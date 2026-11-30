// The extension's link to your Ezri server: the same named actions as the app (POST /api/actions/<name>).
// The address is yours (your Tailscale address, or http://127.0.0.1:8000): nothing goes anywhere else.

export async function server() {
  return (await chrome.storage.local.get("server")).server || "";
}

/** "https://pc.tailnet.ts.net/" or "127.0.0.1:8000" -> "https://pc.tailnet.ts.net" / "http://127.0.0.1:8000" */
export function normalize(address) {
  let a = address.trim().replace(/\/+$/, "");
  if (!a) return "";
  if (!/^https?:\/\//i.test(a)) a = `${/^(localhost|127\.|\[::1\])/.test(a) ? "http" : "https"}://${a}`;
  try { return new URL(a).origin; } catch { return ""; }
}

export const originPattern = (origin) => `${origin}/*`;

export async function call(action, payload = {}) {
  const base = await server();
  if (!base) throw new Error("Set your Ezri address first.");
  let res;
  try {
    res = await fetch(`${base}/api/actions/${action}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload), credentials: "include",
    });
  } catch {
    throw new Error("Ezri can't be reached. Is the server on (and Tailscale connected)?");
  }
  const body = await res.json().catch(() => ({}));
  if (res.status === 401) throw new Error("Sign in to Ezri in a tab first, then try again.");
  if (!res.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw new Error(detail || `${action} failed (${res.status})`);
  }
  return body.result;
}

export async function fileUrl(path) {
  return `${await server()}/files/${path.split("/").map(encodeURIComponent).join("/")}`;
}

export async function appUrl(hash = "") {
  return `${await server()}/${hash ? `#${hash}` : ""}`;
}

// Job application sites where "Mark applications as sent" watches for the "thank you for applying" page
// (asked once when you turn it on; any site where you fill a form with Ezri is added).
export const JOB_SITES = [
  "https://*.greenhouse.io/*", "https://jobs.lever.co/*", "https://jobs.eu.lever.co/*", "https://jobs.ashbyhq.com/*",
  "https://*.myworkdayjobs.com/*", "https://*.smartrecruiters.com/*", "https://*.workable.com/*",
  "https://*.teamtailor.com/*", "https://*.recruitee.com/*", "https://*.bamboohr.com/*", "https://*.personio.de/*",
  "https://*.personio.com/*", "https://*.breezy.hr/*", "https://*.jobvite.com/*", "https://*.welcomekit.co/*",
  "https://www.welcometothejungle.com/*", "https://www.linkedin.com/*",
];
