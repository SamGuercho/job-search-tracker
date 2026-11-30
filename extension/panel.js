// Ezri's side panel: on the page you are on, see if you track it, measure your match (and fix what your CV says
// with other words), create the application with its tailored CV and download it, fill the application form,
// mark it Applied when it's sent, or save what a company's own site says about it. Everything runs on your own
// Ezri server (see api.js).
import { appUrl, call, fileUrl, JOB_SITES, normalize, originPattern, server } from "./api.js";
import { fillForm, scanForm } from "./form.js";
import { readPage } from "./page.js";

const root = document.getElementById("root");
let tab = null;          // the active tab {id, url, title, favIconUrl}
let page = null;         // what readPage() returned
let tracked = null;      // browser.lookup result
let matchResult = null;  // browser.match result
let added = null;        // browser.add_job result
let improve = null;      // fixing the CV for this job: {selected: Set, placement, chosen: {bullet_id: draft index}, saved}
let about = null;        // browser.company_facts result + {picked: Set of fields}
let showJob = false;     // a tracked company's page: the "add a job" card only on demand
let fillError = "";
let fill = null;         // the form filled on this page: {filled: [labels], drafted: [{label, needs_you}], left: [labels]}
let appliedEvent = null; // this tab's "thank you for applying" page: browser.applied result (+ undone)
let watchOn = false;     // "Mark applications as sent" is on
let busy = "";           // "read" | "match" | "add" | "place" | "save" | "about" | "saveAbout" | "summary"
let error = "";
let refreshing = 0;

// ------------------------------------------------------------------ helpers
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
const slug = (s) => s.toLowerCase().replace(/[^a-z]+/g, "-");
const hostOf = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return ""; } };
const originOf = (url) => { try { return new URL(url).origin; } catch { return ""; } };

function toast(message, isError = false) {
  const t = h("div", { class: `toast${isError ? " error" : ""}` }, message);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), isError ? 6000 : 2500);
}

function fromTitle(title) {  // LinkedIn's tab title: "(3) Data Scientist | Nimbus | LinkedIn"
  const parts = (title || "").replace(/^\(\d+\)\s*/, "").split("|").map((p) => p.trim());
  return parts.length >= 3 && parts.at(-1).toLowerCase() === "linkedin" ? { company: parts.at(-2), position: parts[0] } : {};
}

async function openInApp(hash) {
  chrome.tabs.create({ url: await appUrl(hash) });
}

async function download(path) {
  const url = await fileUrl(path);
  const filename = path.split("/").pop();
  try {
    await chrome.downloads.download({ url, filename, conflictAction: "uniquify" });
    toast(`Downloading ${filename}`);
  } catch (e) {
    toast(e.message, true);
  }
}

// ------------------------------------------------------------------- setup
async function renderSetup(message = "") {
  const current = await server();
  const input = h("input", { placeholder: "https://your-pc.your-tailnet.ts.net", value: current, autofocus: true, "aria-label": "Ezri address" });
  const save = async (e) => {
    e.preventDefault();
    const origin = normalize(input.value);
    if (!origin) return toast("That doesn't look like an address", true);
    // Asked right away (inside your click): Chrome only shows the permission prompt for a click
    const granted = await chrome.permissions.request({ origins: [originPattern(origin)] }).catch(() => false);
    if (!granted) return toast("Ezri needs permission to reach that address", true);
    try {
      const res = await fetch(`${origin}/health`);
      const health = await res.json();
      if (health.status !== "ok") throw new Error();
    } catch {
      return toast("No Ezri answers at that address. Is the server on, and Tailscale connected?", true);
    }
    await chrome.storage.local.set({ server: origin });
    toast("Connected to Ezri");
    refresh();
  };
  root.replaceChildren(h("form", { class: "card", onsubmit: save },
    h("h2", {}, "Connect to your Ezri"),
    h("p", { class: "muted" }, "The address you open Ezri at: your Tailscale address (https://…ts.net), or http://127.0.0.1:8000 on this computer. "
      + "Pages you read here are sent to that server only."),
    message && h("p", { class: "err" }, message),
    h("label", {}, "Ezri address", input),
    h("button", { class: "primary", type: "submit" }, "Connect")));
}

