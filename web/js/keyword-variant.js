// "Include keyword": ask which keyword, then draft a wording of ONE achievement that uses it (cv.variant.draft).
// Used on every bullet of the CV builder's preview and on every achievement of the Master CV page.
import { call } from "./api.js";
import { draftCard, diffLegend, draftsFeedback } from "./diff.js";
import { attempt, field, h, keywordPattern, modal, mount, splitList } from "./ui.js";

/**
 * Opens the sheet. Nothing is saved until the user keeps a draft.
 *   bullet: {id, lead, text}, the wording shown to the user
 *   suggestions: words to offer as chips (the job's); the ones the bullet already says are left out
 *   vocabulary: known keywords, to autocomplete the field
 *   keepLabel; onKept(keywords the wording covers, draft): after the wording is saved
 */
export function keywordVariantSheet(bullet, { suggestions = [], vocabulary = [], keepLabel = "Keep", onKept } = {}) {
  const current = `${bullet.lead ? `${bullet.lead} ` : ""}${bullet.text}`;
  const offered = [...new Map(suggestions.map((k) => [k.toLowerCase(), k])).values()]
    .filter((k) => !keywordPattern(k).test(current)).slice(0, 15);
  const listId = `kw-variant-${bullet.id}`;
  const input = h("input", { list: listId, placeholder: "e.g. SQL, Leadership…", "aria-label": "Keyword to include" });
  const facts = h("input", { placeholder: "e.g. the reports were built in Excel" });
  const factsField = h("div", { hidden: true }, field("A true detail that shows it (optional)", facts));
  const out = h("div", { class: "stack-tight" });
  const go = h("button", { type: "submit", class: "primary" }, "Write the variant");
  let close;

  const draft = async () => {
    const keywords = splitList(input.value);
    if (!keywords.length) return input.focus();
    go.disabled = true;
    go.textContent = "Writing…";
    const r = await attempt(() => call("cv.variant.draft", { bullet_id: bullet.id, keywords, count: 2, facts: facts.value.trim() }));
    go.disabled = false;
    go.textContent = "Write again";
    if (!r) return;
    factsField.hidden = false;
    mount(out,
      r.drafts.length > 0 && diffLegend(),
      r.drafts.map((d) => draftCard(r.original, d, {
        keywords: r.keywords, actions: [{
          label: keepLabel, primary: true, onclick: async () => {
            const ok = await attempt(() => call("cv.variant.add", { bullet_id: bullet.id, text: d.text, lead: d.lead, keywords: d.keywords }), "Wording kept");
            if (ok) { close(); await onKept?.(d.covers || [], d); }
            return ok;
          },
        }],
      })),
      !r.drafts.length && h("p", { class: "small" }, `No wording of this achievement uses “${r.keywords.join("”, “")}” truthfully and naturally. `
        + "Add a true detail that shows it above and write again, or try another form of the word."),
      r.rejected.length > 0 && h("details", { class: "small muted" }, h("summary", {}, `${r.rejected.length} draft(s) rejected automatically`),
        r.rejected.map((x) => h("div", {}, `“${x.text}”: ${x.reason}`))),
      draftsFeedback(r.run_id));
  };

  close = modal("Include a keyword", h("form", { class: "stack-tight", onsubmit: (e) => { e.preventDefault(); if (!go.disabled) draft(); } },
    h("blockquote", { class: "small", dir: "auto", style: "margin:0" }, current),
    field("Which keyword?", input),
    h("datalist", { id: listId }, vocabulary.map((k) => h("option", { value: k }))),
    offered.length > 0 && h("div", { class: "chips" }, offered.map((k) => h("button", {
      type: "button", class: "chip suggest", onclick: () => { input.value = k; input.focus(); },
    }, k))),
    factsField,
    h("div", { class: "row" }, go),
    out));
  setTimeout(() => input.focus(), 50);
}
