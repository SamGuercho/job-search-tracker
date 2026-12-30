// Today: the page to open each morning, in the order things matter: the interview to train for first and the next
// interviews (with readiness), interviews to debrief, applications to send (positions fill fast), follow-ups and
// "probably no answer", then what's waiting, what came back and what to review. The rules are in services/rules.py.
import { call } from "../api.js";
import { proposalText } from "./training.js";
import { addToCalendar, attempt, chatHref, companyLogo, formatSlot, h, mount, promptSheet, studyRow, toast } from "../ui.js";

const chat = (q) => chatHref(q);
const DISMISSED_KEY = "today-dismissed";  // debrief prompts closed on this device (they expire after 3 days anyway)

function dayChip(i) {
  const d = new Date(`${i.date}T00:00:00`);
  const top = i.days === 0 ? "Today" : i.days === 1 ? "Tomorrow" : d.toLocaleDateString(undefined, { weekday: "short" });
  return h("div", { class: `day-chip ${i.days <= 1 ? "soon" : ""}` },
    h("span", { class: "small" }, top), h("b", {}, String(d.getDate())),
    h("span", { class: "small" }, d.toLocaleDateString(undefined, { month: "short" })));
}

function greeting() {
  const hour = new Date().getHours();
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

const inDays = (d) => (d === 0 ? "today" : d === 1 ? "tomorrow" : `in ${d} days`);

function dismissed() {
  try { return JSON.parse(localStorage.getItem(DISMISSED_KEY) || "[]"); } catch { return []; }
}
function dismiss(key) {
  try { localStorage.setItem(DISMISSED_KEY, JSON.stringify([...dismissed().slice(-50), key])); } catch { /* private mode */ }
}

export async function renderToday(root) {
  const [raw, info] = await Promise.all([call("today.get"), call("app.info")]);
  // defaults: an offline copy saved by an older version may lack the newer lists
  const t = { to_apply: [], no_answer: [], debriefs: [], train_first: null, goals: null, study: null, ...raw };
  const study = { today: [], upcoming: [], suggested: [], moved: [], hours_set: true, ...(t.study || {}) };
  const isLink = (s) => /^https?:\/\//.test(s || "");
  const reload = () => renderToday(root);
  const logo = (x, size = 32) => companyLogo({ name: x.company, logo_file: x.logo_file, logo_checked_at: x.logo_checked_at }, size);

  // --------------------------------------------------------------- interviews
  const readiness = (i) => {
    const r = i.readiness || { score: 0, practised: 0, total: null, average: null, weak: [], level: "low" };
    if (i.prep.status === "running") return h("span", { class: "pill warn-pill" }, "Prep being written…");
    const detail = r.total ? `${r.practised}/${r.total} exercises` : r.practised ? `${r.practised} answers` : (i.prep.ready ? "not practised yet" : info.premium ? "no prep yet" : "no practice yet");
    return h("div", { class: "readiness", title: "Exercises practised × your average score on them" },
      h("div", { class: `readiness-bar ${r.level}` }, h("span", { style: `width:${Math.max(r.score, 3)}%` })),
      h("span", { class: "small" }, h("b", {}, `Ready ${r.score}%`), ` · ${detail}`
        + (r.average !== null ? ` · ${r.average}/10` : "") + (r.weak.length ? ` · work on ${r.weak.join(", ")}` : "")));
  };
  // Practise opens the interview's prep page where its practice is: the exercises for the rounds that test the work
  // (coding, design, take-home, case), the flashcards for the others
  const DEEP = ["live_coding", "system_design", "take_home", "case_study"];
  const practiseHref = (i) => `#/company/${i.company_id}/prep/${i.step_id}?tab=${DEEP.includes(i.format) ? "prep" : "cards"}`;

  const interview = (i) => h("div", { class: "today-item" },
    dayChip(i),
    h("div", { class: "today-main" },
      h("a", { href: `#/company/${i.company_id}`, class: "today-title row", style: "gap:8px", dir: "auto" }, logo(i, 22), `${i.step} · ${i.company}`),
      h("div", { class: "small muted" }, [i.time && `${i.time}${i.duration_min ? ` · ${i.duration_min} min` : ""}`, i.position].filter(Boolean).join(" · ")),
      i.location && (isLink(i.location)
        ? h("a", { class: "small", href: i.location, target: "_blank", rel: "noopener" }, "🎥 Join the call")
        : h("div", { class: "small", dir: "auto" }, `📍 ${i.location}`)),
      readiness(i),
      h("div", { class: "row today-actions" },
        i.prep.ready
          ? h("a", { class: "btn small primary", href: practiseHref(i) }, "Practise")
          : h("a", { class: "btn small", href: `#/company/${i.company_id}/prep/${i.step_id}` }, info.premium && i.prep.status !== "running" ? "Prepare" : "Open"),
        i.to_schedule && h("a", { class: "btn small", href: `#/company/${i.company_id}/prep/${i.step_id}?tab=plan&slots=1` }, "📅 Schedule my prep"),
        i.prep.ready && h("a", { class: "btn small", href: `#/company/${i.company_id}/prep/${i.step_id}` }, "Review prep"),
        h("button", { class: "small", title: "Add to calendar", onclick: () => addToCalendar(i.company_id, i.step_id) }, "📅"))));

  const trainFirst = (f) => f && h("a", { class: `card train-first ${f.readiness.level}`, href: f.prep.ready ? practiseHref(f) : `#/company/${f.company_id}/prep` },
    h("div", { class: "today-main" },
      h("div", { class: "small muted" }, "Train first"),
      h("b", { dir: "auto" }, `${f.company}: ${f.step} ${inDays(f.days)}`),
      h("div", { class: "small" }, f.readiness.total
        ? `${f.readiness.practised} of ${f.readiness.total} exercises done · ready ${f.readiness.score}%`
        : f.prep.ready ? `Ready ${f.readiness.score}%` : "No prep yet: prepare, then practise")),
    h("span", { class: "btn small primary" }, f.prep.ready ? "Practise" : "Prepare"));

  // ------------------------------------------------------------ study
  // Today's sessions of the teach/check cycle, the next one, sessions moved because they were missed, and checks
  // suggested for notions that are new to you.
  const moveSession = async (s) => { if (await attempt(() => call("learning.move", { session: s.id }), "Moved to the next free slot")) reload(); };
  const suggestion = (c) => {
    const teach = c.sessions[0];
    return h("div", { class: "today-row" },
      h("span", { class: `score ${teach.score >= 7 ? "good" : "low"}` }, `${teach.score}/10`),
      h("div", { class: "today-main" },
        h("b", { dir: "auto" }, c.topic),
        h("div", { class: "small muted", dir: "auto" }, c.reason === "new notion"
          ? "New for you: two short checks in the coming days fix it in memory." : "Your first good score on it: two checks will show it's not luck."),
        h("div", { class: "row today-actions" },
          study.hours_set
            ? h("button", { class: "small primary", onclick: async () => {
              if (await attempt(() => call("learning.accept", { courses: [c.id] }), "Checks scheduled")) reload();
            } }, "Schedule 2 checks")
            : h("a", { class: "btn small primary", href: "#/profile" }, "Set your study hours first"),
          h("button", { class: "small", onclick: async () => {
            if (await attempt(() => call("learning.decline", { courses: [c.id] }))) reload();
          } }, "No thanks"))));
  };
  // The sessions that prepare an interview (flashcards, rehearsal, check), and what their results call for
  const training = { today: [], upcoming: [], missed: [], unscheduled: [], proposals: [], ...(study.training || {}) };
  const planHref = (s) => `#/company/${s.company_id}/prep/${s.step}?tab=plan`;
  const slotsHref = (s) => `${planHref(s)}&slots=1`;
  const trainingRow = (s, note, action, href = planHref(s)) => h("div", { class: "study-row" },
    h("span", { class: "chip on" }, "Prep"),
    h("div", { class: "today-main" }, h("b", { dir: "auto" }, s.label || s.step_name),
      h("div", { class: "small muted", dir: "auto" }, note)),
    h("div", { class: "row today-actions" }, h("a", { class: "btn small primary", href }, action)));
  const trainingRows = () => [
    ...training.missed.map((s) => trainingRow(s, `Missed (${formatSlot(s.start)}) · ${s.company}`, "New slot", slotsHref(s))),
    ...training.today.map((s) => trainingRow(s, `${s.start.slice(11, 16)} · ${s.duration_min} min · ${s.company}`, "Open")),
    ...training.unscheduled.map((s) => trainingRow({ ...s, label: s.labels.join(", ") }, `No slot yet · ${s.company}`, "Choose a slot", slotsHref(s))),
    ...training.proposals.map((p) => trainingRow({ ...p, label: "" }, `${p.company} · ${proposalText(p)}`, "See")),
    !training.today.length && training.upcoming[0] && h("div", { class: "small muted" }, "Next prep session: ",
      h("a", { href: planHref(training.upcoming[0]) }, `${training.upcoming[0].label} · ${training.upcoming[0].company}`), `, ${formatSlot(training.upcoming[0].start)}`),
  ];
  const studyCard = () => {
    const next = study.upcoming[0];
    const rows = [
      ...trainingRows(),
      ...study.today.map((s) => studyRow(s, { onMove: moveSession })),
      !study.today.length && next && h("div", { class: "small muted" }, "Nothing today. Next: ", h("b", {}, `${next.label} · ${next.topic}`), `, ${formatSlot(next.start)}`),
      ...study.moved.map((s) => h("div", { class: "small muted" }, `Missed, moved: ${s.label} · ${s.topic} → ${s.start ? formatSlot(s.start) : "no free slot"}`)),
      study.suggested.length > 0 && h("div", { class: "group-label small muted" }, "Checks to schedule"),
      ...study.suggested.map(suggestion),
    ].filter(Boolean);
    return rows.length > 0 && h("section", { class: "card today-card" }, h("h2", {}, "Study", h("span", { class: "small muted" }, " learn, then check")), rows);
  };

  // ------------------------------------------------------------ weekly goals
  const goals = (g) => {
    if (!g) return null;
    const bar = (label, x, href) => x && h("a", { class: "goal", href },
      h("div", { class: "row" }, h("span", { class: "small" }, label), h("span", { class: "spacer" }),
        h("b", { class: x.done >= x.goal ? "done" : "" }, `${x.done}/${x.goal}`)),
      h("div", { class: `readiness-bar ${x.done >= x.goal ? "good" : ""}` }, h("span", { style: `width:${Math.min(100, Math.max(3, (100 * x.done) / x.goal))}%` })));
    return h("section", { class: "card goals" },
      h("div", { class: "row" }, h("b", {}, "This week"), h("span", { class: "spacer" }),
        h("a", { class: "small muted", href: "#/profile" }, g.days_left === 0 ? "last day" : `${g.days_left} days left · goals`)),
      h("div", { class: "goal-grid" },
        bar("Applications sent", g.applications, "#/today"),
        bar("Practice answers", g.practice_answers, "#/practice")));
  };

  // ------------------------------------------------------------ debriefs
  const debrief = (d) => {
    const key = `debrief:${d.step_id}:${d.date}`;
    if (dismissed().includes(key)) return null;
    const when = d.days_ago === 1 ? "yesterday" : `${d.days_ago} days ago`;
    return h("div", { class: "today-row debrief" },
      logo(d),
      h("div", { class: "today-main" },
        h("b", { dir: "auto" }, `${d.step} · ${d.company}`),
        h("div", { class: "small muted" }, `${when}. Debrief it while it's fresh, and send a thank-you note within 24 hours.`),
        h("div", { class: "row today-actions" },
          h("a", { class: "btn small primary", href: chat(`My ${d.step} at ${d.company} was ${when}. Debrief me: ask me how it went (questions, what went well, what didn't), save notes on that step, mark it done, and tell me what to work on next.`) }, "Debrief"),
          h("a", { class: "btn small", href: `#/company/${d.company_id}` }, "Add the recording"),
          h("a", { class: "btn small", href: chat(`Draft a short thank-you note for my ${d.step} at ${d.company} (${when}). Ask me who I met and one thing we discussed if you don't know.`) }, "Thank-you note"))),
      h("button", { class: "ghost icon", title: "Hide", "aria-label": "Hide", onclick: (e) => { dismiss(key); e.target.closest(".today-row").remove(); } }, "✕"));
  };

  // ------------------------------------------------------------ to apply
  const toApply = (a) => h("div", { class: "today-row" },
    logo(a),
    h("div", { class: "today-main" },
      h("a", { href: `#/company/${a.company_id}`, class: "today-title", dir: "auto" }, a.company),
      h("div", { class: "small muted", dir: "auto" }, [a.position, a.cv_ready ? "CV ready" : "no CV yet"].filter(Boolean).join(" · "),
        a.job_url && h("a", { href: a.job_url, target: "_blank", rel: "noopener", title: "The job posting" }, " ↗")),
      (a.fit || []).length > 0 && h("div", { class: "small fit-warning", dir: "auto", title: "Compared with what you're looking for (Profile)" },
        `⚠ ${a.fit.join(" · ")}`),
      a.stale
        ? h("div", { class: "row today-actions" }, h("span", { class: "small" }, `Added ${a.age} days ago. Still interested?`),
          h("button", { class: "small", onclick: () => drop(a) }, "Drop it"),
          h("button", { class: "small", onclick: () => snooze(a, "Kept: asked again in 2 weeks") }, "Keep"))
        : [referral(a), h("div", { class: "row today-actions" },
          !a.cv_ready && h("a", { class: "btn small", href: chat(`Make my CV for ${a.company}${a.position ? ` (${a.position})` : ""}.`) }, "Make CV"),
          a.applied_step_id && a.referral !== "no_answer" && h("button", { class: `small ${a.cv_ready ? "primary" : ""}`, onclick: () => markApplied(a) }, "✓ Applied"))]),
    h("span", { class: `age ${a.level}`, title: "Days since you added it: positions fill fast" }, `${a.age}d`));

  // A referral multiplies the chances: ask the referee; no answer in 24 h: find another one or apply directly
  const myLinkedin = t.me?.linkedin ? ` My LinkedIn: ${t.me.linkedin}.` : "";
  const role = (a) => `the ${a.position || "open"} role at ${a.company}${a.job_url ? ` (${a.job_url})` : ""}`;
  const peopleSearch = (a) => `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(a.company)}&network=%5B%22F%22%2C%22S%22%5D`;
  const tried = (a) => (a.referees_tried || []).length;
  const triedNote = (a) => tried(a) ? ` · tried before: ${a.referees_tried.join(", ")}` : "";
  const ago = (hours) => hours < 1 ? "just now" : hours < 24 ? `${hours}h ago` : `${Math.floor(hours / 24)}d ago`;
  const referral = (a) => {
    if (a.referral === "none" && a.contacts_count) {
      const p = a.contacts[0];
      return h("div", { class: "row today-actions referral none" },
        h("span", { class: "small", dir: "auto" }, "🤝 You know ", h("a", { href: p.url, target: "_blank", rel: "noopener" }, h("b", {}, p.name)),
          p.position ? ` (${p.position})` : "", a.contacts_count > 1 ? ` and ${a.contacts_count - 1} more` : "", " there",
          h("span", { class: "muted" }, triedNote(a))),
        h("button", { class: "small primary", onclick: () => makeReferee(a, p.name) }, `Ask ${p.name.split(" ")[0]}`),
        a.contacts_count > 1 && h("a", { class: "btn small", href: `#/company/${a.company_id}` }, "See all"));
    }
    if (a.referral === "none") {
      return h("div", { class: "row today-actions referral none" },
        h("span", { class: "small muted", dir: "auto" }, "No referee yet", triedNote(a)),
        h("a", { class: "btn small", href: peopleSearch(a), target: "_blank", rel: "noopener", title: "Your 1st and 2nd-degree connections there" }, "Find one on LinkedIn ↗"),
        h("button", { class: "small", onclick: () => setReferee(a) }, "+ Referee"));
    }
    const first = a.referee.split(" ")[0];
    const ask = chat(`Draft a short, warm LinkedIn message to ${a.referee} asking if they'd refer me for ${role(a)}. Say in one line why I fit, from my CV.${myLinkedin}`);
    if (a.referral === "no_answer") {
      return h("div", { class: "row today-actions referral no_answer" },
        h("span", { class: "small", dir: "auto" }, "🤝 Did ", h("b", {}, a.referee), ` answer you? Asked ${ago(a.asked_hours)}`,
          tried(a) ? h("span", { class: "muted" }, ` · ${tried(a) + 1} people asked here`) : ""),
        h("button", { class: "small primary", onclick: () => outcome(a, "referred", `${first} referred you: marked Applied`) }, `✓ ${first} referred me`),
        h("button", { class: "small", onclick: () => outcome(a, "no_answer", "Find someone else, or apply directly") }, "Find a new one"),
        a.applied_step_id && h("button", { class: "small", onclick: () => markApplied(a) }, "Apply directly"));
    }
    return h("div", { class: `row today-actions referral ${a.referral}` },
      h("span", { class: "small", dir: "auto" }, "🤝 ", h("b", {}, a.referee),
        a.referral === "to_ask" ? " · not asked yet" : ` · asked ${ago(a.asked_hours)}: waiting 24h for an answer`,
        tried(a) ? h("span", { class: "muted" }, ` · referee #${tried(a) + 1} here`) : ""),
      a.referral === "to_ask" && h("a", { class: "btn small primary", href: ask }, `Message ${first}`),
      a.referral === "to_ask" && h("button", { class: "small", onclick: () => asked(a, `Asked ${a.referee}: you'll be asked in 24h if they answered`) }, "✓ Asked"),
      a.referral === "asked" && h("button", { class: "small", onclick: () => outcome(a, "referred", `${first} referred you: marked Applied`) }, `✓ ${first} referred me`));
  };
  const outcome = async (a, kind, msg) => {
    if (await attempt(() => call("company.referral", { company: a.company_id, outcome: kind }), msg)) reload();
  };
  const setReferee = async (a) => {
    const name = await promptSheet("Who can refer you there? Today will remind you to ask them.", "", { title: `Referee at ${a.company}`, ok: "Save", placeholder: "e.g. Dana Levi" });
    if (name?.trim() && await attempt(() => call("company.referral", { company: a.company_id, referee: name, asked: false }), `${name.trim()} added`)) reload();
  };
  const makeReferee = async (a, name) => {
    if (await attempt(() => call("company.referral", { company: a.company_id, referee: name, asked: false }), `${name} added as your referee`)) reload();
  };
  const asked = async (a, msg) => {
    if (await attempt(() => call("company.referral", { company: a.company_id, asked: true }), msg)) reload();
  };

  const markApplied = async (a) => {
    if (await attempt(() => call("process.set_state", { company: a.company_id, step: a.applied_step_id, state: "done" }), `${a.company}: applied`)) reload();
  };
  const drop = async (a) => {
    if (await attempt(() => call("process.close", { company: a.company_id, reason: "Not interested anymore" }), `${a.company} dropped (reopen it from its page)`)) reload();
  };
  const snooze = async (a, msg) => {
    if (await attempt(() => call("today.snooze", { company: a.company_id, days: 14 }), msg)) reload();
  };

  // ----------------------------------------------------- follow-ups, no answer
  const followUp = (f) => h("div", { class: "today-row" },
    logo(f),
    h("a", { href: `#/company/${f.company_id}`, class: "today-main" },
      h("b", { dir: "auto" }, f.company), h("div", { class: "small muted", dir: "auto" }, f.why)),
    h("span", { class: "app-days due" }, `${f.days}d`),
    h("button", {
      class: "small", title: "I followed up today (resets the counter)", onclick: async (e) => {
        if (await attempt(() => call("company.log_update", { id: f.company_id, by: "me" }), `Follow-up logged for ${f.company}`)) {
          e.target.closest(".today-row").remove();
        }
      },
    }, "✓ Followed up"));

  const noAnswer = (n) => h("div", { class: "today-row" },
    logo(n),
    h("div", { class: "today-main" },
      h("a", { href: `#/company/${n.company_id}`, class: "today-title", dir: "auto" }, n.company),
      h("div", { class: "small muted", dir: "auto" }, `${n.why}${n.position ? ` · ${n.position}` : ""}`),
      h("div", { class: "row today-actions" },
        h("button", {
          class: "small", onclick: async () => {
            if (await attempt(() => call("process.close", { company: n.company_id, reason: "No answer" }), `${n.company} closed: no answer (reopen it from its page if they reply)`)) reload();
          },
        }, "Close: no answer"),
        h("button", { class: "small", onclick: () => snooze(n, "Asked again in 2 weeks") }, "Keep waiting"))));

  // ------------------------------------------------------------------ others
  const item = (r) => h("a", { class: "today-row", href: r.what === "Debrief ready" ? `#/debriefs/${r.recording_id}` : `#/company/${r.company_id}` },
    h("div", { class: "today-main" }, h("b", {}, r.what), h("div", { class: "small muted", dir: "auto" },
      [r.company, r.step, r.detail].filter(Boolean).join(" · "))), h("span", { class: "chev" }, "›"));

  const review = (e) => h("a", { class: "today-row", href: `#/company/${e.company_id}/prep/company?tab=exercises` },
    h("span", { class: `score ${e.last_score >= 7 ? "good" : "low"}` }, `${e.last_score}/10`),
    h("div", { class: "today-main" }, h("b", { dir: "auto" }, e.exercise), h("div", { class: "small muted" }, `${e.company} · ${e.capability || e.topic || e.kind}`)),
    h("span", { class: "chev" }, "›"));

  // News found in the user's email: what happened and what Apply does; nothing changes until they tap it
  const mailRow = (e) => {
    const row = h("div", { class: "today-row mail-row" },
      h("div", { class: "today-main" },
        h("b", { dir: "auto" }, h("a", { href: `#/company/${e.company_id}` }, e.company), ` · ${e.label}`),
        h("div", { class: "small", dir: "auto" }, e.summary || e.subject),
        h("div", { class: "small muted", dir: "auto" }, `${e.action} · ${e.received_at.slice(0, 16).replace("T", " ")} · ${e.subject}`),
        h("div", { class: "row", style: "margin-top:6px" },
          h("button", { class: "small primary", onclick: async (ev) => {
            ev.target.disabled = true;
            const r = await attempt(() => call("mail.apply", { update: e.id }));
            if (r) { toast(`${e.company}: ${r.applied.result}`); renderToday(root); } else ev.target.disabled = false;
          } }, "Apply"),
          h("button", { class: "small", onclick: (ev) => {
            // one tap more says what was wrong (the monitor counts it; nothing about the email itself)
            const reasons = [["wrong_application", "Wrong application"], ["wrong_kind", "Misread"], ["not_news", "Not news"], ["already_done", "Already done"]];
            const dismiss = async (reason) => { if (await attempt(() => call("mail.dismiss", { update: e.id, reason }))) row.remove(); };
            ev.target.parentElement.replaceWith(h("div", { class: "row", style: "margin-top:6px;flex-wrap:wrap" },
              h("span", { class: "small muted" }, "Why?"),
              reasons.map(([value, label]) => h("button", { class: "small", onclick: () => dismiss(value) }, label)),
              h("button", { class: "small ghost", onclick: () => dismiss("") }, "Just dismiss")));
          } }, "Dismiss"))));
    return row;
  };

  const card = (title, items, extra, note) => {
    const shown = items.filter(Boolean);
    return shown.length > 0 && h("section", { class: "card today-card" }, h("h2", {}, title, note && h("span", { class: "small muted" }, ` ${note}`)), shown, extra);
  };
  const debriefs = t.debriefs.map(debrief).filter(Boolean);
  const nothing = !t.interviews.length && !t.follow_ups.length && !t.no_answer.length && !t.to_apply.length && !debriefs.length
    && !t.waiting.length && !(t.mail || []).length && !t.recent.length && !t.practice.to_review.length && !study.today.length && !study.upcoming.length && !study.suggested.length
    && !trainingRows().some(Boolean);
  const date = new Date(`${t.date}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  const urgentApply = t.to_apply.filter((a) => a.level !== "new").length;
  const withReferee = t.to_apply.filter((a) => a.referee);
  const noReferee = t.to_apply.filter((a) => !a.referee);

  mount(root,
    h("div", { class: "page-head" },
      h("div", {}, h("h1", { dir: "auto" }, greeting() + (t.me?.greeting ? `, ${t.me.greeting}` : "")), h("div", { class: "sub muted" }, date))),
    (t.server || []).length > 0 && h("div", { class: "card server-warning", role: "status" },
      h("b", {}, "Server"), (t.server || []).map((w) => h("p", { class: "small" }, w))),
    h("div", { class: "today-stats" },
      h("a", { href: "#/today" }, h("b", {}, t.week.interviews_next_7_days), "interviews this week"),
      h("a", { href: "#/today" }, h("b", { class: urgentApply ? "due" : "" }, t.to_apply.length), "to apply"),
      h("a", { href: "#/today" }, h("b", { class: t.follow_ups.length + t.no_answer.length ? "due" : "" }, t.follow_ups.length + t.no_answer.length), "to follow up"),
      h("a", { href: "#/practice" }, h("b", {}, t.practice.to_review.length), "to review")),
    goals(t.goals),
    trainFirst(t.train_first),
    nothing && h("div", { class: "card empty" }, h("h2", {}, "Nothing urgent today"),
      h("p", { class: "muted" }, "No interview coming, nothing to apply to or follow up. A good moment to add a job or practise."),
      h("div", { class: "row", style: "justify-content:center" },
        h("a", { class: "btn primary", href: chat("Add this job and make my CV: ") }, "+ Add a job"),
        h("a", { class: "btn", href: "#/practice" }, "Practise"))),
    h("div", { class: "today-grid" },
      h("div", { class: "stack" },
        card("From your email", (t.mail || []).map(mailRow), null, "nothing changes until you apply"),
        card("Next interviews", t.interviews.map(interview)),
        studyCard(),
        card("How did it go?", debriefs),
        card("To apply", [
          withReferee.length > 0 && noReferee.length > 0 && h("div", { class: "group-label small muted" }, "With a referee"),
          withReferee.map(toApply),
          withReferee.length > 0 && noReferee.length > 0 && h("div", { class: "group-label small muted" }, "No referee yet: find one before applying"),
          noReferee.map(toApply)].flat(), null, "oldest first: positions fill fast")),
      h("div", { class: "stack" },
        card("Follow-ups due", t.follow_ups.map(followUp)),
        card("Probably no answer", t.no_answer.map(noAnswer), null, "nothing closes by itself"),
        card("Waiting for you", t.waiting.map(item)),
        card("Just in", t.recent.map(item)),
        card("To review", t.practice.to_review.map(review),
          h("a", { class: "btn small", href: chat("Quiz me on my weak spots: pick from my practice profile's to-review list.") }, "Quiz me on my weak spots")),
        t.practice.needs_work.length > 0 && h("section", { class: "card today-card" }, h("h2", {}, "Needs work"),
          h("p", { class: "small" }, t.practice.needs_work.join(" · ")), h("a", { class: "small", href: "#/practice" }, "See your progress ›")))));
}