// -------------------------------------------------------------------- views
function siteLine() {
  return h("div", { class: "site", title: tab.url },
    tab.favIconUrl && h("img", { src: tab.favIconUrl, alt: "" }), hostOf(tab.url) || tab.url);
}

function trackedCard(app) {
  return h("section", { class: "card tracked" },
    h("div", { class: "row" },
      h("div", { style: "min-width:0;flex:1" },
        h("h2", { dir: "auto" }, app.name),
        h("div", { class: "muted small", dir: "auto" }, app.position || "Position not set")),
      h("span", { class: `pill ${slug(app.status)}` }, app.status)),
    h("p", { class: "small muted" }, app.how === "job" ? "You track this job." : "You track an application at this company.",
      app.stage && app.stage !== app.status ? ` Stage: ${app.stage}.` : "",
      app.days_since_update !== null ? ` Last news ${app.days_since_update}d ago.` : ""),
    app.next && h("p", { class: "small next" }, `📅 ${app.next.date ? app.next.date.slice(0, 10) : ""}${app.next.time ? ` ${app.next.time}` : ""} · ${app.next.name}`),
    h("div", { class: "row wrap" },
      app.cv_pdf && h("button", { class: "primary", onclick: () => download(app.cv_pdf) }, "⬇ Download CV"),
      h("button", { onclick: () => openInApp(`/company/${app.id}`) }, "Open in Ezri")),
    h("button", { class: "ghost small", disabled: Boolean(busy), onclick: () => updateCompany(app),
      title: "Save what this page says about the company (what they do, size, funding, values…): interview prep uses it" },
      busy === "about" ? [h("span", { class: "spin" }), "Reading what it says…"] : `↻ Update ${app.name} info from this page`));
}

function jobCard() {
  const guess = fromTitle(page.title);
  const company = h("input", { value: page.company || guess.company || "", placeholder: "Read from the page if empty", "aria-label": "Company" });
  const position = h("input", { value: page.position || guess.position || "", placeholder: "Read from the page if empty", "aria-label": "Position" });
  const isTracked = tracked?.job?.length > 0;
  const add = async () => {
    busy = "add"; error = ""; draw();
    try {
      added = await call("browser.add_job", {
        text: page.text, url: page.url, title: page.title, company: company.value.trim(), position: position.value.trim(),
      });
      tracked = await call("browser.lookup", { url: page.url }).catch(() => tracked);
      chrome.runtime.sendMessage({ type: "remark", tabId: tab.id, url: tab.url }).catch(() => {});
    } catch (e) {
      error = e.message;
    }
    busy = ""; draw();
  };
  const match = async () => {
    busy = "match"; error = ""; draw();
    try {
      matchResult = await call("browser.match", { text: page.text, url: page.url });
      improve = startImprove(matchResult);
    } catch (e) {
      error = e.message;
    }
    busy = ""; draw();
  };
  return h("section", { class: "card" },
    h("h2", {}, isTracked ? "This job" : page.jobPosting ? "A job? Add it" : "This page"),
    !page.jobPosting && h("p", { class: "small muted" }, "This page doesn't look like a job posting. You can still add it if it is one."),
    h("div", { class: "row" }, h("label", { style: "flex:1" }, "Company", company), h("label", { style: "flex:1" }, "Position", position)),
    h("div", { class: "row" },
      h("button", { onclick: match, disabled: Boolean(busy), title: "How much of this job your CV covers (no CV made)" },
        busy === "match" ? h("span", { class: "spin" }) : h("span", {}, "◎"), h("span", {}, "Match score")),
      h("button", { class: "primary", style: "flex:1", onclick: add, disabled: Boolean(busy) },
        busy === "add" ? [h("span", { class: "spin" }), "Making your CV…"] : isTracked ? "Make a new CV" : "Add & make my CV")),
    busy === "add" && h("p", { class: "small muted" }, "Creating the application, matching the job and building your one-page CV. About a minute."),
    error && h("p", { class: "err small" }, error));
}

