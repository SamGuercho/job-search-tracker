// Debriefs: every recorded interview, company by company, and every question asked in them.
// #/debriefs (interviews) · #/debriefs/questions (all questions) · #/debriefs/<recording id>[?tab=…&at=H:MM:SS]
// Uploading and transcribing stay on the application page (recordings.js); this page is for reading.
import { call, fileUrl } from "../api.js";
import { attempt, companyLogo, confirmSheet, debounce, factTiles, formatDate, h, LANGUAGES, markdown, mount, share, svg, toast, usd } from "../ui.js";
import { flowMap } from "./flow.js";

export const STATUS = {
  uploaded: "Ready to transcribe", transcribing: "Transcribing…", choose_speaker: "Which voice is yours?",
  analyzing: "Writing the debrief…", done: "Debrief ready", error: "Failed",
};
export const languageSelect = (r) => h("select", { title: "Language of the debrief", class: "auto" },
  [["", `My language (${r.app_language || "Profile"})`], ["interview", "The interview's language"], ...LANGUAGES].map(([v, label]) => h("option", { value: v, selected: v === (r.language || "") }, label)));
export const total = (o) => Object.values(o || {}).reduce((a, b) => a + (b || 0), 0);
export const minutes = (s) => {
  const m = Math.round(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}` : m ? `${m} min` : `${Math.round(s)} s`;
};

const LEVEL = { weak: "Weak", mixed: "Mixed", strong: "Strong" };
const RANGE = { strong: "7 to 10", mixed: "5 to 6.9", weak: "0 to 4.9" };
const level = (score) => (score >= 7 ? "strong" : score >= 5 ? "mixed" : "weak");
const clock = (s) => `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const seconds = (at) => (at || "").split(":").reduce((a, b) => a * 60 + Number(b), 0) || 0;
const capital = (s) => (s ? s[0].toUpperCase() + s.slice(1) : "");
const key = (s) => (s || "").trim().toLowerCase();  // the same type or skill, however it is written
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

export const scoreBadge = (score, size = "") => h("span", { class: `score-badge ${size} ${score === null ? "" : level(score)}`, title: score === null ? "No score" : LEVEL[level(score)] },
  h("b", {}, score === null ? "–" : String(score)), h("small", {}, "/10"));

// An interview's score: the average of its graded answers, computed by the server (recordings.score) so that every
// place shows the same one, always with its decimal ("6.9", "7.0"). Its colour comes from that decimal value too.
const decimal = (score) => (score === null || score === undefined ? "–" : score.toFixed(1));
export const interviewBadge = (r, size = "") => {
  const badge = scoreBadge(r.score ?? null, size);
  badge.querySelector("b").textContent = decimal(r.score);
  return badge;
};

// ------------------------------------------------------------- the steps: transcript, voice, review, flow map, prep check
const STEP = {
  transcript: ["Transcript", "10 to 15 minutes for a long interview"], voice: ["Your voice", ""],
  debrief: ["Review", "a minute or two"], flow: ["Flow map", "about a minute"], prep: ["Prep check", "under a minute"],
};
const STATE = { done: "Done", running: "In progress", failed: "Failed", you: "Your turn", next: "Next", todo: "Later" };
const MARK = { done: "✓", failed: "✗", you: "!" };
export const running = (r) => (r.steps || []).some((s) => s.state === "running");
export const finished = (r) => (r.steps || []).every((s) => s.state === "done");
const costLeft = (r) => total(Object.fromEntries((r.steps || []).filter((s) => s.state !== "done").map((s) => [s.id, s.cost])));

/** Which step is finished, which one runs, which one is next. */
export function stepList(r) {
  const names = (state) => r.steps.filter((s) => s.state === state).map((s) => STEP[s.id][0].toLowerCase()).join(", ");
  const parts = r.parts_total && !r.model ? `${r.parts_done} of ${r.parts_total} parts` : "";
  const line = [names("done") && `Finished: ${names("done")}.`, names("running") && `Now: ${names("running")} (${STEP[r.steps.find((s) => s.state === "running").id][1]}).`,
    names("failed") && `Failed: ${names("failed")}.`, names("you") && "Your turn: pick your voice.", names("next") && `Next: ${names("next")}.`].filter(Boolean).join(" ");
  return h("div", { class: "steps-box" },
    h("ol", { class: "steps" }, r.steps.map((s, i) => h("li", { class: s.state, "aria-current": s.state === "running" ? "step" : null },
      h("span", { class: "step-mark", "aria-hidden": "true" }, MARK[s.state] || String(i + 1)),
      h("span", {}, h("b", {}, STEP[s.id][0]), h("span", { class: "small muted" }, s.id === "transcript" && parts && s.state !== "done" ? `${STATE[s.state]} · ${parts}` : STATE[s.state]))))),
    h("p", { class: "small muted", "aria-live": "polite" }, line,
      running(r) && " You can leave this page."));
}

/** What went wrong, step by step (null when nothing did). */
export function stepErrors(r) {
  const errors = [r.status === "error" && r.error, r.flow_status === "error" && `Flow map: ${r.flow_error}`, r.prep_status === "error" && `Prep check: ${r.prep_error}`].filter(Boolean);
  return errors.length ? h("div", { class: "result warn card" }, errors.map((e) => h("div", {}, e))) : null;
}

/** The one button: does every step, or goes on from the one that is missing or failed. Nothing to press while a step
 *  runs or the voice has to be picked. `start` makes the call (recording.process). */
export function processButton(r, start) {
  if (!r.steps || finished(r) || running(r) || r.steps.some((s) => s.state === "you")) return null;
  const failed = r.steps.find((s) => s.state === "failed");
  const label = r.steps[0].state === "next" ? "Transcribe, review and compare" : failed ? `Retry from the ${STEP[failed.id][0].toLowerCase()}` : `Make the ${STEP[r.steps.find((s) => s.state === "next").id][0].toLowerCase()}`;
  const button = h("button", { class: "primary", onclick: async () => {
    button.disabled = true;
    await start();
    button.disabled = false;
  } }, `${label} · ≈ ${usd(costLeft(r))}`);
  return button;
}

export async function renderDebriefs(root, page, params) {
  const list = await call("recording.list");
  if (page && page !== "questions") {
    const r = list.find((x) => x.id === page);
    if (!r) return mount(root, h("div", { class: "empty" }, "This debrief doesn't exist any more. ", h("a", { href: "#/debriefs" }, "All debriefs")));
    return interviewPage(root, r, list, params);
  }
  const done = list.filter((r) => r.debrief);
  const count = done.reduce((a, r) => a + r.debrief.questions.length, 0);
  const tab = (href, label, on) => h("a", { class: `tab ${on ? "on" : ""}`, href, "aria-current": on ? "page" : null }, label);
  mount(root,
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Debriefs"),
      h("div", { class: "sub muted" }, "Your recorded interviews: how each went, and every question you were asked."))),
    h("nav", { class: "page-tabs", "aria-label": "Debriefs" },
      tab("#/debriefs", `Interviews (${list.length})`, !page), tab("#/debriefs/questions", `All questions (${count})`, page === "questions")),
    page === "questions"
      ? questionList(done.flatMap((r) => r.debrief.questions.map((q) => ({ q, r }))), { filters: everywhere, across: true })
      : interviewList(list));
}

