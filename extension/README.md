# Ezri for Chrome and Edge

A side panel on the page you are on:

- **Already tracked?** The icon shows a mark on a job you track (✓ applied, ▶ in process, ★ offer, ✕ closed, • not
  applied yet) or on a page of a company you applied to. The panel shows its status, next step, latest CV.
- **Match score:** how much of the job your master CV covers, before any CV is made: what is covered, what your CV
  says with other words (an ATS may miss it: a variant of a bullet fixes it), and the gaps.
- **Add & make my CV:** creates the application from the page (company, position, location, work model, salary,
  main qualities, the job description and its link), matches it and builds your one-page CV, like the assistant.
  Then **Download CV**: ready to apply. If Ezri suggests a summary written for the job, *Use it & remake the CV*.

Pages are read in your own browser (your logins: LinkedIn works), only when you ask, and only the text goes to
your own Ezri server. Nothing is marked as applied: do it in Ezri once you have sent the application.

## Install (developer mode, no store)

1. Chrome: open `chrome://extensions` (Edge: `edge://extensions`) and turn on **Developer mode**.
2. **Load unpacked** → choose this `extension` folder.
3. Pin Ezri (puzzle icon → pin), click it: the side panel opens.
4. Enter your Ezri address: your Tailscale address (`https://<pc>.<tailnet>.ts.net`, Tailscale on) or
   `http://127.0.0.1:8000` when Ezri runs on this computer. Allow the permission Chrome asks for.
5. On a job page, click **Read this page** (once per site, Chrome asks to allow it), then *Match score* or
   *Add & make my CV*.

After `git pull`, click the ↻ on Ezri's card in `chrome://extensions` to load the new version.

With Tailscale users on, the extension acts as the Tailscale login of the computer it runs on, like the app.
With a password (no Tailscale), sign in to Ezri in a tab first.

## Permissions

`sidePanel`, `storage` (your Ezri address), `tabs` (the page's address, for the mark on the icon), `scripting`
(reads a page when you ask), `downloads` (the CV). Sites: your Ezri address, and each site you choose to read,
asked the first time. Nothing else.

## How it works

Plain JavaScript, no build step: `panel.html/js/css` (the side panel), `page.js` (reads the page: the job data
embedded for search engines, else its text; same reading as the app's "Send to Ezri" bookmark),
`background.js` (the mark on the icon), `api.js` (calls `POST /api/actions/<name>` on your server).
Server side: the `browser.lookup`, `browser.match` and `browser.add_job` actions
(`jobtracker/services/browser.py`), which the assistant and MCP clients don't see.