function matchCard() {
  const m = matchResult;
  const chip = (cls, r, title) => h("span", { class: `chip ${cls}${r.required ? " req" : ""}`, title: title || (r.required ? "Required" : "") }, r.requirement);
  return h("section", { class: "card" },
    h("div", { class: "score" },
      h("div", { class: "ring", style: `--p:${m.best ?? 0}` }, h("b", {}, m.best === null ? "–" : `${m.best}%`)),
      h("div", {},
        h("h2", {}, "Your match"),
        h("p", { class: "small muted" }, m.best === null ? "No requirements found in this page."
          : `Your CV covers ${m.best}% of this job's requirements (required ones count double).`))),
    m.covered.length > 0 && [h("h3", {}, `Covered · ${m.covered.length}`),
      h("div", { class: "chips" }, m.covered.map((r) => chip("ok", r, `In your CV: ${r.cv_terms.join(", ")}`)))],
    m.reword.length > 0 && [h("h3", {}, `Said with other words · ${m.reword.length}`),
      h("p", { class: "small muted" }, "You have these, but not with the job's word: an ATS may miss them. A variant of a bullet fixes it."),
      h("div", { class: "chips" }, m.reword.map((r) => chip("reword", r, `Your CV says: ${r.cv_terms.join(", ")}`)))],
    m.gaps.length > 0 && [h("h3", {}, `Not in your CV · ${m.gaps.length}`),
      h("div", { class: "chips" }, m.gaps.map((r) => chip("gap", r)))],
    !m.ai_used && h("p", { class: "small muted" }, "Matched without AI (exact words and synonyms only)."),
    improveSection());
}

// ------------------------------------------------------- improve the CV
// The job's words your CV says differently (or doesn't say): pick the ones that are true for you, Ezri finds the
// achievement where each fits and rewords it around the job's word; you choose, it saves them as wordings.
const startImprove = (m, saved = 0) => ({ selected: new Set(m.reword.map((r) => r.requirement)), placement: null, chosen: {}, saved });

function improveSection() {
  const m = matchResult;
  const items = [...m.reword.map((r) => ({ ...r, kind: "reword" })), ...m.gaps.map((r) => ({ ...r, kind: "gap" }))];
  if (!improve || (!items.length && !improve.saved)) return null;
  const toggle = (r) => () => {
    improve.selected.has(r.requirement) ? improve.selected.delete(r.requirement) : improve.selected.add(r.requirement);
    improve.placement = null;
    draw();
  };
  return h("div", { class: "improve" },
    h("h3", {}, "Improve your CV for this job"),
    improve.saved > 0 && h("p", { class: "small ok" }, `✓ ${improve.saved} wording${improve.saved > 1 ? "s" : ""} saved: `
      + `your next CV for this job uses ${improve.saved > 1 ? "them" : "it"} (Make a new CV).`),
    items.length > 0 && [
      h("p", { class: "small muted" }, "Tick what is true for you (orange: you have it, with other words; red: tap if you do have it). "
        + "Ezri finds where it fits in your achievements and rewords them. Nothing is saved until you choose."),
      h("div", { class: "chips" }, items.map((r) => {
        const on = improve.selected.has(r.requirement);
        return h("button", { class: `chip pick ${r.kind}${on ? " on" : ""}`, onclick: toggle(r),
          title: r.kind === "gap" ? "Tap if you do have it" : `Your CV says: ${r.cv_terms.join(", ")}` }, on ? "✓ " : "", r.requirement);
      })),
      improve.placement ? placementView() : h("button", { class: "wide", disabled: Boolean(busy) || !improve.selected.size, onclick: findPlaces },
        busy === "place" ? [h("span", { class: "spin" }), "Finding where to say them…"] : `Find where to say ${improve.selected.size || "them"} in my CV`)]);
}

