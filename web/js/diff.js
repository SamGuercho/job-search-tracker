// Word-level diff of a proposed wording against the original, and the draft card every AI wording uses
// (variants, What · How · Result drafts, placements of a job's words, the chat's approval cards).
//   added words: green underline · removed: red strikethrough · replaced: old struck, new in yellow
//   the job's keyword: bold purple mark · swappable words: dotted underline, tap to choose another
import { call } from "./api.js";
import { attempt, h, mount, modal } from "./ui.js";
import { changeCount, diffNodes } from "./wordiff.js";

export { changeCount } from "./wordiff.js";

/** The draft as DOM nodes, changes against `original` marked (see wordiff.js). */
export function renderDiff(original, draft, opts = {}) {
  return diffNodes(h, original, draft, opts);
}

/** Pick another word for a swappable phrase. Resolves the chosen text, or null. */
function chooseSwap(swap) {
  return new Promise((resolve) => {
    let done = false;
    const pick = (v) => { if (!done) { done = true; close(); resolve(v); } };
    const body = h("div", { class: "swap-sheet" },
      h("p", { class: "small muted" }, "Same meaning, same sentence: pick the word that sounds like you."),
      h("div", { class: "swap-options" },
        swap.options.map((o) => h("button", { type: "button", onclick: () => pick(o) }, o)),
        h("button", { type: "button", class: "ghost", onclick: () => pick(null) }, `Keep “${swap.phrase}”`)));
    const close = modal(`Instead of “${swap.phrase}”`, body, { onClose: () => pick(null) });
  });
}

/**
 * One AI draft with its changes highlighted.
 *   original: the text it rewrites ("" or null for a brand-new achievement)
 *   d: {lead, text, covers, spans, swaps, edit|order}; keywords: the target keywords
 *   actions: [{label, primary?, onclick(draft) -> truthy when done}]
 * Swapping a word or editing the text changes d.text in place, so the actions save what the user sees.
 */
export function draftCard(original, d, { keywords = [], actions = [], note = "" } = {}) {
  const card = h("div", { class: "draft draft-card" });
  let showChanges = !!original;
  let editor = null;   // the textarea while the user fixes the wording by hand
  let edited = false;
  const has = (text, k) => text.toLowerCase().includes(k.toLowerCase());
  // Take the hand-edited text: the job's words still in it stay covered, the others drop
  const applyEdit = () => {
    const text = editor.value.replace(/\s+/g, " ").trim();
    editor = null;
    if (!text || text === d.text) return;
    d.text = text;
    edited = true;
    const full = `${d.lead || ""} ${text}`;
    if (d.covers) d.covers = keywords.filter((k) => has(full, k));
    if (d.keywords) d.keywords = d.keywords.filter((k) => has(full, k));
  };
  const runAction = (a) => async (e) => {
    if (editor) { applyEdit(); draw(); }
    const btn = [...card.querySelectorAll("button")].find((b) => b.textContent === a.label) || e.target;
    btn.disabled = true;
    if (!(await a.onclick(d))) btn.disabled = false;
  };
  const draw = () => {
    if (editor) {
      const box = h("textarea", { class: "draft-edit", dir: "auto", rows: 3 });
      box.value = editor.value;
      editor = box;
      mount(card,
        h("div", { class: "draft-edit-row" }, d.lead && h("b", {}, d.lead), box),
        h("div", { class: "row draft-meta" },
          h("span", { class: "small muted" }, "Fix the wording, then keep it"),
          h("span", { class: "spacer" }),
          h("button", { class: "ghost small", onclick: () => { editor = null; draw(); } }, "Cancel"),
          h("button", { class: "small", onclick: () => { applyEdit(); draw(); } }, "Done"),
          actions.map((a) => h("button", { class: `small${a.primary ? " primary" : ""}`, onclick: runAction(a) }, a.label))));
      box.focus();
      box.setSelectionRange(box.value.length, box.value.length);
      return;
    }
    const full = `${d.lead ? `${d.lead} ` : ""}${d.text}`;
    const onSwap = async (swap) => {
      const chosen = await chooseSwap(swap);
      if (!chosen) return;
      d.text = d.text.replace(swap.phrase, chosen);
      swap.options = [swap.phrase, ...swap.options.filter((o) => o !== chosen)];
      swap.phrase = chosen;
      draw();
    };
    const changed = original ? changeCount(original, full) : 0;
    const badge = edited ? "Edited by you" : d.order ? { "how-led": "What · How · Result", "result-first": "Result first", compact: "Compact" }[d.order]
      : d.edit === "swap" ? (changed <= 1 ? "1 word changed" : `${changed} words changed`)
        : d.edit === "restructure" ? "Reworded" : "";
    mount(card,
      h("div", { class: "draft-text", dir: "auto" },
        renderDiff(showChanges ? original : null, full, { spans: d.spans || [], swaps: d.swaps || [], onSwap })),
      h("div", { class: "row draft-meta" },
        badge && h("span", { class: "pill small" }, badge),
        h("span", { class: "chips small" },
          keywords.map((k) => (d.covers || []).includes(k)
            ? h("span", { class: "chip ok" }, `✓ ${k}`)
            : h("span", { class: "chip", title: "Not in this draft" }, k))),
        (d.swaps || []).length > 0 && h("span", { class: "small muted" }, "Tap a dotted word to swap it"),
        note && h("span", { class: "small muted" }, note),
        h("span", { class: "spacer" }),
        original && h("button", { class: "ghost small", onclick: () => { showChanges = !showChanges; draw(); } },
          showChanges ? "Plain" : "Show changes"),
        actions.length > 0 && h("button", {
          class: "ghost small", title: "Fix a word yourself before keeping it",
          onclick: () => { editor = { value: d.text }; draw(); },
        }, "✎ Edit"),
        actions.map((a) => h("button", { class: `small${a.primary ? " primary" : ""}`, onclick: runAction(a) }, a.label))));
  };
  draw();
  return card;
}

