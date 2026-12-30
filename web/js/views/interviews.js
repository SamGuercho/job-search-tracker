// One interview (a process step) on the prep page, in tabs: its own prep (pitch, likely questions…), the flashcards
// to check yourself, a rehearsal (a prompt to paste in ChatGPT / Claude voice, or the in-app assistant), and, after
// it, the notes and the check of what the preps assumed. A wrong assumption gets its correction, used by every later
// prep.
import { call, fileUrl } from "../api.js";
import { attempt, chatHref, clamp, confirmSheet, factTiles, h, markdown, mount, toast } from "../ui.js";
import { flashcardsBlock } from "./flashcards.js";
import { trainingBlock } from "./training.js";

const VERDICTS = [["right", "✓ Right"], ["wrong", "✗ Wrong"], ["unclear", "? Partly"]];
const FORMAT_BLURB = {
  screen: "Who runs it, your thread and pitch, why us, the risky points and how to answer them, and a flashcard deck on the company and the role.",
  high_level: "Who runs it, how to explain concepts and projects, a short pitch, the likely questions, and a flashcard deck on the field, foundations first.",
  live_coding: "How to run a live coding session, 4 to 6 problems like theirs with solutions and rubrics, a 30-second pitch, and flashcards on the patterns.",
  system_design: "A step-by-step approach with a time plan, 2 or 3 design prompts on their product with reference designs, and flashcards on the building blocks.",
  take_home: "What reviewers grade, a time plan, a mock assignment with what a strong submission contains, and how to present it.",
  case_study: "A framework with a time plan, 2 or 3 cases on their business with worked answers, and flashcards on the metrics.",
  general: "Who runs it, your thread and pitch, why us, the likely questions, the risky points, and a flashcard deck to check yourself.",
};

const DEEP = new Set(["live_coding", "system_design", "take_home", "case_study"]);  // rounds that test the work itself

export const INTERVIEW_TABS = [["prep", "Prep"], ["plan", "Schedule"], ["cards", "Flashcards"], ["rehearse", "Rehearse"], ["after", "After the interview"]];

/** `step`: the interview's step id. `tab`: the tab to open first (default: Prep, or After once it is done);
 *  `onTab(key)` is told when the user switches; `onChange()` when its prep, notes or readiness changed. */
