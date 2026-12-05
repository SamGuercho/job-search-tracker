// "Send to Ezri": a job read in your own browser (bookmark on a computer, Share → Ezri on a phone) arrives here,
// in the address's #fragment (never sent to the server). Like the browser extension's panel (extension/): already
// tracked? match score, then the application and its CV in one tap, then send the CV. Nothing changes until you tap.
import { call, fileUrl } from "../api.js";
import { askAssistant, h, mount, sendPdfButton, toast } from "../ui.js";

export function decodeClip(data) {
  try {
    const json = decodeURIComponent(escape(atob(data.replace(/-/g, "+").replace(/_/g, "/"))));
    const c = JSON.parse(json);
    return { url: String(c.u || ""), title: String(c.t || ""), text: String(c.x || ""), greenhouse: String(c.g || "") };
  } catch {
    return null;
  }
}

const slug = (s) => s.toLowerCase().replace(/[^a-z]+/g, "-");

function fromTitle(title) {  // LinkedIn's tab title: "(3) Data Scientist | Nimbus | LinkedIn"
  const parts = (title || "").replace(/^\(\d+\)\s*/, "").split("|").map((p) => p.trim());
  return parts.length >= 3 && parts.at(-1).toLowerCase() === "linkedin" ? { company: parts.at(-2), position: parts[0] } : {};
}

// A PDF: Send (the phone's share sheet: Gmail, WhatsApp, a job site's upload…) and Open.
const cvButtons = (pdf, docx) => [
  pdf && sendPdfButton(fileUrl(pdf), "btn primary"),
  pdf && h("a", { class: "btn", href: fileUrl(pdf), target: "_blank" }, "Open CV"),
  !pdf && docx && h("a", { class: "btn primary", href: fileUrl(docx) }, "Download CV (Word)"),
];