// ------------------------------------------------------------- the interviews, company by company
const listState = { sort: "recent" };

function interviewList(list) {
  if (!list.length) {
    return h("div", { class: "card empty" }, h("p", {}, "No recorded interview yet."),
      h("p", { class: "small" }, "Open an ", h("a", { href: "#/" }, "application"), " and add the audio under “Interview recordings”. Its debrief then shows here."));
  }
  const box = h("div", {});
  const sort = h("select", { class: "auto", "aria-label": "Sort", onchange: (e) => { listState.sort = e.target.value; draw(); } },
    [["recent", "By company, latest first"], ["weak", "Weakest first"], ["strong", "Strongest first"]].map(([v, l]) => h("option", { value: v, selected: v === listState.sort }, l)));

  const row = (r, withCompany) => {
    const d = r.debrief;
    const facts = [formatDate(r.date), minutes(r.duration_s), d && plural(d.questions.length, "question")].filter(Boolean).join(" · ");
    return h("a", { class: "iv-row", href: d ? `#/debriefs/${r.id}` : `#/company/${r.company_id}` },
      d ? interviewBadge(r) : h("span", { class: "score-badge" }, "…"),
      withCompany && companyLogo(r, 28),
      h("div", { class: "iv-main" }, h("b", { dir: "auto" }, withCompany ? `${r.company} · ${r.step_name || "Interview"}` : r.step_name || "Interview"),
        h("div", { class: "small muted" }, facts)),
      d && r.timeline.length > 0 && strip(r),
      r.status !== "done" && h("span", { class: `pill rec-${r.status}` }, STATUS[r.status] || r.status),
      h("span", { class: "chev", "aria-hidden": "true" }, "›"));
  };

  function draw() {
    if (listState.sort !== "recent") {
      const score = (r) => r.score ?? null;
      const scored = list.filter((r) => score(r) !== null).sort((a, b) => (listState.sort === "weak" ? score(a) - score(b) : score(b) - score(a)));
      return mount(box, h("div", { class: "card iv-card" }, [...scored, ...list.filter((r) => score(r) === null)].map((r) => row(r, true))));
    }
    const groups = new Map();  // the list comes latest first, so the companies do too
    for (const r of list) groups.set(r.company_id, [...(groups.get(r.company_id) || []), r]);
    mount(box, h("div", { class: "stack" }, [...groups.values()].map((rs) => h("section", { class: "card iv-card" },
      h("div", { class: "iv-company" }, companyLogo(rs[0], 32),
        h("div", { class: "iv-main" }, h("h2", { dir: "auto" }, rs[0].company), h("div", { class: "small muted", dir: "auto" }, rs[0].position)),
        h("a", { class: "small", href: `#/company/${rs[0].company_id}` }, "Application")),
      rs.map((r) => row(r, false))))));
  }
  draw();
  return h("div", {}, h("div", { class: "toolbar" }, sort), box);
}

// The strength graph in miniature: one coloured segment per stretch, as wide as it lasted.
const strip = (r) => h("span", { class: "strip", role: "img", "aria-label": `Strength over time: ${r.timeline.map((t) => t.score).join(", ")} out of 10`, title: "Strength from start to end" },
  r.timeline.map((t) => h("i", { class: level(t.score), style: `flex-grow:${Math.max(t.end - t.start, 1)}; height:${20 + t.score * 8}%` })));

// ------------------------------------------------------------- questions: search, filter, sort
const fresh = () => ({ text: "", level: "", kind: "", capability: "", company: "", sort: "" });
const everywhere = fresh();  // the filters of "All questions" are kept while you read a debrief and come back

