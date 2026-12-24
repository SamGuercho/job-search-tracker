// Flashcards (one interview's deck, written with its prep): flip a card to see the expected answer and mark it
// yourself (knew it / partly / missed), or quiz yourself one card at a time, type your answer and let the AI check
// it. The readiness score is the share of the deck known: unanswered cards count as not known, except foundation
// cards whose concept you answered right in another deck recently ("carried over", until you answer them here).
import { call } from "../api.js";
import { attempt, confirmSheet, formatDate, h, markdown, modal, mount, toast } from "../ui.js";

const AREAS = { company: "Company & product", role: "Role & team", technical: "Technical", behavioral: "Behavioral" };
const LEVELS = { ready: ["Ready", "ok"], close: ["Getting there", "warn"], not_yet: ["Not ready yet", "bad"] };
const MARKS = [["knew", "✓ Knew"], ["partly", "~ Partly"], ["missed", "✗ Missed"]];
// Thumbs-down reasons on a card itself (ids: jobtracker/telemetry/flags.py USER_REASONS)
export const CARD_REASONS = [["card_irrelevant", "Not relevant to this interview"], ["card_wrong_answer", "The answer is wrong"],
  ["card_badly_asked", "Badly asked or unclear"], ["card_wrong_level", "Too basic or too advanced"], ["card_duplicate", "Same as another card"]];
const VERDICT_CHIP = { knew: ["✓ knew", "ok"], partly: ["~ partly", "warn"], missed: ["✗ missed", "bad"] };

const PRIORITY = { must: ["must-have", "on"], important: ["important", ""], nice: ["nice to have", "unknown"] };

