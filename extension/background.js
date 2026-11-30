// Opens the side panel on the icon, and marks the icon on pages you already track ("job": this posting,
// "company": a page of that company's own site). Only the page's address goes to your Ezri server, and only
// once you've set that server up.
import { call, originPattern, server } from "./api.js";

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

const BADGE = {  // status -> short text and colour on the icon
  "Not applied": ["•", "#6b6688"], Applied: ["✓", "#4934c9"], "In process": ["▶", "#b26a00"],
  Offer: ["★", "#1f8a4c"], Rejected: ["✕", "#c4332f"],
};

async function canReachServer() {
  const base = await server();
  return Boolean(base) && chrome.permissions.contains({ origins: [originPattern(base)] });
}

async function mark(tabId, url) {
  if (!/^https?:/.test(url || "") || !(await canReachServer())) return;
  let found;
  try {
    found = await call("browser.lookup", { url });
  } catch {
    return;  // server off: no badge, nothing to say
  }
  const app = found.job[0] || found.company[0];
  if (!app) return chrome.action.setBadgeText({ tabId, text: "" });
  const [text, color] = BADGE[app.status] || ["•", "#6b6688"];
  await chrome.action.setBadgeText({ tabId, text });
  await chrome.action.setBadgeBackgroundColor({ tabId, color });
  await chrome.action.setTitle({ tabId, title: `Ezri · ${app.name}: ${app.stage || app.status}` });
}

chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  if (change.url || change.status === "complete") mark(tabId, tab.url);
});
chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (tab) mark(tabId, tab.url);
});
chrome.runtime.onMessage.addListener((message) => {  // the panel changed something: mark the tab again
  if (message?.type === "remark" && message.tabId) mark(message.tabId, message.url);
});
