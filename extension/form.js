// Reads and fills a job application form, inside the page (each frame: Greenhouse and others embed theirs).
// Runs through chrome.scripting, so each function stays self-contained: no imports, no outside variables.
// It never submits anything: the user reviews the form and presses the site's own button.

/** The form's fields: [{key, kind, label, type, required, filled}] — `kind` is what Ezri recognised. */
export function scanForm() {
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return (r.width > 0 && r.height > 0 && style.visibility !== "hidden" && style.display !== "none") || el.type === "file";
  };
  const text = (el) => (el ? el.innerText || el.textContent || "" : "").replace(/\s+/g, " ").trim();
  const labelOf = (el) => {
    const byFor = el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
    const wrap = el.closest("label");
    const aria = el.getAttribute("aria-label") || (el.getAttribute("aria-labelledby") || "").split(/\s+/)
      .map((id) => text(document.getElementById(id))).join(" ");
    const group = el.closest("fieldset")?.querySelector("legend");
    let near = "";
    for (let p = el.parentElement, i = 0; p && i < 3 && !near; p = p.parentElement, i++) {
      const l = p.querySelector("label, .label, [class*='label'], [class*='question']");
      if (l && !l.contains(el)) near = text(l);
    }
    return (text(byFor) || text(wrap) || aria || near || text(group) || el.placeholder || el.name || "").slice(0, 300);
  };
  const KINDS = [  // first match wins: [kind, pattern on label / name / autocomplete]
    ["first_name", /first.?name|given.?name|pr[ée]nom|fname/i], ["last_name", /last.?name|family.?name|surname|nom de famille|lname/i],
    ["name", /^(full.?)?name\b|your name|nom complet|^nom$/i], ["email", /e-?mail/i], ["phone", /phone|mobile|t[ée]l[ée]phone/i],
    ["linkedin", /linkedin/i], ["github", /github/i], ["website", /website|portfolio|personal (site|url)|site web/i],
    ["location", /^(current )?(location|city)\b|where are you (based|located)|ville|localisation/i],
    ["cv", /resume|r[ée]sum[ée]|\bcv\b|curriculum/i], ["cover_letter", /cover.?letter|lettre de motivation/i],
  ];
  const fields = [];
  let n = 0;
  for (const el of document.querySelectorAll("input, textarea, select")) {
    const type = (el.type || el.tagName).toLowerCase();
    if (["hidden", "submit", "button", "image", "reset", "search", "password"].includes(type) || el.disabled || !visible(el)) continue;
    const rawLabel = labelOf(el);
    const label = rawLabel.replace(/\s*\*\s*$/, "");  // "Email *": the star says required
    const hint = `${label} ${el.name || ""} ${el.id || ""} ${el.autocomplete || ""}`;
    let kind = (KINDS.find(([, re]) => re.test(label) || re.test(`${el.name || ""} ${el.id || ""} ${el.autocomplete || ""}`)) || [""])[0];
    if (type === "file") kind = /cover/i.test(hint) ? "cover_letter_file" : "cv";
    else if (kind === "cv" || kind === "cover_letter_file") kind = type === "textarea" ? "question" : "";
    else if (type === "email") kind = "email";
    else if (type === "tel") kind = "phone";
    if (!kind && (type === "textarea" || (type === "text" && label.length > 25))) kind = "question";
    if (type === "checkbox" || type === "radio" || el.tagName === "SELECT") kind = "choice";  // left for the user
    const key = `ezri-${Date.now().toString(36)}-${n++}`;
    el.setAttribute("data-ezri", key);
    fields.push({ key, kind, label, type, required: el.required || /\*\s*$/.test(rawLabel), filled: type === "file" ? el.files?.length > 0 : Boolean(el.value) });
  }
  // the same radio group once
  const seen = new Set();
  return fields.filter((f) => f.kind !== "choice" || !seen.has(f.label) && seen.add(f.label));
}

/** Fills fields by key: values {key: text}; file {key, name, base64, type} for a CV upload. Never submits. */
export function fillForm(values, file) {
  const done = [];
  const set = (el, value) => {  // through the native setter, so React / Vue forms see the change
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  };
  for (const [key, value] of Object.entries(values || {})) {
    const el = document.querySelector(`[data-ezri="${key}"]`);
    if (el && value) { set(el, value); done.push(key); }
  }
  if (file) {
    const el = document.querySelector(`[data-ezri="${file.key}"]`);
    if (el) {
      const bytes = Uint8Array.from(atob(file.base64), (c) => c.charCodeAt(0));
      const transfer = new DataTransfer();
      transfer.items.add(new File([bytes], file.name, { type: file.type || "application/pdf" }));
      el.files = transfer.files;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      if (el.files.length) done.push(file.key);
    }
  }
  return done;
}