// Thumbs-down reasons on drafts (ids: jobtracker/telemetry/flags.py USER_REASONS)
const DRAFT_REASONS = [["not_true", "Not true to my CV"], ["clumsy", "Reads clumsily"], ["too_different", "Changed too much"],
  ["missed_word", "Didn't use the job's word"], ["nothing_found", "Found nothing, but it fits"], ["other", "Something else"]];

/**
 * 👍 / 👎 under the drafts of one AI run (`runId` from cv.variant.draft, cv.keywords.place, cv.bullet.compose).
 * A 👎 asks what went wrong and lands in the monitor's review queue with the run's LLM calls. Nothing when the
 * run wasn't recorded (no runId).
 */
export function draftsFeedback(runId) {
  if (!runId) return null;
  let current = null;   // {rating, reasons, comment}
  const box = h("div", { class: "msg-foot drafts-feedback" });
  const send = async (rating, reasons = [], comment = "") => {
    const r = await attempt(() => call("cv.drafts.feedback", { run_id: runId, rating, reasons, comment }),
      rating === "down" ? "Thanks: this goes to the review queue" : null);
    if (!r) return;
    current = rating ? r : null;
    draw();
  };
  const thumbsDown = () => {
    const picked = new Set(current?.rating === "down" ? current.reasons : []);
    const comment = h("textarea", { rows: 3, placeholder: "What did you expect? (optional)", "aria-label": "What did you expect?" },
      current?.rating === "down" ? current.comment : "");
    const close = modal("What went wrong with these drafts?", h("form", { class: "sheet-body", onsubmit: (e) => {
      e.preventDefault();
      close();
      send("down", [...picked], comment.value.trim());
    } },
      h("div", { class: "chips feedback-reasons" }, DRAFT_REASONS.map(([id, text]) => h("button", {
        type: "button", class: `chip ${picked.has(id) ? "on" : ""}`, "aria-pressed": String(picked.has(id)),
        onclick: (e) => {
          if (picked.has(id)) picked.delete(id); else picked.add(id);
          e.currentTarget.classList.toggle("on", picked.has(id));
          e.currentTarget.setAttribute("aria-pressed", String(picked.has(id)));
        },
      }, text))),
      comment,
      h("div", { class: "sheet-actions" },
        current?.rating === "down" && h("button", { type: "button", onclick: () => { close(); send(null); } }, "Remove my 👎"),
        h("span", { class: "spacer" }),
        h("button", { type: "button", onclick: () => close() }, "Cancel"),
        h("button", { type: "submit", class: "primary" }, "Send"))));
  };
  const draw = () => {
    const rating = current?.rating;
    mount(box,
      h("span", { class: "small muted" }, "These drafts:"),
      h("button", { type: "button", class: `thumb ${rating === "up" ? "on" : ""}`, title: "Good drafts", "aria-label": "Good drafts",
        "aria-pressed": String(rating === "up"), onclick: () => send(rating === "up" ? null : "up") }, "👍"),
      h("button", { type: "button", class: `thumb ${rating === "down" ? "on" : ""}`, title: "Something went wrong", "aria-label": "Something went wrong",
        "aria-pressed": String(rating === "down"), onclick: thumbsDown }, "👎"),
      rating === "down" && current.reasons.length > 0 && h("span", { class: "small muted" },
        current.reasons.map((r) => (DRAFT_REASONS.find(([id]) => id === r) || [r, r])[1]).join(", ")));
  };
  draw();
  return box;
}

/** Inline legend for the colours (shown once above a list of drafts). */
export const diffLegend = () => h("div", { class: "diff-legend small muted" },
  h("mark", { class: "kw" }, "job's word"), h("span", { class: "d-add" }, "added"),
  h("span", { class: "d-rep" }, "replaced"), h("del", { class: "d-del" }, "removed"),
  h("span", { class: "d-swap-legend" }, "tap to swap"));
