// Opens the side panel on the icon, marks the icon on pages you already track ("job": this posting, "company": a
// page of that company's own site), and, if you turned it on, marks an application Applied when a job site says it
// was sent (applied.js). Only page addresses go to your Ezri server, and only once you've set that server up.
import { call, originPattern, server } from "./api.js";

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

const BADGE = {  // status -> short text and colour on the icon
  "Not applied": ["•", "#6b6688"], Applied: ["✓", "#4934c9"], "In process": ["▶", "#b26a00"],
  Offer: ["★", "#1f8a4c"], Rejected: ["✕", "#c4332f"],
};
const RECENT_MS = 3 * 3600_000;  // a "thank you" page within 3 hours of a tracked job in the same tab is that job's

async function canReachServer() {
  const base = await server();
  return Boolean(base) && chrome.permissions.contains({ origins: [originPattern(base)] });
}

async function badge(tabId, app) {
  if (!app) return chrome.action.setBadgeText({ tabId, text: "" });
  const [text, color] = BADGE[app.status] || ["•", "#6b6688"];
  await chrome.action.setBadgeText({ tabId, text });
  await chrome.action.setBadgeBackgroundColor({ tabId, color });
  await chrome.action.setTitle({ tabId, title: `Ezri · ${app.name}: ${app.stage || app.status}` });
}

async function mark(tabId, url) {
  if (!/^https?:/.test(url || "") || !(await canReachServer())) return;
  let found;
  try {
    found = await call("browser.lookup", { url });
  } catch {
    return;  // server off: no badge, nothing to say
  }
  if (found.job[0]) {  // remembered for this tab: its apply / thank-you pages may live on another site
    const { recent = {} } = await chrome.storage.session.get("recent");
    recent[tabId] = { id: found.job[0].id, name: found.job[0].name, at: Date.now() };
    await chrome.storage.session.set({ recent });
  }
  await badge(tabId, found.job[0] || found.company[0]);
}

// -------------------------------------------------- applications sent
async function onApplied(tabId, url) {
  if (!(await canReachServer())) return;
  const { recent = {}, applied = {} } = await chrome.storage.session.get(["recent", "applied"]);
  const before = recent[tabId] && Date.now() - recent[tabId].at < RECENT_MS ? recent[tabId].id : "";
  let r;
  try {
    r = await call("browser.applied", { url, company: before });
  } catch {
    return;
  }
  if (!r.application) return;
  applied[tabId] = { ...r, url, at: Date.now() };
  await chrome.storage.session.set({ applied });
  await badge(tabId, r.application);
  chrome.runtime.sendMessage({ type: "applied-event", tabId }).catch(() => {});  // the panel, if open
}

/** The sites where applied.js runs: the job sites you allowed, plus sites where you filled a form with Ezri. */
export async function syncWatch() {
  await chrome.scripting.unregisterContentScripts({ ids: ["ezri-applied"] }).catch(() => {});
  const { watch } = await chrome.storage.local.get("watch");
  if (!watch?.on) return;
  const granted = [];
  for (const pattern of watch.patterns || []) {
    if (await chrome.permissions.contains({ origins: [pattern] })) granted.push(pattern);
  }
  if (!granted.length) return;
  await chrome.scripting.registerContentScripts([{
    id: "ezri-applied", matches: granted, js: ["applied.js"], runAt: "document_idle", allFrames: true, persistAcrossSessions: true,
  }]).catch(() => {});
}

chrome.runtime.onInstalled.addListener(() => syncWatch());
chrome.runtime.onStartup.addListener(() => syncWatch());
chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  if (change.url || change.status === "complete") mark(tabId, tab.url);
});
chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (tab) mark(tabId, tab.url);
});
chrome.tabs.onRemoved.addListener(async (tabId) => {
  const { recent = {}, applied = {} } = await chrome.storage.session.get(["recent", "applied"]);
  delete recent[tabId];
  delete applied[tabId];
  await chrome.storage.session.set({ recent, applied });
});
chrome.runtime.onMessage.addListener((message, sender) => {
  if (message?.type === "remark" && message.tabId) mark(message.tabId, message.url);  // the panel changed something
  if (message?.type === "sync-watch") syncWatch();
  if (message?.type === "applied" && sender.tab?.id) onApplied(sender.tab.id, message.url);  // from applied.js
});
