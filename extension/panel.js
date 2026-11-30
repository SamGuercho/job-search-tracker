// Ezri's side panel: on the page you are on, see if you track it, measure your match, create the application
// with its tailored CV and download it. Everything runs on your own Ezri server (see api.js).
import { appUrl, call, fileUrl, normalize, originPattern, server } from "./api.js";
import { readPage } from "./page.js";

const root = document.getElementById("root");
let tab = null;          // the active tab {id, url, title, favIconUrl}
let page = null;         // what readPage() returned
let tracked = null;      // browser.lookup result
let matchResult = null;  // browser.match result
let added = null;        // browser.add_job result
let busy = "";           // "read" | "match" | "add"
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
      h("button", { onclick: () => openInApp(`/company/${app.id}`) }, "Open in Ezri")));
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
    !m.ai_used && h("p", { class: "small muted" }, "Matched without AI (exact words and synonyms only)."));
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

function draw() {
  if (!tab || !/^https?:/.test(tab.url || "")) {
    return root.replaceChildren(h("div", { class: "card empty" }, "Open a job posting or a company's website: Ezri reads it here."));
  }
  const apps = (tracked ? [...tracked.job, ...tracked.company] : []).filter((a) => a.id !== added?.company.id);  // just added: its own card
  root.replaceChildren(...[
    siteLine(),
    apps.map(trackedCard),
    added && addedCard(),
    page ? jobCard() : h("section", { class: "card" },
      h("p", { class: "muted" }, "Ezri reads this page only when you ask (once per site, Chrome asks you to allow it)."),
      error && h("p", { class: "err small" }, error),
      h("button", { class: "primary wide", onclick: () => readThisPage(true), disabled: busy === "read" },
        busy === "read" ? [h("span", { class: "spin" }), "Reading…"] : "Read this page")),
    matchResult && matchCard(),
    h("div", { class: "foot" }, h("button", { class: "ghost small", onclick: () => renderSetup() }, "Ezri address…")),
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
  if (!sameUrl) { page = null; tracked = null; matchResult = null; added = null; error = ""; }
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
chrome.tabs.onUpdated.addListener((id, change) => { if (id === tab?.id && (change.url || change.status === "complete")) refresh(); });
refresh();
