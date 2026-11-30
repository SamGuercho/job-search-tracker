// Reads the page you are on, in your browser (your logins, LinkedIn included). Runs inside the page through
// chrome.scripting, so it must stay self-contained: no imports, no outside variables.
// Same reading as the app's "Send to Ezri" bookmark (web/js/views/clip.js).

export function readPage() {
  const ld = [...document.querySelectorAll('script[type="application/ld+json"]')]
    .map((s) => { try { return JSON.parse(s.textContent); } catch { return null; } });
  const all = ld.flatMap((d) => (Array.isArray(d) ? d : (d && d["@graph"]) || [d])).filter(Boolean);
  const job = all.find((d) => [].concat(d["@type"]).includes("JobPosting"));
  const div = document.createElement("div");
  div.innerHTML = job && job.description ? String(job.description) : "";
  let text = (div.innerText || div.textContent || document.body.innerText || "").replace(/\n{3,}/g, "\n\n");
  if (!div.textContent && /(^|\.)linkedin\.com$/.test(location.hostname)) {  // the job, not the list around it
    const a = text.search(/\nAbout the job\n/), e = text.search(/\nAbout the company\n/);
    if (a >= 0) text = text.slice(Math.max(0, a - 3000), e > a ? e : undefined);
  }
  const org = job && job.hiringOrganization;
  const place = job && [].concat(job.jobLocation || [])[0];
  const address = place && place.address;
  const name = (x) => (x && typeof x === "object" ? x.name : x) || "";
  const pick = (sel) => document.querySelector(sel)?.innerText?.trim() || "";
  const linkedin = /(^|\.)linkedin\.com$/.test(location.hostname);
  return {
    url: location.href,
    title: document.title,
    text: text.slice(0, 15000),
    jobPosting: Boolean(job) || /\b(apply|responsibilities|requirements|qualifications)\b/i.test(text.slice(0, 6000)),
    company: name(org) || (linkedin ? pick(".job-details-jobs-unified-top-card__company-name") : ""),
    position: (job && job.title) || (linkedin ? pick(".job-details-jobs-unified-top-card__job-title") : ""),
    location: (address && [name(address.addressLocality), name(address.addressCountry)].filter(Boolean).join(", ")) || "",
  };
}