function placementView() {
  const p = improve.placement;
  return [
    p.placements.map((pl) => h("div", { class: "placement" },
      h("div", { class: "small" }, h("b", {}, pl.owner || "Achievement"), ` · ${pl.keywords.join(", ")}`),
      h("div", { class: "small muted", dir: "auto" }, `Now: ${pl.original}`),
      pl.drafts.map((d, i) => h("label", { class: "draft" },
        h("input", { type: "radio", name: `pl-${pl.bullet_id}`, checked: improve.chosen[pl.bullet_id] === i, onchange: () => { improve.chosen[pl.bullet_id] = i; } }),
        h("span", { dir: "auto" }, `${d.lead ? `${d.lead} ` : ""}${d.text}`))),
      h("label", { class: "draft muted" },
        h("input", { type: "radio", name: `pl-${pl.bullet_id}`, checked: improve.chosen[pl.bullet_id] === -1, onchange: () => { improve.chosen[pl.bullet_id] = -1; } }),
        h("span", {}, "Keep it as it is")))),
    p.no_slot.length > 0 && h("div", { class: "placement" },
      h("p", { class: "small" }, h("b", {}, "None of your achievements says these yet: "), p.no_slot.map((n) => n.keyword).join(", ")),
      h("button", { onclick: () => tellAssistant(p.no_slot.map((n) => n.keyword)) }, "Tell the assistant what you did ↗")),
    p.placements.length > 0 && h("button", { class: "primary wide", disabled: Boolean(busy), onclick: saveWordings },
      busy === "save" ? [h("span", { class: "spin" }), "Saving…"] : "Save the chosen wordings"),
  ];
}

async function findPlaces() {
  busy = "place"; draw();
  try {
    improve.placement = await call("cv.keywords.place", { keywords: [...improve.selected] });
    improve.chosen = Object.fromEntries(improve.placement.placements.map((pl) => [pl.bullet_id, pl.drafts.length ? 0 : -1]));
  } catch (e) {
    toast(e.message, true);
  }
  busy = ""; draw();
}

async function saveWordings() {
  busy = "save"; draw();
  let saved = 0;
  try {
    for (const pl of improve.placement.placements) {
      const d = pl.drafts[improve.chosen[pl.bullet_id]];
      if (!d) continue;
      await call("cv.variant.add", { bullet_id: pl.bullet_id, text: d.text, lead: d.lead });
      saved += 1;
    }
    matchResult = await call("browser.match", { text: page.text, url: page.url });
    improve = startImprove(matchResult, improve.saved + saved);
    toast(saved ? `${saved} wording${saved > 1 ? "s" : ""} saved to your master CV` : "Nothing chosen");
  } catch (e) {
    toast(e.message, true);
  }
  busy = ""; draw();
}

