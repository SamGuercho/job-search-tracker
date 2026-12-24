// The sessions that prepare one interview (#/company/<id>/prep/<step>?tab=plan): flashcards, a rehearsal as long as
// the real interview, the flashcards again. The user picks each slot among those proposed, one after the other, and
// the plan follows the results: skip the last session, rehearse again, rehearse another subject. The rules and the
// lengths are in services/training.py.
import { call } from "../api.js";
import { addSessionsToCalendar, attempt, chatHref, confirmSheet, formatDate, formatSlot, h, mount, toast } from "../ui.js";

const VERDICTS = [["yes", "Yes"], ["maybe", "Maybe"], ["no", "No"]];
const VERDICT_CHIP = { yes: ["passed", "ok"], maybe: ["not a clear pass", "warn"], no: ["not passed", "bad"] };
const PRIORITY = { must: "must-have", important: "important", nice: "nice to have", keyword: "in the job description" };

/** What a proposal says, in one sentence (also on Today). */
export function proposalText(p) {
  if (p.kind === "skip_check") {
    return `Flashcards ${p.score}%: you may not need the check.${p.subject ? ` A rehearsal on ${p.subject} would be more useful.` : ""}`;
  }
  return `The rehearsal ${p.verdict === "no" ? "wasn't passed" : "wasn't a clear pass"}: do one more interview on ${p.subject}.`;
}