function questionList(items, { filters: f = fresh(), across = false, jump } = {}) {
  if (!items.length) return h("div", { class: "card empty" }, "No question in the debriefs yet.");
  const matches = (it, skip) => (skip === "level" || !f.level || level(it.q.score) === f.level)
    && (!f.kind || key(it.q.kind) === f.kind) && (!f.capability || key(it.q.capability) === f.capability)
    && (!f.company || it.r.company_id === f.company)
    && (!f.text || [it.q.question, it.q.answer_summary, it.q.topic, it.q.feedback, ...it.q.missed].join(" ").toLowerCase().includes(f.text.toLowerCase()));
  const SORTS = {
    "": [across ? "Latest interview first" : "In the order asked", () => 0],
    weak: ["Weakest first", (a, b) => a.q.score - b.q.score],
    strong: ["Strongest first", (a, b) => b.q.score - a.q.score],
    skill: ["By skill", (a, b) => a.q.capability.localeCompare(b.q.capability) || a.q.score - b.q.score],
  };

  const results = h("div", { class: "q-list" });
  const levels = h("div", { class: "seg-switch", role: "group", "aria-label": "Score" });
  const found = h("span", { class: "small muted", "aria-live": "polite" });
  const expand = h("button", { class: "small", onclick: () => {
    const cards = [...results.querySelectorAll("details")];
    const open = cards.some((c) => !c.open);
    cards.forEach((c) => { c.open = open; });
  } }, "Expand all");
  results.addEventListener("toggle", () => {
    expand.textContent = [...results.querySelectorAll("details")].some((c) => !c.open) ? "Expand all" : "Collapse all";
  }, true);

  // One option per value found, with how many questions and their average, so a weak skill stands out
  const select = (field, label, value, name) => {
    const groups = new Map();
    for (const it of items) {
      const g = groups.get(value(it)) || { name: name(it), scores: [] };
      g.scores.push(it.q.score);
      groups.set(value(it), g);
    }
    if (f[field] && !groups.has(f[field])) f[field] = "";
    if (groups.size < 2) return null;
    return h("select", { "aria-label": label, onchange: (e) => { f[field] = e.target.value; draw(); } },
      h("option", { value: "" }, label),
      [...groups].sort((a, b) => a[1].name.localeCompare(b[1].name)).map(([v, g]) => h("option", { value: v, selected: v === f[field] },
        `${g.name} (${g.scores.length}, avg ${(g.scores.reduce((a, b) => a + b, 0) / g.scores.length).toFixed(1)})`)));
  };
  const search = h("input", { type: "search", placeholder: "Search questions, answers, topics…", "aria-label": "Search the questions", value: f.text,
    oninput: debounce((e) => { f.text = e.target.value.trim(); draw(); }, 150) });
  const toolbar = h("div", { class: "q-toolbar" }, search,
    across && select("company", "All companies", (it) => it.r.company_id, (it) => it.r.company),
    select("kind", "All types", (it) => key(it.q.kind), (it) => capital(it.q.kind.trim())),
    select("capability", "All skills", (it) => key(it.q.capability), (it) => it.q.capability.trim()),
    h("select", { "aria-label": "Sort", onchange: (e) => { f.sort = e.target.value; draw(); } },
      Object.entries(SORTS).map(([v, [label]]) => h("option", { value: v, selected: v === f.sort }, `Sort: ${label.toLowerCase()}`))));

  function draw() {
    const pool = items.filter((it) => matches(it, "level"));
    mount(levels, [["", "All"], ...Object.entries(LEVEL)].map(([v, label]) => h("button", { class: f.level === v ? "on" : "", "aria-pressed": String(f.level === v),
      title: v ? `${RANGE[v]} out of 10` : "Every score", onclick: () => { f.level = v; draw(); } },
    v && h("i", { class: `key ${v}` }), `${label} ${v ? pool.filter((it) => level(it.q.score) === v).length : pool.length}`)));
    const shown = pool.filter((it) => matches(it)).sort(SORTS[f.sort][1]);
    const mean = shown.reduce((a, it) => a + it.q.score, 0) / shown.length;
    found.textContent = shown.length ? `${plural(shown.length, "question")} · average ${mean.toFixed(1)}/10` : "";
    expand.hidden = !shown.length;
    expand.textContent = "Expand all";
    mount(results, shown.length ? shown.map((it) => questionCard(it, { across, jump }))
      : h("div", { class: "card empty" }, h("p", {}, "No question matches these filters."), h("button", { onclick: () => {
        Object.assign(f, fresh(), { sort: f.sort });
        search.value = "";
        toolbar.querySelectorAll("select").forEach((s) => { if (s.getAttribute("aria-label") !== "Sort") s.value = ""; });
        draw();
      } }, "Clear the filters")));
  }
  draw();
  return h("div", {}, toolbar, h("div", { class: "q-bar" }, levels, found, h("span", { class: "spacer" }), expand), results);
}

const bullets = (list) => h("ul", { dir: "auto" }, list.map((x) => h("li", {}, x)));
const verdict = (cls, label, list) => list?.length > 0 && h("div", { class: `verdict ${cls}` }, h("h4", {}, label), bullets(list));

function questionCard({ q, r }, { across, jump }) {
  return h("details", { class: `q-card ${level(q.score)}` },
    h("summary", {}, scoreBadge(q.score),
      h("div", { class: "q-head" },
        h("div", { class: "q-title", dir: "auto" }, q.question),
        h("div", { class: "q-meta" }, across && h("span", { dir: "auto" }, `${r.company} · ${r.step_name || "Interview"}`),
          !across && q.at && h("span", { class: "time" }, q.at),
          h("span", {}, capital(q.kind)), key(q.capability) !== key(q.kind) && h("span", {}, q.capability), q.topic && key(q.topic) !== key(q.capability) && h("span", { dir: "auto" }, q.topic)),
        h("p", { class: "q-teaser", dir: "auto" }, q.feedback)),
      h("span", { class: "chev", "aria-hidden": "true" }, "›")),
    h("div", { class: "q-body" },
      h("h4", {}, "Your answer"), h("p", { dir: "auto" }, q.answer_summary),
      h("div", { class: "verdicts" }, verdict("good", "✓ Went well", q.went_well), verdict("bad", "✗ Went wrong", q.went_wrong), verdict("miss", "＋ Missing", q.missed)),
      q.feedback && h("div", { class: "q-feedback" }, h("h4", {}, "Feedback"), h("p", { dir: "auto" }, q.feedback)),
      h("div", { class: "row small" }, q.at && atLink(r, q.at, jump, `Read it in the transcript (${q.at})`),
        across && h("a", { href: `#/debriefs/${r.id}` }, "Open this interview"))));
}

