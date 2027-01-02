# Ezri

<img src="web/logo.png" alt="Ezri" width="120">

**Ezri is a job search coach that learns from your data.** The more you tell it about your experience, the better it
tailors each CV. Applying through it raises your chances, and it plans your training before every interview.

[![CI](https://github.com/SamGuercho/job-search-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/SamGuercho/job-search-tracker/actions/workflows/ci.yml) [![License: All rights reserved](https://img.shields.io/badge/license-all%20rights%20reserved-lightgrey.svg)](LICENSE)

*Screenshots show fictional example data.*

A job search is three jobs at once: selling your experience, applying well, and preparing for interviews. Most
tools help with one of them. Ezri connects all three around one record of your career.

### 1. Train your CV with data
Write your career down once as **achievements**: one fact each, in several wordings. The more you share, the more
Ezri has to work with. For every job it matches the posting's requirements to the words **actually in your CV**,
builds a **one-page CV tailored to that job** (Word + PDF), gives it a **match score** and lists the gaps. It
never invents a fact or a number. Over time it learns which keywords the jobs you target ask for, and how often the
wider market asks for them.

<img src="docs/screenshots/cv-builder.png" alt="CV builder: the job's requirements matched to the achievements in your CV" width="800">


### 2. Apply to improve your chances
Add a job in one tap from any job page (browser extension, bookmark or phone share). You get your match score, a
tailored CV and **the people you know there** (from your LinkedIn export), since a referral beats a cold application.
Ezri then follows each application through its process: follow-ups due, news read from your email (read-only),
interviews in your calendar, and analytics on where your applications stop.

<img src="docs/screenshots/follow-up.png" alt="Follow-up: every application, its current step and the follow-ups due" width="800">


### 3. Train before interviews, on a schedule
For each interview Ezri researches the company and writes a **prep pack**: likely process, topics, exercises with
rubrics, and questions to ask. It then **schedules your training** in your study hours, before the interview date: a
session to learn each topic, then spaced checks on what you missed. You practise with the assistant, which grades
your answers. Your behavioural stories are kept in STAR form, and recorded interviews come back as a graded debrief.

<img src="docs/screenshots/today.png" alt="Today: the next interview, how ready you are, study sessions and follow-ups" width="800">


### Why it's built this way
- **Grounded, not generated:** CVs are built from your own record, and AI rewordings never add a fact or a number.
  Any AI text that would add to your CV waits for your approval.
- **Your data stays yours:** it runs on your computer or your home server, in plain files. AI features are optional
  and only send the text they need.
- **One engine, every interface:** each feature is one typed action, exposed as the web app, a CLI, the in-app
  assistant's tools and an **MCP server** (use it from Claude, Cursor or Codex).
- **Measured:** every assistant turn is traced. Flagged turns become eval cases, and prompts are fixed against those
  cases. A small local model is being distilled for CV drafting ([`distill/`](distill/README.md)).

---

## Contents
1. [Quick start](#quick-start)
2. [First steps](#first-steps)
3. [Train your CV with data](#1-train-your-cv-with-data-1)
4. [Apply to improve your chances](#2-apply-to-improve-your-chances-1)
5. [Train before interviews](#3-train-before-interviews)
6. [The assistant](#the-assistant)
7. [Use it from Cursor / Claude (MCP)](#use-it-from-cursor--claude-mcp)
8. [Your data and privacy](#your-data-and-privacy)
9. [Configuration](#configuration)
10. [Troubleshooting](#troubleshooting)
11. [For developers](#for-developers)

---

## Quick start

**You need**
- **Python 3.11+** (`python3 --version`). macOS: `brew install python` or python.org. Windows: python.org.
- **For PDF export** (optional but recommended), one of:
  - **LibreOffice** (free, recommended): `brew install --cask libreoffice` on macOS, or libreoffice.org.
  - **Microsoft Word** (macOS/Windows). The first export asks permission to control Word: accept it.
  Without either, you still get the Word file; the one-page fit is then estimated.
- **For AI features** (optional): an OpenAI API key — see [Configuration](#configuration).

**Install and run (macOS / Linux)**
```bash
git clone <this repository's URL> job-search-tracker
cd job-search-tracker
./run.sh
```
Open **http://127.0.0.1:8000**. The first run creates a virtual environment, installs the dependencies
and creates your `.env` file. Stop the app with `Ctrl+C`; run `./run.sh` again to restart it.

**Windows** (PowerShell)
```powershell
git clone <this repository's URL> job-search-tracker
cd job-search-tracker
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python -m jobtracker serve --port 8000
```

**Or with Docker** (nothing else to install: LibreOffice and the CV font are in the image)
```bash
git clone <this repository's URL> job-search-tracker
cd job-search-tracker
cp .env.example .env        # optional: OpenAI key, password…
docker compose up --build
```
Open **http://127.0.0.1:8000**. Data stays in `./data` (shared with `./run.sh`), CVs go to `./output`
(or `HOST_OUTPUT_DIR` in `.env`). Linux hosts: the container runs as user id 10001, so give it write access
to `./data` and `./output` (e.g. `sudo chown -R 10001 data output`).

**Updating:** `git pull`, then `./run.sh` (new dependencies are installed automatically) or
`docker compose up --build`.

**Language:** *Profile → Language* sets the language the AI writes to you in (English, French, Hebrew): debriefs, flow
maps, preps, feedback, email summaries, the assistant, even when the interview or the email was in another language.
Preps can have their own, and one debrief can be written in another. What you send to others (CVs, thank-you emails)
stays in their language. The app's own menus are in English.

**On your phone:** the app is installable (home-screen icon, full screen), and reachable from anywhere through
[Tailscale](https://tailscale.com) (free private network between your devices, with https):
- **Always on (recommended): a home server.** Run it on a computer that stays on at home, with Docker and
  automatic updates: step-by-step guide in [`deploy/home-server/`](deploy/home-server/README.md) (Windows).
- **From your laptop**, while it's awake: set `JOBTRACKER_PASSWORD` in `.env`, run `./run.sh --tailscale`, and
  open the printed `https://….ts.net` address on your phone.
- **Friends** can use your home server with their own separate data: share the PC with them in Tailscale,
  nothing else to set up. See [Share with friends](deploy/home-server/README.md#11-share-with-friends).

Then *Install app* (Chrome on Android) or *Add to Home Screen* (Safari on iPhone).

---

## First steps

The app starts with **example data** (a fictional "Your Name" CV and two sample applications) so the
pages aren't empty. Replace it with yours:

1. **Your CV** → *Master CV* tab.
   - With an OpenAI key: **Import from CV file** (.docx / .pdf), review the result, choose *Replace*.
   - Without: fill in Profile, then add your experiences and their bullet points by hand.
   - Fill **Position (shown under your name)** and your **LinkedIn URL**.
2. **Delete the two sample applications** (open each from *Follow-up* → *Delete*).
3. **Choose where CVs are saved** (default: the `output/` folder of the app): set `JOBTRACKER_OUTPUT_DIR`
   in `.env`, e.g. a folder in iCloud Drive or Dropbox, then restart.
4. **Optional:** add your `OPENAI_API_KEY` in `.env` and restart to enable the assistant and AI features.

Then add your first application with **+ Add company** (paste the job description) or ask the assistant
"*Add this job and make my CV: <link or text>*".

---

## 1. Train your CV with data

### Master CV
Your whole career, as **achievements** (one fact each) with keywords. An achievement can have several
**wordings** (same facts, different keywords); a CV uses at most one wording per achievement, so nothing
is repeated. Keywords only count when they are written in the text (✓/✗ shown live).
**✨ Draft wordings with AI** proposes rewordings that never add facts or numbers; nothing is saved until
you click *Keep*. **+ Include keyword** (here, and on every bullet of the CV builder's preview) asks which keyword
you want and writes a wording of that achievement with it. **📄 Create general CV** makes a CV for no job in particular (headhunters, networking),
saved in a `Master CV` folder. Also: education, skills, languages, synonyms, extra keywords to watch.

### CV builder (a CV for one job)
Pick the application or paste the job description → **Find matching keywords**: each requirement of the
ad is matched to the words **actually written in your CV** (same word, synonym, or AI), with the
requirements your CV doesn't cover listed as gaps. The preview shows which achievements are used and why;
**Create CV** writes `<Company>/<First>-<Last>-<Position>-<Company>.docx` and `.pdf` (first and last name from your profile). Every achievement is used, each in its wording
that best fits the job, so a short job description still gets a full CV; only when it exceeds one page are
bullets cut, those matching no keyword first, then those repeating covered keywords.

Each generated CV gets a **match score**: the share of the job's requirements written in the Word file
(required ones count double), next to the most your master CV could reach. The application page lists the
requirements in this CV, those cut to fit one page, and those your CV doesn't have. **Check again** after
editing the file or the job description.

### Keyword trends
Every week Ezri stores a snapshot of **what you apply to**: your applications by role family (data science,
sales, nursing…, read from the position's title) and the keywords those jobs asked for. It also stores **how often the
market asks for your keywords**: it reads the public boards of about 160 companies on Greenhouse, Lever and Ashby (plus
the boards it learned from your job links), one request per second, and counts the postings that mention each of your
keywords, overall and per role family. No AI is used, so it costs nothing.

Big job sites (LinkedIn, Indeed) don't give access to their postings and forbid scraping them, and the "skills on the
rise" lists they publish are yearly reports. Company boards are public JSON, so Ezri reads those.

There is no page for this yet: the data builds up so that later features can show your interests over time, the
skills that are rising in the roles you target, and the gaps worth learning. Ask the assistant (`trends.history`), or
turn it off with `JOBTRACKER_TRENDS=0`.

---

## 2. Apply to improve your chances

### Adding a job from a link
Ezri reads job links through the job boards' official public APIs when it can (Greenhouse, Lever, Ashby,
SmartRecruiters, including Greenhouse jobs shown on a company's own site once Ezri knows its account), else
the page itself (the job data embedded for search engines, or its text). It never pretends to be a browser:
sites that refuse robots or need a login (LinkedIn) are sent from your own browser instead:
- **computer:** 🔔 → drag **➕ Send to Ezri** to your bookmarks bar, then click it on any job page;
- **Android:** select the job's text (or share its link) → *Share* → *Ezri*; **iPhone:** paste the text in the
  assistant.
- **Chrome / Edge extension** (`extension/`): a side panel on any job page shows whether you track it, your match
  score (and fixes for what your CV says with other words), *Add & make my CV* then *Download CV*, *Fill this form*
  (never submitted), applications marked Applied when sent, and on a company's site *Update its info*. See
  [extension/README.md](extension/README.md).
The bookmark and *Share → Ezri* open *Add this job?*: whether you already track it, your **match score**, then **Add & make my CV**
and **Send** the CV (the phone's share sheet) or open it. A link alone is read there once you tap *Read the job*.
Nothing happens until you tap. A link to the assistant coming from
outside the app only pre-fills the message: it is never sent by itself.

### Today
The app opens on **Today**: your next interviews (time, place or call link, prep ready or not, your practice
score, 📅), what is waiting for you (a recording to finish, a prep being written), follow-ups due (one tap to log
them), what came back (preps, debriefs), and what to review.

### Follow-up (home page)
One row per application: status and current step, days since the last update (by you or them), location
(📍 opens Google Maps) and work model, salary, source, keywords, main qualities, contact, referee,
seniority. Sort by any column, search (including keywords), filter by status or work model, choose the
visible columns (**Columns**), and log a follow-up in one click. The chat bar sends a request to the assistant.
**Board** shows a column per status: drag a card (or use its **⋯**) to move it; this marks that application's own
steps, so moving to *In process* asks which step happened, and moving back asks before turning steps off.

### Application page
- **Process graph** — default steps *Applied → Response received → First HR interview → Reference check*,
  plus a red **Rejected / Closed** node every step can lead to. Click a step to turn it Off / Planned / Done,
  date it, add notes, set its type; **+** on a link inserts a step there; **⑂ Branch** adds a parallel path.
  The application's **status is computed from the graph** (Not applied, Applied, In process, Offer, Rejected).
- **CV summary** — the paragraph at the top of the CV, tailorable per application, with an AI relevance check.
- **Details** — position, location/address, work model, job posting link, source, salary (yours and posted),
  contact, referee, qualities, notes, keywords, job description.
- **Job description** — saved as `Job_Description.md` in the company's folder, so you keep it when the posting
  disappears. Updated when you change it; older copies go to `archive/`.
- **About the company** — what you saved from its website with the browser extension (what they do, size,
  funding, values, news); interview prep uses it.
- **Generated CVs**, map, follow-up log.

### LinkedIn contacts and profile
LinkedIn gives no app access to your network, so Ezri uses your own **LinkedIn data export**. On **Profile →
Update my LinkedIn contacts**: request your data on LinkedIn (Connections, Profile, Positions, Education,
Skills), download the zip it emails you, and upload it. Only names, companies, positions, links and your
profile are kept; the zip itself isn't stored. Do it again every few weeks.
- Each application shows **the people you know there** (recruiters and close roles first): set one as your
  referee, draft the message, or open LinkedIn searches for your 2nd-degree contacts there (someone can
  introduce you). Today names them on applications without a referee.
- Once you've asked a referee (**✓ Asked**), don't wait more than a day: 24 hours later without an answer, a
  notification asks *"Acme – did your referee Dana answer you?"* and Today offers **Dana referred me** (marks
  Applied), **Find a new one** (and counts the referees you've tried there) or **Apply directly**.
- **Check LinkedIn vs my CV** lists what differs: roles or schools on one side only, dates, job titles, CV skills
  missing from LinkedIn, the headline. The assistant can give you the exact text to paste on LinkedIn.

### Email (news about your applications)
Connect your Gmail, your personal Outlook or both on **Profile → Email** (read-only: Ezri can't send or delete anything;
an email that reaches both, forwarded from one to the other, is proposed once). Every 10 minutes the
server looks at your new emails and keeps only those that name one of your applications: sent from the company's
domain, or with the company's name or the position in the subject or text (recruiting platforms' no-reply emails
always say who they're from). The cheap model then says which application it's about and what happened:
application received, you were referred (by whom), rejection, interview invite (date, time, link), next step, offer,
a recruiter's message. Any news from the company (not a recruiter's first message) also marks Applied when you
hadn't, and a referral notes who referred you and the source.
Each one shows on **Today** under *From your email* with what **Apply** would do (close the application, plan the
interview step, mark Applied, log the news) and **Dismiss**, plus a notification. Nothing changes by itself.
Setting it up needs a Google OAuth client and/or a Microsoft app registration, once, by the server's owner: see the
[home-server guide](deploy/home-server/README.md#email-news-from-your-gmail-or-outlook).

**When Ezri misses one.** After you change a step yourself (a reply, an interview, a rejection), a one-tap row asks
*How did you hear?* (email, call, in person, LinkedIn). "Email" when Ezri proposed nothing means it missed it:
**Find it** lists your likely recent emails, you pick the one, and the server says why: not checked yet, the email
doesn't name the application the way Ezri knows it, or the AI misread it. Then you fix it yourself: add another name
(e.g. the company's name in Hebrew; prefixes like מ/ב/ל are understood) or email domain to the application (also in
its Details), or tell Ezri what the email really was. You can also choose to share that one email with the server's
owner. Dismissing an update asks why in one tap (wrong application, misread, not news, already done).

### Analytics
Applications sent, response rate, interviews (incl. technical), offers, days searching, time to a response,
funnel, where applications stop, applications per week, results by source and work model.

### On your phone
- **Add to calendar:** give an interview step a date, time, duration and place (address or video link), then
  📅 *Add to calendar*: Google Calendar, or an `.ics` file for Apple Calendar / Outlook (reminders the day
  before and 1 hour before). 🔔 → *Subscribe to my interviews* gives a calendar of every scheduled interview that
  stays up to date (Apple Calendar, Outlook; Google Calendar can't reach a private Tailscale address).
- **Share a job (Android):** in LinkedIn or Chrome, *Share* → *Ezri*: the assistant adds the job and makes
  your CV. On iPhone, paste the link in the assistant.
- **Record an interview** in the app (🎙 on the application page): keep the screen on until you stop.
- **Notifications** (🔔 → *Turn on*): interview reminders, prep ready, debrief ready, follow-ups due, a referee who hasn't answered in 24h. On iPhone
  they work in the app installed on the Home Screen (iOS 16.4+). The follow-ups due also show as a badge on the
  app icon (Android, desktop).

### Offline reading
Your applications, preps, debriefs, practice and CV are saved on each device in the background. Without network
(train, plane) or when the home server is off, the app still opens and shows them, with an *Offline · read
only* banner; changes wait until the server is back. 🔔 → *Save now* refreshes the saved copy.

### Company logos
When an application has a website, Ezri finds the company's logo on it (the icon the site declares for phones,
else its other icons) and shows it in the lists, on the application page and on Today; without one, colored
initials. Tap the logo on the application page to search again, use your own image, or show the initials. The
logo is fetched from the company's own site only (no third-party logo service), and SVG logos can never run code.

---

## 3. Train before interviews

### Interview prep
On an application's page, **✨ Prepare interview** (premium accounts) has Codex research the company and write a
prep pack: likely interview process, topics, your angle, exercises with solutions and 10-point rubrics, questions
to ask (also saved as `Interview_Prep.md`). **Practice with the assistant** then quizzes you and grades your
answers with the rubrics. Codex runs with your ChatGPT plan, not API billing: setup in the home-server guide.

### Schedule my prep: flashcards, rehearsal, check
Once an interview has its flashcards, **📅 Schedule my prep** (its *Schedule* tab) plans three sessions before it:

1. **Flashcards**, to see what you don't know: 30 s per general card and 60 s per company card, rounded up to
   5 minutes, 10 minutes at least.
2. **Rehearsal**, a mock interview: the length of the real one + 30 minutes to go over it.
3. **Flashcards check**: the length of session 1 + 30 minutes to go over what is still missed.

Ezri proposes the dates in order, at least a night apart, in your study hours, and you choose each slot (or type
another time); the later sessions follow. It can't see your calendar: it only uses the free hours of your
Profile, and avoids your interviews and what is already planned in Ezri. Booked sessions show on Today and in the calendar feed. A missed
one asks for a new slot. Today also offers **📅 Schedule my prep** for an interview that has flashcards but no plan,
and lists the sessions still without a slot. **Add to calendar**, under the booked sessions, gives one `.ics` file with
all of them, or a Google Calendar link for each.

Flashcards come in a random order, in session 1 as in **Quiz me**; the check asks the weakest first (missed, not
answered, partly, then known), at random among equals. Tap a category to leave it out or take it back,
before or during the quiz. In a session, the cards you leave out count as not
known when you finish it.

The plan then follows your results:

- **90% or more on the first flashcards**: it proposes to skip the check and rehearse another subject instead.
- **Rehearsal not passed** (*Maybe* or *No*): it proposes another interview on the weak subject, from exercises
  you haven't practised yet; when there are none, Codex writes one.
- **Rehearse other subjects** lists what else the job needs: add an interview on any of them.

The times and limits are the constants at the top of `jobtracker/services/training.py`.

### Study topic by topic: learn, then check
Under the shared prep, **Schedule these exercises** turns each technical exercise into a topic to learn, with an estimated time: a
**learn** session (the assistant teaches the notion, then gives the exercise and grades it), **check 1** one or two
days later, and **check 2** three or four days after check 1. A 3rd check is added only when check 2 scores below
7/10 or drops 2 points below check 1. Checks ask new questions, never the exercise again, and must cover the
rubric points you missed last time.

Slots are proposed between now and the interview, only in your free hours (**Profile → When you can study**: a
grid of the week where you paint, day by day, the hours you are free; the others are never proposed), at most so many
minutes a day, and never around interviews. You accept them (untick what you don't want); they then
show on Today with **Start** (opens the session with the assistant) and **Move**, and in the calendar feed. A
missed session moves to the next free slot by itself. Practice answers that show a notion new to you (a first
score below 7, or a first 7+ after low scores) suggest two checks on Today.

### Stories (for "tell me about a time…" questions)
Behavioral questions ("Tell me about a disagreement with your manager", "…a project that failed") have no right
answer: the interviewer wants a true story from your past, told well. The **Stories** page keeps yours, written
once in the STAR shape (Situation, Task, Action, Result, plus the lesson), each tagged with the questions it
answers and linked to the master CV achievements it tells. It shows which common questions have no story yet;
tap one to write it with the assistant, which asks you one question at a time and only uses what you say.

A prep has **technical exercises** (a reference solution, a rubric, scheduled as study sessions) and **story
questions** (no model answer: the prep names which of your stories fits, how to tell it, and what this
interviewer listens for). Story questions are never scheduled as study sessions; practising one grades how you
told your story and records it on the story.

### Interview recordings
On an application's page, upload the audio of an interview (from your phone's recorder, Zoom/Meet…). You see the
estimated cost first (≈ $0.006 per minute to transcribe, a few cents for the rest). **One button does everything**:
the transcript (speaker labels and timestamps), the review, the flow map and the comparison with your prep. It only stops once, for you to pick which
voice is yours. The steps show what is finished and what comes next; if one fails, the same button goes on from there
and nothing finished is paid again. The review gives:
- a **score** /10 with one decimal, the average of your graded answers, next to an overall verdict on the whole
  interview, and a **graph of when you were strong or weak** during the interview;
- **what went right and wrong**, with the time of each moment and what you could have said instead;
- every question with your answer graded /10, what to improve and **what to revise**;
- the **pathos**: how you come across (conviction, warmth, stories), judged from your words, not your tone of voice;
- what they said about the role, next steps, and a thank-you email;
- **the interviews to come**: when they told you about the next interview, or the whole process, each one is added to the
  application's process by itself, off and without a date, with its type, format and what they said about it in its
  notes (its prep reads them first). One that was already there keeps your notes, state and date: what they said goes
  under your notes. *Redo* never brings back a step you deleted.

The **Debriefs** page is where you read them: the interviews company by company, each on its own full page, and **all
the questions you were ever asked**, to search, filter (score, type, skill, company) and sort (weakest first…). Each
time shown opens the transcript at that moment.

The **Flow** tab of an interview draws the conversation as a map (a few cents, made
right after the review): each subject is a node coloured by the average score of the review's questions asked during it
(grey when there was none: the map never grades anything itself), and a subject that came up because of something said earlier branches
off from it. A link is drawn only when it points to the words that led there. The debrief itself never changes.

The **Prep vs interview** tab compares the questions with what you had prepared before that day (flashcards, likely
questions, exercises, subjects): what was covered, what came as a surprise, what never came up, each with your scores.
It suggests which flashcards they asked, for you to confirm, and drafts a **note for the next interview** (what they said
comes next, what to fix, what may come back). You can edit it; it shows on the next interview's prep page, and the next
prep reads it. A few cents.

It is also saved as `Debrief_….md`. The graded answers go to the Practice page (as "interview"), and the next prep
builds on them: every prep weighs each weak spot by risk (how likely the interviews need it, and how much a poor answer
would hurt), so a weak but unimportant skill stays out. Long recordings are transcribed in parts of about 10 minutes
(OpenAI refuses more than 23 minutes at once); each finished part is saved, so Retry only does what is missing. Expect
10 to 15 minutes for a 1h30 interview. A debrief written before these scores existed gets them with *Redo*. Needs
`OPENAI_API_KEY` and ffmpeg (included in the Docker image).

---

## The assistant

### Assistant (needs an OpenAI key)
A chat that uses the app's features for you: add a job from a link or pasted text (company, details, saved
description, tailored CV, gaps), update process steps ("I got an HR call for Monday 10am"), list follow-ups,
review your summary, interview you to grow your master CV, show analytics. Anything that **deletes or
overwrites data, or adds text to your CV, waits for your Approve / Reject**. Conversations are titled
"Company · stage" automatically. Answers stream in as they are written; the tools it uses show as they run
(several at once when it asks for several).

### Costs
The **Costs** page shows what the AI features cost: this month and last, per day, by feature, provider and model,
the typical cost of one use of each feature, and (owner, shared server) per person. Each Assistant answer shows
its cost too. These are estimates from the usage the providers report × list prices (`jobtracker/prices.py`);
your OpenAI / Anthropic bills are the reference. Codex preps are $0 (ChatGPT plan).

### Monitor (the assistant's telemetry)
Every assistant turn is recorded as a stream of events: the turn and its trigger (your message or an approval),
the history it worked from, each AI call (model, time to first token, thinking, text, tokens in/out/cached,
cost, how it ended), each tool call and its result (status, size, estimated tokens), approvals, title changes,
switches to Claude and errors. All carry a timestamp, the conversation, the turn (`<conversation id>:<n>`), the
person and the AI call they belong to. They are written live to `telemetry.db` (SQLite), kept on this computer:
not in your data folder, so a synced data folder (iCloud, OneDrive) never carries it.

The **monitor** is a separate small app that reads them (owner only), installable like the app
(home-screen icon, own window, as *Ezri Monitor*):
```bash
.venv/bin/python -m jobtracker monitor        # http://127.0.0.1:8100
```
- **Dashboard**: turns per day and person, latency (turn, first token, AI call, tool; p50/p95), tokens and cost
  per person, model and tool, how turns ended, approvals, errors.
- **Conversations → turns → trace**: a waterfall of the turn on one time axis (tools that ran in parallel overlap),
  with every span's content, the turn's metrics and timing checks (the totals must match the raw start/end
  timestamps), and a place for evaluations (LLM-as-a-judge scores, to come; `turn_scores` table).
- **Review**: what went wrong. 👍/👎 under each assistant reply in the chat (a 👎 asks what went wrong); a ⚑
  button on a turn, an LLM call or a tool call in the monitor (categories: misread intent, didn't finish, made up,
  wrong argument, redundant call, wrong style or level, out of character, too costly…); and **detectors** that
  suggest flags when a turn ends (a failed tool or invalid arguments, the same call twice, a rejected action, max
  steps, a turn above `JOBTRACKER_FLAG_COST_USD` or `JOBTRACKER_FLAG_SLOW_S`), to confirm or dismiss. "To fix" is the
  queue the fixing process works through (`GET /api/review/queue` returns it with each turn's whole trace).
  Each AI call records a `prompt_version` (a hash of the instructions and tools), so flags can be compared before
  and after a fix.
- **Email**: the email check, from its events (counts and traits only, never an email's content): emails read,
  updates found and how long after the email arrived, **precision** (updates applied vs dismissed, per kind, and why
  they were dismissed), **recall** (news people said came by email that Ezri had caught), misses by cause (not
  checked, filter, AI) with the email's platform (Greenhouse, Comeet…) and language, the corrections people gave the
  AI, check errors, and the emails people chose to share.
- **Fixing what was flagged** (with Claude Code: type `/fix-flagged`, see `.claude/skills/fix-flagged/SKILL.md`):
  the flags become **eval cases** (a frozen snapshot of the turn: the conversation before it, the person's data,
  recorded web pages, plus the checks that define "fixed" and yes/no questions graded by Claude Code), a baseline
  run proves each case reproduces the problem, the fix is made, one run after it proves the fix and that earlier
  cases still pass (the ones that newly fail are re-run twice: noise or a real break), then the flags are marked fixed.
  `python -m jobtracker eval --help` lists the commands. Cases are stored on the server (telemetry database, never in
  git: they hold real conversations); runs replay them with the real model in a throwaway data folder (never your
  data), and write their results to `evals/local/` (git-ignored). Set `JOBTRACKER_MONITOR_URL` to the server's monitor.
- **Every AI call is traced**, not only the chat's: a call made from a page's button, a background job (email
  check, recording debrief, Codex prep and research runs, transcription), the CLI or MCP becomes a run of its own in
  the monitor (`<feature>:<id>`), with its input, output, cost and how it ended. Background jobs are never flagged
  as too slow.
- **Playbooks**: the assistant's multi-turn activities (practising, rehearsals, debriefs, flashcards, stories,
  study sessions, referrals, growing the master CV) have their rules in `services/playbooks.py`. A small router
  call picks the activity of each message, and its playbook goes with the message while the activity lasts
  (`JOBTRACKER_ROUTER=0`: no router, every playbook in the instructions).
- **The assistant suite** (`python -m jobtracker eval suite --help`): ~45 multi-turn scenarios across every flow
  (new application, CV tailoring, master CV, process news, referrals, practice, stories, study sessions, debriefs,
  research, guardrails), played through the chat's own code (each message, each approval) on synthetic people of
  other professions whose data is built through the actions at run time (dates relative to the run day). Job texts
  are real postings from public job boards. Each turn has code checks (tools called, data after the turn) and
  yes/no questions an AI judge answers (`eval suite grade`). `eval suite compare` puts two runs side by side (a
  prompt change, another model: `--model`, `--provider claude`). The scenarios and runs are datasets: they stay in
  `evals/local/suite/` (git-ignored).
Parallel work is never added up as wall time: "tools · wall" counts overlapping tools once, "tools · work" adds
their durations. Telemetry never slows or breaks the chat; `JOBTRACKER_TELEMETRY=0` turns it off.

---

## Use it from Cursor / Claude (MCP)

The app is also an **MCP server**: AI tools like Cursor, Claude Code, Claude Desktop or Codex get every feature as a
tool (52 of them: add an application, update its process, generate a CV, analytics…), with the same data as
the web app. Example prompts once connected: *"Add this job to my tracker and make my CV: <text>"*,
*"I had the HR interview with Nimbus today"*, *"Which applications need a follow-up?"*.

1. Install the app once (`./run.sh`, see Quick start), then print the configuration for your machine:
   ```bash
   .venv/bin/python -m jobtracker mcp-config
   ```
2. Add it to your tool:
   - **Cursor**: Settings → MCP → *Add new MCP server*, or paste the printed JSON into `~/.cursor/mcp.json`
     (merge it into `mcpServers` if the file already exists).
   - **Claude Code**: run the printed `claude mcp add …` command.
   - **Codex** (in the ChatGPT app or the CLI): run the printed `codex mcp add …` command. Codex uses your
     ChatGPT plan, not API billing: heavy work (interview prep with a top model and high reasoning) costs
     nothing extra there. Inside the ChatGPT app the CLI is at
     `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex`.
   - **Claude Desktop**: Settings → Developer → *Edit Config*, paste the JSON, restart Claude Desktop.
3. The client starts the server itself when needed; the web app doesn't have to be running.

**Remote (the app on another machine, e.g. the home server):** the web app also serves the same tools over
HTTP at `/mcp`. Connect a client by URL instead of a command, through Tailscale:
```bash
codex mcp add job-search-tracker --url https://<server>.<tailnet>.ts.net/mcp
```
Each call runs as your Tailscale login, like the web app: friends sharing the server only see their own data.

Tools that delete or overwrite data, or add text to your CV, are flagged *destructive* and tell the AI to ask
you first; most clients also ask for your confirmation before any tool call. The AI-powered tools (matching,
drafts, reviews, import) use the `OPENAI_API_KEY` from `.env` (and Claude as fallback, see `ANTHROPIC_API_KEY`). Pair it with the instructions in
`skills/job-search/SKILL.md` (Claude Code: copy the folder to `~/.claude/skills/`).

---

## Your data and privacy

| What | Where | In git? |
|---|---|---|
| Master CV, applications, chats | `data/*.json` (or `JOBTRACKER_DATA_DIR`) | **No** (ignored) |
| Backups made by the app, uploaded CVs | `data/backups/`, `data/uploads/` | **No** |
| Generated CVs, saved job descriptions | `output/<Company>/` (or `JOBTRACKER_OUTPUT_DIR`) | **No** |
| OpenAI key, local paths | `.env` | **No** |
| Email access (a read-only Google or Microsoft token) and the updates found | `data/mail.json` | **No** |
| Keyword trends (yours; the market's shape, nothing personal) | `data/keyword_trends.json`, `data/market_trends.json` | **No** |
| Assistant telemetry (messages, answers, tool results, timings) | `data/telemetry.db` in the app folder, never in `JOBTRACKER_DATA_DIR` (or `JOBTRACKER_TELEMETRY_DB`) | **No** |
| Example data for new users | `data/seed/` | Yes (fictional) |

- Files are never overwritten silently: a regenerated CV or changed job description moves the previous one
  to `archive/`.
- **Sent to OpenAI** (only with a key, only when you use an AI feature): the text of the CV you import, your
  master CV and the job description when matching/reviewing/drafting, your chat messages, and, if you connect
  your email, the emails that name one of your applications (never the others). Nothing else.
- The **telemetry** keeps the full content of assistant turns (yours and, on a shared server, your friends'), so
  that turns can be reviewed and evaluated. Only the owner can open the monitor.
- To back up your data, copy the `data/` folder (or point `JOBTRACKER_DATA_DIR` to a synced folder).

---

## Configuration

All settings live in `.env` (created from `.env.example` on first run). Restart after a change.

| Setting | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | empty | Enables the assistant and AI features. Keys: platform.openai.com/api-keys. Usage is billed by OpenAI, typically cents per action. |
| `OPENAI_MODEL` | `gpt-5.4-mini` | Model for import, matching, drafts, reviews. |
| `OPENAI_CHAT_MODEL` | = `OPENAI_MODEL` | Model for the assistant (a stronger one gives better conversations). |
| `JOBTRACKER_STUDENT_URLS` | (empty) | Fine-tuned drafting model's llama-servers, tried in order before the API model (e.g. the GPU PC, then the home server's CPU): [deploy/gpu-pc](deploy/gpu-pc/README.md). |
| `JOBTRACKER_STUDENT_TIMEOUT` | `120` | Seconds a drafting call to one of them may take before the next drafter is tried. |
| `ANTHROPIC_API_KEY` | empty | Fallback: when OpenAI fails on quota, billing, access or rate limits, the app switches to Claude and says so (a toast, or a note in the chat; a chat then stays on Claude). Used directly if there is no OpenAI key. Billed per token by Anthropic. |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` | Claude model for the fallback. |
| `ANTHROPIC_EFFORT` | `medium` | Claude reasoning effort for the assistant: `low` … `max`. |
| `JOBTRACKER_PREMIUM` | empty | Tailscale logins allowed to use **✨ Prepare interview** (interview prep written by Codex with your ChatGPT plan, see the home-server guide). Single-user mode: always allowed. |
| `JOBTRACKER_PREP_MODEL` / `JOBTRACKER_PREP_EFFORT` | `gpt-6.2-astra` / `high` | Codex model and reasoning for interview preps. |
| `JOBTRACKER_TRANSCRIBE_MODEL` | `gpt-4o-transcribe-diarize` | Transcription with speaker labels. OpenAI shuts it down on 2027-02-26; then the fallback below is used and the debrief tells speakers apart from the content. |
| `JOBTRACKER_TRANSCRIBE_FALLBACK_MODEL` | `gpt-transcribe` | Text-only transcription when the model above fails. |
| `JOBTRACKER_MAX_RECORDING_MB` | `500` | Largest recording you can upload. |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | empty | A Google OAuth client ("Web application", redirect URI `<app address>/mail/callback`) so people can connect their Gmail (read-only) for news on Today. See the home-server guide, "Email". |
| `MICROSOFT_CLIENT_ID` / `MICROSOFT_CLIENT_SECRET` | empty | A Microsoft Entra app registration (personal Microsoft accounts only, Web redirect URI `<app address>/mail/callback`) so people can connect their Outlook (read-only). See the home-server guide, "Email". |
| `JOBTRACKER_MAIL_EVERY_MIN` | `10` | How often the server checks the connected mailboxes (`JOBTRACKER_MAIL=0`: never). |
| `JOBTRACKER_TRENDS` / `JOBTRACKER_TRENDS_EVERY_DAYS` | on / `7` | The keyword trends snapshot: `0` turns it off; how many days between two snapshots. |
| `JOBTRACKER_PRICES` | empty | A JSON file to override or add model prices for the Costs page (same shape as `jobtracker/prices.py`). |
| `JOBTRACKER_CODEX` | `codex` | The Codex command (installed in the Docker image; on a Mac, the one inside the ChatGPT app works too). |
| `JOBTRACKER_OUTPUT_DIR` | `./output` | Where company folders with CVs and job descriptions go. `~` allowed. |
| `JOBTRACKER_DATA_DIR` | `./data` | Where your data files live. |
| `JOBTRACKER_CV_FILENAME` | `{first_name}-{last_name}-{position}-{company}` | CV file name; also `{name}` = your full name. Empty parts are left out. |
| `JOBTRACKER_PDF_ENGINE` | auto | `libreoffice`, `word` or `none`. |
| `JOBTRACKER_PASSWORD` | empty | When set, every page and API call requires signing in (signed, HTTP-only session cookie). |
| `JOBTRACKER_TAILSCALE_USERS` | off | Several users behind `tailscale serve` (on in the home-server deployment): each Tailscale login gets its own space, Tailscale decides who gets in, requests without Tailscale identity are refused (no password). Only with the app listening on 127.0.0.1. |
| `JOBTRACKER_OWNER` | from the CV | Who keeps the existing data: by default the login equal to the master CV's email, remembered in `<data>/owner.txt`. Set it only if your Tailscale login differs. |
| `JOBTRACKER_USERS_DIR` | `<data>/users` | Where the other users' data lives. |
| `JOBTRACKER_SESSION_DAYS` | `30` | How long a sign-in lasts. Changing the password signs everyone out. |
| `JOBTRACKER_HOST` / `PORT` | `127.0.0.1` / `8000` | Where the server listens (`0.0.0.0` to reach it from other devices: set a password). |
| `JOBTRACKER_TELEMETRY` | on | `0` stops recording the assistant's telemetry. |
| `JOBTRACKER_ROUTER` | on | `0`: no routing call before each chat message; every playbook goes in the instructions. |
| `JOBTRACKER_TELEMETRY_DB` | `./data/telemetry.db` | The telemetry database: keep it out of synced folders (in Docker: `/telemetry/telemetry.db` on its own volume). |
| `JOBTRACKER_TELEMETRY_BACKUP_DIR` | empty | A folder for compressed copies of the telemetry (`telemetry-<date>.db.xz`); none by default. On the home server: `data/telemetry-backups`, mirrored to OneDrive. |
| `JOBTRACKER_TELEMETRY_BACKUP_EVERY_DAYS` | `7` | How often a copy is made. |
| `JOBTRACKER_TELEMETRY_BACKUP_KEEP` | `3` | How many copies are kept (the oldest is deleted when a new one is made). |
| `MONITOR_PORT` | `8100` | Port of the monitor (`python -m jobtracker monitor`). |
| `JOBTRACKER_FLAG_COST_USD` | `0.10` | A turn costing more is suggested for review in the monitor (`0`: never). |
| `JOBTRACKER_MONITOR_URL` | `http://127.0.0.1:8100` | Where `python -m jobtracker eval` reaches the monitor (the server's: `https://<pc>.<tailnet>.ts.net:8443`). |
| `JOBTRACKER_FLAG_SLOW_S` | `60` | A turn taking longer (seconds) is suggested for review (`0`: never). |
| `LOG_FORMAT` / `LOG_LEVEL` | `text` / `INFO` | `json` writes one JSON object per request (method, path, status, duration). |

The CV font is **STIX Two Text** (included in macOS). On Windows/Linux, install it from
github.com/stipub/stixfonts for the PDF to look identical; otherwise a similar serif font is used.

---

## Troubleshooting

- **No PDF, only Word** → install LibreOffice (recommended) or set `JOBTRACKER_PDF_ENGINE`. With Word on macOS,
  a "control Microsoft Word" permission dialog may be waiting: accept it, then restart the app.
- **"No AI key set"** → add `OPENAI_API_KEY` (or `ANTHROPIC_API_KEY`) to `.env` and restart.
- **Port 8000 already used** → `PORT=8001 ./run.sh`.
- **A job link can't be read** → some sites (LinkedIn…) block it: paste the job text instead.
- **Page looks outdated after an update** → reload the page.
- **Undo a deletion** → deletions in the app are final; keep a copy of `data/` (see
  [Your data and privacy](#your-data-and-privacy)). To restore one, stop the app and copy it back.

---

## For developers

### Architecture
```mermaid
flowchart LR
  subgraph Clients
    UI[Web UI / installable app]
    CLI[CLI]
    MCPC[Cursor · Claude Code · Claude Desktop]
    AS[In-app assistant]
  end
  UI -- "POST /api/actions/name" --> API[FastAPI · login · logs · /health]
  CLI --> REG
  MCPC -- "MCP (stdio)" --> MCPS[MCP server]
  API --> REG
  MCPS --> REG
  AS -- "OpenAI tool calls" --> REG
  API --> AS
  REG[Action registry · 58 typed actions] --> SVC[Services: applications · process graph · master CV · matching · CV builder · analytics]
  SVC --> DATA[(data/*.json)]
  SVC --> OUT[(CVs + job descriptions per company)]
  SVC --> LO[LibreOffice / Word → PDF]
  SVC -. "optional" .-> OAI[OpenAI]
```

```
jobtracker/
  models.py, process.py   data models; process graph (steps, links, derived status) 
  storage.py              atomic JSON persistence (swap for a database here)
  registry.py             @action decorator: one typed function = API endpoint + CLI command + AI tool
  actions.py              every operation of the app, as named actions
  services/               business logic (no HTTP): companies, master_cv, cv_builder, jd_match, wording,
                          summary, analytics, keyword_stats, keyword_trends, cv_import, assistant, llm, pdf, files, web
  telemetry/              assistant events: schema (envelope + payload), emit (turn/span context), store
                          (SQLite, one row per event, written live by one thread), metrics (latency math)
  cv_templates/           Word templates (elegant.py); add one and register it in __init__.py
  api.py                  FastAPI: POST /api/actions/<name>, GET /api/actions, /files/…, /health, the web UI
  users.py, auth.py       who is visiting (Tailscale identity, per-user folders), optional password
  logs.py                 request logging (text or JSON)
  __main__.py             CLI
  mcp_server.py           MCP server: one tool per action, generated from the registry
web/                      vanilla JavaScript UI, no build step (js/views/<page>.js)
extension/                Chrome / Edge extension (side panel, vanilla JS): calls the same actions (browser.*)
monitor/                  the monitor app (FastAPI + vanilla JS): dashboard, turn traces and review queue over telemetry.db
jobtracker/evals/         eval cases from flagged turns, the assistant suite (suite.py, profiles.py), matching and
                          drafting evals (`python -m jobtracker eval`)
skills/job-search/        SKILL.md: instructions for AI agents (e.g. Claude Code)
tests/                    unit tests (no network; OpenAI is stubbed)
```

### Actions = API = CLI = agent tools
Every feature is a function in `actions.py` decorated with `@action("group.verb")`. Its signature becomes the
JSON schema and its docstring the description, so it is automatically:
- an HTTP endpoint: `POST /api/actions/company.create` with a JSON body;
- a CLI command: `.venv/bin/python -m jobtracker company.create '{"name": "Acme"}'`;
- a tool of the in-app assistant (`@action(..., confirm=True)` makes it wait for the user's approval);
- an MCP tool (`process_set_state`…), flagged destructive when `confirm=True` and read-only when listed in
  `READ_ONLY` in `jobtracker/mcp_server.py`.

```bash
.venv/bin/python -m jobtracker help        # list actions
.venv/bin/python -m jobtracker actions     # JSON schemas (e.g. to expose them as MCP tools)
```
External agents: connect over MCP (above) or use the CLI, with `skills/job-search/SKILL.md` as their guide.

### Tests, lint, CI
```bash
.venv/bin/python -m unittest discover -t . -s tests
.venv/bin/pip install ruff && .venv/bin/ruff check .
```
Tests always run on throwaway folders: `tests/__init__.py` configures them before the app is imported and every
test checks it, so they can never touch your data, your output folder or `.env`. They never call OpenAI and
don't need a PDF engine.

**Deployment:** CI publishes `ghcr.io/samguercho/job-search-tracker` on every push to `main`;
[`deploy/home-server/`](deploy/home-server/README.md) runs it with Docker Compose behind Tailscale https, and a
scheduled task pulls each new image (continuous deployment to a home server), with backup and update scripts.

**CI** (`.github/workflows/ci.yml`, GitHub Actions): on every push and pull request, lint (ruff) and tests on
Python 3.11 and 3.13; on `main`, build the Docker image, start it and check `/health` (including the PDF engine),
then publish it to the GitHub Container Registry as `ghcr.io/<owner>/job-search-tracker:latest`.

### Distilling drafting into a local model

Work in progress: a small open-weights model, served on the home server's CPU, learns to draft CV variants from
Claude. The plan, the history of runs and the next step are in [`distill/README.md`](distill/README.md),
[`distill/JOURNAL.md`](distill/JOURNAL.md) and [`distill/NEXT.md`](distill/NEXT.md). Commands:
`python -m jobtracker distill status | estimate | bench`. The monitor's **Distill** tab shows the runs, spend against
the budget caps, live training curves and a tagger.

### Docker image
`Dockerfile`: Python 3.13 slim + LibreOffice (PDF export) + STIX Two Text (pinned release) · non-root user ·
`/data`, `/output` and `/telemetry` volumes · health check on `/health` · JSON logs. `compose.yaml` runs it locally on the same
`./data` folder as `./run.sh`, with the monitor on http://127.0.0.1:8100.

---

## License
All rights reserved. The code is public for viewing only: no use, copying, modification or redistribution without written permission. See [LICENSE](LICENSE).
