// Company page: details, follow-up counter, process graph, generated CVs.
import { call, fileUrl, upload } from "../api.js";
import { attempt, chatHref, chips, companyLogo, confirmSheet, daysBadge, field, formatDate, h, joinList, mapsUrl, matchPanel, modal, mount, readForm, sendPdfButton, toast } from "../ui.js";
import { processCard } from "./process-graph.js";
import { recordingsCard } from "./recordings.js";

export async function renderCompany(root, id) {
  const [company, info, master] = await Promise.all([call("company.get", { id }), call("app.info"), call("cv.master.get")]);
  const prep = await call("prep.get", { company: id });
  let interviews = await call("interview.list", { company: id }).catch(() => []);
  let top = await call("cv.headline.for_application", { company: id });  // title & summary this CV will show
  const recordings = recordingsCard(company, info);
  let review = null;   // last AI review of the summary, kept across re-renders
  let network = await call("linkedin.contacts", { company: id }).catch(() => null);  // LinkedIn contacts there
  const mailConnected = Boolean((await call("mail.status").catch(() => null))?.connected);  // asks how news came

  const save = async (fields, msg = "Saved") => {
    const updated = await attempt(() => call("company.update", { id, fields }), msg);
    if (updated) Object.assign(company, updated);
    return updated;
  };

  // ---------------------------------------------------------------- header
  const header = () => h("div", { class: "page-head" },
    h("div", {},
      h("a", { href: "#/", class: "small" }, "← Follow-up"),
      h("div", { class: "company-title" },
        h("button", { class: "logo-button", title: "Company logo", "aria-label": "Change the company logo", onclick: () => logoSheet() },
          companyLogo(company, 48)),
        h("h1", {}, company.name)),
      h("div", { class: "sub muted" }, company.position,
        (company.location || company.address) && [" · ", h("a", { href: mapsUrl(company), target: "_blank" }, "📍 ", company.location || company.address)],
        company.work_model && [" · ", company.work_model],
        company.website && [" · ", h("a", { href: company.website, target: "_blank" }, "Website ↗")],
        company.job_url && [" · ", h("a", { href: company.job_url, target: "_blank" }, "Job posting ↗")])),
    h("div", { class: "row" },
      h("a", { class: "btn primary", href: `#/cv?company=${id}` }, "Create tailored CV"),
      h("button", {
        class: "danger", onclick: async () => {
          if (!(await confirmSheet("This cannot be undone.", { title: `Delete ${company.name}?`, ok: "Delete", danger: true }))) return;
          if (await attempt(() => call("company.delete", { id }), "Company deleted")) location.hash = "#/";
        },
      }, "Delete")));

  // ------------------------------------------------------------------ logo
  // Found on the website automatically; here: search again, use your own image, or show the initials.
  const logoSheet = () => {
    const fileInput = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp,image/svg+xml,image/x-icon,.ico,.svg", style: "display:none" });
    const done = async (fn, msg) => {
      const r = await attempt(fn, msg);
      if (r) { Object.assign(company, await call("company.get", { id })); close(); render(); }
    };
    fileInput.addEventListener("change", () => fileInput.files[0]
      && done(() => upload(`/api/companies/logo?company=${encodeURIComponent(id)}`, fileInput.files[0]), "Logo updated"));
    const source = company.logo_source === "uploaded" ? "Your own image."
      : company.logo_source === "removed" ? "Initials (no logo)."
        : company.logo_file ? "Found on the company's website." : company.website ? "No logo found on the website yet." : "Add the website in Details to find the logo automatically.";
    const close = modal("Company logo", h("div", { class: "logo-sheet" },
      companyLogo(company, 96), h("p", { class: "small muted", style: "margin:0" }, source),
      h("div", { class: "actions" },
        company.website && h("button", { class: "primary", onclick: (e) => { e.target.textContent = "Searching…"; done(() => call("company.find_logo", { company: id }), "Logo updated"); } },
          "Find it on the website"),
        h("button", { onclick: () => fileInput.click() }, "Use my own image"),
        company.logo_file && h("button", { onclick: () => done(() => call("company.remove_logo", { company: id }), "Showing initials") }, "Show initials instead")),
      fileInput));
  };

  // -------------------------------------------------------------- follow-up
  const followUp = () => h("div", { class: "card" },
    h("h2", {}, "Follow-up"),
    h("div", { class: "row", style: "gap:16px" },
      daysBadge(company.days_since_update, company.last_update_by),
      h("div", { class: "muted small" }, `Last update ${formatDate(company.last_update)}`),
      h("span", { class: "spacer" }),
      h("button", { onclick: () => logUpdate("me") }, "I followed up today"),
      h("button", { onclick: () => logUpdate("them") }, "They replied today")),
    h("div", { class: "row", style: "margin-top:10px" },
      h("input", { id: "update-note", placeholder: "Optional note added to the log (e.g. 'Sent thank-you email')" })));

  const logUpdate = async (by) => {
    const note = root.querySelector("#update-note").value;
    const updated = await attempt(() => call("company.log_update", { id, by, note }), "Update logged");
    if (updated) { Object.assign(company, updated); render(); }
  };

  // --------------------------------------------------------- process graph
  // The graph keeps its own state (selection, forms); it re-renders the page after each change.
  const process = () => processCard(company, { stepTypes: info.step_types, askHeard: mailConnected, onChange: async () => { await reload(); interviews = await call("interview.list", { company: id }).catch(() => interviews); render(); } });



  // ---------------------------------------------------------------- details
  const select = (name, options, value) => h("select", { name },
    h("option", { value: "" }, "Unknown"), options.map((o) => h("option", { value: o, selected: o === value }, o)));

  const details = () => {
    const c = company.contact;
    const form = h("form", { class: "form-grid" },
      field("Position", h("input", { name: "position", value: company.position })),
      field("Seniority", h("input", { name: "seniority", value: company.seniority })),
      field("Location", h("input", { name: "location", value: company.location })),
      field("Work model", select("work_model", info.work_models, company.work_model)),
      field("Exact address (for the map)", h("input", { name: "address", value: company.address, placeholder: "Optional" })),
      field("Website", h("input", { name: "website", type: "url", value: company.website })),
      field("Job posting link", h("input", { name: "job_url", type: "url", value: company.job_url })),
      field("Other names in emails (comma separated)", h("input", { name: "other_names", "data-list": true, value: joinList(company.other_names), placeholder: "e.g. Zafran Security, its name in Hebrew" })),
      field("Other email domains (comma separated)", h("input", { name: "email_domains", "data-list": true, value: joinList(company.email_domains), placeholder: "e.g. zafran-sec.com" })),
      field("Source", select("source_type", info.source_types, company.source_type)),
      field("Source detail", h("input", { name: "source_detail", value: company.source_detail, placeholder: "LinkedIn, Dana from TalentCo…" })),
      field("My salary expectation", h("input", { name: "salary_expectation", value: company.salary_expectation, placeholder: "e.g. 38k ILS/month" })),
      field("Salary posted", h("input", { name: "salary_posted", value: company.salary_posted, placeholder: "Range in the ad, if any" })),
      field("Contact name", h("input", { name: "contact.name", value: c.name })),
      field("Contact role", h("input", { name: "contact.role", value: c.role })),
      field("Contact email", h("input", { name: "contact.email", type: "email", value: c.email })),
      field("Contact phone", h("input", { name: "contact.phone", value: c.phone })),
      field("Contact LinkedIn", h("input", { name: "contact.linkedin", value: c.linkedin })),
      field("Referee", h("input", { name: "referee", value: company.referee })),
      field("Main qualities required (comma separated)", h("input", { name: "qualities", "data-list": true, value: joinList(company.qualities) }), "wide"),
      field("Notes", h("textarea", { name: "notes", rows: 6 }, company.notes), "wide"),
      field("CV keywords (comma separated)", h("input", { name: "keywords", "data-list": true, value: joinList(company.keywords) }), "wide"),
      field("Job description", h("textarea", { name: "job_description", rows: 6 }, company.job_description), "wide"),
      h("div", { class: "row wide" },
        h("button", { type: "button", onclick: extract }, "Match job description with my CV"),
        h("span", { class: "spacer" }), h("button", { type: "submit", class: "primary" }, "Save details")));
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (await save(readForm(form), "Details saved")) render();
    });
    return h("div", { class: "card" }, h("h2", {}, "Details"), form);
  };

  async function extract() {
    const text = root.querySelector("[name=job_description]").value;
    if (!text.trim()) return toast("Paste the job description first", true);
    toast("Matching the job description with your CV…");
    const r = await attempt(() => call("cv.keywords.match_job", { text, company: text === company.job_description ? id : undefined }));
    if (!r) return;
    const found = r.keywords;
    const input = root.querySelector("[name=keywords]");
    const merged = [...new Set([...input.value.split(",").map((s) => s.trim()).filter(Boolean), ...found])];
    input.value = merged.join(", ");
    toast(`${found.length} keywords from your CV match${r.gaps.length ? `; not in your CV: ${r.gaps.map((g) => g.jd_term).join(", ")}` : ""}. Save to keep them.`);
  }

  // -------------------------------------------------------------- CV summary
  // The application's own summary if it has one, else the master CV summary.
  const summaryCard = () => {
    const variant = top.variant || { title: master.profile.title, summary: master.profile.summary };
    const tailored = top.summary_tailored;
    const text = h("textarea", { rows: 5, dir: "auto" }, top.summary);
    const how = { pinned: "chosen for this application", closest: "closest to the job's title", default: "default (no title fits better)" }[top.how] || "";
    const variantSelect = h("select", {
      "aria-label": "Title variant", onchange: async (e) => {
        const r = await attempt(() => call("company.set_cv_headline", { company: id, headline_id: e.target.value }), "Title variant changed");
        if (r) { top = r; render(); toast("Regenerate the CV to apply it"); }
      },
    }, h("option", { value: "", selected: top.how !== "pinned" }, `Automatic${top.how !== "pinned" && top.variant ? ` (${top.variant.title})` : ""}`),
    top.variants.map((v) => h("option", { value: v.id, selected: top.how === "pinned" && top.variant?.id === v.id }, v.title + (v.default ? " · default" : ""))));
    const titleInput = h("input", { value: top.title, placeholder: variant.title || "Your title", dir: "auto" });
    const titleRow = h("div", { class: "stack-tight", style: "margin-bottom:12px" },
      h("div", { class: "row cv-title-row" }, h("b", {}, "Title variant"), variantSelect,
        h("span", { class: "small muted" }, how)),
      h("div", { class: "row" }, h("b", {}, "Title under your name"), h("span", { class: "spacer" }),
        h("span", { class: `pill ${top.title_tailored ? "applied" : "not-applied"}` },
          top.title_tailored ? "Tailored" : top.title_from === "job" ? "The job's title" : `From “${variant.title}”`)),
      h("div", { class: "row cv-title-row" }, titleInput,
        top.title_tailored && h("button", { class: "ghost small", onclick: () => saveTitle("", company.position ? "Back to the job's title" : "Back to the variant's title") },
          company.position ? `Use “${company.position}”` : "Variant's title"),
        h("button", { class: "small", onclick: () => saveTitle(titleInput.value === (company.position || variant.title) ? "" : titleInput.value, "Title saved for this application") }, "Save")));
    const checkBtn = h("button", {
      disabled: !info.llm_available || !company.job_description,
      title: !company.job_description ? "Add the job description first" : !info.llm_available ? "Needs OPENAI_API_KEY" : "",
      onclick: async () => {
        checkBtn.disabled = true;
        checkBtn.textContent = "Checking…";
        review = await attempt(() => call("cv.summary.review", { company: id, summary: text.value }));
        render();
      },
    }, "✨ Check relevance with AI");
    return h("div", { class: "card" },
      h("div", { class: "row" }, h("h2", { style: "margin:0" }, "CV summary"), h("span", { class: "spacer" }),
        h("span", { class: `pill ${tailored ? "applied" : "not-applied"}` }, tailored ? "Tailored for this application" : `From “${variant.title}”`)),
      h("p", { class: "small muted" }, "The top of this application's CV. Saving here changes this application only."),
      titleRow,
      text,
      h("div", { class: "row", style: "margin-top:8px" },
        checkBtn,
        h("span", { class: "spacer" }),
        tailored && h("button", { class: "ghost", onclick: () => saveSummary("", "Back to the variant's summary") }, "Variant's summary"),
        h("button", { class: "primary", onclick: () => saveSummary(text.value.trim() === (variant.summary || "").trim() ? "" : text.value, "Summary saved for this application") }, "Save for this application")),
      review && reviewPanel(review, text));
  };

  const saveTitle = async (value, msg) => {
    if (await attempt(() => call("company.set_cv_title", { company: id, title: value }), msg)) {
      await reload();
      top = await call("cv.headline.for_application", { company: id });
      render();
      toast("Regenerate the CV to apply it");
    }
  };

  const saveSummary = async (value, msg) => {
    if (await attempt(() => call("company.set_cv_summary", { company: id, summary: value }), msg)) {
      await reload();
      top = await call("cv.headline.for_application", { company: id });
      render();
      toast("Regenerate the CV to apply it");
    }
  };

  const VERDICT = { relevant: "offer", "partly relevant": "in-process", "not relevant": "rejected" };
  const reviewPanel = (r, text) => h("div", { class: "review stack-tight" },
    h("div", { class: "row" },
      h("span", { class: `pill ${VERDICT[r.verdict]}` }, `${r.verdict} · ${r.score}/100`),
      h("span", { class: "small muted" }, "for the summary as written above"),
      h("span", { class: "spacer" }), h("button", { class: "ghost small", onclick: () => { review = null; render(); } }, "Close")),
    r.strengths.length > 0 && h("div", {}, h("div", { class: "small muted" }, "Already fits"), chips(r.strengths, "ok")),
    r.missing_but_in_cv.length > 0 && h("div", {}, h("div", { class: "small muted" }, "The job wants it, your CV has it, the summary doesn't say it"),
      h("ul", { class: "small" }, r.missing_but_in_cv.map((m) => h("li", { dir: "auto" }, h("b", {}, m.requirement), m.evidence ? `: ${m.evidence}` : "")))),
    r.gaps.length > 0 && h("div", {}, h("div", { class: "small muted" }, "Not in your CV (don't claim it)"), chips(r.gaps, "bad")),
    r.warnings.map((w) => h("p", { class: "small", style: "color:var(--amber)" }, `⚠ ${w}`)),
    r.suggestion && h("div", {},
      h("div", { class: "small muted" }, "Suggested summary (only facts from your CV)"),
      h("blockquote", {}, r.suggestion),
      h("p", { class: "small muted" }, r.explanation),
      h("button", { onclick: () => { text.value = r.suggestion; text.focus(); toast("Suggestion copied above: edit it if needed, then save"); } }, "Use this suggestion")));

  // ------------------------------------------------- saved job description
  const jobDescription = () => h("div", { class: "card" },
    h("h2", {}, "Job description"),
    company.job_description_file
      ? h("div", { class: "stack-tight" },
        h("div", { class: "row" },
          h("a", { class: "btn", href: fileUrl(company.job_description_file), target: "_blank" }, "📄 Open saved copy"),
          h("span", { class: "small muted" }, `Saved ${formatDate(company.job_description_saved_at) || ""} in ${company.job_description_file}`)),
        h("p", { class: "small muted", style: "margin:0" }, "Kept even if the company removes the posting. Updated automatically when you change the description (older copies go to archive/)."))
      : h("p", { class: "muted" }, company.job_description ? "Not saved yet." : "Paste the job description in Details: a copy is saved in the company folder."),
    company.job_description && h("details", { style: "margin-top:8px" }, h("summary", { class: "small" }, "Read it here"),
      h("div", { class: "jd-text" }, company.job_description)));

  // ---------------------------------------------------------------------- map
  const map = () => (company.location || company.address) && h("div", { class: "card", style: "padding:0; overflow:hidden" },
    h("iframe", {
      class: "map", referrerpolicy: "no-referrer-when-downgrade", title: "Map",
      // the embedded map shows the address, or the city (Google picks a sensible zoom); the link below
      // searches company + city, which finds the office itself when Google knows it
      src: `https://www.google.com/maps?q=${encodeURIComponent(company.address || company.location)}&output=embed`,
    }),
    h("div", { class: "row", style: "padding:8px 12px" },
      h("span", { class: "small muted" }, company.address || company.location), h("span", { class: "spacer" }),
      h("a", { href: mapsUrl(company), target: "_blank", class: "small" }, "Open in Google Maps ↗")));

  // ---------------------------------------------------------------- network
  // People you know there (LinkedIn export, see services/linkedin.py): who could refer you, or introduce you.
  const networkCard = () => {
    if (!network) return null;
    const role = `the ${company.position || "open"} role at ${company.name}${company.job_url ? ` (${company.job_url})` : ""}`;
    const makeReferee = async (person) => {
      const r = await attempt(() => call("company.referral", { company: id, referee: person.name, asked: false }), `${person.name} is your referee here`);
      if (r) { Object.assign(company, r); render(); }
    };
    const shown = network.contacts.slice(0, 8);
    const person = (p) => h("div", { class: "contact-row stack-tight" },
      h("div", { class: "row" },
        h("a", { href: p.url, target: "_blank", rel: "noopener", dir: "auto" }, h("b", {}, p.name), " ↗"),
        p.recruiter && h("span", { class: "chip on" }, "Recruiting"),
        p.close_role && !p.recruiter && h("span", { class: "chip ok" }, "Close role"),
        company.referee === p.name && h("span", { class: "chip ok" }, "Your referee")),
      h("div", { class: "small muted", dir: "auto" }, [p.position, p.connected_on && `connected ${p.connected_on.slice(0, 4)}`].filter(Boolean).join(" · ")),
      h("div", { class: "row" },
        company.referee !== p.name && h("button", { class: "small", title: "Set as this application's referee: Today reminds you to ask, then asks after 24h if they answered", onclick: () => makeReferee(p) }, "Ask them"),
        h("a", { class: "btn small", href: chatHref(`Draft a short, warm LinkedIn message to ${p.name} (${p.position || "works"} at ${company.name}) asking if they'd refer me for ${role}. Say in one line why I fit, from my CV.`) }, "Draft message")));
    const links = h("div", { class: "row" },
      h("a", { class: "btn small", href: network.search.second_degree, target: "_blank", rel: "noopener", title: "People there one of your contacts knows: ask that contact to introduce you" }, "2nd-degree there ↗"),
      h("a", { class: "btn small", href: network.search.first_degree, target: "_blank", rel: "noopener", title: "Also finds contacts who joined since your last import" }, "1st-degree there ↗"),
      h("a", { class: "btn small", href: network.search.recruiters, target: "_blank", rel: "noopener" }, "Recruiters ↗"));
    return h("div", { class: "card" },
      h("h2", {}, "People you know there"),
      !network.imported
        ? h("p", { class: "small muted" }, "Import your LinkedIn contacts to see who you know here: ", h("a", { href: "#/profile" }, "Profile → Update my LinkedIn contacts"), ".")
        : network.contacts.length
          ? [h("p", { class: "small muted" }, `From your LinkedIn contacts (imported ${formatDate(network.contacts_imported_at.slice(0, 10))}). A referral multiplies your chances.`),
            h("div", { class: "stack-tight" }, shown.map(person)),
            network.contacts.length > shown.length && h("p", { class: "small muted" }, `+${network.contacts.length - shown.length} more: ask the assistant.`)]
          : h("p", { class: "small muted" }, "None of your LinkedIn contacts worked here at your last import. Someone you know may know someone:"),
      h("div", { style: "margin-top:10px" }, links));
  };

  // ------------------------------------------------------------ about the company
  // What the user saved from the company's website (Ezri extension → "Update … from this page"); used by prep.
  const aboutCard = () => {
    const info = company.info || {};
    const rows = [["What they do", info.summary], ["Products", info.products], ["Customers", info.customers],
      ["Size", info.size], ["Funding", info.funding], ["Founded", info.founded], ["Headquarters", info.headquarters],
      ["Values", info.values], ["Tech", info.tech], ["Recent news", info.news]]
      .filter(([, v]) => (Array.isArray(v) ? v.length : v));
    return h("div", { class: "card" },
      h("h2", {}, "About the company"),
      rows.length
        ? [h("dl", { class: "about-list" }, rows.map(([label, v]) => [h("dt", {}, label),
            h("dd", { dir: "auto" }, Array.isArray(v) ? (label === "Recent news" ? h("ul", {}, v.map((n) => h("li", {}, n))) : chips(v)) : v)])),
          h("p", { class: "small muted" }, `Saved ${info.updated_at ? formatDate(info.updated_at) : ""} from `,
            (info.sources || []).slice(0, 3).flatMap((u, i) => [i ? ", " : "",
              h("a", { href: u, target: "_blank", rel: "noopener" }, u.replace(/^https?:\/\/(www\.)?/, "").slice(0, 40))]),
            ". Interview prep uses it.")]
        : h("p", { class: "small muted" }, "Nothing yet. On the company's website, open the Ezri extension and tap ",
          h("b", {}, `Update ${company.name} from this page`), ": what they do, size, funding, values… Interview prep uses it."));
  };

  // ------------------------------------------------------------ match score
  // How much of the job's requirements the latest CV covers; computed when a CV is generated.
  const matchCard = () => {
    const doc = company.documents.find((d) => d.kind === "cv" && d.docx);
    if (!doc || !company.job_description) return null;
    const rescore = (useAi) => async (e) => {
      e.target.disabled = true;
      e.target.textContent = "Checking…";
      const r = await attempt(() => call("cv.match_score", { company: id, use_ai: useAi }));
      if (r) Object.assign(company, await call("company.get", { id }));
      render();
    };
    const m = doc.match;
    return h("div", { class: "card" },
      h("div", { class: "row" }, h("h2", { style: "margin:0" }, "CV match"), h("span", { class: "spacer" }),
        h("span", { class: "small muted" }, `CV of ${formatDate(doc.created_at.slice(0, 10))}`)),
      h("p", { class: "small muted" }, "How much of the job's requirements your latest CV covers, as written in the Word file. Required ones count double."),
      m ? matchPanel(m) : h("p", { class: "muted" }, "Not scored yet."),
      h("div", { class: "row", style: "margin-top:8px" },
        h("button", { class: "small", onclick: rescore(false) }, m ? "Check again" : "Score this CV"),
        info.llm_available && !m?.ai_used && h("button", { class: "small", title: "Reads the job's requirements with AI: more complete (one AI call, then kept)", onclick: rescore(true) }, "✨ Read requirements with AI"),
        h("span", { class: "spacer" }),
        h("a", { class: "btn small", href: `#/cv?company=${id}` }, "Regenerate CV")));
  };

  // -------------------------------------------------------------- documents
  const documents = () => h("div", { class: "card" },
    h("h2", {}, "Generated CVs"),
    company.documents.length
      ? company.documents.map((d) => h("div", { class: "row", style: "padding:6px 0; border-top:1px solid var(--border)" },
        h("span", { class: "small muted" }, d.created_at.replace("T", " ")),
        h("span", { class: "spacer" }),
        d.match && h("span", { class: "chip", title: "Match score when it was last checked" }, `${d.match.score}%`),
        d.docx && h("a", { class: "btn", href: fileUrl(d.docx) }, "Word"),
        d.pdf && h("a", { class: "btn", href: fileUrl(d.pdf), target: "_blank" }, "PDF"),
        d.pdf && sendPdfButton(fileUrl(d.pdf))))
      : h("p", { class: "muted" }, "No CV generated yet."));

  // --------------------------------------------------------- interview prep
  // The prep lives on its own page (#/company/<id>/prep); here, how ready the user is, interview by interview.
  const prepSummary = () => {
    const today = new Date().toISOString().slice(0, 10);
    const next = interviews.find((s) => s.state === "planned" && (!s.date || s.date.slice(0, 10) >= today)) || interviews.find((s) => s.state !== "done");
    const shared = (prep?.run || prep)?.status === "running" ? "preparing…" : prep?.status === "done" ? "ready" : "not prepared yet";
    const cls = { ready: "ok", close: "warn", not_yet: "bad" };
    const row = (s) => h("a", { class: "prep-row", href: `#/company/${id}/prep/${s.step}` },
      h("span", { dir: "auto" }, s.step === next?.step ? h("b", {}, s.name) : s.name),
      h("span", { class: "small muted" }, s.date ? formatDate(s.date.slice(0, 10)) : ""),
      h("span", { class: "spacer" }),
      s.state === "done" ? h("span", { class: "chip" }, "done")
        : s.running ? h("span", { class: "chip" }, "preparing…")
          : s.readiness ? h("span", { class: `chip ${cls[s.readiness.level] || ""}`, title: `${s.readiness.reviewed} / ${s.readiness.total} cards answered` +
            (s.readiness.carried ? `, ${s.readiness.carried} carried over from other decks` : "") }, `ready ${s.readiness.score}%`)
            : s.prep === "done" ? h("span", { class: "chip ok" }, "prepared") : h("span", { class: "chip unknown" }, "not prepared"));
    return h("div", { class: "card stack-tight" },
      h("div", { class: "row" }, h("h2", { style: "margin:0" }, "Interview prep"), h("span", { class: "spacer" }),
        h("a", { class: "btn primary", href: `#/company/${id}/prep` }, "Open prep →")),
      h("a", { class: "prep-row", href: `#/company/${id}/prep/company` }, h("span", {}, "Company & role"),
        h("span", { class: "small muted" }, "research, what the job needs, exercises"), h("span", { class: "spacer" }),
        h("span", { class: `chip${shared === "ready" ? " ok" : shared === "not prepared yet" ? " unknown" : ""}` }, shared)),
      interviews.length ? interviews.map(row)
        : h("p", { class: "small muted", style: "margin:0" }, "No interview in the process yet: add a step (e.g. “Phone screen”, “Technical interview”) above."));
  };

  const reload = async () => Object.assign(company, await call("company.get", { id }));

  function render() {
    mount(root, header(),
      h("div", { class: "stack" },
        process(),
        prepSummary(),
        recordings,
        h("div", { class: "grid cols-main" },
          h("div", { class: "stack" }, summaryCard(), details()),
          h("div", { class: "stack" }, followUp(), networkCard(), aboutCard(), matchCard(), jobDescription(), documents(), map()))));
  }
  render();
}