// A time that opens the transcript there: in place on the interview's page (`jump`), else through its address
const atLink = (r, at, jump, label = at) => h("a", { class: label === at ? "time" : "", href: `#/debriefs/${r.id}?tab=transcript&at=${at}`, title: "Open the transcript here",
  onclick: (e) => { if (jump) { e.preventDefault(); jump(at); } } }, label);

// ------------------------------------------------------------- one interview, full window
const TABS = [["overview", "Overview"], ["questions", "Questions"], ["flow", "Flow"], ["prep", "Prep vs interview"], ["improve", "To improve"], ["role", "Role & follow-up"], ["transcript", "Transcript"]];

function interviewPage(root, r, list, params) {
  const d = r.debrief;
  const base = `#/debriefs/${r.id}`;
  const here = () => location.hash.split("?")[0] === base;
  if (running(r)) {
    const check = async () => {
      if (!here()) return;  // stops when you leave the page
      const now = await call("recording.get", { id: r.id }).catch(() => r);
      if (!here()) return;
      if (now.status === r.status && now.flow_status === r.flow_status && now.prep_status === r.prep_status && now.parts_done === r.parts_done) setTimeout(check, 8000);
      else renderDebriefs(root, r.id, new URLSearchParams(location.hash.split("?")[1] || ""));
    };
    setTimeout(check, 8000);
  }
  const redo = async (language) => {
    if (await attempt(() => call("recording.reanalyze", { id: r.id, language }), "Writing the debrief") === undefined) return;
    if (here()) await renderDebriefs(root, r.id, new URLSearchParams());
  };

  const start = async () => {
    if (await attempt(() => call("recording.process", { id: r.id }), "Started") === undefined) return;
    if (here()) await renderDebriefs(root, r.id, new URLSearchParams(location.hash.split("?")[1] || ""));
  };

  const side = h("aside", { class: "iv-side" }, h("a", { class: "small", href: "#/debriefs" }, "← All debriefs"),
    h("nav", { "aria-label": "Interviews" }, [...new Set(list.map((x) => x.company_id))].map((id) => {
      const rs = list.filter((x) => x.company_id === id && (x.debrief || x.id === r.id));
      return rs.length > 0 && [h("div", { class: "iv-side-company", dir: "auto" }, companyLogo(rs[0], 18), rs[0].company),
        rs.map((x) => h("a", { class: `iv-side-item ${x.id === r.id ? "on" : ""}`, href: `#/debriefs/${x.id}`, "aria-current": x.id === r.id ? "page" : null },
          h("span", { dir: "auto" }, x.step_name || "Interview"), x.debrief && h("span", { class: `side-score ${x.score === null ? "" : level(x.score)}` }, decimal(x.score))))];
    })));

  const head = h("div", { class: "iv-head" }, companyLogo(r, 44),
    h("div", { class: "iv-main" }, h("h1", { dir: "auto" }, r.step_name || "Interview"),
      h("div", { class: "sub muted" }, h("a", { href: `#/company/${r.company_id}`, dir: "auto" }, r.company), ` · ${formatDate(r.date)} · ${minutes(r.duration_s)}`)),
    d && h("div", { class: "row" }, h("button", { onclick: () => share({ title: `Debrief – ${r.company}`, text: debriefText(r) }) }, "Share"),
      r.debrief_file && h("a", { class: "btn", href: fileUrl(r.debrief_file), target: "_blank" }, "File")));

  // Until everything is done: where it is, what went wrong, and the button that goes on from there
  const news = !finished(r) && h("section", { class: "card steps-card" }, stepList(r),
    stepErrors(r),
    r.status === "choose_speaker" ? h("a", { class: "btn primary", href: `#/company/${r.company_id}` }, "Pick your voice on the application page") : processButton(r, start));

  const panel = h("div", { class: "iv-panel" });
  const tabs = h("nav", { class: "page-tabs", "aria-label": "Parts of the debrief" });
  const show = (tab, at = "", first = false) => {
    history[first ? "replaceState" : "pushState"](null, "", `${base}${tab === "overview" ? "" : `?tab=${tab}${at ? `&at=${at}` : ""}`}`);  // Back returns to the previous tab
    mount(tabs, TABS.map(([id, label]) => h("button", { class: `tab ${id === tab ? "on" : ""}`, "aria-current": id === tab ? "page" : null, onclick: () => show(id) },
      id === "questions" ? `${label} (${d.questions.length})` : label)));
    mount(panel, { overview, questions, flow, prep, improve, role, transcript: () => transcript(at) }[tab]());
  };
  const jump = (at) => show("transcript", at);
  const card = (title, ...body) => h("section", { class: "card" }, h("h2", {}, title), body);

  // ----------------------------------------------------------- tabs
  const moments = (kind, title) => {
    const found = d.moments.filter((m) => m.kind === kind);
    return found.length > 0 && h("section", { class: `card moments ${kind}` }, h("h2", {}, `${title} (${found.length})`),
      found.map((m) => h("div", { class: "moment" }, atLink(r, m.at, jump),
        h("div", {}, h("b", { dir: "auto" }, m.what), h("p", { dir: "auto" }, m.why),
          m.say_instead && h("p", { class: "say", dir: "auto" }, h("b", {}, "Say instead: "), m.say_instead)))));
  };

  // The interviews they announced: already steps of the process, off until the user has a date
  const toCome = () => r.upcoming_steps?.length > 0 && card("Interviews to come",
    h("p", { class: "small muted" }, "Announced in this interview, and put in your process with what they said. Plan each one when you have its date."),
    h("div", { class: "revise" }, r.upcoming_steps.map((s) => h("div", { class: "revise-item" },
      h("h3", { dir: "auto" }, h("a", { href: `#/company/${r.company_id}/prep/${s.id}` }, s.name)),
      h("p", { class: "small muted" }, [s.format, s.state === "done" ? "done" : s.date ? formatDate(s.date) : "no date yet", s.created ? "added to the process" : "was already in the process"].join(" · ")),
      s.notes && h("p", { dir: "auto" }, s.notes)))));

  const overview = () => {
    const graded = d.questions.length > 0;
    const facts = [graded && { label: "Your score", value: `Average of ${plural(d.questions.length, "answer")}` }, d.pathos && { label: "Pathos", value: `${d.pathos.score}/10` },
      r.delivery && { label: "You spoke", value: `${Math.round(r.delivery.talk_share * 100)}% of the time` },
      r.delivery && { label: "Pace", value: `${r.delivery.words_per_minute} words/min` },
      r.delivery && { label: "Longest answer", value: r.delivery.longest_answer_s < 60 ? `${Math.round(r.delivery.longest_answer_s)} s` : `${Math.floor(r.delivery.longest_answer_s / 60)} min ${Math.floor(r.delivery.longest_answer_s % 60)} s` }].filter(Boolean);
    return h("div", { class: "stack" },
      h("section", { class: "card verdict-card" }, interviewBadge(r, "big"),
        h("div", { class: "iv-main" }, h("p", { class: "one-liner", dir: "auto" }, d.score_reason
          ? [d.overall_score !== null && h("b", {}, `Overall verdict ${d.overall_score}/10: `), d.score_reason]
          : "This debrief was written before the overall verdict and the strength graph existed. Write it again (bottom of the page) to add them."),
          facts.length > 0 && factTiles(facts))),
      r.timeline.length > 0 && card("When you were strong, when you were weak", strengthGraph(r, jump)),
      card("Summary", h("div", { class: "md" }, markdown(d.summary)), d.next_steps && h("p", { dir: "auto" }, h("b", {}, "Next steps: "), d.next_steps)),
      toCome(),
      h("div", { class: "grid cols-2 top" }, moments("right", "What went right"), moments("wrong", "What went wrong")));
  };

  const questions = () => questionList(d.questions.map((q) => ({ q, r })), { jump });

  // The map never grades: its questions, scores and feedback are the debrief's. "Map again" only redraws the subjects
  const flow = () => {
    const remap = async () => {
      if (await attempt(() => call("recording.flow", { id: r.id }), "Mapping the conversation") === undefined) return;
      if (here()) await renderDebriefs(root, r.id, new URLSearchParams("tab=flow"));
    };
    const cost = usd(r.estimate_usd?.flow);
    if (!r.flow.length) {  // the steps above say why, and hold the button
      return h("section", { class: "card" }, h("h2", {}, "See how the conversation flowed"),
        h("p", {}, "Every subject on a map, coloured by the scores of your answers. A subject that came up because of something said earlier branches off from it, so you see which of your answers opened which questions."),
        h("p", { class: "muted" }, r.flow_status === "running" ? "The map is being made: this page updates by itself." : r.steps?.some((s) => s.id === "flow") ? "It isn't made yet: use the button above." : "This recording was transcribed without times, so it can't be mapped."));
    }
    const by = new Map(r.flow.map((t) => [t.number, t]));
    const detail = h("div", { class: "flow-detail", "aria-live": "polite" });
    const go = (t) => h("a", { href: "#", dir: "auto", onclick: (e) => { e.preventDefault(); choose(t); } }, t.title);
    let map = null;
    const choose = (t) => map.querySelector(`[data-topic="${t.number}"]`)?.click();
    const onpick = (t) => {
      const next = r.flow.filter((x) => x.came_from === t.number);
      const from = by.get(t.came_from);
      mount(detail,
        h("div", { class: "row" }, t.score !== null && scoreBadge(t.score), h("h2", { style: "margin:0", dir: "auto" }, t.title),
          t.starts.map((s) => atLink(r, clock(s), jump)), h("span", { class: "small muted" }, minutes(t.seconds))),
        h("p", { dir: "auto" }, t.about),
        h("div", { class: "flow-links" },
          h("div", {}, h("h4", {}, "Where it came from"), from
            ? [h("p", {}, go(from)), h("p", { class: "muted", dir: "auto" }, t.link), h("p", { class: "small" }, atLink(r, clock(t.trigger), jump, `Read those words (${clock(t.trigger)})`))]
            : h("p", { class: "muted" }, t.brought_by === "candidate" ? "A new idea, brought by you." : "A new idea, brought by the interviewer.")),
          h("div", {}, h("h4", {}, "What it led to"), next.length ? h("ul", {}, next.map((x) => h("li", {}, go(x), x.score !== null && ` (${x.score}/10)`))) : h("p", { class: "muted" }, "Nothing else grew from it."))),
        !t.questions.length ? h("p", { class: "small muted" }, "No graded question here, so no score.") : [h("h4", {}, plural(t.questions.length, "graded question")), h("div", { class: "q-list" }, t.questions.map((i) => questionCard({ q: d.questions[i], r }, { jump })))]);
    };
    map = flowMap(r.flow, r.duration_s, { level, clock, onpick, detail });
    const branches = r.flow.filter((t) => t.came_from !== null);
    const yours = r.flow.filter((t) => t.brought_by === "candidate").length;
    return h("div", { class: "stack" },
      h("section", { class: "card" }, h("h2", {}, "How the conversation flowed"),
        h("p", { class: "muted" }, `${plural(r.flow.length, "subject")}: ${plural(r.flow.length - branches.length, "new idea")} and ${branches.length} that grew from another. You steered ${yours}.`),
        h("div", { class: "row small muted legend" }, Object.entries(LEVEL).map(([k, label]) => h("span", {}, h("i", { class: `key ${k}` }), label)), h("span", {}, h("i", { class: "key none" }), "No graded question"),
          h("span", {}, h("i", { class: "line-key" }), "Picked up by the interviewer"), h("span", {}, h("i", { class: "line-key yours" }), "Picked up by you")),
        map),
      window.innerWidth >= 760 && h("section", { class: "card" }, detail),
      h("p", { class: "small muted" }, "The links are the AI's reading of the transcript: a branch is drawn only when it can point to the words that led to it. A subject's score is the average of the review's questions asked during it. ",
        h("button", { class: "small", disabled: running(r), onclick: remap }, `Map again · ≈ ${cost}`)));
  };

  // What came up against what was prepared. Scores are the review's; the note is the user's to edit
  const prep = () => {
    const again = async () => {
      if (await attempt(() => call("recording.compare", { id: r.id }), "Comparing with your prep") === undefined) return;
      if (here()) await renderDebriefs(root, r.id, new URLSearchParams("tab=prep"));
    };
    const p = r.prep_check;
    if (!p) {
      return h("section", { class: "card" }, h("h2", {}, "Did your prep cover what they asked?"),
        h("p", {}, "Each question is matched with your flashcards, likely questions, exercises and subjects: what you had prepared, what came as a surprise and what never came up. You also get a note for the next interview."),
        h("p", { class: "muted" }, r.prep_status === "running" ? "Being compared: this page updates by itself." : "Not compared yet: use the button above."));
    }
    const group = (coverage) => p.questions.filter((x) => x.coverage === coverage);
    const average = (list) => (list.length ? (list.reduce((a, x) => a + d.questions[x.question].score, 0) / list.length).toFixed(1) : "–");
    const KIND = { flashcard: "Flashcard", question: "Likely question", exercise: "Exercise", story: "Story question" };
    const GROUPS = [["new", "Not in your prep", "Neither a card nor a subject you had prepared: the first things to add."],
      ["subject", "Subject prepared, not this question", "The subject was in your prep, but no card or exercise asked this."],
      ["prepared", "Prepared", "Something in your prep asked the same thing."], ["", "Not compared", "The AI skipped these: compare again to include them."]];
    const source = (x) => h("div", { class: "prep-source small muted" },
      x.items.map((it) => h("div", { dir: "auto" }, h("b", {}, `${KIND[it.kind]}: `), it.text)),
      x.domain && h("div", { dir: "auto" }, h("b", {}, "Subject: "), [x.domain, x.concept].filter(Boolean).join(" · ")));
    const section = ([coverage, title, note]) => {
      const found = group(coverage);
      return found.length > 0 && card(`${title} (${found.length})`, h("p", { class: "small muted" }, note),
        h("div", { class: "q-list" }, found.map((x) => h("div", {}, questionCard({ q: d.questions[x.question], r }, { jump }), (x.items.length > 0 || x.domain) && source(x)))));
    };
    const tiles = factTiles(GROUPS.map(([coverage, title]) => [group(coverage), title]).filter(([list], i) => i < 3 || list.length)
      .map(([list, title]) => ({ label: title, value: list.length ? `${plural(list.length, "question")} · avg ${average(list)}` : "None" })));
    const missed = p.domains.filter((x) => !x.questions.length);
    return h("div", { class: "stack" },
      p.has_prep ? card("Did your prep cover what they asked?", d.questions.length ? tiles : h("p", { class: "muted" }, "No question was graded in this interview."))
        : h("section", { class: "card" }, h("h2", {}, "Nothing to compare with"), h("p", { class: "muted" }, "No prep was ready before this interview. Preps written afterwards don't count: they already knew what was asked.")),
      nextNote(),
      p.has_prep && [askedCards(p), GROUPS.map(section)],
      p.domains.length > 0 && card("Your subjects", h("div", { class: "revise" }, p.domains.filter((x) => x.questions.length).map((x) => h("div", { class: "revise-item" },
        h("h3", { dir: "auto" }, x.name), h("p", { class: "small muted" }, `${plural(x.questions.length, "question")} · average ${average(x.questions.map((question) => ({ question })))}/10`),
        x.concepts.length > 0 && h("p", { dir: "auto" }, "Came up: ", x.concepts.join(", "))))),
      missed.length > 0 && h("p", { dir: "auto" }, h("b", {}, "Never came up: "), missed.map((x) => x.name).join(", "))),
      p.not_asked.length > 0 && h("details", { class: "card" }, h("summary", {}, `Prepared but not asked (${p.not_asked.length})`),
        h("ul", {}, p.not_asked.map((x) => h("li", { dir: "auto" }, h("span", { class: "small muted" }, `${KIND[x.kind]}: `), x.text)))),
      h("p", { class: "small muted" }, "The matches are the AI's reading; the scores are the review's. ",
        h("button", { class: "small", disabled: running(r), onclick: again }, `Compare again · ≈ ${usd(r.estimate_usd?.prep)}`)));
  };

  // The note for the next interview: a draft until the user changes it, then theirs
  const nextNote = () => {
    const text = h("textarea", { rows: 9, dir: "auto", "aria-label": "Note for the next interview" });
    text.value = r.next_note;
    const state = h("span", { class: "small muted" }, r.next_note_edited ? "Your version: comparing again keeps it." : "A draft: change what you like.");
    return card(r.next_step ? `For your next interview: ${r.next_step.name}` : "For your next interview",
      h("p", { class: "small muted" }, "The next prep you write for this company reads it.", !r.next_step && " No interview follows this one in the process yet: the note will show on it once you add it."),
      text, h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
        const saved = await attempt(() => call("recording.save_note", { id: r.id, text: text.value }), "Note saved");
        if (!saved) return;
        Object.assign(r, { next_note: saved.next_note, next_note_edited: saved.next_note_edited });
        state.textContent = saved.next_note_edited ? "Your version: comparing again keeps it." : "Empty: comparing again writes a new draft.";
      } }, "Save note"), r.next_step && h("a", { class: "btn", href: `#/company/${r.company_id}/prep/${r.next_step.id}` }, "Open its prep"), state));
  };

  // The matched flashcards still in the interview's deck: one tap says they were asked, after unticking the wrong ones
  const askedCards = (p) => {
    const box = h("div", {});
    const wanted = new Set(p.questions.flatMap((x) => x.items).filter((x) => x.kind === "flashcard").map((x) => key(x.text)));
    if (!r.step || !wanted.size) return null;
    call("flashcards.get", { company: r.company_id, step: r.step }).then((deck) => {
      const cards = deck.cards.filter((c) => wanted.has(key(c.question)) && !c.asked);
      if (!cards.length) return;
      const rows = cards.map((c) => ({ c, tick: h("input", { type: "checkbox", checked: true }) }));
      const save = h("button", { class: "primary", onclick: async () => {
        save.disabled = true;
        for (const { c } of rows.filter((x) => x.tick.checked)) {
          if (!await attempt(() => call("flashcards.asked", { company: r.company_id, step: r.step, card: String(c.n), asked: true }))) { save.disabled = false; return; }
        }
        toast("Saved: these cards come back in your reviews");
        box.replaceChildren();
      } }, "They were asked");
      mount(box, card(`${plural(cards.length, "flashcard")} they seem to have asked`, h("p", { class: "small muted" }, "Untick what isn't right. The others are saved in your flashcards as asked in a real interview."),
        rows.map(({ c, tick }) => h("label", { class: "check-row", dir: "auto" }, tick, c.question)), h("div", { class: "row" }, save)));
    }).catch(() => {});  // the interview may have left the process: nothing to tick
    return box;
  };

  const improve = () => h("div", { class: "stack" },
    h("div", { class: "grid cols-2 top" }, card("To improve", bullets(d.to_improve)), card("Strengths to keep", bullets(d.strengths))),
    d.to_revise.length > 0 && card(`To revise (${d.to_revise.length})`, h("div", { class: "revise" }, d.to_revise.map((t) => h("div", { class: "revise-item" },
      h("h3", { dir: "auto" }, t.topic), h("p", { class: "muted", dir: "auto" }, t.why), h("p", { dir: "auto" }, t.how))))),
    d.pathos && h("section", { class: "card" }, h("div", { class: "row" }, scoreBadge(d.pathos.score), h("h2", { style: "margin:0" }, "Pathos: how you came across")),
      h("p", { dir: "auto" }, d.pathos.impression),
      h("div", { class: "grid cols-2 top" }, d.pathos.moments.length > 0 && h("div", {}, h("h3", {}, "Moments"), bullets(d.pathos.moments)),
        d.pathos.suggestions.length > 0 && h("div", {}, h("h3", {}, "To connect better"), bullets(d.pathos.suggestions))),
      h("p", { class: "small muted" }, "Judged from your words: the transcript doesn't carry the tone of your voice.")));

  const role = () => h("div", { class: "stack" },
    d.next_steps && card("Next steps", h("p", { dir: "auto" }, d.next_steps)),
    card("What they said about the role", h("div", { class: "md" }, markdown(d.about_the_role))),
    card("Thank-you email", h("p", { class: "email", dir: "auto" }, d.thank_you_email),
      h("button", { onclick: () => share({ title: `Thank you – ${r.company}`, text: d.thank_you_email }) }, "Share or copy")));

  const transcript = (at) => {
    const box = h("section", { class: "card turns" }, h("p", { class: "muted" }, "Loading the transcript…"));
    call("recording.transcript", { id: r.id }).then((t) => {
      const turns = t.text.split("\n").map((line) => {
        const [, time = "", who = "", text] = line.match(/^(?:\[(\d+:\d\d:\d\d)\] )?(?:\[(CANDIDATE|UNCLEAR|INTERVIEWER[^\]]*)\] )?(.*)$/);
        const name = who === "CANDIDATE" ? "You" : capital(who.toLowerCase()).replace(/ (\w)$/, (m) => m.toUpperCase());
        return { time, el: h("div", { class: `turn ${who === "CANDIDATE" ? "me" : ""}` }, h("span", { class: "time" }, time),
          h("div", {}, name && h("div", { class: "who" }, name), h("div", { dir: "auto" }, text))) };
      });
      mount(box, turns.length ? turns.map((x) => x.el) : h("p", { class: "muted" }, "No transcript."));
      const target = at && turns.filter((x) => x.time && seconds(x.time) <= seconds(at)).pop();
      if (target) { target.el.classList.add("hit"); target.el.scrollIntoView({ block: "center" }); }
    }).catch((e) => mount(box, h("p", { class: "muted" }, e.message)));
    return box;
  };

  // ----------------------------------------------------------- costs, language, delete
  const lang = languageSelect(r);
  const redoButton = h("button", { disabled: running(r), onclick: () => redo(lang.value) });
  const written = (v) => (v === "interview" ? "the language of the interview" : v || r.app_language);  // as recordings.language()
  const price = () => { redoButton.textContent = `Redo · ≈ ${usd((r.estimate_usd?.analysis || 0) + (r.flow.length && written(lang.value) === r.flow_language ? 0 : r.estimate_usd?.flow || 0) + (r.estimate_usd?.prep || 0))}`; };
  lang.addEventListener("change", price);
  price();
  const manage = h("details", { class: "card manage" }, h("summary", {}, "Manage this debrief"),
    h("p", { class: "small muted" }, `Cost: ${usd(total(r.cost_usd))} (transcription ${usd(r.cost_usd?.transcription)}, debrief ${usd(r.cost_usd?.analysis)}${r.cost_usd?.flow ? `, map ${usd(r.cost_usd.flow)}` : ""}${r.cost_usd?.prep ? `, prep check ${usd(r.cost_usd.prep)}` : ""})`),
    h("div", { class: "row" }, h("span", {}, "Write it again in"), lang,
      redoButton, h("span", { class: "spacer" }),
      h("button", { class: "danger", onclick: async () => {
        if (!await confirmSheet("The audio, its debrief and the answers graded from it are deleted.", { title: "Delete this recording?", ok: "Delete", danger: true })) return;
        if (await attempt(() => call("recording.delete", { id: r.id }), "Deleted") !== undefined) location.hash = "#/debriefs";
      } }, "Delete recording")));

  mount(root, h("div", { class: "iv-layout" }, side, h("div", { class: "iv-content" }, head, news, d && [tabs, panel, manage])));
  if (d) show(TABS.some(([id]) => id === params.get("tab")) ? params.get("tab") : "overview", params.get("at") || "", true);
}