export function interviewPanel(company, info, step, { language = () => "English", tab = null, quiz = false, session = "", review = false, slots = false, onTab = () => {}, onChange = () => {} } = {}) {
  const root = h("div", { class: "interview-panel stack-tight" });
  const id = company.id;
  const path = location.hash.split("?")[0];
  let list = [];      // [this interview] (interview.list's entry)
  const preps = {};   // step id -> prep.get(step) result
  const notes = {};   // step id -> interview.notes.get result
  const tabs = tab ? { [step]: tab } : {};
  let plan = null;    // the training sessions, kept across redraws (the slots being chosen)
  const decks = {};   // step id -> {key, el}: the flashcard block, kept across redraws (its flips, tab, quiz)
  let loaded = false;

  const load = async () => {
    list = (await call("interview.list", { company: id }).catch(() => list)).filter((s) => s.step === step);
    await Promise.all(list.map(async (s) => {
      [preps[s.step], notes[s.step]] = await Promise.all([
        call("prep.get", { company: id, step: s.step }).catch(() => preps[s.step] ?? null),
        call("interview.notes.get", { company: id, step: s.step }).catch(() => notes[s.step] ?? null)]);
    }));
    if (loaded) onChange();
    loaded = true;
    draw();
    if (list.some((s) => s.running)) setTimeout(() => { if (location.hash.split("?")[0] === path) load(); }, 15000);
  };

  // ------------------------------------------------------------------ prep
  const prepBlock = (s) => {
    const p = preps[s.step];
    const run = p?.run || (p && p.status !== "done" ? p : null);
    const running = run?.status === "running";
    const r = p?.status === "done" ? p.step_result : null;
    const start = info.premium && h("button", {
      class: r ? "small" : "small primary", disabled: running, onclick: async () => {
        if (r && !(await confirmSheet("A new version is written; your own pitch is kept.", { title: "Prepare again?", ok: "Prepare" }))) return;
        if (await attempt(() => call("prep.start", { company: id, step: s.step, language: language() }), "Preparation started: it takes a few minutes")) load();
      },
    }, running ? "Preparing…" : r ? "Prepare again" : "✨ Prepare this interview");
    const qa = (items, cls = "") => h("div", { class: "qa-list" }, items.map((q) => h("details", { class: `qa ${cls}` },
      h("summary", { dir: "auto" }, q.question),
      h("div", { class: "md" }, h("p", { class: "small muted" }, h("i", {}, "What they check: "), q.why), markdown(q.how_to_answer)))));
    const section = (title, note, ...content) => h("section", { class: "prep-block" },
      h("div", { class: "row" }, h("h3", { style: "margin:0" }, title), note), ...content);
    const before = notes[s.step]?.previous;
    return h("div", { class: "stack-tight" },
      before && section(`From your last interview${before.from ? `: ${before.from}` : ""}`,
        h("a", { class: "small", href: `#/debriefs/${before.recording_id}?tab=prep` }, "Edit"),
        h("div", { class: "md", dir: "auto" }, markdown(before.text)),
        r && before.at > (p.finished_at || "") && h("p", { class: "small muted" }, "Written after this prep: use “Prepare again” to include it.")),
      h("div", { class: "row small muted" },
        r && [`By ${p.by} · ${(p.finished_at || "").replace("T", " ").slice(0, 16)}`,
          p.file && [" · ", h("a", { href: fileUrl(p.file), target: "_blank" }, "📄 file")]],
        h("span", { class: "spacer" }), start),
      !p && h("p", { class: "small muted" }, info.premium
        ? `${FORMAT_BLURB[s.format] || FORMAT_BLURB.general} A few minutes.`
        : "Ask an AI assistant connected to the tracker (MCP) to write it with prep.brief and prep.save (with this step)."),
      running && h("p", { class: "small" }, `⏳ Being prepared by ${run.by} since ${run.requested_at.slice(11, 16)}.`),
      run?.status === "error" && h("div", { class: "result warn card" }, "The last preparation failed: ", run.error),
      r && section("This interview", null, factTiles(r.glance), h("div", { class: "md" }, clamp(markdown(r.stage_goal), r.glance?.length ? 2 : 4))),
      r?.approach && section("How to run it", null, h("div", { class: "md" }, clamp(markdown(r.approach), 8))),
      r?.exercises?.length > 0 && section("Practice", h("span", { class: "chip" }, r.exercises.length),
        h("p", { class: "small muted", style: "margin:0" }, "Try each one before opening the solution; or practice it with the assistant, who grades you with the rubric."),
        h("div", { class: "qa-list" }, r.exercises.map((e, i) => exerciseCard(s, e, i + 1)))),
      r && section("Your thread", h("span", { class: "small muted" }, "the sentence every answer comes back to"),
        h("p", { class: "thread-big", dir: "auto" }, r.thread)),
      (r || p?.my_pitch) && pitchSection(s, p, section),
      r && [
        section("Why us, why this role, why now", null, h("div", { class: "md" }, clamp(markdown(r.why_us), 7))),
        section(`Likely questions`, h("span", { class: "chip" }, r.likely_questions.length), h("p", { class: "small muted", style: "margin:0" }, "Tap a question for what they check and how to answer it."), qa(r.likely_questions)),
        r.sensitive_points.length > 0 && section("Sensitive points", h("span", { class: "chip warn" }, r.sensitive_points.length),
          h("p", { class: "small muted", style: "margin:0" }, "What they may see as a risk in your profile, and how to answer calmly."), qa(r.sensitive_points, "risk")),
        r.to_find_out.length > 0 && section("To find out", h("span", { class: "small muted" }, "questions to ask them"),
          h("ul", { class: "find-out" }, r.to_find_out.map((q) => h("li", { dir: "auto" }, q)))),
        r.sources.length > 0 && h("details", { class: "small muted" }, h("summary", {}, `Sources (${r.sources.length})`),
          h("ul", {}, r.sources.map((x) => h("li", {}, /^https?:\/\//.test(x) ? h("a", { href: x, target: "_blank" }, x) : x))))]);
  };

  const exerciseCard = (s, e, n) => h("details", { class: "qa" },
    h("summary", { dir: "auto" }, `${n}. ${e.title}`, h("span", { class: "small muted", style: "font-weight:400" }, ` · ${e.kind} · ${e.difficulty}`)),
    h("div", { class: "md" },
      h("p", { class: "small muted" }, h("i", {}, "Why they'd give it: "), e.why),
      markdown(e.prompt),
      h("div", { class: "row" }, h("a", { class: "btn small", href: chatHref(`Let's practice exercise ${n} ("${e.title}") of my "${s.name}" prep at ${company.name}. Give me the exercise as the interviewer would, then grade my answer with its rubric.`) }, "Practice with the assistant")),
      h("details", {}, h("summary", { class: "small" }, "Solution, rubric and strong answer"),
        markdown(e.solution),
        h("p", { class: "md-h" }, "Rubric (10 points)"),
        h("ul", {}, e.rubric.map((pt) => h("li", { dir: "auto" }, `${pt.point} (${pt.points})`))),
        h("p", { class: "md-h" }, "Strong answer"), markdown(e.strong_answer),
        e.common_mistakes.length > 0 && [h("p", { class: "md-h" }, "Common mistakes"), h("ul", {}, e.common_mistakes.map((m) => h("li", { dir: "auto" }, m)))])));

  // After the interview: which cards of the deck they actually asked (saved for later; the best measure of the deck)
  const askedBlock = (s) => {
    if (!s.readiness) return null;
    const box = h("details", { class: "asked-cards" }, h("summary", {}, "Which of your flashcards did they ask? ", h("span", { class: "small muted" }, "loading…")));
    const fill = (d) => {
      const asked = d.cards.filter((c) => c.asked).length;
      box.replaceChildren(
        h("summary", {}, h("b", {}, "Which of your flashcards did they ask?"),
          h("span", { class: "small muted" }, asked ? ` ${asked} of ${d.cards.length}` : " tick them: they're saved for later")),
        h("div", { class: "stack-tight", style: "padding-top:6px" },
          [...new Set(d.cards.map((c) => c.topic))].map((t) => h("div", {},
            h("div", { class: "small muted", style: "margin:4px 0" }, t),
            d.cards.filter((c) => c.topic === t).map((c) => h("label", { class: "check-row", dir: "auto" },
              h("input", { type: "checkbox", checked: c.asked, onchange: async (e) => {
                const ok = await attempt(() => call("flashcards.asked", { company: id, step: s.step, card: String(c.n), asked: e.target.checked }));
                if (!ok) { e.target.checked = !e.target.checked; return; }
                c.asked = e.target.checked;
                fill(d);
                box.open = true;
              } }), c.question))))));
    };
    call("flashcards.get", { company: id, step: s.step }).then(fill).catch(() => box.remove());
    return box;
  };

  // How the interview is run: guessed from its name and notes, changeable; its prep follows it.
  const formatRow = (s) => {
    const formats = info.interview_formats || {};
    const pick = h("select", { "aria-label": "Interview format", style: "width:auto", onchange: async () => {
      const ok = await attempt(() => call("process.update_step", { company: id, step: s.step, fields: { interview_format: pick.value } }),
        preps[s.step]?.status === "done" ? "Format saved: prepare again to get its prep" : "Format saved");
      if (ok) load();
    } }, Object.entries(formats).map(([k, label]) => h("option", { value: k, selected: k === s.format }, label)));
    return h("div", { class: "row wrap small muted", style: "gap:6px" }, "Format", pick,
      !s.format_set && h("span", {}, "guessed from its name: change it if it's wrong"));
  };

  // "Tell me about yourself": shown as text, edited in place; the user's own version wins over the drafted one.
  const editingPitch = new Set();
  const pitchSection = (s, p, section) => {
    const drafted = p?.step_result?.pitch || "";
    const text = p.my_pitch || drafted;
    const editing = editingPitch.has(s.step);
    const area = h("textarea", { rows: 9, placeholder: "Your “tell me about yourself”, in your words" });
    area.value = text;
    if (editing) requestAnimationFrame(() => area.focus());
    const toggle = (on) => { on ? editingPitch.add(s.step) : editingPitch.delete(s.step); draw(); };
    const save = async () => {
      const saved = await attempt(() => call("prep.set_pitch", { company: id, step: s.step, pitch: area.value === drafted ? "" : area.value }), "Pitch saved");
      if (saved) { editingPitch.delete(s.step); load(); }
    };
    return section("Tell me about yourself",
      [h("span", { class: "chip" + (p.my_pitch ? " ok" : "") }, p.my_pitch ? "your version" : "drafted: make it yours"),
        h("span", { class: "spacer" }),
        editing ? [h("button", { class: "small", onclick: () => toggle(false) }, "Cancel"), h("button", { class: "small primary", onclick: save }, "Save")]
          : h("button", { class: "small", onclick: () => toggle(true) }, "✏️ Edit")],
      h("p", { class: "small muted", style: "margin:0" }, DEEP.has(s.format)
        ? "30 seconds out loud: what you do now and the experience closest to this round. Then the work starts."
        : "60 to 90 seconds out loud: what you do now, two proofs from your past, why this job is next."),
      editing ? area : h("div", { class: "pitch md", dir: "auto" }, markdown(text)),
      /\[ask:/.test(text) && h("p", { class: "small muted", style: "margin:0" }, "[ask: …] marks a fact only you can give (a number, a reason): fill it in, or rehearse and the coach will ask you."));
  };

  // ----------------------------------------------------------- flashcards
  const chip = (r) => {
    const cls = { ready: "ok", close: "warn", not_yet: "bad" }[r.level] || "";
    return h("span", { class: `chip ${cls}`, title: `Flashcards: ${r.reviewed} of ${r.total} answered` }, `ready ${r.score}%`);
  };
  const flashBlock = (s) => {
    const p = preps[s.step];
    const cards = p?.status === "done" ? p.step_result?.flashcards || [] : [];
    if (!cards.length) {
      return h("p", { class: "small muted" }, p?.status === "done" && p.step_result
        ? "This prep was written before flashcards existed. Prepare again (Prep tab) to get a deck; your pitch is kept."
        : "The deck is written with this interview's prep (Prep tab): the questions to check yourself on, with the expected answers.");
    }
    const key = `${p.id}`;
    if (decks[s.step]?.key !== key) {
      const el = flashcardsBlock(id, s.step, { autoQuiz: quiz, session, review, onScore: (r) => {
        s.readiness = { score: r.score, level: r.level, total: r.total, reviewed: r.reviewed };
        document.querySelectorAll(`[data-ready="${s.step}"]`).forEach((x) => mount(x, chip(s.readiness)));
        if (list[0] === s) draw();  // the tab's score
        onChange(s.readiness);
      } });
      decks[s.step] = { key, el };
    }
    return decks[s.step].el;
  };

  // ------------------------------------------------------------ sessions
  const planBlock = (s) => plan ??= trainingBlock(company, s.step, { language, onChange, slots });

  // ------------------------------------------------------------ rehearsal
  const rehearseBlock = (s) => {
    const copy = (channel) => h("button", { class: "small", onclick: async () => {
      const r = await attempt(() => call("rehearsal.prompt", { company: id, step: s.step, channel, language: language() }));
      if (!r) return;
      try { await navigator.clipboard.writeText(r.prompt); toast("Copied: paste it in a new ChatGPT or Claude chat"); }
      catch { toast("Couldn't copy (browser blocked it)", true); }
    } }, channel === "voice" ? "📋 Copy prompt for voice" : "📋 Copy prompt for text");
    const recruiter = s.format === "screen";
    return h("div", { class: "stack-tight" },
      h("p", { class: "small muted", style: "margin:0" }, recruiter
        ? "A mock call with a recruiter, then coaching on what was missing and a redo. Ends with your final pitch."
        : "A mock interview for this stage, then coaching on what was missing and a redo."),
      h("div", { class: "row wrap" }, copy("voice"), copy("text"),
        h("a", { class: "btn small", href: chatHref(`Rehearse my "${s.name}" interview at ${company.name} with me: run rehearsal.prompt for it and play the interviewer.`) }, "Rehearse with the assistant")));
  };

  // ---------------------------------------------------------------- notes
  const notesBlock = (s) => {
    const n = notes[s.step];
    if (!n) return null;
    const checks = n.checks.map((c) => ({ ...c }));
    const who = h("input", { placeholder: "Who ran it (names, roles)", value: n.interviewers });
    const text = h("textarea", { rows: 4, placeholder: "How it went: what they asked, what they said about the role, the process and the next steps…" });
    text.value = n.notes;
    const checkRow = (c) => {
      const correction = h("input", { placeholder: "What was actually true", value: c.correction, oninput: (e) => { c.correction = e.target.value; } });
      const row = h("div", { class: `assumption ${c.verdict}` },
        h("div", { class: "row" }, h("span", { dir: "auto", class: c.verdict === "wrong" ? "strike" : "" }, c.claim),
          c.origin === "company" && h("span", { class: "chip", title: "From the shared prep" }, "shared"),
          c.suggested && h("span", { class: "chip warn", title: "Proposed by the AI from your notes: confirm or change it" }, "suggested")),
        h("div", { class: "row wrap" }, VERDICTS.map(([v, label]) => h("button", {
          class: `small chip${c.verdict === v ? " on" : ""}`, onclick: () => {
            c.verdict = c.verdict === v ? "unchecked" : v;
            c.suggested = false;
            row.replaceWith(checkRow(c));
          },
        }, label))),
        (c.verdict === "wrong" || c.verdict === "unclear") && correction);
      return row;
    };
    const save = async () => {
      const missing = checks.find((c) => c.verdict === "wrong" && !c.correction.trim());
      if (missing) return toast(`Say what was actually true: “${missing.claim}”`, true);
      const saved = await attempt(() => call("interview.notes.save", {
        company: id, step: s.step, interviewers: who.value, notes: text.value,
        checks: checks.map(({ claim, verdict, correction, origin }) => ({ claim, verdict, correction, origin })),
      }), "Notes saved: later preps use them");
      if (saved) load();
    };
    const suggest = async (e) => {
      if (text.value !== n.notes || who.value !== n.interviewers) {
        await attempt(() => call("interview.notes.save", { company: id, step: s.step, interviewers: who.value, notes: text.value }));
      }
      e.target.disabled = true;
      e.target.textContent = "Checking…";
      const r = await attempt(() => call("interview.notes.suggest", { company: id, step: s.step }), "Suggestions ready: confirm them");
      if (r) load(); else { e.target.disabled = false; e.target.textContent = "✨ Check with AI"; }
    };
    const wrong = checks.filter((c) => c.verdict === "wrong").length;
    return h("div", { class: "stack-tight" },
      who, text,
      askedBlock(s),
      checks.length > 0 && [
        h("div", { class: "row" }, h("b", {}, "Were the prep's assumptions right?"),
          wrong > 0 && h("span", { class: "chip bad" }, `${wrong} corrected`)),
        h("p", { class: "small muted", style: "margin:0" }, "Mark a wrong one with what was actually true: later preps use it as a fact."),
        checks.map(checkRow)],
      h("div", { class: "row wrap" },
        h("button", { class: "primary small", onclick: save }, "Save notes"),
        checks.some((c) => c.verdict === "unchecked" || c.suggested) && h("button", { class: "small", onclick: suggest }, "✨ Check with AI"),
        h("a", { class: "btn small", href: chatHref(`Debrief my "${s.name}" interview at ${company.name} with me: ask me how it went, then check the prep's assumptions one by one and save the notes.`) }, "Debrief with the assistant")));
  };

  // ----------------------------------------------------------------- draw
  const draw = () => {
    const s = list[0];
    if (!loaded) return mount(root, h("p", { class: "muted" }, "Loading…"));
    if (!s) return mount(root, h("p", { class: "muted" }, "This interview is no longer in the process."));
    const p = preps[s.step];
    const current = tabs[s.step] || (s.state === "done" ? "after" : "prep");
    const body = { prep: prepBlock, plan: planBlock, cards: flashBlock, rehearse: rehearseBlock, after: notesBlock }[current](s);
    const extra = {
      prep: p?.status === "done" ? null : s.running ? " ⏳" : null,
      cards: s.readiness && h("span", { class: "small muted" }, ` ${s.readiness.score}%`),
      after: s.wrong > 0 && h("span", { class: "small muted" }, ` · ${s.wrong} corrected`),
    };
    mount(root,
      formatRow(s),
      h("div", { class: "iv-tabs" }, INTERVIEW_TABS.map(([key, label]) => h("button", {
        class: `iv-tab${current === key ? " on" : ""}`, onclick: () => { tabs[s.step] = key; onTab(key); draw(); },
      }, label, extra[key]))),
      h("div", { class: "stack-tight", style: "padding:12px 0 4px" }, body));
  };

  draw();
  load();
  root.refresh = load;
  return root;
}
