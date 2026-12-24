// Interview prep page of an application: #/company/<id>/prep[/<section>][?tab=…]. On top, how ready the user is for the
// next interview. On the left, "Company & role" (the shared prep: research, what the job needs, exercises) and each
// interview (its own prep, flashcards, rehearsal and notes). One section and one tab at a time.
import { call, fileUrl } from "../api.js";
import { attempt, chatHref, clamp, companyLogo, confirmSheet, factTiles, formatDate, formatSlot, h, markdown, mount, studyRow } from "../ui.js";
import { domainList } from "./flashcards.js";
import { interviewPanel } from "./interviews.js";
import { researchSection } from "./research.js";

const SHARED_TABS = [["overview", "Overview"], ["needs", "What the job needs"], ["exercises", "Exercises"], ["questions", "Questions & sources"]];
const LEVEL_CLS = { ready: "ok", close: "warn", not_yet: "bad" };

export async function renderPrep(root, id, section = "", params = new URLSearchParams()) {
  const [company, info] = await Promise.all([call("company.get", { id }), call("app.info")]);
  let list = await call("interview.list", { company: id }).catch(() => []);
  let prep = await call("prep.get", { company: id });
  let practiceLog = await call("practice.history", { company: id }).catch(() => []);
  let prepLanguage = (await call("profile.get").catch(() => null))?.interview_language || "English";
  let courses = await call("learning.courses", { company: id }).catch(() => []);
  const bank = (await call("story.list").catch(() => null))?.stories ?? null;  // the user's stories (null: not loaded)
  let checked = await sharedChecks();
  let proposal = null;  // study slots proposed, not accepted yet
  let research = await call("research.list", { company: id }).catch(() => []);

  const today = new Date().toISOString().slice(0, 10);
  const nextOf = (l) => l.find((s) => s.state === "planned" && (!s.date || s.date.slice(0, 10) >= today)) || l.find((s) => s.state !== "done");
  const next = nextOf(list);
  // the section shown: "company", or an interview's step id (default: the next interview once it has a prep)
  const current = section && (section === "company" || section === "research" || list.some((s) => s.step === section)) ? section
    : next?.prep === "done" ? next.step : "company";
  let tab = params.get("tab") || "";
  const setTab = (key) => {
    tab = key;
    history.replaceState(null, "", `#/company/${id}/prep/${current}?tab=${key}`);
  };

  async function sharedChecks() {  // every checked assumption of the application, by claim (latest wins)
    const all = await Promise.all(list.map((s) => call("interview.notes.get", { company: id, step: s.step }).catch(() => null)));
    const out = {};
    for (const n of all.filter(Boolean)) for (const c of n.checks) if (c.verdict !== "unchecked") out[c.claim.trim().toLowerCase()] = { ...c, step: n.step_name };
    return out;
  }

  // ------------------------------------------------------------------ head
  const languagePicker = () => info.premium && h("label", { class: "small muted row", style: "gap:6px" }, "Prep language",
    h("select", { onchange: (e) => { prepLanguage = e.target.value; } },
      [["English", "English"], ["Hebrew", "Hebrew · עברית"], ["French", "French"]].map(([v, label]) => h("option", { value: v, selected: v === prepLanguage }, label))));

  const header = () => h("div", { class: "page-head" },
    h("div", {},
      h("a", { href: `#/company/${id}`, class: "small" }, `← ${company.name}`),
      h("div", { class: "company-title" }, companyLogo(company, 40), h("h1", {}, "Interview prep")),
      h("div", { class: "sub muted" }, `${company.name}${company.position ? ` · ${company.position}` : ""}`)),
    languagePicker());

  const days = (date) => Math.round((new Date(date.slice(0, 10)) - new Date(today)) / 86_400_000);
  const readyBanner = () => {
    const next = nextOf(list);  // (fresh: the list is reloaded when a card is answered)
    if (!next) return null;
    const r = next.readiness;
    const d = next.date && days(next.date);
    const when = next.date ? `${formatDate(next.date.slice(0, 10))}${next.time ? ` ${next.time}` : ""}${d >= 0 ? ` · ${d === 0 ? "today" : d === 1 ? "tomorrow" : `in ${d} days`}` : ""}` : "no date yet";
    const go = (t) => `#/company/${id}/prep/${next.step}?tab=${t}`;
    return h("div", { class: "card prep-banner" },
      h("div", { class: "row", style: "flex-wrap:nowrap;align-items:flex-start" },
        h("div", { style: "flex:1;min-width:0" },
          h("div", { class: "small muted" }, "Next interview"),
          h("div", { class: "row" }, h("b", { style: "font-size:16px" }, next.name), h("span", { class: "muted" }, when)),
          r ? [h("div", { class: "row small", style: "margin-top:6px" },
            h("span", { class: `chip ${LEVEL_CLS[r.level] || ""}` }, `ready ${r.score}%`),
            r.qualified != null && [h("span", { title: "Foundation cards: the field's general knowledge" }, `Qualified ${r.qualified}%`), "·",
              h("span", { title: "Applied cards: this company's situation, the company and the role" }, `Fit ${r.fit}%`)],
            h("span", { class: "muted" }, `${r.reviewed} / ${r.total} cards answered`),
            r.carried > 0 && h("span", { class: "muted", title: "Foundation cards you answered right in another deck recently: they count as known until you answer them here" },
              `· ${r.carried} carried over`)),
          r.reviewed > 0 && r.review_first?.length > 0 && h("div", { class: "small muted" }, "Review first: ", r.review_first.slice(0, 3).join(", "))]
            : h("div", { class: "small muted", style: "margin-top:6px" }, next.prep === "done"
              ? "No flashcards in this prep yet: prepare it again to get a deck and a readiness score."
              : "Not prepared yet: its prep writes the pitch, the likely questions and the flashcards."),
          next.training?.next && h("div", { class: "small", style: "margin-top:4px" }, next.training.next.late ? "Session missed: " : "Next session: ",
            h("b", {}, next.training.next.label), ` · ${formatSlot(next.training.next.start)}`)),
        h("div", { class: "row", style: "flex:none" },
          r && h("a", { class: "btn primary", href: go("plan") }, next.training ? "My sessions" : "📅 Schedule my prep"),
          r ? h("a", { class: "btn", href: go("cards") }, "Flashcards")
            : h("a", { class: "btn", href: go("prep") }, "Open"))));
  };

  // ------------------------------------------------------------------- nav
  const nav = () => {
    const item = (key, label, sub, chips) => h("a", { class: `prep-nav-item${current === key ? " on" : ""}`, href: `#/company/${id}/prep/${key}` },
      h("div", { class: "row", style: "flex-wrap:nowrap;gap:6px" }, h("span", { class: "prep-nav-name", dir: "auto" }, label), chips),
      sub && h("div", { class: "small muted" }, sub));
    const sharedState = (prep?.run || prep)?.status;
    const active = research.filter((j) => j.status === "queued" || j.status === "running").length;
    const toReview = research.filter((j) => j.status === "done" && !j.dismissed).reduce((n, j) => n + j.counts.pending, 0);
    return h("nav", { class: "prep-nav" },
      item("company", "Company & role", sharedState === "running" ? "preparing…" : prep?.status === "done" ? "research, exercises" : "not prepared"),
      h("div", { class: "prep-nav-label small muted" }, "Interviews"),
      list.length ? list.map((s) => item(s.step, s.name,
        [info.interview_formats?.[s.format], s.date && formatDate(s.date.slice(0, 10)), s.state === "done" && "done"].filter(Boolean).join(" · "),
        h("span", { "data-ready": s.step }, s.readiness && h("span", { class: `chip ${LEVEL_CLS[s.readiness.level] || ""}` }, `${s.readiness.score}%`))))
        : h("p", { class: "small muted", style: "padding:0 10px" }, "No interview yet: add a step in the process on the application page."),
      h("div", { class: "prep-nav-label small muted" }, "Learn more"),
      item("research", "Domain research", active ? "researching…" : toReview ? `${toReview} cards to review` : "a field you don't master",
        (active || toReview) ? h("span", { class: `chip ${active ? "warn" : "on"}` }, active ? "⏳" : String(toReview)) : null));
  };

  // ----------------------------------------------------------- shared prep
  const sharedSection = () => {
    const p = prep;
    const run = p?.run || (p && p.status !== "done" ? p : null);
    const running = run?.status === "running";
    const start = info.premium && h("button", {
      class: p?.status === "done" ? "small" : "small primary", disabled: running, onclick: async () => {
        if (p?.status === "done" && !(await confirmSheet("A new version is written; the current one stays available in the version list.",
          { title: "Prepare again?", ok: "Prepare" }))) return;
        const started = await attempt(() => call("prep.start", { company: id, language: prepLanguage }), "Preparation started: it takes a few minutes");
        if (started) { prep = await call("prep.get", { company: id }); render(); poll(); }
      },
    }, running ? "Preparing…" : p?.status === "done" ? "Prepare again" : "✨ Prepare");
    const done = p?.status === "done";
    const latest = done && (!p.versions.length || p.id === p.versions[p.versions.length - 1].id);
    const current = SHARED_TABS.some(([k]) => k === tab) ? tab : "overview";
    return h("div", { class: "stack-tight" },
      h("div", { class: "row" }, h("h2", { style: "margin:0" }, "Company & role"), h("span", { class: "spacer" }), versionPicker(p), start),
      h("div", { class: "row small muted" },
        done ? [`By ${p.by} · ${(p.finished_at || "").replace("T", " ").slice(0, 16)}`,
          latest && p.file && [" · ", h("a", { href: fileUrl(p.file), target: "_blank" }, "📄 Interview_Prep.md")]]
          : "Written once for all the interviews: the company research, what the job needs, and the exercises.",
        info.premium && !running && [h("span", { class: "spacer" }), "Covered by your ChatGPT plan: no API cost."]),
      !p && h("p", { class: "muted" }, info.premium
        ? "Research on the company, the likely interview process, what the job needs, technical exercises with solutions and grading rubrics, and the story questions to expect. Takes a few minutes."
        : "No prep yet. Ask an AI assistant connected to the tracker (MCP) to write one with prep.brief and prep.save."),
      running && h("p", {}, `⏳ Being prepared by ${run.by} since ${run.requested_at.slice(11, 16)}. This takes a few minutes: you can leave this page.`),
      run?.status === "error" && h("div", { class: "result warn card" }, "The last preparation failed: ", run.error),
      done && [
        h("div", { class: "iv-tabs" }, SHARED_TABS.map(([key, label]) => h("button", {
          class: `iv-tab${current === key ? " on" : ""}`, onclick: () => { setTab(key); render(); },
        }, label))),
        h("div", { class: "stack-tight", style: "padding-top:12px" }, { overview, needs, exercises, questions }[current](p.result))]);
  };

  const versionPicker = (p) => p?.versions?.length > 1 && h("label", { class: "small muted row" }, "Version ",
    h("select", {
      onchange: async (e) => { prep = await call("prep.get", { company: id, version: e.target.value }); render(); },
    }, [...p.versions].reverse().map((v, i) => h("option", { value: v.id, selected: v.id === p.id },
      `${(v.finished_at || "").replace("T", " ").slice(0, 16)}${i === 0 ? " (latest)" : ""}`))));

  const block = (title, content) => h("section", { class: "prep-block" }, h("h3", {}, title), h("div", { class: "md" }, content));

  const overview = (r) => [
    r.one_liner && h("p", { class: "one-liner", dir: "auto" }, r.one_liner),
    factTiles(r.glance),
    block("The company", clamp(markdown(r.company_summary), r.glance?.length ? 4 : 7)),
    h("div", { class: "prep-cols" },
      block("Likely interview process", clamp(markdown(r.interview_process), 6)),
      block("Your angle", clamp(markdown(r.candidate_angle), 6)))];

  const needs = (r) => [
    (r.domains || []).length
      ? block("What the job needs", [h("p", { class: "small muted" }, "The fields of knowledge this job needs, most important first, with what someone qualified in each knows. Each interview's flashcards check them."),
        domainList(r.domains)])
      : h("p", { class: "small muted" }, "This prep was written before the domain map existed: prepare again to see what the job needs, field by field."),
    (prep.added_domains || []).length > 0 && block("Added by your research", [
      h("p", { class: "small muted" }, "Fields you researched and added: the next preps build on them."), domainList(prep.added_domains)]),
    h("div", { class: "row" }, h("span", { class: "small muted" }, "A field missing, or one you don't master?"),
      h("a", { class: "btn small", href: `#/company/${id}/prep/research` }, "＋ Research a new domain")),
    block("Focus topics", h("ul", {}, r.focus_topics.map((t) => h("li", { dir: "auto" }, t))))];

  const questions = (r) => [
    block("Questions to ask them", h("ul", {}, r.questions_to_ask.map((q) => h("li", { dir: "auto" }, q)))),
    (r.assumptions || []).length > 0 && block("Assumptions to check in the interviews", h("ul", {}, r.assumptions.map((a) => {
      const c = checked[a.claim.trim().toLowerCase()];
      return h("li", { dir: "auto" },
        h("span", { class: c?.verdict === "wrong" ? "strike" : "" }, a.claim), h("span", { class: "small muted" }, ` (${a.basis})`), " ",
        c?.verdict === "right" && h("span", { class: "chip ok", title: `Checked after: ${c.step}` }, "✓ right"),
        c?.verdict === "unclear" && h("span", { class: "chip warn", title: `Checked after: ${c.step}` }, "partly"),
        c?.verdict === "wrong" && h("span", { class: "chip bad", title: `Checked after: ${c.step}` }, "✗ wrong"),
        c?.correction && h("div", { class: "small" }, h("b", {}, "Actually: "), c.correction));
    }))),
    block("Sources", h("ul", {}, r.sources.map((s) => h("li", { dir: "auto" }, /^https?:\/\//.test(s) ? h("a", { href: s, target: "_blank" }, s) : s))))];

  // ------------------------------------------------------------- exercises
  const scores = () => {  // practice scores per exercise title (from the log, newest first)
    const out = {};
    for (const a of practiceLog) (out[a.exercise] ??= []).push(a.score);
    return out;
  };
  const scoreBadge = (list) => list && h("span", { class: `score ${list[0] >= 7 ? "good" : "low"}`, title: `Scores, newest first: ${list.join(", ")}` },
    `${list[0]}/10${list.length > 1 ? ` · ${list.length} tries` : ""}`);

  const exercises = (r) => {
    const byTitle = scores();
    const numbered = r.exercises.map((e, i) => ({ e, n: i + 1 }));
    const technical = numbered.filter(({ e }) => e.category !== "story");
    const told = numbered.filter(({ e }) => e.category === "story");
    // The stories for a story question: those the prep named (if they still exist), else the user's stories tagged
    // with its competency (written after the prep)
    const storiesFor = (e) => {
      if (!bank) return { titles: e.stories || [], guessed: false };
      const named = (e.stories || []).filter((t) => bank.some((b) => b.title.toLowerCase() === t.toLowerCase()));
      if (named.length) return { titles: named, guessed: false };
      const want = (e.competency || "").toLowerCase();
      return { titles: want ? bank.filter((b) => b.competencies.some((c) => c.toLowerCase() === want)).map((b) => b.title) : [], guessed: true };
    };
    const practice = (i, e) => h("a", {
      class: "btn small", href: chatHref(`Let's practice exercise ${i} ("${e.title}") of my ${company.name} interview prep. Give me the exercise, then grade my answer with the rubric.`),
    }, "Practice with the assistant");
    return [
      technical.length > 0 && h("section", { class: "prep-block" }, h("h3", {}, `Technical exercises (${technical.length})`),
        technical.map(({ e, n }) => h("details", { class: "exercise" },
          h("summary", {}, h("b", {}, `${n}. ${e.title}`), h("span", { class: "small muted" }, ` · ${e.kind} · ${e.difficulty} `),
            scoreBadge(byTitle[e.title])),
          h("div", { class: "md" },
            h("p", { class: "small muted" }, h("i", {}, "Why they'd ask it: "), e.why),
            markdown(e.prompt),
            h("div", { class: "row" }, practice(n, e)),
            h("details", {}, h("summary", { class: "small" }, "Solution, rubric and strong answer"),
              markdown(e.solution),
              h("p", { class: "md-h" }, "Rubric (10 points)"),
              h("ul", {}, e.rubric.map((pt) => h("li", { dir: "auto" }, `${pt.point} (${pt.points})`))),
              h("p", { class: "md-h" }, "Strong answer"), markdown(e.strong_answer),
              h("p", { class: "md-h" }, "Common mistakes"), h("ul", {}, e.common_mistakes.map((m) => h("li", { dir: "auto" }, m)))))))),
      told.length > 0 && h("section", { class: "prep-block" }, h("h3", {}, `Story questions (${told.length})`),
        h("p", { class: "small muted" }, "“Tell me about a time…”: answered with one of your true stories, not a solution to learn. ", h("a", { href: "#/stories" }, "Your stories ›")),
        told.map(({ e, n }) => h("details", { class: "exercise" },
          h("summary", {}, h("b", {}, `${n}. ${e.title}`), h("span", { class: "small muted" }, ` · ${e.competency || e.kind} `),
            storiesFor(e).titles.length ? h("span", { class: "chip ok" }, "story ready") : h("span", { class: "chip unknown" }, "no story yet"),
            scoreBadge(byTitle[e.title])),
          h("div", { class: "md" },
            h("p", { class: "small muted" }, h("i", {}, "Why they'd ask it: "), e.why),
            markdown(e.prompt),
            h("p", {}, h("b", {}, "Your story: "), storiesFor(e).titles.length
              ? [storiesFor(e).titles.map((t, i) => [i ? ", " : "", h("a", { href: "#/stories" }, t)]),
                storiesFor(e).guessed && h("span", { class: "small muted" }, ` (tagged “${e.competency}”)`)]
              : ["none fits yet. ", h("a", { href: chatHref(`Help me write a story for this ${company.name} interview question: "${e.prompt}". Ask me one question at a time, then save it in my story bank.`) }, "Write it with the assistant →")]),
            h("div", { class: "row" }, h("a", {
              class: "btn small", href: chatHref(`Ask me story question ${n} ("${e.title}") of my ${company.name} interview prep, as the interviewer would. I'll answer with my story; then grade how I told it with the rubric and record it.`),
            }, "Practice with the assistant")),
            h("details", {}, h("summary", { class: "small" }, "How to answer and what they listen for"),
              markdown(e.solution),
              h("p", { class: "md-h" }, "What they listen for (10 points)"),
              h("ul", {}, e.rubric.map((pt) => h("li", { dir: "auto" }, `${pt.point} (${pt.points})`))),
              h("p", { class: "md-h" }, "A strong answer"), markdown(e.strong_answer),
              h("p", { class: "md-h" }, "Common mistakes"), h("ul", {}, e.common_mistakes.map((m) => h("li", { dir: "auto" }, m)))))))),
      studyPlan(),
      practiceLog.length > 0 && h("section", { class: "prep-block" }, h("h3", {}, `Your practice (${practiceLog.length})`),
        h("ul", {}, practiceLog.slice(0, 15).map((a) => h("li", {},
          h("b", {}, `${a.score}/10`), ` · ${a.exercise} · ${a.at.slice(0, 10)}`,
          a.missed.length > 0 && h("span", { class: "small muted" }, ` · missed: ${a.missed.join("; ")}`)))))];
  };

  // The exercises as courses: a learn session then spaced checks, in the user's free study time (Profile).
  const studyPlan = () => {
    const refresh = async () => { courses = await call("learning.courses", { company: id }).catch(() => courses); render(); };
    const move = async (s) => { if (await attempt(() => call("learning.move", { session: s.id }), "Moved to the next free slot")) refresh(); };
    const schedule = async (e) => {
      e.target.disabled = true;
      const r = await attempt(() => call("learning.propose", { company: id }));
      e.target.disabled = false;
      if (r) { proposal = r; proposal.picked = new Set(r.courses.map((c) => c.id)); render(); }
    };
    const accept = async () => {
      const ids = [...proposal.picked];
      if (!ids.length) { await attempt(() => call("learning.decline", { company: id })); proposal = null; return refresh(); }
      if (await attempt(() => call("learning.accept", { company: id, courses: ids }), "Booked: it's on Today and in your calendar feed")) { proposal = null; refresh(); }
    };
    const cancel = async () => { await attempt(() => call("learning.decline", { company: id })); proposal = null; render(); };
    const active = courses.filter((c) => c.state === "scheduled" || c.state === "done");
    const due = proposal?.due || active[0]?.due;

    const proposed = proposal && h("div", { class: "stack-tight" },
      h("div", { class: "small" }, proposal.courses.length
        ? `${proposal.courses.length} topics, ${proposal.minutes} min in all${proposal.due ? `, before your ${proposal.due_step || "interview"} on ${formatDate(proposal.due.slice(0, 10))}` : ""}. Untick what you don't want.`
        : "Nothing new to schedule."),
      proposal.note && h("div", { class: "small", style: "color:var(--amber)" }, proposal.note),
      proposal.courses.map((c) => h("div", { class: "course" },
        h("label", { class: "course-head" },
          h("input", { type: "checkbox", checked: proposal.picked.has(c.id), onchange: (e) => { e.target.checked ? proposal.picked.add(c.id) : proposal.picked.delete(c.id); } }),
          h("b", { dir: "auto" }, c.topic), h("span", { class: "small muted" }, `${c.estimated_min} min to learn · ${c.exercise}`)),
        c.sessions.map((s) => studyRow(s, { showCompany: false, showTopic: false })))),
      proposal.skipped.length > 0 && h("div", { class: "small muted" }, "Not proposed: ", proposal.skipped.map((x) => `${x.exercise} (${x.why})`).join(", ")),
      h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { onclick: cancel }, "Cancel"),
        proposal.courses.length > 0 && h("button", { class: "primary", onclick: accept }, "Accept these slots")));

    const booked = active.length > 0 && h("div", { class: "stack-tight" }, active.map((c) => h("div", { class: "course" },
      h("div", { class: "course-head" }, h("b", { dir: "auto" }, c.topic),
        c.outcome === "learned" && h("span", { class: "chip ok" }, "learned ✓"),
        c.outcome === "needs_work" && h("span", { class: "chip bad" }, "learn it again"),
        c.reason !== "prep" && h("span", { class: "chip" }, c.reason),
        h("span", { class: "spacer" }),
        c.state === "scheduled" && h("button", { class: "ghost small", title: "Stop this course and free its slots", onclick: async () => {
          if (await attempt(() => call("learning.decline", { courses: [c.id] }), "Course stopped")) refresh();
        } }, "Stop")),
      c.sessions.map((s) => studyRow(s, { onMove: move, showCompany: false, showTopic: false })))));

    return h("section", { class: "prep-block stack-tight" },
      h("div", { class: "row" }, h("h3", { style: "margin:0" }, "Study topic by topic"), h("span", { class: "spacer" }),
        !proposal && h("button", { class: "small", onclick: schedule }, active.length ? "Schedule the rest" : "Schedule these exercises")),
      !proposal && !active.length && h("p", { class: "small muted" },
        "Each technical exercise becomes a topic to learn: a learn session, then check 1 a day or two later and check 2 three to four days after it, in your free study time",
        due ? " before the interview." : ".", " ", h("a", { href: "#/profile" }, "Your hours ›"),
        next && [" To get ready for a whole interview (flashcards, rehearsal, check): ", h("a", { href: `#/company/${id}/prep/${next.step}?tab=plan` }, "schedule my prep ›")]),
      proposed, booked);
  };

  // ------------------------------------------------------------ interview
  let panel = null;
  const interviewSection = () => {
    const s = list.find((x) => x.step === current);
    panel ??= interviewPanel(company, info, current, {
      language: () => prepLanguage, tab: tab || null, quiz: params.get("quiz") === "1", session: params.get("session") || "", review: params.get("review") === "1", slots: params.get("slots") === "1", onTab: setTab,
      onChange: async () => {  // a prep finished, notes saved, a card answered: the banner and the nav follow
        list = await call("interview.list", { company: id }).catch(() => list);
        mountChrome();
      },
    });
    return h("div", { class: "stack-tight" },
      h("div", { class: "row" }, h("h2", { style: "margin:0", dir: "auto" }, s.name),
        s.date && h("span", { class: "muted" }, `${formatDate(s.date.slice(0, 10))}${s.time ? ` ${s.time}` : ""}`),
        s.state === "done" && h("span", { class: "chip" }, "done")),
      panel);
  };

  // -------------------------------------------------------------- research
  let researchEl = null;
  const researchPanel = () => researchEl ??= researchSection(company, info, list, {
    jobId: params.get("job") || "",
    onChange: async () => {  // a job finished or a card was approved: the nav and the readiness follow
      research = await call("research.list", { company: id }).catch(() => research);
      list = await call("interview.list", { company: id }).catch(() => list);
      mountChrome();
    },
  });

  // ------------------------------------------------------------------ draw
  // While the shared prep is being written, check every 15 s (stops when you leave the page).
  const path = location.hash.split("?")[0];
  const poll = () => setTimeout(async () => {
    const isRunning = () => (prep?.run || prep)?.status === "running";
    if (location.hash.split("?")[0] !== path || !isRunning()) return;
    prep = await call("prep.get", { company: id }).catch(() => prep);
    render();
    if (isRunning()) poll();
  }, 15000);

  const bannerSlot = h("div", {});
  const navSlot = h("div", { class: "prep-nav-wrap" });
  const mountChrome = () => { mount(bannerSlot, readyBanner()); mount(navSlot, nav()); };
  const main = h("div", { class: "card prep-main" });

  function render() {
    mountChrome();
    mount(main, current === "company" ? sharedSection() : current === "research" ? researchPanel() : interviewSection());
  }
  mount(root, header(), h("div", { class: "stack" }, bannerSlot, h("div", { class: "prep-layout" }, navSlot, main)));
  render();
  if ((prep?.run || prep)?.status === "running") poll();
}