export function trainingBlock(company, step, { language = () => "English", onChange = () => {}, slots = false } = {}) {
  const root = h("div", { class: "stack-tight training" });
  const place = { company: company.id, step };
  const path = location.hash.split("?")[0];
  let plan = null;
  let picking = null;    // {slots, picks}: the slots being chosen
  let error = "";
  const open = new Set();   // rehearsals unfolded (how to run it, how it went)
  const forms = {};         // session id -> {verdict, weak: Set, notes}, kept across redraws

  const set = (p) => { plan = p; draw(); onChange(); poll(); };
  const run = async (name, args, done) => {
    const p = await attempt(() => call(name, args), done);
    if (p) { picking = null; set(p); }
    return p;
  };
  const load = async () => {
    try { plan = await call("training.get", place); } catch (e) { error = e.message; }
    draw();
    poll();
  };
  let timer = null;
  const writing = () => plan?.sessions.some((s) => ["queued", "running"].includes(s.mock?.status));
  const poll = () => {   // while Codex writes an interview
    clearTimeout(timer);
    if (writing()) timer = setTimeout(async () => {
      if (location.hash.split("?")[0] !== path || !root.isConnected) return;
      plan = await call("training.get", place).catch(() => plan);
      if (!picking && !root.contains(document.activeElement)) draw();
      poll();
    }, 10000);
  };

  // ------------------------------------------------------------- slots
  const choose = async (picks = {}) => {
    const slots = await attempt(() => call("training.slots", { ...place, picks }));
    if (slots) { picking = { slots, picks }; draw(); }
  };
  const book = async () => {
    const starts = Object.fromEntries(picking.slots.sessions.filter((s) => s.start).map((s) => [s.id, s.start]));
    if (!Object.keys(starts).length) return toast("Choose at least one slot", true);
    await run("training.schedule", { ...place, starts }, "Booked: it's on Today. Add it to your calendar below");
  };
  const slotPicker = () => {
    const { slots, picks } = picking;
    const pick = (id, start) => choose({ ...picks, [id]: start });
    return h("div", { class: "stack-tight" },
      h("p", { class: "small muted", style: "margin:0" }, slots.note, " Choose what suits you: the next sessions follow."),
      !slots.hours_set && h("p", { class: "small", style: "margin:0;color:var(--amber)" }, "Set your study hours to get slots proposed, or type each time yourself. ",
        h("a", { href: "#/profile" }, "Your hours ›")),
      slots.sessions.map((s) => {
        const other = h("input", { type: "datetime-local", step: 900, "aria-label": `Another time for ${s.label}`,
          value: s.start && !s.options.includes(s.start) ? s.start : "", onchange: (e) => e.target.value && pick(s.id, e.target.value) });
        return h("div", { class: "course slot-pick" },
          h("div", { class: "course-head" }, h("b", { dir: "auto" }, `${plan.sessions.find((x) => x.id === s.id)?.n ?? ""}. ${s.label}`), h("span", { class: "small muted" }, `${s.duration_min} min`),
            h("span", { class: "spacer" }), h("b", { class: "small" }, s.start ? formatSlot(s.start) : "no slot yet")),
          s.changed && h("div", { class: "small", style: "color:var(--amber)" }, `Your choice (${s.changed}): moved.`),
          s.after_interview && h("div", { class: "small", style: "color:var(--amber)" }, "After the interview: there is no room before it."),
          s.same_day && h("div", { class: "small", style: "color:var(--amber)" }, "Same day as the session before: a night between them is better."),
          !s.options.length && slots.hours_set && h("div", { class: "small muted" }, `No free ${s.duration_min} min in your study hours before the interview: type a time, or change your hours on your Profile.`),
          h("div", { class: "chips" }, s.options.map((o) => h("button", { class: `chip pick${o === s.start ? " on" : ""}`, "aria-pressed": String(o === s.start), onclick: () => pick(s.id, o) }, formatSlot(o)))),
          h("label", { class: "row small muted" }, "Another time", other));
      }),
      h("div", { class: "row" }, h("span", { class: "spacer" }),
        h("button", { onclick: () => { picking = null; draw(); } }, "Cancel"),
        h("button", { class: "primary", onclick: book }, "Book these slots")));
  };

  // ---------------------------------------------------------- sessions
  const cards = () => `${plan.deck.cards} cards`;
  const lengthText = (s) => ({
    shock: cards(),
    rehearsal: `${plan.interview.duration_min} min like the real one + ${plan.wrap_up_min} min wrap-up`,
    check: `${cards()} + ${plan.wrap_up_min} min wrap-up`,
  }[s.kind]);
  const what = (s) => ({
    shock: "Every card once, fast: what do you know today?",
    rehearsal: s.mock ? `${s.mock.title}.` : "The real interview, played by an AI, then its feedback and a redo of the weak answers.",
    check: "The cards again, then go over what you still miss.",
  }[s.kind]);

  const result = (s) => {
    const chip = s.kind === "rehearsal" ? VERDICT_CHIP[s.verdict] : [`${s.score}%`, s.score >= 80 ? "ok" : s.score >= 50 ? "warn" : "bad"];
    return h("div", { class: "row wrap small" }, h("span", { class: `chip ${chip[1]}` }, chip[0]),
      s.kind !== "rehearsal" && h("span", { class: "muted" }, `${s.answered} of ${s.total} answered`),
      s.weak.length > 0 && h("span", { dir: "auto" }, `to work on: ${s.weak.slice(0, 4).join(", ")}`),
      h("span", { class: "muted" }, formatDate(s.done_at.slice(0, 10))),
      s.kind !== "rehearsal" && s.score < 100 && h("a", { href: `#/company/${company.id}/prep/${step}?tab=cards&review=1` }, "Go over the cards you missed ›"));
  };

  const rehearsalPanel = (s) => {
    const f = forms[s.id] ??= { verdict: "", weak: new Set(), notes: "" };
    const copy = (channel, label) => h("button", { class: "small", onclick: async () => {
      const r = await attempt(async () => {
        await call("training.start", { session: s.id });
        return call("rehearsal.prompt", { ...place, channel, language: language(), session: s.id });
      });
      if (!r) return;
      try { await navigator.clipboard.writeText(r.prompt); toast("Copied: paste it in a new ChatGPT or Claude chat"); }
      catch { toast("Couldn't copy (browser blocked it)", true); }
    } }, label);
    const notes = h("textarea", { rows: 2, placeholder: "What to remember from the feedback (optional)", "aria-label": "What to remember", oninput: (e) => { f.notes = e.target.value; } });
    notes.value = f.notes;
    const choices = [...new Set([...(s.subject ? [s.subject] : []), ...plan.domains])];
    return h("div", { class: "stack-tight rehearsal-run" },
      h("div", { class: "row wrap" }, copy("voice", "📋 Copy prompt for voice"), copy("text", "📋 Copy prompt for text"),
        h("a", { class: "btn small", href: chatHref(`Rehearse my "${plan.step_name}" interview at ${company.name} with me: it is my training session ${s.id}. Start it, run rehearsal.prompt with that session, play the interviewer, then record how it went.`) }, "Rehearse with the assistant")),
      h("b", { class: "small" }, "How did it go? Would this interviewer pass you?"),
      h("div", { class: "row wrap" }, VERDICTS.map(([v, label]) => h("button", { class: `small chip pick${f.verdict === v ? " on" : ""}`, "aria-pressed": String(f.verdict === v),
        onclick: () => { f.verdict = v; draw(); } }, label))),
      f.verdict && choices.length > 0 && [h("div", { class: "small muted" }, "What was weak?"),
        h("div", { class: "chips" }, choices.map((d) => h("button", { class: `chip pick${f.weak.has(d) ? " on" : ""}`, dir: "auto", "aria-pressed": String(f.weak.has(d)),
          onclick: () => { f.weak.has(d) ? f.weak.delete(d) : f.weak.add(d); draw(); } }, d)))],
      f.verdict && [notes, h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "small primary", onclick: () =>
        run("training.complete", { session: s.id, verdict: f.verdict, weak: [...f.weak], notes: f.notes }, "Saved") }, "Save the result"))]);
  };

  const mockState = (s) => {
    const m = s.mock;
    if (!m || s.state !== "planned") return null;
    const rewrite = (label) => h("button", { class: "link small", onclick: () => run("training.rewrite", { session: s.id }, "Codex is writing it, in the background") }, label);
    if (m.status === "error") return h("div", { class: "small", style: "color:var(--red)" }, "Writing it failed: ", m.error, " ", rewrite("Try again"));
    if (m.status !== "done") {
      return h("div", { class: "small muted" }, m.status === "queued" && m.waiting_behind.length ? `⏳ Codex will write it after ${m.waiting_behind.join(", ")}.`
        : `⏳ Codex is writing it${m.stage ? `: ${m.stage}` : ""}. You can already choose its slot.`);
    }
    return h("div", { class: "small muted" }, `${m.questions} question${m.questions === 1 ? "" : "s"}`,
      m.source === "prep" && !s.started_at && plan.can_write && [" · ", rewrite("write new ones with Codex")]);
  };

  const sessionRow = (s) => {
    const todo = s.state === "planned";
    const ready = plan.saved && todo && (!s.mock || s.mock.status === "done");
    const unfold = () => { open.has(s.id) ? open.delete(s.id) : open.add(s.id); draw(); };
    return h("div", { class: `course training-row ${s.state}` },
      h("div", { class: "course-head" },
        h("span", { class: "training-n" }, s.state === "done" ? "✓" : String(s.n)),
        h("b", { dir: "auto" }, s.label), h("span", { class: "chip" }, `${s.duration_min} min`),
        h("span", { class: "spacer" }),
        s.state === "skipped" ? h("span", { class: "small muted" }, "skipped")
          : todo && h("b", { class: "small" }, s.start ? formatSlot(s.start) : plan.saved ? "not scheduled" : "")),
      todo && h("div", { class: "small muted", dir: "auto" }, `${what(s)} ${lengthText(s)}.`),
      mockState(s),
      s.late && h("div", { class: "small", style: "color:var(--amber)" }, "You missed this slot: choose a new one."),
      s.after_interview && h("div", { class: "small", style: "color:var(--amber)" }, "After the interview."),
      s.state === "done" && result(s),
      plan.saved && s.state !== "done" && h("div", { class: "row wrap" },
        ready && (s.kind === "rehearsal"
          ? h("button", { class: "small primary", onclick: unfold }, open.has(s.id) ? "Close" : s.started_at ? "Continue" : "Start")
          : h("a", { class: "btn small primary", href: `#/company/${company.id}/prep/${step}?tab=cards&session=${s.id}` }, s.started_at ? "Continue" : "Start")),
        h("button", { class: "small ghost", onclick: () => run("training.skip", { session: s.id, skipped: todo }, todo ? "Skipped" : "Back in your sessions") }, todo ? "Skip" : "Bring it back")),
      ready && open.has(s.id) && rehearsalPanel(s));
  };

  // --------------------------------------------------- proposals, subjects
  const sourceText = (existing) => existing ? `Ready: ${existing}.` : "You have no interview on it yet: Codex writes one, in the background.";
  const add = async (subject, extra = {}) => {
    if (await run("training.add_interview", { ...place, subject, ...extra }, "Added: choose its slot")) choose();
  };
  const proposalCard = (p) => h("div", { class: "card result training-proposal stack-tight" },
    h("div", { dir: "auto" }, h("b", {}, proposalText(p))),
    p.subject && h("div", { class: "small muted", dir: "auto" }, sourceText(p.existing)),
    h("div", { class: "row wrap" },
      p.kind === "another_interview"
        ? h("button", { class: "small primary", onclick: () => add(p.subject, { because: p.session }) }, p.existing ? "Add it" : "Write it with Codex")
        : [p.subject && h("button", { class: "small primary", onclick: () => add(p.subject, { instead_of: p.session }) }, `Rehearse ${p.subject} instead`),
          h("button", { class: `small${p.subject ? "" : " primary"}`, onclick: () => run("training.skip", { session: p.session }, "Check skipped") }, "Just skip it")],
      h("button", { class: "small ghost", onclick: () => run("training.dismiss", { ...place, proposal: p.key }) }, p.kind === "skip_check" ? "Keep the check" : "No thanks")));

  const subjectsBlock = () => {
    const field = h("input", { placeholder: "Another subject, e.g. SQL", "aria-label": "Another subject" });
    const request = async (subject) => {
      if (await confirmSheet("It uses an interview you haven't had yet when there is one; otherwise Codex writes one, in the background.",
        { title: `Add a rehearsal on ${subject}?`, ok: "Add" })) add(subject);
    };
    return h("details", { class: "prep-block", open: plan.subjects.length > 0 && plan.saved },
      h("summary", {}, h("b", {}, "Rehearse other subjects"), plan.subjects.length > 0 && h("span", { class: "small muted" }, ` this job also needs ${plan.subjects.length}`)),
      plan.subjects.map((x) => h("div", { class: "study-row" },
        h("div", { class: "today-main" }, h("b", { dir: "auto" }, x.subject),
          h("div", { class: "small muted", dir: "auto" }, [PRIORITY[x.priority], x.score !== null && `flashcards ${x.score}%`].filter(Boolean).join(" · "))),
        h("button", { class: "small", onclick: () => request(x.subject) }, "Add"))),
      h("form", { class: "row", style: "flex-wrap:nowrap;margin-top:8px", onsubmit: (e) => { e.preventDefault(); if (field.value.trim()) request(field.value.trim()); } },
        field, h("button", { class: "small", type: "submit" }, "Add")));
  };

  // ------------------------------------------------------------- draw
  const draw = () => {
    if (error) return mount(root, h("p", { class: "muted" }, error));
    if (!plan) return mount(root, h("p", { class: "muted" }, "Loading…"));
    const { deck, interview } = plan;
    if (!plan.sessions.length) {
      return mount(root, h("p", { class: "small muted" }, "The sessions are built on this interview's flashcards: prepare it first (Prep tab), then schedule them here."));
    }
    const todo = plan.sessions.filter((s) => s.state === "planned");
    const waiting = todo.some((s) => !s.start || s.late);
    const per = deck.seconds_per_card;
    mount(root,
      h("p", { class: "small muted", style: "margin:0" },
        interview.date ? `Before ${formatDate(interview.date.slice(0, 10))}${interview.time ? ` ${interview.time}` : ""}. ` : "This interview has no date yet: set it on the step to plan before it. ",
        `${deck.cards} flashcards ≈ ${deck.minutes} min (${per.foundation} s per general card, ${per.applied} s per company card).`),
      plan.proposals.map(proposalCard),
      picking ? slotPicker() : [
        plan.sessions.map(sessionRow),
        interview.past ? h("p", { class: "small muted" }, "This interview is past.")
          : todo.length > 0 && h("div", { class: "row wrap" }, h("span", { class: "small muted", style: "flex:1;min-width:200px" }, plan.note),
            h("button", { class: waiting ? "primary" : "small", onclick: () => choose() }, waiting ? "📅 Choose the slots" : "Change the slots"),
            plan.saved && todo.some((s) => s.start && !s.late) && h("button", { class: waiting ? "small" : "small primary", onclick: () => addSessionsToCalendar(company.id, step) }, "Add to calendar")),
        subjectsBlock(),
        plan.saved && h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "link small", onclick: async () => {
          if (await confirmSheet("Its slots and results are deleted. Your flashcard answers stay.", { title: "Delete this plan?", ok: "Delete", danger: true })) run("training.cancel", place);
        } }, "Delete this plan"))]);
  };

  draw();
  load().then(() => {   // asked to choose the slots: straight to them, when some are missing
    if (slots && !plan?.interview?.past && plan?.sessions.some((s) => s.state === "planned" && (!s.start || s.late))) choose();
  });
  root.refresh = load;
  return root;
}
