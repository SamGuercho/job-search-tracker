// Interviews card (application page): one block per interview (process step), each with its own prep, a rehearsal
// (a prompt to paste in ChatGPT / Claude voice, or the in-app assistant), and, after it, the notes and the check of
// what the preps assumed. A wrong assumption gets its correction, used by every later prep.
import { call, fileUrl } from "../api.js";
import { attempt, chatHref, confirmSheet, formatDate, h, markdown, mount, toast } from "../ui.js";
import { flashcardsBlock } from "./flashcards.js";

const VERDICTS = [["right", "✓ Right"], ["wrong", "✗ Wrong"], ["unclear", "? Partly"]];

export function interviewsCard(company, info, { language = () => "English" } = {}) {
  const root = h("div", { class: "card interviews stack-tight" });
  const id = company.id;
  const here = location.hash;
  let list = [];
  const preps = {};   // step id -> prep.get(step) result
  const notes = {};   // step id -> interview.notes.get result
  const open = new Set();
  const tabs = {};    // step id -> the tab shown: prep, cards, rehearse, after
  const decks = {};   // step id -> {key, el}: the flashcard block, kept across redraws (its flips, tab, quiz)
  let loaded = false;

  const load = async () => {
    list = await call("interview.list", { company: id }).catch(() => list);
    await Promise.all(list.map(async (s) => {
      [preps[s.step], notes[s.step]] = await Promise.all([
        call("prep.get", { company: id, step: s.step }).catch(() => preps[s.step] ?? null),
        call("interview.notes.get", { company: id, step: s.step }).catch(() => notes[s.step] ?? null)]);
    }));
    if (!loaded) {  // open the next interview (or the last one done) the first time
      const today = new Date().toISOString().slice(0, 10);
      const next = list.find((s) => s.state === "planned" && (!s.date || s.date >= today)) || [...list].reverse().find((s) => s.state === "done");
      if (next) open.add(next.step);
      loaded = true;
    }
    draw();
    if (list.some((s) => s.running)) setTimeout(() => { if (location.hash === here) load(); }, 15000);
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
    const qa = (items) => items.map((q) => h("details", { class: "exercise" }, h("summary", { dir: "auto" }, q.question),
      h("div", { class: "md" }, h("p", { class: "small muted" }, h("i", {}, "What they check: "), q.why), markdown(q.how_to_answer))));
    return h("div", { class: "stack-tight" },
      h("div", { class: "row small muted" },
        r && [`By ${p.by} · ${(p.finished_at || "").replace("T", " ").slice(0, 16)}`,
          p.file && [" · ", h("a", { href: fileUrl(p.file), target: "_blank" }, "📄 file")]],
        h("span", { class: "spacer" }), start),
      !p && h("p", { class: "small muted" }, info.premium
        ? "Who runs it, your thread and pitch, why us, the likely questions, the risky points, and a flashcard deck to check yourself. A few minutes."
        : "Ask an AI assistant connected to the tracker (MCP) to write it with prep.brief and prep.save (with this step)."),
      running && h("p", { class: "small" }, `⏳ Being prepared by ${run.by} since ${run.requested_at.slice(11, 16)}.`),
      run?.status === "error" && h("div", { class: "result warn card" }, "The last preparation failed: ", run.error),
      r && [
        h("div", { class: "md" }, markdown(r.stage_goal)),
        h("div", { class: "thread", dir: "auto" }, h("b", {}, "Your thread: "), r.thread)],
      (r || p?.my_pitch) && pitchEditor(s, p),
      r && [
        h("details", {}, h("summary", {}, "Why us, why this role, why now"), h("div", { class: "md" }, markdown(r.why_us))),
        h("details", {}, h("summary", {}, `Likely questions (${r.likely_questions.length})`), qa(r.likely_questions)),
        r.sensitive_points.length > 0 && h("details", {}, h("summary", {}, `Sensitive points (${r.sensitive_points.length})`), qa(r.sensitive_points)),
        h("details", {}, h("summary", {}, "To find out (questions to ask)"), h("ul", {}, r.to_find_out.map((q) => h("li", { dir: "auto" }, q)))),
        r.sources.length > 0 && h("details", {}, h("summary", { class: "small" }, "Sources"),
          h("ul", {}, r.sources.map((x) => h("li", {}, /^https?:\/\//.test(x) ? h("a", { href: x, target: "_blank" }, x) : x))))]);
  };

  const pitchEditor = (s, p) => {
    const drafted = p?.step_result?.pitch || "";
    const area = h("textarea", { rows: 6, placeholder: "Your “tell me about yourself”, in your words" }, p.my_pitch || drafted);
    area.value = p.my_pitch || drafted;
    return h("details", {},
      h("summary", {}, "Tell me about yourself ",
        h("span", { class: "chip" + (p.my_pitch ? " ok" : "") }, p.my_pitch ? "your version" : "drafted: make it yours")),
      h("div", { class: "stack-tight", style: "padding-top:6px" },
      h("div", { class: "row" }, h("span", { class: "spacer" }),
        h("button", { class: "small", onclick: async () => {
          const saved = await attempt(() => call("prep.set_pitch", { company: id, step: s.step, pitch: area.value === drafted ? "" : area.value }), "Pitch saved");
          if (saved) load();
        } }, "Save")),
      area,
      drafted && /\[ask:/.test(drafted) && h("p", { class: "small muted" }, "[ask: …] marks a fact only you can give (a number, a reason): fill it in, or rehearse and the coach will ask you.")));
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
      const el = flashcardsBlock(id, s.step, { onScore: (r) => {
        s.readiness = { score: r.score, level: r.level, total: r.total, reviewed: r.reviewed };
        document.querySelectorAll(`[data-ready="${s.step}"]`).forEach((x) => mount(x, chip(s.readiness)));
      } });
      decks[s.step] = { key, el };
    }
    return decks[s.step].el;
  };

  // ------------------------------------------------------------ rehearsal
  const rehearseBlock = (s) => {
    const copy = (channel) => h("button", { class: "small", onclick: async () => {
      const r = await attempt(() => call("rehearsal.prompt", { company: id, step: s.step, channel, language: language() }));
      if (!r) return;
      try { await navigator.clipboard.writeText(r.prompt); toast("Copied: paste it in a new ChatGPT or Claude chat"); }
      catch { toast("Couldn't copy (browser blocked it)", true); }
    } }, channel === "voice" ? "📋 Copy prompt for voice" : "📋 Copy prompt for text");
    const recruiter = s.type === "hr" || /phone|screen|recruit|hr\b/i.test(s.name);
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
  const stepBlock = (s) => {
    const p = preps[s.step];
    const tab = tabs[s.step] || (s.state === "done" ? "after" : "prep");
    const body = { prep: prepBlock, cards: flashBlock, rehearse: rehearseBlock, after: notesBlock }[tab](s);
    const tabBtn = (key, label, extra) => h("button", { class: `iv-tab${tab === key ? " on" : ""}`,
      onclick: () => { tabs[s.step] = key; draw(); } }, label, extra);
    const readyChip = () => h("span", { "data-ready": s.step }, s.readiness && chip(s.readiness));
    return h("details", { class: "interview", open: open.has(s.step), ontoggle: (e) => { e.target.open ? open.add(s.step) : open.delete(s.step); } },
      h("summary", {},
        h("b", { dir: "auto" }, s.name),
        s.date && h("span", { class: "small muted" }, ` · ${formatDate(s.date.slice(0, 10))}${s.time ? ` ${s.time}` : ""}`), " ",
        s.state === "done" && h("span", { class: "chip" }, "done"), " ",
        s.running && h("span", { class: "chip" }, "preparing…"), " ",
        readyChip(), " ",
        s.state === "done" && s.unchecked > 0 && h("span", { class: "chip warn" }, `${s.unchecked} to check`)),
      h("div", { class: "iv-tabs" },
        tabBtn("prep", "Prep", p?.status === "done" ? null : s.running ? " ⏳" : null),
        tabBtn("cards", "Flashcards", s.readiness && h("span", { class: "small muted" }, ` ${s.readiness.score}%`)),
        tabBtn("rehearse", "Rehearse"),
        tabBtn("after", "After the interview", s.wrong > 0 && h("span", { class: "small muted" }, ` · ${s.wrong} corrected`))),
      h("div", { class: "stack-tight", style: "padding:10px 0 4px" }, body));
  };

  const draw = () => mount(root,
    h("div", { class: "row" }, h("h2", { style: "margin:0" }, "Interviews")),
    h("p", { class: "small muted" }, "Each interview has its own prep, flashcards, rehearsal and notes. The company research is shared: Interview prep below."),
    list.length
      ? list.map(stepBlock)
      : h("p", { class: "muted" }, "No interview in the process yet: add a step (e.g. “Phone screen”, “HR interview”) in the process above."));

  draw();
  load();
  root.refresh = load;  // after a process change (a step added, renamed, scheduled)
  return root;
}