function tellAssistant(keywords) {  // opens Ezri's assistant with the message ready (from outside, it's never sent by itself)
  const app = tracked?.job?.[0];
  const job = app ? `the ${app.position || "job"} at ${app.name}` : `this job (${page.url})`;
  openInApp(`/chat?q=${encodeURIComponent(`For ${job}, my CV doesn't say: ${keywords.join(", ")}. Here is what I did: `)}`);
}

// ------------------------------------------------------ about the company
const FIELDS = { summary: "What they do", products: "Products", customers: "Customers", size: "Size", funding: "Funding",
  founded: "Founded", headquarters: "Headquarters", values: "Values", tech: "Tech", news: "Recent news" };
const has = (v) => (Array.isArray(v) ? v.length > 0 : Boolean(v && String(v).trim()));
const isNew = (found, current) => (Array.isArray(found)
  ? found.some((x) => !(current || []).map((c) => c.toLowerCase()).includes(x.toLowerCase()))
  : has(found) && found.trim() !== (current || "").trim());

async function updateCompany(app) {
  if (!page) {  // read it first (asks for the site the first time: still inside your click)
    await readThisPage(true);
    if (!page) return;
  }
  busy = "about"; draw();
  try {
    const r = await call("browser.company_facts", { text: page.text, url: page.url, company: app.id });
    about = { ...r, picked: new Set(Object.keys(FIELDS).filter((k) => isNew(r.found[k], r.current[k]))) };
  } catch (e) {
    toast(e.message, true);
  }
  busy = ""; draw();
}

function aboutCard() {
  const rows = Object.entries(FIELDS).filter(([k]) => has(about.found[k]));
  const save = async () => {
    busy = "saveAbout"; draw();
    try {
      const info = Object.fromEntries([...about.picked].filter((k) => has(about.found[k])).map((k) => [k, about.found[k]]));
      await call("company.set_info", { company: about.company.id, info, source: about.source });
      toast(`Saved to ${about.company.name}`);
      about = null;
    } catch (e) {
      toast(e.message, true);
    }
    busy = ""; draw();
  };
  return h("section", { class: "card about" },
    h("h2", {}, `About ${about.company.name}`),
    h("p", { class: "small muted" }, `What ${hostOf(about.source)} says. Tick what to save: interview prep uses it.`),
    rows.length ? rows.map(([k, label]) => {
      const v = about.found[k];
      const now = about.current[k];
      return h("label", { class: "fact" },
        h("input", { type: "checkbox", checked: about.picked.has(k), onchange: (e) => { e.target.checked ? about.picked.add(k) : about.picked.delete(k); } }),
        h("div", {},
          h("div", { class: "small muted" }, label, !isNew(v, now) ? " · already saved" : ""),
          h("div", { dir: "auto" }, Array.isArray(v) ? v.join(" · ") : v),
          !Array.isArray(v) && has(now) && isNew(v, now) && h("div", { class: "small muted", dir: "auto" }, `Now: ${now}`)));
    }) : h("p", { class: "small muted" }, "This page says little about the company: try its home or About page."),
    h("div", { class: "row" },
      rows.length > 0 && h("button", { class: "primary", disabled: Boolean(busy), onclick: save },
        busy === "saveAbout" ? [h("span", { class: "spin" }), "Saving…"] : "Save to Ezri"),
      h("button", { onclick: () => { about = null; draw(); } }, "Close")));
}

function addedCard() {
  const a = added;
  const cv = a.cv;
  const c = a.company;
  return h("section", { class: "card done" },
    h("h2", { dir: "auto" }, `✓ ${c.name}${c.position ? ` · ${c.position}` : ""}`),
    h("p", { class: "small muted" }, cv
      ? `Application saved and CV ready${cv.pages ? ` (${cv.pages} page${cv.pages > 1 ? "s" : ""})` : ""}`
        + `${cv.match ? `: it says ${cv.match.score}% of the job's requirements (your best: ${cv.match.best}%)` : ""}.`
      : "Application saved."),
    a.proposals?.filter((p) => p.action === "company.set_cv_summary").map((p) => h("div", { class: "card", style: "box-shadow:none" },
      h("p", { class: "small" }, h("b", {}, "A summary written for this job"), p.why ? ` · ${p.why}` : ""),
      h("p", { class: "small muted", dir: "auto" }, p.args.summary),
      h("button", { disabled: Boolean(busy), onclick: () => useSummary(p) },
        busy === "summary" ? [h("span", { class: "spin" }), "Remaking your CV…"] : "Use it & remake the CV"))),
    cv?.warnings?.length > 0 && h("p", { class: "small muted" }, cv.warnings.join(" ")),
    h("div", { class: "row wrap" },
      cv?.pdf ? h("button", { class: "primary", onclick: () => download(cv.pdf) }, "⬇ Download CV")
        : cv?.docx && h("button", { class: "primary", onclick: () => download(cv.docx) }, "⬇ Download CV (Word)"),
      h("button", { onclick: () => openInApp(`/company/${c.id}`) }, "Open in Ezri")),
    h("p", { class: "small muted" }, "It isn't marked as applied: do it in Ezri once you've sent it."));
}

async function useSummary(proposal) {
  busy = "summary"; draw();
  try {
    await call(proposal.action, proposal.args);
    added.cv = await call("cv.generate", { keywords: added.keywords, company_id: added.company.id });
    added.proposals = [];
    toast("CV remade with the new summary");
  } catch (e) {
    toast(e.message, true);
  }
  busy = ""; draw();
}

// ------------------------------------------------------- fill the form
const PROFILE_KEYS = { first_name: "first_name", last_name: "last_name", name: "name", email: "email", phone: "phone",
  linkedin: "linkedin", github: "github", website: "website", location: "location" };

function currentApplication() {  // the application this form is for: this job, or the one just added
  if (added) return { id: added.company.id, name: added.company.name, cv_pdf: added.cv?.pdf || null };
  return tracked?.job?.[0] || null;
}

async function toBase64(url) {
  const res = await fetch(url, { credentials: "include" });
  if (!res.ok) throw new Error("The CV couldn't be downloaded from Ezri");
  const bytes = new Uint8Array(await res.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

async function fillThisForm() {
  const origin = originOf(tab.url);
  const ok = await chrome.permissions.request({ origins: [originPattern(origin)] }).catch(() => false);  // inside the click
  if (!ok) return toast("Ezri needs your permission for this site", true);
  busy = "fill"; fillError = ""; draw();
  try {
    const frames = (await chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, func: scanForm }))
      .filter((r) => Array.isArray(r.result) && r.result.length);
    const fields = frames.flatMap((r) => r.result.map((x) => ({ ...x, frameId: r.frameId })));
    if (!fields.length) throw new Error("No form found on this page (if it's in a frame from another site, open the form on its own page)");
    const app = currentApplication();
    const me = await call("profile.get");
    const values = {};
    for (const x of fields) {
      if (PROFILE_KEYS[x.kind] && !x.filled && me[PROFILE_KEYS[x.kind]]) values[x.key] = me[PROFILE_KEYS[x.kind]];
    }
    const open = fields.filter((x) => ["question", "cover_letter"].includes(x.kind) && !x.filled);
    let drafted = [];
    if (open.length && app) {
      const answers = await call("browser.answers", { company: app.id,
        questions: open.map((x) => (x.kind === "cover_letter" ? `${x.label || "Cover letter"} (a short cover letter)` : x.label)) });
      open.forEach((x, i) => {
        const a = answers[i] || {};
        if (a.answer) values[x.key] = a.answer;
        drafted.push({ label: x.label, answered: Boolean(a.answer), needs_you: a.needs_you || "" });
      });
    }
    const cvField = fields.find((x) => x.kind === "cv" && !x.filled);
    let file = null;
    if (cvField && app?.cv_pdf) {
      file = { key: cvField.key, name: app.cv_pdf.split("/").pop(), type: "application/pdf", base64: await toBase64(await fileUrl(app.cv_pdf)) };
    }
    const done = new Set();
    for (const r of frames) {
      const mine = new Set(r.result.map((x) => x.key));
      const [{ result }] = await chrome.scripting.executeScript({
        target: { tabId: tab.id, frameIds: [r.frameId] }, func: fillForm,
        args: [Object.fromEntries(Object.entries(values).filter(([k]) => mine.has(k))), file && mine.has(file.key) ? file : null],
      });
      (result || []).forEach((k) => done.add(k));
    }
    const label = (x) => x.label || x.kind.replace("_", " ");
    fill = {
      app,
      filled: fields.filter((x) => done.has(x.key) && x.kind !== "question" && x.kind !== "cover_letter")
        .map((x) => (x.kind === "cv" ? `CV: ${file.name}` : label(x))),
      drafted: drafted.map((d) => ({ ...d, answered: d.answered && fields.some((x) => x.label === d.label && done.has(x.key)) })),
      left: fields.filter((x) => !done.has(x.key) && !x.filled && (x.kind === "choice" || x.required || (x.kind === "cv" && !file)))
        .filter((x) => !drafted.some((d) => d.label === x.label)).map(label),
      noApp: !app,
    };
    await watchSite(origin);
  } catch (e) {
    fillError = e.message;
  }
  busy = ""; draw();
}

function fillCard() {
  const app = currentApplication();
  return h("section", { class: "card" },
    h("h2", {}, "Application form"),
    !fill && h("p", { class: "small muted" }, app
      ? `Ezri fills your details, attaches the CV made for ${app.name} and drafts the open questions. It never presses Submit: you review and send.`
      : "Ezri fills your details. Add this job first (above) to attach its tailored CV and draft the open questions."),
    fill && [
      fill.filled.length > 0 && [h("h3", {}, `Filled · ${fill.filled.length}`), h("ul", { class: "list" }, fill.filled.map((l) => h("li", {}, `✓ ${l}`)))],
      fill.drafted.length > 0 && [h("h3", {}, "Drafted: read them before sending"),
        h("ul", { class: "list" }, fill.drafted.map((d) => h("li", {}, d.answered ? `✎ ${d.label}` : h("span", { class: "warn" }, `⚠ ${d.label}${d.needs_you ? `: ${d.needs_you}` : ""}`))))],
      fill.left.length > 0 && [h("h3", {}, `Left for you · ${fill.left.length}`), h("ul", { class: "list" }, fill.left.map((l) => h("li", {}, l)))],
      h("p", { class: "small muted" }, "Nothing was sent: check the form, then press the site's own Submit button."),
    ],
    fillError && h("p", { class: "err small" }, fillError),
    h("button", { class: fill ? "wide" : "primary wide", disabled: Boolean(busy), onclick: fillThisForm },
      busy === "fill" ? [h("span", { class: "spin" }), "Filling…"] : fill ? "Fill again" : "Fill this form"));
}

// ---------------------------------------------------- applications sent
async function watchSite(origin) {  // a site where you filled a form: its "thank you" page is watched too
  if (!watchOn) return;
  const { watch = { on: true, patterns: [] } } = await chrome.storage.local.get("watch");
  const pattern = originPattern(origin);
  if (!watch.patterns.includes(pattern)) {
    watch.patterns.push(pattern);
    await chrome.storage.local.set({ watch });
    chrome.runtime.sendMessage({ type: "sync-watch" }).catch(() => {});
  }
}

async function toggleWatch() {
  if (!watchOn) {
    const ok = await chrome.permissions.request({ origins: JOB_SITES }).catch(() => false);  // inside the click
    if (!ok) return toast("Ezri needs to see those job sites' pages to notice the “thank you” page", true);
  }
  watchOn = !watchOn;
  const { watch = { patterns: [] } } = await chrome.storage.local.get("watch");
  await chrome.storage.local.set({ watch: { on: watchOn, patterns: [...new Set([...JOB_SITES, ...(watch.patterns || [])])] } });
  chrome.runtime.sendMessage({ type: "sync-watch" }).catch(() => {});
  toast(watchOn ? "On: applications are marked Applied when a job site says they were sent" : "Off");
  draw();
}

function appliedCard() {
  const e = appliedEvent;
  const app = e.application;
  const undo = async () => {
    busy = "undo"; draw();
    try {
      await call("process.move", { company: app.id, status: e.previous });
      appliedEvent = { ...e, undone: true };
      const { applied = {} } = await chrome.storage.session.get("applied");
      applied[tab.id] = appliedEvent;
      await chrome.storage.session.set({ applied });
      chrome.runtime.sendMessage({ type: "remark", tabId: tab.id, url: tab.url }).catch(() => {});
    } catch (err) {
      toast(err.message, true);
    }
    busy = ""; draw();
  };
  return h("section", { class: "card done" },
    h("h2", { dir: "auto" }, e.undone ? `${app.name}: back to ${e.previous}` : e.changed ? `✓ ${app.name}: marked as applied` : `${app.name}: application sent`),
    h("p", { class: "small muted" }, e.undone ? "Undone." : e.changed
      ? "This page says your application was sent, so Ezri marked it Applied (today). Follow-up reminders start now."
      : `This page says your application was sent. It was already ${app.status}: nothing changed.`),
    h("div", { class: "row wrap" },
      e.changed && !e.undone && h("button", { disabled: Boolean(busy), onclick: undo }, "Undo"),
      h("button", { onclick: () => openInApp(`/company/${app.id}`) }, "Open in Ezri")));
}

function draw() {
  if (!tab || !/^https?:/.test(tab.url || "")) {
    return root.replaceChildren(h("div", { class: "card empty" }, "Open a job posting or a company's website: Ezri reads it here."));
  }
  const apps = (tracked ? [...tracked.job, ...tracked.company] : []).filter((a) => a.id !== added?.company.id);  // just added: its own card
  root.replaceChildren(...[
    siteLine(),
    apps.map(trackedCard),
    appliedEvent && appliedCard(),
    about && aboutCard(),
    added && addedCard(),
    page?.form && fillCard(),
    page && tracked?.company?.length && !tracked.job.length && !page.jobPosting && !showJob && !added
      ? h("div", { class: "foot" }, h("button", { class: "ghost small", onclick: () => { showJob = true; draw(); } }, "Is this a job posting? Add it"))
      : page ? jobCard() : h("section", { class: "card" },
      h("p", { class: "muted" }, "Ezri reads this page only when you ask (once per site, Chrome asks you to allow it)."),
      error && h("p", { class: "err small" }, error),
      h("button", { class: "primary wide", onclick: () => readThisPage(true), disabled: busy === "read" },
        busy === "read" ? [h("span", { class: "spin" }), "Reading…"] : "Read this page")),
    matchResult && matchCard(),
    h("div", { class: "foot" },
      h("label", { class: "switch", title: "When a job site shows “thank you for applying”, mark that application Applied" },
        h("input", { type: "checkbox", checked: watchOn, onchange: (e) => { e.target.checked = watchOn; toggleWatch(); } }),
        "Mark applications Applied when sent"),
      h("button", { class: "ghost small", onclick: () => renderSetup() }, "Ezri address…")),
  ].flat().filter(Boolean));
}

// ------------------------------------------------------------------ reading
async function readThisPage(asked = false) {
  const origin = originOf(tab.url);
  if (asked) {  // first thing in the click: the prompt needs it
    const ok = await chrome.permissions.request({ origins: [originPattern(origin)] }).catch(() => false);
    if (!ok) { error = "Ezri needs your permission to read this site."; return draw(); }
  } else if (!(await chrome.permissions.contains({ origins: [originPattern(origin)] }))) {
    return;  // not allowed yet: the button asks
  }
  busy = "read"; error = ""; draw();
  try {
    const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: readPage });
    page = result;
  } catch (e) {
    error = `This page can't be read: ${e.message}`;
  }
  busy = ""; draw();
}