export async function renderClip(root, params) {
  const clip = decodeClip(params.get("d") || "");
  let host = "";
  try { host = clip?.url ? new URL(clip.url).hostname.replace(/^www\./, "") : ""; } catch { /* not a URL */ }
  if (!clip || (!clip.text.trim() && !clip.url)) {
    return mount(root, h("div", { class: "card empty" }, h("h2", {}, "Nothing to add"),
      h("p", { class: "muted" }, "This link doesn't contain a job. Use “Send to Ezri” from a job page, or paste the job in the assistant.")));
  }
  // A whole LinkedIn page (or another site's buttons around the job): keep the job alone, shown before you confirm.
  if (clip.text.trim()) {
    const cleaned = await call("job.clean_text", { text: clip.text, url: clip.url, title: clip.title }).catch(() => null);
    if (cleaned?.text) clip.text = cleaned.text;
  }
  const guess = fromTitle(clip.title);
  const state = {
    company: guess.company || "", position: guess.position || "",
    tracked: null, match: null, added: null, busy: "", error: "", readError: "",
  };
  if (guess.position) clip.title = guess.position;

  const draw = () => mount(root,
    h("div", { class: "page-head" }, h("div", {}, h("h1", {}, state.added ? "Ready to apply" : "Add this job?"),
      h("div", { class: "sub muted" }, host ? `Sent from ${host}` : "Sent from your browser"))),
    h("div", { class: "clip-stack" },
      (state.tracked ? [...state.tracked.job, ...state.tracked.company] : [])
        .filter((a) => a.id !== state.added?.company.id).map(trackedCard),
      state.added && addedCard(),
      clip.text.trim() ? jobCard() : readCard(),
      state.match && matchCard(),
      h("p", { class: "small muted clip-alt" }, "Prefer a conversation? ",
        h("a", { href: "#", onclick: (e) => { e.preventDefault(); toAssistant(); } }, "Ask the assistant instead"))));

  const run = async (busy, fn) => {
    state.busy = busy; state.error = ""; draw();
    try { await fn(); } catch (e) { state.error = e.message; }
    state.busy = ""; draw();
  };

  // ------------------------------------------------------------ cards
  const trackedCard = (a) => h("section", { class: "card clip-tracked" },
    h("div", { class: "row" },
      h("div", { style: "min-width:0;flex:1" }, h("h2", { dir: "auto", style: "margin:0" }, a.name),
        h("div", { class: "small muted", dir: "auto" }, a.position || "Position not set")),
      h("span", { class: `pill ${slug(a.status)}` }, a.status)),
    h("p", { class: "small muted" }, a.how === "job" ? "You already track this job." : "You track an application at this company.",
      a.stage && a.stage !== a.status ? ` Stage: ${a.stage}.` : ""),
    a.next && h("p", { class: "small app-next" }, `📅 ${a.next.date ? a.next.date.slice(0, 10) : ""}${a.next.time ? ` ${a.next.time}` : ""} · ${a.next.name}`),
    h("div", { class: "row wrap" }, cvButtons(a.cv_pdf), h("a", { class: "btn", href: `#/company/${a.id}` }, "Open application")));

  const readCard = () => h("section", { class: "card stack-tight" },
    h("h2", { style: "margin:0" }, "Read the job from its link"),
    h("a", { class: "small", href: clip.url, target: "_blank", rel: "noopener" }, clip.url.slice(0, 90)),
    state.readError
      ? h("p", { class: "small err" }, state.readError)
      : h("p", { class: "small muted" }, "Ezri opens the link and keeps the job's text. Some sites (LinkedIn) need you to share the text instead."),
    h("div", { class: "sheet-actions" },
      h("button", { class: "primary", disabled: Boolean(state.busy), onclick: readLink },
        state.busy === "read" ? "Reading…" : "Read the job")));

  const jobCard = () => {
    const company = h("input", { value: state.company, placeholder: "Read from the job if empty", "aria-label": "Company",
      oninput: (e) => { state.company = e.target.value; } });
    const position = h("input", { value: state.position, placeholder: "Read from the job if empty", "aria-label": "Position",
      oninput: (e) => { state.position = e.target.value; } });
    const tracked = state.tracked?.job?.length > 0;
    return h("section", { class: "card stack-tight clip" },
      clip.title && h("h2", { dir: "auto", style: "margin:0" }, clip.title),
      clip.url && h("a", { class: "small", href: clip.url, target: "_blank", rel: "noopener" }, clip.url.slice(0, 90)),
      h("details", {}, h("summary", { class: "small muted" }, "The job's text"),
        h("pre", { class: "transcript", dir: "auto" }, clip.text.slice(0, 3000) + (clip.text.length > 3000 ? "…" : ""))),
      h("div", { class: "form-grid" }, h("label", { class: "field" }, "Company", company), h("label", { class: "field" }, "Position", position)),
      h("div", { class: "clip-actions" },
        h("button", { disabled: Boolean(state.busy), onclick: measure, title: "How much of this job your CV covers (no CV made)" },
          state.busy === "match" ? "Measuring…" : "◎ Match score"),
        h("button", { class: "primary", disabled: Boolean(state.busy), onclick: add },
          state.busy === "add" ? "Making your CV…" : tracked ? "Make a new CV" : "Add & make my CV")),
      state.busy === "add" && h("p", { class: "small muted" }, "Creating the application, matching the job and building your one-page CV. About a minute."),
      state.error && h("p", { class: "small err" }, state.error));
  };

  const matchCard = () => {
    const m = state.match;
    const chip = (cls, r, title) => h("span", { class: `chip ${cls}${r.required ? " req" : ""}`, title: title || (r.required ? "Required" : "") }, r.requirement);
    return h("section", { class: "card stack-tight" },
      h("div", { class: "row clip-score" },
        h("div", { class: "clip-ring", style: `--p:${m.best ?? 0}` }, h("b", {}, m.best === null ? "–" : `${m.best}%`)),
        h("div", {}, h("h2", { style: "margin:0" }, "Your match"),
          h("p", { class: "small muted" }, m.best === null ? "No requirements found in this job."
            : `Your CV covers ${m.best}% of this job's requirements (required ones count double).`))),
      m.covered.length > 0 && [h("div", { class: "small muted" }, `Covered · ${m.covered.length}`),
        h("div", { class: "chips" }, m.covered.map((r) => chip("ok", r, `In your CV: ${r.cv_terms.join(", ")}`)))],
      m.reword.length > 0 && [h("div", { class: "small muted" }, `Said with other words · ${m.reword.length}: an ATS may miss them, a variant of a bullet may fix it`),
        h("div", { class: "chips" }, m.reword.map((r) => chip("reword", r, `Your CV says: ${r.cv_terms.join(", ")}`)))],
      m.gaps.length > 0 && [h("div", { class: "small muted" }, `Not in your CV · ${m.gaps.length}`),
        h("div", { class: "chips" }, m.gaps.map((r) => chip("gap", r)))]);
  };

  const addedCard = () => {
    const { cv, company: c } = state.added;
    return h("section", { class: "card stack-tight clip-done" },
      h("h2", { dir: "auto", style: "margin:0" }, `✓ ${c.name}${c.position ? ` · ${c.position}` : ""}`),
      h("p", { class: "small muted" }, cv
        ? `Application saved and CV ready${cv.pages ? ` (${cv.pages} page${cv.pages > 1 ? "s" : ""})` : ""}`
          + `${cv.match ? `: it says ${cv.match.score}% of the job's requirements (your best: ${cv.match.best}%)` : ""}.`
        : "Application saved."),
      (state.added.proposals || []).filter((p) => p.action === "company.set_cv_summary").map((p) => h("div", { class: "clip-proposal" },
        h("p", { class: "small" }, h("b", {}, "A summary written for this job"), p.why ? ` · ${p.why}` : ""),
        h("p", { class: "small muted", dir: "auto" }, p.args.summary),
        h("button", { disabled: Boolean(state.busy), onclick: () => useSummary(p) },
          state.busy === "summary" ? "Remaking your CV…" : "Use it & remake the CV"))),
      h("div", { class: "row wrap" }, cvButtons(cv?.pdf, cv?.docx), h("a", { class: "btn", href: `#/company/${c.id}` }, "Open application")),
      h("p", { class: "small muted" }, "It isn't marked as applied: do it once you've sent it."));
  };

  // ---------------------------------------------------------- actions
  async function readLink() {
    state.busy = "read"; state.readError = ""; draw();
    try {
      const job = await call("job.fetch_url", { url: clip.url });
      clip.text = job.text || "";
      clip.title = job.title || clip.title;
      state.company = state.company || job.company || "";
      state.position = state.position || job.title || "";
      if (!clip.text.trim()) state.readError = "No job text found at this link.";
    } catch (e) {
      state.readError = e.message;
    }
    state.busy = ""; draw();
  }

  const rememberBoard = () => (clip.greenhouse && clip.url  // the page told us its job board: next links go through its API
    ? call("job.remember_board", { url: clip.url, platform: "greenhouse", account: clip.greenhouse }).catch(() => null) : null);

  const measure = () => run("match", async () => {
    state.match = await call("browser.match", { text: clip.text, url: clip.url });
  });

  const add = () => run("add", async () => {
    await rememberBoard();
    state.added = await call("browser.add_job", {
      text: clip.text, url: clip.url, title: clip.title, company: state.company.trim(), position: state.position.trim(),
    });
    if (clip.url) state.tracked = await call("browser.lookup", { url: clip.url }).catch(() => state.tracked);
    toast(`${state.added.company.name} saved`);
  });

  async function useSummary(proposal) {
    await run("summary", async () => {
      await call(proposal.action, proposal.args);
      state.added.cv = await call("cv.generate", { keywords: state.added.keywords, company_id: state.added.company.id });
      state.added.proposals = [];
      toast("CV remade with the new summary");
    });
  }

  async function toAssistant() {
    await rememberBoard();
    const source = clip.url ? ` It comes from ${clip.url}` : "";
    askAssistant(clip.text.trim()
      ? `Add this job and make my CV.${source} (read in my browser):\n\n${clip.title ? `${clip.title}\n\n` : ""}${clip.text.trim()}`
      : `Add this job and make my CV: ${clip.url}`);
  }

  draw();
  if (clip.url) {  // read-only: is it a job or a company you already track?
    state.tracked = await call("browser.lookup", { url: clip.url }).catch(() => null);
    draw();
  }
}

