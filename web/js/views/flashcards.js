// Flashcards (one interview's deck, written with its prep): flip a card to see the expected answer and mark it
// yourself (knew it / partly / missed), or quiz yourself one card at a time, type your answer and let the AI check
// it. The readiness score is the share of the deck known: unanswered cards count as not known.
import { call } from "../api.js";
import { attempt, confirmSheet, h, markdown, mount, toast } from "../ui.js";

const AREAS = { company: "Company & product", role: "Role & team", technical: "Technical", behavioral: "Behavioral" };
const LEVELS = { ready: ["Ready", "ok"], close: ["Getting there", "warn"], not_yet: ["Not ready yet", "bad"] };
const MARKS = [["knew", "✓ Knew"], ["partly", "~ Partly"], ["missed", "✗ Missed"]];
const VERDICT_CHIP = { knew: ["✓ knew", "ok"], partly: ["~ partly", "warn"], missed: ["✗ missed", "bad"] };

const PRIORITY = { must: ["must-have", "on"], important: ["important", ""], nice: ["nice to have", "unknown"] };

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

export function flashcardsBlock(companyId, step, { onScore = () => {}, autoQuiz = false } = {}) {
  const root = h("div", { class: "flashcards stack-tight" });
  let deck = null;
  let topic = "all";
  let onlyToReview = false;
  let quiz = null;   // {queue: [n…], i, answer, revealed, review}
  const flipped = new Set();

  const set = (d) => { deck = d; onScore(d.readiness); draw(); };
  const load = async () => {
    const d = await attempt(() => call("flashcards.get", { company: companyId, step }));
    if (!d) return;
    set(d);
    if (autoQuiz && d.cards.length) { autoQuiz = false; startQuiz(); }  // opened from "Quiz me"
  };
  const mark = async (n, verdict) => {
    const d = await attempt(() => call("flashcards.mark", { company: companyId, step, card: String(n), verdict }));
    if (d) set(d);
    return d;
  };
  const toReview = (c) => !c.review || c.review.verdict !== "knew";
  const shown = () => deck.cards.filter((c) => (topic === "all" || c.topic === topic) && (!onlyToReview || toReview(c)));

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
            h("span", { class: "muted" }, `${r.reviewed} / ${r.total} answered`)),
          bar(r.score)),
        !quiz && h("button", { class: "small", title: "One card at a time, the weakest first; type your answer and let the AI check it",
          onclick: startQuiz }, topic === "all" ? "Quiz me" : `Quiz me on ${topic}`)),
      h("div", { class: "small muted" }, split, weak));
  };

  // ----------------------------------------------------------------- grid
  const cardEl = (c) => {
    const el = h("div", { class: "fc-card" + (flipped.has(c.n) ? " flipped" : ""), title: "Tap to flip", onclick: () => {
      flipped.has(c.n) ? flipped.delete(c.n) : flipped.add(c.n);
      el.classList.toggle("flipped");
    } });
    const [vLabel, vCls] = c.review ? VERDICT_CHIP[c.review.verdict] : [];
    const guess = /guess/i.test(c.basis);
    el.append(h("div", { class: "fc-inner" },
      h("div", { class: "fc-face fc-front" },
        h("div", { class: "row" }, topic === "all" && h("span", { class: `fc-tag area-${c.area}` }, c.topic),
          c.layer === "foundation" && h("span", { class: "small muted", title: "The field's general knowledge, whatever the company" }, "foundation"),
          h("span", { class: "spacer" }),
          c.review && h("span", { class: `chip ${vCls}`, title: c.review.by === "ai" ? "Checked by the AI" : "Marked by you" },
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
            onclick: () => mark(c.n, v) }, label))))));
    return el;
  };

  // ----------------------------------------------------------------- quiz
  const startQuiz = () => {
    // the funnel: weakest first, and within each, the field's foundations before this company's applied cards
    const order = { missed: 0, undefined: 1, partly: 2, knew: 3 };
    const rank = (c) => order[c.review?.verdict] * 2 + (c.layer === "foundation" ? 0 : 1);
    const queue = shown().slice().sort((a, b) => rank(a) - rank(b) || a.n - b.n).map((c) => c.n);
    if (!queue.length) return toast("No card to quiz in this view", true);
    quiz = { queue, i: 0, answer: "", revealed: false, review: null };
    draw();
  };
  const quizBlock = () => {
    const c = deck.cards.find((x) => x.n === quiz.queue[quiz.i]);
    const area = h("textarea", { rows: 4, placeholder: "Your answer, as you would say it (optional: you can just reveal and mark yourself)" });
    area.value = quiz.answer;
    area.addEventListener("input", () => { quiz.answer = area.value; });
    const next = () => {
      if (quiz.i + 1 >= quiz.queue.length) { quiz = null; toast(`Deck done: readiness ${deck.readiness.score}%`); }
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
    // categories (the domains, then the company, role and behavioral themes), each with how many cards are known
    const topics = [...new Set(deck.cards.map((c) => c.topic))];
    const known = (cards) => cards.filter((c) => c.review?.verdict === "knew").length;
    const tab = (id, label, cards) => h("button", { class: `small chip${topic === id ? " on" : ""}`, onclick: () => { topic = id; draw(); } },
      label, h("span", { class: "muted" }, ` ${known(cards)}/${cards.length}`));
    const link = (label, onclick) => h("button", { class: "link small", onclick }, label);
    mount(root,
      scoreBlock(),
      !quiz && deck.domains?.length > 0 && h("details", {},
        h("summary", { class: "small" }, `What this job needs (${deck.domains.length} domains)`),
        domainList(deck.domains, deck.readiness.by_topic)),
      quiz ? quizBlock() : [
        topics.length > 1 && h("div", { class: "row wrap fc-tabs" },
          tab("all", "All", deck.cards),
          topics.map((t) => tab(t, t, deck.cards.filter((c) => c.topic === t)))),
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
          : h("p", { class: "small muted" }, "Every card here is known: untick “only to review” to see them all.")]);
  };

  draw();
  load();
  root.refresh = load;
  return root;
}