async function refresh() {
  const run = ++refreshing;
  const base = await server();
  if (!base || !(await chrome.permissions.contains({ origins: [originPattern(base)] }))) return renderSetup();
  const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (run !== refreshing) return;
  const sameUrl = tab && active && tab.url === active.url;
  tab = active || null;
  if (!sameUrl) { page = null; tracked = null; matchResult = null; added = null; improve = null; about = null; showJob = false; fill = null; fillError = ""; error = ""; }
  watchOn = Boolean((await chrome.storage.local.get("watch")).watch?.on);
  appliedEvent = tab ? (await chrome.storage.session.get("applied")).applied?.[tab.id] || null : null;
  draw();
  if (!tab || !/^https?:/.test(tab.url || "")) return;
  tracked = await call("browser.lookup", { url: tab.url }).catch((e) => { error = e.message; return null; });
  if (run !== refreshing) return;
  draw();
  if (!page) await readThisPage(false);
}

document.getElementById("open-app").addEventListener("click", async () => {
  if (await server()) openInApp(); else renderSetup();
});
chrome.tabs.onActivated.addListener(() => refresh());
chrome.runtime.onMessage.addListener((message) => { if (message?.type === "applied-event" && message.tabId === tab?.id) refresh(); });
chrome.tabs.onUpdated.addListener((id, change) => { if (id === tab?.id && (change.url || change.status === "complete")) refresh(); });
refresh();