/** The "Send to Ezri" bookmarklet for this server: reads the page you are on (your browser, your login) and
 *  opens Ezri with it. The job text, title, link and any Greenhouse account travel in the #fragment. */
export function bookmarklet() {
  const origin = location.origin;
  const code = `(()=>{try{const ld=[...document.querySelectorAll('script[type="application/ld+json"]')].map(s=>{try{return JSON.parse(s.textContent)}catch(e){return null}});`
    + `const all=ld.flatMap(d=>Array.isArray(d)?d:(d&&d['@graph'])||[d]).filter(Boolean);`
    + `const job=all.find(d=>[].concat(d['@type']).includes('JobPosting'));`
    + `const div=document.createElement('div');div.innerHTML=job&&job.description?String(job.description):'';`
    + `let text=(div.innerText||document.body.innerText||'').replace(/\\n{3,}/g,'\\n\\n');`
    // LinkedIn: the job list and the company blurb around the job could push it past the limit; keep the top card on
    + `if(!div.innerText&&/(^|\\.)linkedin\\.com$/.test(location.hostname)){const a=text.search(/\\nAbout the job\\n/),e=text.search(/\\nAbout the company\\n/);if(a>=0)text=text.slice(Math.max(0,a-3000),e>a?e:undefined)}`
    + `text=text.slice(0,15000);`
    + `const gh=(document.documentElement.innerHTML.match(/greenhouse\\.io\\/embed\\/job_(?:board(?:\\/js)?|app)\\?for=([A-Za-z0-9_-]+)/)||[])[1]||'';`
    + `const d=btoa(unescape(encodeURIComponent(JSON.stringify({u:location.href,t:(job&&job.title)||document.title,x:text,g:gh})))).replace(/\\+/g,'-').replace(/\\//g,'_').replace(/=+$/,'');`
    + `window.open('${origin}/#/clip?d='+d,'_blank')}catch(e){alert('Send to Ezri: '+e.message)}})()`;
  return `javascript:${encodeURI(code)}`;
}