// The strength of each stretch of the interview over time: one bar per stretch, as wide as it lasted.
function strengthGraph(r, jump) {
  const narrow = window.innerWidth < 700;
  const W = narrow ? 360 : 960, H = narrow ? 170 : 200, L = 22, R = 6, T = 8, B = 20;
  const last = r.timeline[r.timeline.length - 1].end;
  const x = (s) => L + (s / last) * (W - L - R);
  const y = (v) => T + (1 - v / 10) * (H - T - B);
  const tip = h("div", { class: "chart-tip", role: "tooltip", hidden: true });
  const show = (e, t) => {
    tip.replaceChildren(h("b", {}, `${t.score}/10 ${LEVEL[level(t.score)]}`), ` · ${t.title}`,
      h("div", { class: "muted" }, `${clock(t.start)} to ${clock(t.end)}`), h("div", { dir: "auto" }, t.why));
    tip.hidden = false;
    const box = e.currentTarget.getBoundingClientRect();
    tip.style.left = `${Math.max(140, Math.min(box.left + box.width / 2, document.documentElement.clientWidth - 140))}px`;
    tip.style.top = `${box.top + y(t.score) * (box.height / (H - T - B)) - 14}px`;
  };
  const hide = () => { tip.hidden = true; };
  const step = [60, 120, 300, 600, 900, 1200, 1800, 3600].find((s) => last / s <= (narrow ? 5 : 9)) || 7200;
  const ticks = Array.from({ length: Math.floor(last / step) + 1 }, (_, i) => i * step);
  return h("div", { class: "strength" },
    h("div", { class: "row small muted legend" }, Object.entries(LEVEL).reverse().map(([k, label]) =>
      h("span", {}, h("i", { class: `key ${k}` }), `${label} (${RANGE[k]})`))),
    svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "strength-chart", role: "group", "aria-label": "Strength over the interview, 0 to 10" },
      [0, 5, 10].map((v) => [svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }),
        svg("text", { x: L - 6, y: y(v) + 4, class: "axis", "text-anchor": "end" }, String(v))]),
      ticks.map((s) => svg("text", { x: x(s), y: H - 4, class: "axis", "text-anchor": !s ? "start" : x(s) > W - 30 ? "end" : "middle" }, clock(s))),
      r.timeline.map((t) => {
        const left = x(t.start), width = Math.max(x(t.end) - left - 2, 1.5);
        const height = Math.max(y(0) - y(t.score), 3);
        return svg("g", { class: "pt", tabindex: 0, role: "img", "aria-label": `${clock(t.start)}, ${t.title}: ${t.score} out of 10. ${t.why}`,
          onpointerenter: (e) => show(e, t), onpointerleave: hide, onfocus: (e) => show(e, t), onblur: hide },
        svg("rect", { x: left, y: T, width: width + 2, height: H - T - B, class: "hit" }),
        svg("rect", { x: left, y: y(0) - height, width, height, rx: Math.min(3, width / 2), class: `fill ${level(t.score)}` }));
      })),
    tip,
    h("details", {}, h("summary", {}, `Stretch by stretch (${r.timeline.length})`),
      r.timeline.map((t) => h("div", { class: "stretch" }, scoreBadge(t.score),
        h("div", {}, h("div", { class: "row" }, h("b", { dir: "auto" }, t.title), atLink(r, clock(t.start), jump)), h("p", { dir: "auto" }, t.why))))));
}

// Plain-text debrief for the share sheet (WhatsApp, mail, notes…)
function debriefText(r) {
  const d = r.debrief;
  return [`${r.step_name || "Interview"} · ${r.date}`,
    r.score !== null && `Score: ${decimal(r.score)}/10`, d.overall_score != null && `Overall verdict: ${d.overall_score}/10. ${d.score_reason}`, "", d.summary, "",
    d.next_steps && `Next steps: ${d.next_steps}`, "", "Questions:",
    ...d.questions.map((q) => `- ${q.question} (${q.score}/10): ${q.feedback}`), "",
    "To improve:", ...d.to_improve.map((t) => `- ${t}`)].filter((x) => x !== false && x !== undefined).join("\n");
}
