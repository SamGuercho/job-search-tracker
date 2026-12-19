// Domain research (#/company/<id>/prep/research[?job=…]): a field the user doesn't master yet, researched in the
// background by Codex (what it is, where it fits in the company, a new domain, flashcards). The user approves, edits
// or rejects each proposed card: approved cards join the interview's deck, the domain joins the job's map.
import { call } from "../api.js";
import { attempt, clamp, confirmSheet, h, markdown, modal, mount } from "../ui.js";
import { CARD_REASONS, domainList } from "./flashcards.js";

const STATUS = { queued: ["waiting its turn", "unknown"], running: ["researching…", "warn"], done: ["ready", "ok"], error: ["failed", "bad"] };

export function researchSection(company, info, interviews, { jobId = "", onChange = () => {} } = {}) {
  const root = h("div", { class: "stack-tight research" });
  let jobs = null;
  let open = jobId;  // the job shown unfolded
  const path = location.hash.split("?")[0];

  async function load() {
    jobs = await call("research.list", { company: company.id }).catch(() => []);
    if (!open && jobs[0]) open = jobs[0].id;
    draw();
    if (jobs.some((j) => j.status === "queued" || j.status === "running")) setTimeout(poll, 10000);
  }
  async function poll() {
    if (location.hash.split("?")[0] !== path || !root.isConnected) return;
    const wasActive = jobs.filter((j) => j.status === "queued" || j.status === "running").length;
    await load();
    const nowActive = jobs.filter((j) => j.status === "queued" || j.status === "running").length;
    if (nowActive < wasActive) onChange();
  }
  const replace = (job) => { jobs = jobs.map((j) => (j.id === job.id ? job : j)); draw(); onChange(); };

  // ------------------------------------------------------------- new job
  const form = () => {
    const today = new Date().toISOString().slice(0, 10);
    const next = interviews.find((s) => s.state === "planned" && (!s.date || s.date.slice(0, 10) >= today)) || interviews.find((s) => s.state !== "done");
    const topic = h("input", { placeholder: "The field, e.g. reinforcement learning, survival analysis, pricing elasticity…", "aria-label": "Field to research" });
    const note = h("textarea", { rows: 4, placeholder: "Optional: what made you ask. Paste the excerpt of the talk, the rehearsal or the chat where it came up.", "aria-label": "What made you ask" });
    const step = h("select", { "aria-label": "Interview whose deck gets the cards" },
      interviews.map((s) => h("option", { value: s.step, selected: s.step === next?.step }, s.name)));
    const go = h("button", { class: "primary", type: "submit" }, "Research it");
    return h("form", { class: "prep-block stack-tight", onsubmit: async (e) => {
      e.preventDefault();
      if (!topic.value.trim()) { topic.focus(); return; }
      go.disabled = true;
      const job = await attempt(() => call("research.start", { company: company.id, topic: topic.value.trim(), context: note.value.trim(), step: step.value || "" }),
        "Research started: it runs in the background");
      go.disabled = false;
      if (job) { open = job.id; topic.value = ""; note.value = ""; load(); }
    } },
    h("h3", { style: "margin:0" }, "Research a new domain"),
    h("p", { class: "small muted", style: "margin:0" }, `A concept came up that you don't master? Codex researches the field, where it fits at ${company.name}, adds it as a domain and proposes flashcards for you to approve. It takes 10 to 20 minutes, in the background.`),
    topic, note,
    h("div", { class: "row" },
      interviews.length > 0 && h("label", { class: "small muted row", style: "gap:6px" }, "Cards for", step),
      h("span", { class: "spacer" }), go));
  };

  // ------------------------------------------------------------ job card
  const progressBox = (j) => {
    const p = j.progress || {};
    return h("div", { class: "research-progress small" },
      j.status === "queued"
        ? h("div", {}, "⏳ Waiting its turn", j.waiting_behind?.length ? ` behind ${j.waiting_behind.join(", ")}` : "", " (one Codex run at a time).")
        : [h("div", {}, h("b", {}, "Now: "), p.stage || "starting", h("span", { class: "muted" }, ` · ${j.minutes} min · ${p.searches || 0} web searches`)),
          (p.steps || []).length > 1 && h("ul", { class: "muted" }, p.steps.slice(0, -1).reverse().map((s) => h("li", { dir: "auto" }, s)))]);
  };

  const decide = async (j, decision, cards = null, reasons = [], comment = "") => {
    const r = await attempt(() => call("research.decide", { id: j.id, decision, cards, reasons, comment }));
    if (r) replace(r);
  };
  const reject = (j, n) => {
    const picked = new Set();
    const comment = h("textarea", { rows: 2, placeholder: "Anything to add? (optional)", "aria-label": "Comment" });
    const close = modal("Why not this card?", h("form", { class: "sheet-body", onsubmit: (e) => { e.preventDefault(); close(); decide(j, "rejected", [n], [...picked], comment.value.trim()); } },
      h("div", { class: "chips feedback-reasons" }, CARD_REASONS.map(([id, text]) => h("button", {
        type: "button", class: "chip", onclick: (e) => {
          if (picked.has(id)) picked.delete(id); else picked.add(id);
          e.currentTarget.classList.toggle("on", picked.has(id));
        },
      }, text))),
      comment,
      h("div", { class: "sheet-actions" }, h("span", { class: "spacer" }),
        h("button", { type: "button", onclick: () => close() }, "Cancel"),
        h("button", { type: "submit", class: "primary" }, "Reject"))));
  };
  const edit = (j, n, card) => {
    const q = h("textarea", { rows: 2, "aria-label": "Question" }, card.question);
    const a = h("textarea", { rows: 4, "aria-label": "Answer" }, card.answer);
    const k = h("textarea", { rows: 3, "aria-label": "Key points, one per line" }, card.key_points.join("\n"));
    const close = modal("Edit the card", h("form", { class: "sheet-body stack-tight", onsubmit: async (e) => {
      e.preventDefault();
      const r = await attempt(() => call("research.edit_card", { id: j.id, card: n, question: q.value, answer: a.value, key_points: k.value.split("\n") }));
      if (r) { close(); replace(r); }
    } },
    h("label", { class: "small muted" }, "Question"), q, h("label", { class: "small muted" }, "Answer"), a,
    h("label", { class: "small muted" }, "Key points (one per line)"), k,
    h("div", { class: "sheet-actions" }, h("span", { class: "spacer" }),
      h("button", { type: "button", onclick: () => close() }, "Cancel"), h("button", { type: "submit", class: "primary" }, "Save"))));
  };

  const cardRow = (j, x, n) => {
    const c = x.card;
    return h("div", { class: `research-card ${x.decision}` },
      h("div", { class: "row", style: "flex-wrap:nowrap;align-items:flex-start;gap:8px" },
        h("span", { class: "muted small", style: "flex:none" }, `${n}.`),
        h("div", { style: "flex:1;min-width:0" },
          h("div", { class: "row", style: "gap:6px" },
            h("span", { class: `chip ${c.layer === "foundation" ? "" : "on"}` }, c.layer === "foundation" ? "foundation" : "applied"),
            x.edited && h("span", { class: "chip unknown" }, "edited"),
            x.decision === "approved" && h("span", { class: "chip ok" }, "✓ in the deck"),
            x.decision === "rejected" && h("span", { class: "chip bad" }, "rejected")),
          h("div", { class: "research-q", dir: "auto" }, c.question),
          h("details", {}, h("summary", { class: "small" }, "Answer"),
            h("div", { class: "md small", dir: "auto" }, markdown(c.answer),
              c.key_points.length > 0 && h("ul", {}, c.key_points.map((p) => h("li", {}, p))),
              h("div", { class: "muted" }, "Basis: ", c.basis)))),
        h("div", { class: "row research-actions", style: "flex:none;gap:4px" },
          x.decision !== "approved" && h("button", { class: "small", title: "Add it to the deck", onclick: () => decide(j, "approved", [n]) }, "✓"),
          h("button", { class: "small ghost", title: "Edit", onclick: () => edit(j, n, c) }, "✎"),
          x.decision !== "rejected" && h("button", { class: "small ghost", title: "Reject", onclick: () => reject(j, n) }, "✕"),
          x.decision !== "pending" && h("button", { class: "small ghost", title: "Back to review", onclick: () => decide(j, "pending", [n]) }, "↺"))));
  };

  const result = (j) => {
    const pending = j.counts.pending;
    const deckLink = j.step && `#/company/${company.id}/prep/${j.step}?tab=cards`;
    return h("div", { class: "stack-tight" },
      h("section", { class: "prep-block" }, h("h3", {}, "The field"), clamp(h("div", { class: "md" }, markdown(j.field_summary)), 6)),
      h("section", { class: "prep-block" }, h("h3", {}, `Where it fits at ${company.name}`), clamp(h("div", { class: "md" }, markdown(j.fit)), 6)),
      j.domain && h("section", { class: "prep-block" },
        h("div", { class: "row" }, h("h3", { style: "margin:0" }, "The new domain"), h("span", { class: "spacer" }),
          j.domain_added ? [h("span", { class: "chip ok" }, "✓ in the domain map"),
            h("button", { class: "small ghost", onclick: async () => { const r = await attempt(() => call("research.add_domain", { id: j.id, added: false })); if (r) replace(r); } }, "Take out")]
            : h("button", { class: "small primary", onclick: async () => { const r = await attempt(() => call("research.add_domain", { id: j.id }), "Added: the next preps build on it"); if (r) replace(r); } }, "Add to the domain map")),
        domainList([j.domain])),
      j.assumptions.length > 0 && h("section", { class: "prep-block" }, h("h3", {}, "Assumptions to check"),
        h("p", { class: "small muted" }, "Once the domain is added, they join the checks after the interview."),
        h("ul", {}, j.assumptions.map((a) => h("li", { dir: "auto" }, a.claim, h("span", { class: "small muted" }, ` (${a.basis})`))))),
      h("section", { class: "prep-block stack-tight" },
        h("div", { class: "row" },
          h("h3", { style: "margin:0" }, `Proposed flashcards (${j.cards.length})`),
          h("span", { class: "small muted" }, `${j.counts.approved} approved · ${j.counts.rejected} rejected · ${pending} to review`),
          h("span", { class: "spacer" }),
          pending > 0 && h("button", { class: "small primary", onclick: async () => {
            if (await confirmSheet(`The ${pending} cards still to review join the ${j.step_name || "interview"} deck.`, { title: "Approve the rest?", ok: "Approve" })) decide(j, "approved");
          } }, `Approve the ${pending} left`)),
        deckLink && j.counts.approved > 0 && h("div", { class: "small" }, h("a", { href: deckLink }, `Open the ${j.step_name} flashcards ›`)),
        !j.step && h("div", { class: "small muted" }, "No interview to add them to yet: add one in the process, then start the research again."),
        j.cards.map((x, i) => cardRow(j, x, i + 1))),
      j.sources.length > 0 && h("details", { class: "prep-block" }, h("summary", { class: "small" }, `Sources (${j.sources.length})`),
        h("ul", { class: "small" }, j.sources.map((s) => h("li", {}, /^https?:\/\//.test(s) ? h("a", { href: s, target: "_blank" }, s) : s)))));
  };

  const jobCard = (j) => {
    const [label, cls] = STATUS[j.status] || [j.status, ""];
    const unfolded = open === j.id;
    return h("div", { class: `card research-job${j.dismissed ? " dismissed" : ""}` },
      h("div", { class: "row", style: "cursor:pointer", onclick: () => { open = unfolded ? "" : j.id; draw(); } },
        h("b", { dir: "auto" }, j.topic), h("span", { class: `chip ${cls}` }, label),
        j.status === "done" && j.counts.pending > 0 && h("span", { class: "small muted" }, `${j.counts.pending} cards to review`),
        j.step_name && h("span", { class: "small muted" }, `for ${j.step_name}`),
        h("span", { class: "spacer" }),
        h("span", { class: "small muted" }, (j.requested_at || "").replace("T", " ").slice(0, 16)),
        h("span", { class: "muted" }, unfolded ? "▾" : "▸")),
      unfolded && [
        j.context && h("div", { class: "small muted", dir: "auto" }, h("i", {}, "Asked because: "), j.context),
        (j.status === "queued" || j.status === "running") && progressBox(j),
        j.status === "error" && h("div", { class: "result warn" }, j.error, " ",
          h("button", { class: "small", onclick: async () => {
            const r = await attempt(() => call("research.start", { company: company.id, topic: j.topic, context: j.context, step: j.step }), "Started again");
            if (r) { open = r.id; load(); }
          } }, "Try again")),
        j.status === "done" && result(j),
        j.status === "done" && h("div", { class: "row" }, h("span", { class: "spacer" }),
          h("button", { class: "small ghost", onclick: async () => { const r = await attempt(() => call("research.dismiss", { id: j.id, dismissed: !j.dismissed })); if (r) replace(r); } },
            j.dismissed ? "Bring back" : "Set aside"))]);
  };

  function draw() {
    mount(root,
      h("div", { class: "row" }, h("h2", { style: "margin:0" }, "Domain research")),
      info.premium ? form() : h("p", { class: "muted" }, "Domain research runs Codex on the server: premium accounts only."),
      jobs === null ? h("p", { class: "muted" }, "Loading…") : jobs.map(jobCard));
  }
  draw();
  load();
  return root;
}
