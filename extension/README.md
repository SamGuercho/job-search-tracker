# Ezri for Chrome and Edge

A side panel on the page you are on:

- **Already tracked?** The icon shows a mark on a job you track (✓ applied, ▶ in process, ★ offer, ✕ closed, • not
  applied yet) or on a page of a company you applied to. The panel shows its status, next step, latest CV.
- **Match score:** how much of the job your master CV covers, before any CV is made: what is covered, what your CV
  says with other words (an ATS may miss it: a variant of a bullet fixes it), and the gaps.
- **Improve your CV for this job** (under the match score): tick the requirements that are true for you (the ones
  your CV says with other words are ticked already, tick a gap if you do have it). Ezri finds the achievement where
  each fits and rewords it around the job's word; pick the wording you like, it's saved to your master CV. What no
  achievement says yet: *Tell the assistant what you did* opens Ezri's assistant with the message ready.
- **Update <company> info from this page:** on a company you track (its website, an article, its job page), Ezri
  reads what the page says (what they do, products, customers, size, funding, values, tech, news); tick what to
  save. It shows on the application page (*About the company*) and interview prep uses it.
- **Fill this form** (on an application form, Greenhouse, Lever, Ashby, Workable… or a company's own): your name,
  email, phone and links, the CV made for this job attached, and drafts for the form's open questions ("Why do you
  want to work here?", a cover letter) written from your CV, the job and what you saved about the company. What
  only you can say (visa, references, dropdowns) is listed for you. **Ezri never submits**: you review, then press
  the site's own button.
- **Mark applications Applied when sent** (switch at the bottom of the panel; Chrome asks once for the job sites):
  when a job site shows "thank you for applying", that application is marked Applied, with *Undo* in the panel.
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
`form.js` (reads and fills application forms, never submits), `applied.js` (the "thank you" page watcher,
only on the sites you allowed), `background.js` (the mark on the icon, applications sent), `api.js` (calls
`POST /api/actions/<name>` on your server).
Server side: the `browser.lookup`, `browser.match`, `browser.add_job`, `browser.company_facts`, `browser.answers` and
`browser.applied` actions
(`jobtracker/services/browser.py`), which the assistant and MCP clients don't see; then the app's own
`cv.keywords.place`, `cv.variant.add` and `company.set_info`.