/** A copy of the list in a random order (Fisher-Yates). */
function shuffled(list) {
  const out = [...list];
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

/** What the job needs: the domain map (each field, its priority, why, its syllabus), with the deck's score per
 *  domain when given (`scores`: topic -> {score, reviewed}). */
export function domainList(domains, scores = null) {
  return h("div", { class: "fc-domains" }, domains.map((d) => {
    const [label, cls] = PRIORITY[d.priority] || [d.priority, ""];
    const sc = scores?.[d.name];
    return h("div", { class: "fc-domain" },
      h("div", { class: "row" }, h("b", { dir: "auto" }, d.name), h("span", { class: `chip ${cls}` }, label),
        h("span", { class: "spacer" }), sc && h("span", { class: "small muted" }, sc.reviewed ? `${sc.score}%` : "not started")),
      h("div", { class: "small muted", dir: "auto" }, d.why),
      h("div", { class: "fc-syllabus", dir: "auto" }, d.syllabus.map((x) => h("span", {}, x))));
  }));
}

export function flashcardsBlock(companyId, step, { onScore = () => {}, autoQuiz = false, session = "", review = false } = {}) {
  const root = h("div", { class: "flashcards stack-tight" });
  let deck = null;
  const out = new Set();   // the categories (card topics) left out
  const topics = () => [...new Set(deck.cards.map((c) => c.topic))];
  const kept = () => topics().filter((t) => !out.has(t));
  const inTopic = (c) => !out.has(c.topic);
  let onlyToReview = review;
  let quiz = null;   // {queue: [n…], i, only, answer, revealed, review}
  let showFilter = false;   // the categories, unfolded during a quiz
  const flipped = new Set();
  // A training session on this deck (services/training.py): every card once, resumed where it was left
  let run = null;    // {label, weakestFirst, left: Set(n), total}
  const beginRun = async () => {
    const r = await attempt(() => call("training.start", { session }));
    if (!r) { session = ""; return draw(); }
    run = { label: r.label, weakestFirst: r.kind === "check", left: new Set(r.todo), total: r.total };
    if (!run.left.size) return finishRun();
    startQuiz((c) => run.left.has(c.n));
  };
  const finishRun = async () => {
    if (await attempt(() => call("training.complete", { session }))) location.hash = `#/company/${companyId}/prep/${step}?tab=plan`;
    else draw();
  };
  const runBar = () => {
    if (!run || quiz) return null;
    const left = deck.cards.filter((c) => run.left.has(c.n) && !flagged(c));
    const here = left.filter(inTopic).length;
    return h("div", { class: "result card row wrap" },
    h("span", { class: "small", style: "flex:1;min-width:180px" }, h("b", {}, run.label), ` · ${run.total - run.left.size} of ${run.total} cards answered. Finishing now counts the others as not known${here < left.length ? `, ${left.length - here} of them in the categories you left out` : ""}.`),
    left.length > 0 && h("button", { class: "small primary", onclick: () => { if (!here) out.clear(); startQuiz((c) => run.left.has(c.n)); } }, here ? "Continue" : "Continue with all categories"),
    run.left.size < run.total && h("button", { class: "small", onclick: finishRun }, "Finish"));
  };

  const set = (d) => { deck = d; onScore(d.readiness); draw(); };
  const load = async () => {
    const d = await attempt(() => call("flashcards.get", { company: companyId, step }));
    if (!d) return;
    set(d);
    if (session && d.cards.length) return beginRun();  // opened from the interview's sessions
    if (autoQuiz && d.cards.length) { autoQuiz = false; startQuiz(); }  // opened from "Quiz me"
  };
  const mark = async (n, verdict) => {
    const d = await attempt(() => call("flashcards.mark", { company: companyId, step, card: String(n), verdict }));
    if (d) { run?.left.delete(n); set(d); }
    return d;
  };
  // 👍 / 👎 on the card itself: a 👎 takes it out of the score and sends it to the review queue
  const rate = async (n, rating, reasons = [], comment = "") => {
    const d = await attempt(() => call("flashcards.rate", { company: companyId, step, card: String(n), rating, reasons, comment }),
      rating === "down" ? "Flagged: it no longer counts, and it goes to the review queue" : null);
    if (d) set(d);
  };
  const thumbsDown = (c) => {
    const picked = new Set(c.rating?.rating === "down" ? c.rating.reasons : []);
    const note = h("textarea", { rows: 3, placeholder: "What's wrong, or what should it say? (optional)", "aria-label": "What's wrong?" });
    note.value = c.rating?.rating === "down" ? c.rating.comment : "";
    const close = modal("What's wrong with this card?", h("form", { class: "sheet-body", onsubmit: (e) => {
      e.preventDefault(); close(); rate(c.n, "down", [...picked], note.value.trim());
    } },
      h("p", { class: "small muted", style: "margin:0", dir: "auto" }, c.question),
      h("div", { class: "chips feedback-reasons" }, CARD_REASONS.map(([id, text]) => h("button", {
        type: "button", class: `chip ${picked.has(id) ? "on" : ""}`, "aria-pressed": String(picked.has(id)),
        onclick: (e) => {
          if (picked.has(id)) picked.delete(id); else picked.add(id);
          e.currentTarget.classList.toggle("on", picked.has(id));
          e.currentTarget.setAttribute("aria-pressed", String(picked.has(id)));
        },
      }, text))),
      note,
      h("div", { class: "sheet-actions" },
        c.rating?.rating === "down" && h("button", { type: "button", onclick: () => { close(); rate(c.n, null); } }, "Remove my 👎"),
        h("span", { class: "spacer" }),
        h("button", { type: "button", onclick: () => close() }, "Cancel"),
        h("button", { type: "submit", class: "primary" }, "Flag it"))));
  };
  const thumbs = (c) => h("span", { class: "fc-thumbs" },
    h("button", { class: `small icon${c.rating?.rating === "up" ? " on" : ""}`, title: "A good card", "aria-label": "A good card",
      onclick: () => rate(c.n, c.rating?.rating === "up" ? null : "up") }, "👍"),
    h("button", { class: `small icon${c.rating?.rating === "down" ? " on" : ""}`, title: "Flag this card", "aria-label": "Flag this card",
      onclick: () => thumbsDown(c) }, "👎"));
  const flagged = (c) => c.rating?.rating === "down";

  const toReview = (c) => (c.review ? c.review.verdict !== "knew" : !c.credited);
  // where the same concept was answered: the other company, or the other interview of this one
  const where = (e) => (e.same_company ? e.step_name || "another interview" : e.company);
  const elsewhereChip = (c) => {
    const e = c.elsewhere;
    if (!e || c.review) return null;   // answered here: this deck's answer counts
    const when = `${e.same_company ? "In" : "At"} ${where(e)}, ${formatDate(e.at)}: “${e.question}”`;
    if (c.credited) return h("span", { class: "chip ok", title: `${when} — answered right, so it counts as known until you answer it here` }, `✓ known · ${where(e)}`);
    if (e.state === "learnt") {
      return h("span", { class: "chip unknown", title: `${when} — answered right${e.fresh ? "" : " a while ago"}; ${c.layer === "foundation" ? "worth a quick recheck" : "this card is about this company, so it doesn't carry over"}` },
        `known · ${where(e)}`);
    }
    return h("span", { class: "chip warn", title: `${when} — not known yet there` }, `weak · ${where(e)}`);
  };
  const shown = () => deck.cards.filter((c) => inTopic(c) && (!onlyToReview || toReview(c)));

  // ---------------------------------------------------------------- score
  const bar = (score) => h("div", { class: "fc-bar" }, h("div", { style: `width:${score}%` }));
  const scoreBlock = () => {
    const r = deck.readiness;
    const [label, cls] = LEVELS[r.level] || ["", ""];
    const split = r.qualified
      ? [h("span", { title: "Foundation cards: the field's general knowledge, whatever the company" }, h("b", {}, `Qualified ${r.qualified.score}%`)),
        " · ", h("span", { title: "Applied cards: the field in this company's situation, the company and the role" }, h("b", {}, `Fit ${r.fit.score}%`))]
      : Object.entries(r.by_area).map(([a, x]) => `${AREAS[a] || a} ${x.score}%`).join(" · ");
    const weak = r.reviewed > 0 && r.review_first.length ? ` — review first: ${r.review_first.slice(0, 3).join(", ")}` : "";
    return h("div", { class: "fc-score" },
      h("div", { class: "row", style: "flex-wrap:nowrap" },
        h("span", { class: "fc-big", title: "Share of the deck you know: knew = 1, partly = ½, missed or not answered = 0. Aim for 80%." }, `${r.score}%`),
        h("div", { style: "flex:1;min-width:0" },
          h("div", { class: "row small" }, h("span", { class: `chip ${cls}` }, label),
            h("span", { class: "muted" }, `${r.reviewed} / ${r.total} answered`),
            r.carried > 0 && h("span", { class: "muted", title: "Foundation cards you answered right in another deck recently: they count as known until you answer them here" },
              `· ${r.carried} carried over`)),
          bar(r.score)),
        !quiz && h("div", { class: "stack-tight" },
          h("button", { class: "small", title: "One card at a time, in a random order; type your answer and let the AI check it",
            onclick: () => startQuiz() }, !out.size || !kept().length ? "Quiz me" : `Quiz me on ${kept().length === 1 ? kept()[0] : `${kept().length} categories`}`),
          r.carried > 0 && h("button", { class: "small", title: "Only the cards carried over from other decks: a quick check that you still know them",
            onclick: () => startQuiz((c) => c.credited) }, `Recheck ${r.carried} carried over`))),
      h("div", { class: "small muted" }, split, weak));
  };

  // ----------------------------------------------------------------- grid
  const cardEl = (c) => {
    const el = h("div", { class: "fc-card" + (flipped.has(c.n) ? " flipped" : "") + (flagged(c) ? " fc-flagged" : ""), title: "Tap to flip", onclick: () => {
      flipped.has(c.n) ? flipped.delete(c.n) : flipped.add(c.n);
      el.classList.toggle("flipped");
    } });
    const [vLabel, vCls] = c.review ? VERDICT_CHIP[c.review.verdict] : [];
    const guess = /guess/i.test(c.basis);
    el.append(h("div", { class: "fc-inner" },
      h("div", { class: "fc-face fc-front" },
        h("div", { class: "row" }, kept().length !== 1 && h("span", { class: `fc-tag area-${c.area}` }, c.topic),
          c.layer === "foundation" && h("span", { class: "small muted", title: "The field's general knowledge, whatever the company" }, "foundation"),
          h("span", { class: "spacer" }),
          flagged(c) && h("span", { class: "chip bad", title: "You flagged it: it doesn't count in the score" }, "👎 flagged"),
          !flagged(c) && elsewhereChip(c),
          !flagged(c) && c.review && h("span", { class: `chip ${vCls}`, title: c.review.by === "ai" ? "Checked by the AI" : "Marked by you" },
            vLabel + (c.review.by === "ai" ? " · AI" : ""))),
        h("div", { class: "fc-q", dir: "auto" }, c.question)),
      h("div", { class: "fc-face fc-back" },
        h("div", { class: "fc-scroll" },
          h("div", { class: "md fc-a", dir: "auto" }, markdown(c.answer)),
          c.key_points.length > 0 && h("ul", { class: "small fc-points", dir: "auto" }, c.key_points.map((k) => h("li", {}, k))),
          h("div", { class: "row small" }, h("span", { class: `chip${guess ? " warn" : ""}`, title: "Where this answer comes from" },
            guess ? "assumption" : c.basis))),
        h("div", { class: "row wrap fc-marks", onclick: (e) => e.stopPropagation() },
          MARKS.map(([v, label]) => h("button", { class: `small chip${c.review?.verdict === v && c.review.by === "self" ? " on" : ""}`,
            onclick: () => mark(c.n, v) }, label)),
          h("span", { class: "spacer" }), thumbs(c)))));
    return el;
  };

  // ----------------------------------------------------------------- quiz
  // The check (the last session) starts with what you know least, by your last answers; random among equals
  const WEAKNESS = { missed: 0, undefined: 1, partly: 2, knew: 4 };
  const weakness = (n) => {
    const c = deck.cards.find((x) => x.n === n);
    return c.credited ? 3 : WEAKNESS[c.review?.verdict];
  };
  const ordered = (cards) => (run?.weakestFirst ? shuffled(cards).sort((a, b) => weakness(a) - weakness(b)) : shuffled(cards));
  // Cards come in a random order, among the categories kept. `only` narrows it further (a recheck, a training
  // session's cards left) and ignores "only to review".
  const candidates = (only) => (only ? deck.cards.filter((c) => inTopic(c) && only(c)) : shown()).filter((c) => !flagged(c)).map((c) => c.n);
  const startQuiz = (only = null) => {
    const queue = ordered(candidates(only));
    if (!queue.length) return toast("No card to quiz in this view", true);
    quiz = { queue, i: 0, only, answer: "", revealed: false, review: null };
    draw();
  };
  // The categories changed during a quiz: keep the card on screen when it still fits, and draw the next ones again
  const requeue = () => {
    const seen = quiz.queue.slice(0, quiz.i);
    const current = deck.cards.find((c) => c.n === quiz.queue[quiz.i]);
    const keep = current && inTopic(current) ? [current.n] : [];
    const rest = ordered(candidates(quiz.only).filter((n) => !seen.includes(n) && !keep.includes(n)));
    quiz = { ...quiz, queue: [...seen, ...keep, ...rest], ...(keep.length ? {} : { answer: "", revealed: false, review: null }) };
  };
  const quizBlock = () => {
    const c = deck.cards.find((x) => x.n === quiz.queue[quiz.i]);
    if (!c) {   // every card left is in a category left out
      return h("div", { class: "fc-quiz stack-tight" }, h("div", { class: "row" },
        h("span", { class: "small muted" }, "No card left in these categories."), h("span", { class: "spacer" }),
        h("button", { class: "small", onclick: () => { quiz = null; draw(); } }, "Stop")));
    }
    const area = h("textarea", { rows: 4, placeholder: "Your answer, as you would say it (optional: you can just reveal and mark yourself)" });
    area.value = quiz.answer;
    area.addEventListener("input", () => { quiz.answer = area.value; });
    const next = () => {
      if (quiz.i + 1 >= quiz.queue.length && run) {
        quiz = null;
        if (!run.left.size) return finishRun();   // skipped cards: the bar offers to continue or finish
      } else if (quiz.i + 1 >= quiz.queue.length) { quiz = null; toast(`Deck done: readiness ${deck.readiness.score}%`); }
      else quiz = { ...quiz, i: quiz.i + 1, answer: "", revealed: false, review: null };
      draw();
    };
    const checkAI = async (e) => {
      if (!area.value.trim()) return toast("Type your answer first", true);
      e.target.disabled = true;
      e.target.textContent = "Checking…";
      const r = await attempt(() => call("flashcards.check", { company: companyId, step, card: String(c.n), answer: area.value }));
      if (!r) { e.target.disabled = false; e.target.textContent = "✨ Check with AI"; return; }
      quiz.review = r.review;
      run?.left.delete(c.n);
      quiz.revealed = true;
      set(r.deck);
    };
    const rv = quiz.review;
    return h("div", { class: "fc-quiz stack-tight" },
      h("div", { class: "row" }, h("span", { class: `fc-tag area-${c.area}` }, c.topic), h("span", { class: "spacer" }),
        h("span", { class: "small muted" }, `${quiz.i + 1} / ${quiz.queue.length}`),
        h("button", { class: "small", onclick: () => { quiz = null; draw(); } }, "Stop")),
      h("div", { class: "fc-q", dir: "auto" }, c.question),
      area,
      !quiz.revealed && h("div", { class: "row wrap" },
        h("button", { class: "small primary", onclick: checkAI }, "✨ Check with AI"),
        h("button", { class: "small", onclick: () => { quiz.revealed = true; draw(); } }, "Show the answer"),
        h("button", { class: "small", onclick: next }, "Skip")),
      quiz.revealed && [
        rv && h("div", { class: `result card ${rv.verdict === "knew" ? "ok" : "warn"}`, dir: "auto" },
          h("b", {}, VERDICT_CHIP[rv.verdict][0] + " · "), rv.feedback,
          rv.missed.length > 0 && h("div", { class: "small" }, "Missing: ", rv.missed.join("; "))),
        h("div", { class: "md fc-expected", dir: "auto" }, h("b", {}, "Expected answer"), markdown(c.answer)),
        h("ul", { class: "small", dir: "auto" }, c.key_points.map((k) => h("li", {}, k))),
        h("div", { class: "row wrap" },
          h("span", { class: "small muted" }, rv ? "Agree? Keep it, or mark it yourself:" : "How did you do?"),
          MARKS.map(([v, label]) => h("button", { class: "small chip", onclick: async () => { if (await mark(c.n, v)) next(); } }, label)),
          rv && h("button", { class: "small primary", onclick: next }, "Next →"))]);
  };

  // ----------------------------------------------------------------- draw
  const draw = () => {
    if (!deck) return mount(root, h("p", { class: "small muted" }, "Loading the flashcards…"));
    if (!deck.cards.length) {
      return mount(root, h("p", { class: "small muted" },
        "No flashcards yet: prepare this interview again to get its deck (the questions to check yourself on, with the expected answers)."));
    }
    // categories (the domains, then the company, role and behavioral themes), each with how many cards are known.
    // Tap one to leave it out or take it back, in the cards below and in the quiz.
    const all = topics();
    const known = (cards) => cards.filter((c) => c.review?.verdict === "knew" || (!c.review && c.credited)).length;
    const refilter = (change) => { change(); if (quiz) requeue(); draw(); };
    const tab = (t) => {
      const cards = deck.cards.filter((c) => c.topic === t && !flagged(c));  // flagged cards don't count
      return h("button", { class: `small chip${out.has(t) ? "" : " on"}`, "aria-pressed": String(!out.has(t)),
        title: out.has(t) ? "Left out: tap to take it back" : "Tap to leave it out",
        onclick: () => refilter(() => (out.has(t) ? out.delete(t) : out.add(t))) },
        t, h("span", { class: "muted" }, ` ${known(cards)}/${cards.length}`));
    };
    const tabs = () => h("div", { class: "row wrap fc-tabs" }, all.map(tab),
      link("All", () => refilter(() => out.clear())), link("None", () => refilter(() => all.forEach((t) => out.add(t)))));
    const link = (label, onclick) => h("button", { class: "link small", onclick }, label);
    mount(root,
      runBar(),
      scoreBlock(),
      !quiz && deck.domains?.length > 0 && h("details", {},
        h("summary", { class: "small" }, `What this job needs (${deck.domains.length} domains)`),
        domainList(deck.domains, deck.readiness.by_topic),
        h("div", { class: "small", style: "margin-top:6px" }, "A field missing, or one you don't master? ",
          h("a", { href: `#/company/${companyId}/prep/research` }, "Research a new domain ›"))),
      quiz && all.length > 1 && h("details", { open: showFilter, ontoggle: (e) => { showFilter = e.target.open; } },
        h("summary", { class: "small" }, out.size ? `Categories: ${kept().length} of ${all.length}` : "Categories: all"), tabs()),
      quiz ? quizBlock() : [
        all.length > 1 && tabs(),
        h("div", { class: "row small" },
          h("span", { class: "muted" }, "Tap a card to see the answer, then mark it."),
          h("label", { class: "fc-filter muted" }, h("input", { type: "checkbox", checked: onlyToReview,
            onchange: (e) => { onlyToReview = e.target.checked; draw(); } }), "only to review"),
          h("span", { class: "spacer" }),
          link("Flip all", () => {
            const all = shown().every((c) => flipped.has(c.n));
            shown().forEach((c) => (all ? flipped.delete(c.n) : flipped.add(c.n)));
            draw();
          }),
          link("Start over", async () => {
            if (!(await confirmSheet("Every answer of this deck is forgotten and the readiness goes back to 0%.", { title: "Start over?", ok: "Reset" }))) return;
            const d = await attempt(() => call("flashcards.reset", { company: companyId, step }));
            if (d) set(d);
          })),
        shown().length ? h("div", { class: "fc-grid" }, shown().map(cardEl))
          : h("p", { class: "small muted" }, kept().length ? "Every card here is known: untick “only to review” to see them all."
            : "No category chosen: tap the ones you want.")]);
  };

  draw();
  load();
  root.refresh = load;
  return root;
}

// ------------------------------------------------------------ saved cards
// The library of saved cards (Practice page): the good cards kept from every deck, with their own review schedule.
const SAVED_VIEWS = [["due", "To review now"], ["weak", "Still weak"], ["asked", "Asked in interviews"], ["all", "All"]];
const WHY = { liked: "👍 liked", retried: "worked on", asked: "asked" };

export function savedCardsBlock() {
  const root = h("section", { class: "card stack-tight saved-cards" });
  let lib = null;
  let view = "due";
  let topic = "all";
  const flipped = new Set();
  const set = (d) => { if (d) { lib = d; draw(); } };
  const load = async () => set(await call("cards.saved").catch(() => null));
  const mark = async (id, verdict) => set(await attempt(() => call("cards.saved.mark", { id, verdict })));
  const update = async (id, fields, msg) => set(await attempt(() => call("cards.saved.update", { id, ...fields }), msg));

  const inView = (c) => (view === "due" ? c.is_due : view === "weak" ? c.state === "weak" : view === "asked" ? c.asked : true)
    && (topic === "all" || c.topic === topic);
  const cardEl = (c) => {
    const el = h("div", { class: "fc-card" + (flipped.has(c.id) ? " flipped" : ""), title: "Tap to flip", onclick: () => {
      flipped.has(c.id) ? flipped.delete(c.id) : flipped.add(c.id);
      el.classList.toggle("flipped");
    } });
    const due = c.is_due ? "due now" : `next: ${formatDate(c.due)}`;
    el.append(h("div", { class: "fc-inner" },
      h("div", { class: "fc-face fc-front" },
        h("div", { class: "row wrap" }, h("span", { class: `fc-tag area-${c.area}` }, c.topic),
          h("span", { class: "spacer" }),
          c.asked && h("span", { class: "chip on", title: "Asked in a real interview" }, "⭐ asked"),
          h("span", { class: `chip ${{ learnt: "ok", weak: "warn" }[c.state] || ""}` }, { learnt: "learnt", weak: "still weak", new: "not answered yet" }[c.state])),
        h("div", { class: "fc-q", dir: "auto" }, c.question),
        h("div", { class: "small muted", style: "margin-top:auto" }, `${c.company}${c.step_name ? ` · ${c.step_name}` : ""} · ${WHY[c.why]} · ${due}`)),
      h("div", { class: "fc-face fc-back" },
        h("div", { class: "fc-scroll" },
          h("div", { class: "md fc-a", dir: "auto" }, markdown(c.answer)),
          c.key_points.length > 0 && h("ul", { class: "small fc-points", dir: "auto" }, c.key_points.map((k) => h("li", {}, k)))),
        h("div", { class: "row wrap fc-marks", onclick: (e) => e.stopPropagation() },
          MARKS.map(([v, label]) => h("button", { class: "small chip", onclick: () => { flipped.delete(c.id); mark(c.id, v); } }, label)),
          h("span", { class: "spacer" }),
          h("button", { class: `small icon${c.asked ? " on" : ""}`, title: c.asked ? "Asked in a real interview (tap to undo)" : "They asked it in a real interview",
            onclick: () => update(c.id, { asked: !c.asked }) }, "⭐"),
          h("button", { class: "small icon", title: "Remove from saved cards",
            onclick: () => update(c.id, { removed: true }, "Removed: it won't be saved again") }, "✕")))));
    return el;
  };

  const draw = () => {
    if (!lib) return mount(root, h("p", { class: "muted" }, "Loading…"));
    const n = lib.counts;
    const head = h("div", { class: "row wrap" }, h("h2", { style: "margin:0" }, "Saved cards"),
      n.total > 0 && h("span", { class: "small muted" }, `${n.total} saved · ${n.weak} still weak · ${n.asked} asked in interviews`));
    if (!n.total) {
      return mount(root, head, h("p", { class: "small muted", style: "margin:0" },
        "The good flashcards from your interview decks are kept here for later, even after a new prep: the ones you give a 👍, the ones you answer more than once, and the ones an interviewer actually asked. They come back for review over time, and the next preps build on them."));
    }
    const cards = lib.cards.filter(inView);
    const count = (k) => lib.cards.filter((c) => (k === "due" ? c.is_due : k === "weak" ? c.state === "weak" : k === "asked" ? c.asked : true)).length;
    mount(root, head,
      h("p", { class: "small muted", style: "margin:0" }, "Kept from your decks: 👍, answered more than once, or asked in a real interview. A card you know comes back in a week, then twice as long each time."),
      h("div", { class: "row wrap", style: "gap:6px" },
        SAVED_VIEWS.map(([k, label]) => h("button", { class: `small chip${view === k ? " on" : ""}`, onclick: () => { view = k; draw(); } },
          label, h("span", { class: "muted" }, ` ${count(k)}`))),
        lib.topics.length > 1 && h("select", { style: "width:auto", "aria-label": "Topic", onchange: (e) => { topic = e.target.value; draw(); } },
          h("option", { value: "all" }, "All topics"), lib.topics.map((t) => h("option", { value: t, selected: t === topic }, t)))),
      cards.length
        ? h("div", { class: "fc-grid" }, cards.map(cardEl))
        : h("p", { class: "small muted" }, view === "due" ? "Nothing to review today. ✓" : "No card here."));
  };

  draw();
  load();
  return root;
}
