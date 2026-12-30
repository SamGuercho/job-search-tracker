"""Every operation of the app, as named actions.

These are the only entry points used by the web UI (`POST /api/actions/<name>`),
the CLI (`python -m jobtracker <name> '<json>'`) and agents (see skills/).
Keep business logic in services/; actions only adapt inputs and outputs.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, create_model

from . import config, maintenance, users
from .cv_templates import TEMPLATES
from .models import (
    SOURCE_TYPES,
    STATUSES,
    WORK_MODELS,
    Bullet,
    BulletParts,
    Company,
    CompanyInfo,
    Contact,
    Education,
    Experience,
    MasterCV,
    Profile,
    Project,
    SkillGroup,
    SourceType,
    StudyHours,
    UpdateSide,
    Variant,
    WeeklyGoals,
    WorkModel,
)
from .process import CATEGORIES, FORMATS, Node, NodeState
from .registry import action
from .services import (
    analytics,
    assistant,
    background,
    browser,
    bullet_builder,
    calendar,
    card_index,
    companies,
    cv_builder,
    cv_import,
    cv_score,
    draft_runs,
    flashcards,
    headlines,
    interviews,
    jd_match,
    jobs,
    keyword_stats,
    keyword_trends,
    learning,
    linkedin,
    llm,
    logos,
    mail,
    master_cv,
    practice,
    prep,
    profile,
    push,
    recordings,
    rehearsal,
    research,
    rules,
    saved_cards,
    stories,
    today,
    training,
    usage,
    wording,
)
from .services import summary as summary_service  # `summary` is also a parameter name below
from .services.cv_import import ImportMode


def partial(model: type[BaseModel], exclude: set[str] = frozenset()) -> type[BaseModel]:
    """Same fields as `model`, all optional: used for "update" payloads."""
    fields = {n: (Optional[f.annotation], None) for n, f in model.model_fields.items() if n not in exclude}
    # Unknown fields are errors (e.g. "status", which is derived from the process graph)
    return create_model(f"{model.__name__}Patch", __config__=ConfigDict(extra="forbid"), **fields)


CompanyPatch = partial(Company, exclude={"id", "status", "process", "documents", "created_at", "cv_summary", "cv_title",
                                         "cv_headline", "cv_include",
                                         "job_description_file", "job_description_saved_at", "logo_file", "logo_source",
                                         "logo_checked_at", "referral_asked_at", "referees_tried", "news_log", "info"})
StepPatch = partial(Node, exclude={"id"})
CompanyInfoPatch = partial(CompanyInfo, exclude={"sources", "updated_at"})
ProfilePatch = partial(Profile)
ExperiencePatch = partial(Experience, exclude={"id", "bullets"})
ProjectPatch = partial(Project, exclude={"id", "bullets"})
BulletPatch = partial(Bullet, exclude={"id", "variants"})
VariantPatch = partial(Variant, exclude={"id"})


def _patch(p: BaseModel) -> dict:
    return {k: getattr(p, k) for k in p.model_fields_set}


# ================================================================ companies

@action("app.info")
def app_info():
    """Static lists the UI needs: application statuses, step states, CV templates."""
    return {"statuses": STATUSES, "step_states": ["todo", "planned", "done"], "step_types": CATEGORIES,
            "interview_formats": FORMATS,
            "work_models": WORK_MODELS, "source_types": SOURCE_TYPES,
            "templates": [{"name": t.name, "label": t.label} for t in TEMPLATES.values()],
            "llm_available": llm.available(), "user": users.current() or users.owner(),
            "premium": users.is_premium(), "version": maintenance.version(),
            "recordings": llm.openai_available() and bool(recordings.shutil.which(config.FFMPEG_BIN)),
            "follow_ups_due": sum(len(v) for v in rules.nudges(companies.list_companies()).values())}


@action("company.list")
def company_list(status: Optional[str] = None, query: Optional[str] = None):
    """List tracked companies, optionally filtered by status or a text query (name/position/location)."""
    return companies.list_companies(status, query)


@action("company.get")
def company_get(id: str):
    """Full details of one company, including its process steps and generated CVs. `id`: its id, or the company
    name / position."""
    return companies.resolve(id)


@action("company.create")
def company_create(name: str, position: str = "",
                   contact: Optional[Contact] = None, referee: str = "", location: str = "",
                   website: str = "", seniority: str = "", qualities: list[str] = [],
                   notes: str = "", job_description: str = "", keywords: list[str] = [],
                   work_model: WorkModel = "", address: str = "", job_url: str = "",
                   source_type: SourceType = "", source_detail: str = "",
                   salary_expectation: str = "", salary_posted: str = ""):
    """Add a company/position to the tracker. `qualities` are the main requirements of the role.
    It starts with the default process (Applied, Response received, First HR interview, Reference check,
    Rejected/Closed), all off: status "Not applied". Mark steps done with process.set_state when they happen.
    The job description is also saved as Job_Description.md in the company's folder (postings disappear).
    source_type: Job board / Company website / Headhunter / Referral / network / Other (+ source_detail)."""
    return companies.create_company(
        name=name, position=position, contact=contact or Contact(), referee=referee,
        location=location, website=website, seniority=seniority, qualities=qualities,
        notes=notes, job_description=job_description, keywords=keywords, work_model=work_model,
        address=address, job_url=job_url, source_type=source_type, source_detail=source_detail,
        salary_expectation=salary_expectation, salary_posted=salary_posted)


@action("company.update")
def company_update(id: str, fields: CompanyPatch):
    """Update some fields of a company (only the fields given are changed)."""
    return companies.update_company(companies.resolve(id).id, **_patch(fields))  # an id, or the company's name


@action("company.delete", confirm=True)
def company_delete(id: str):
    """Delete a company and its process (generated files on disk are kept)."""
    companies.delete_company(id)
    return {"deleted": id}


@action("company.find_logo")
def company_find_logo(company: str):
    """Look for the company's logo on its website now (done automatically when a website is added). Without a
    website, the website is found first (job posting site, contact's email domain, <name>.com…, verified against
    the company's name) and saved: say so to the user (`website_found`)."""
    return logos.refresh(company)


@action("company.remove_logo")
def company_remove_logo(company: str):
    """Remove the company's logo: its initials are shown instead."""
    return logos.remove(company)


@action("company.set_info")
def company_set_info(company: str, info: CompanyInfoPatch, source: str = ""):
    """Save what the user learned about the company (from its website, an article, an interview): `info` fields
    summary, products, customers, size, funding, founded, headquarters, values, tech, news. Text fields replace
    the old ones; list items are added. `source`: the page it comes from. Used by interview prep."""
    c = companies.resolve(company)
    info = browser.merge_info(c.info, _patch(info), source)
    return companies.update_company(c.id, fetch_logo=False, info=info).view()


@action("company.log_update")
def company_log_update(id: str, by: UpdateSide = "me", date: Optional[str] = None, note: str = ""):
    """Record news from you ('me') or from the company ('them'); resets the 'days since update' counter.
    `date` is YYYY-MM-DD (default today). An optional note is appended to the company notes."""
    return companies.log_update(companies.resolve(id).id, by, date, note)  # an id, or the company's name


# ============================================================ interview prep

def _prep_view(p) -> dict | None:
    return p.model_dump(mode="json") if p else None


@action("prep.get")
def prep_get(company: str, version: Optional[str] = None, step: str = ""):
    """The interview prep pack of an application (company research, likely interview process, focus topics,
    exercises with reference solution and a 10-point grading rubric, questions to ask), or null if none: the
    latest finished one, or `version` (an id from `versions`). `status` is running (being written, takes
    minutes), done or error; `run` is a newer run still running or failed. Each exercise is `category`
    "technical" (a reference solution) or "story" (a "tell me about a time…" question: `stories` names the
    user's stories that answer it, `solution` says how to answer, never a model story). To practice with the
    user: give one exercise's prompt at a time, wait for their answer, grade it against the rubric (score /10,
    points hit and missed), record it with practice.record, then show the solution if they want it.
    `step` (a process step id or name): that interview's own prep instead (`step_result`: what the interview
    checks, the candidate's thread and pitch, why us, likely questions, sensitive points, what to find out,
    assumptions to check, `flashcards`: the self-check deck, see flashcards.get; `my_pitch`: the user's own
    rehearsed pitch, which wins over the drafted one)."""
    p = prep.get(company, version, step)
    if p is None:
        return None
    run = prep.latest_run(company, step)
    return {**_prep_view(p),
            "versions": [{"id": v.id, "finished_at": v.finished_at, "by": v.by}
                         for v in prep.versions(company, step) if v.status == "done"],
            "run": _prep_view(run) if run and run.id != p.id else None,
            "added_domains": [d.model_dump(mode="json") for d in research.added_domains(p.company_id)] if not step else []}


@action("prep.set_pitch")
def prep_set_pitch(company: str, step: str, pitch: str):
    """Save the user's own "tell me about yourself" pitch for one interview (e.g. the final version after a
    rehearsal, in their words). "" goes back to the drafted pitch."""
    return _prep_view(prep.set_pitch(company, step, pitch))


@action("interview.list")
def interview_list(company: str):
    """An application's interviews (process steps), in order: date, state, whether each has its own prep and
    notes, how many of its assumptions are still unchecked or were wrong, and `readiness` (the flashcard score: score
    0-100, level ready / close / not_yet, cards reviewed of total, qualified and fit scores, review_first topics;
    null without a deck), `training` (its sessions left and the next one: training.get; null when not scheduled)."""
    c = companies.resolve(company)
    out = []
    for n in interviews.interview_steps(c):
        p = prep.get(c.id, step=n.id)
        run = prep.latest_run(c.id, n.id)
        note = interviews.get(c.id, n.id)
        out.append({"step": n.id, "name": n.name, "type": n.type(), "format": n.format(),
                    "format_set": bool(n.interview_format), "state": n.state, "date": n.date, "time": n.time,
                    "prep": p.status if p else None, "running": bool(run and run.status == "running"),
                    "has_notes": bool(note["notes"] or note["interviewers"]),
                    "unchecked": sum(1 for x in note["checks"] if x["verdict"] == "unchecked"),
                    "wrong": sum(1 for x in note["checks"] if x["verdict"] == "wrong"),
                    "readiness": flashcards.summary(c.id, n.id), "training": training.summary(c.id, n.id)})
    return out


@action("interview.notes.get")
def interview_notes_get(company: str, step: str):
    """One interview's notes: who ran it, what happened (`notes`), and `checks`: every assumption its prep (and
    the shared prep) made, with a verdict (unchecked, right, wrong, unclear), the correction when wrong, and
    `suggested` when the verdict was proposed by the AI and not confirmed by the user yet. `previous`: the note
    the interview before this one left for it (null: none)."""
    return interviews.get(company, step)


@action("interview.notes.save")
def interview_notes_save(company: str, step: str, interviewers: Optional[str] = None, notes: Optional[str] = None,
                         checks: Optional[list[dict]] = None):
    """Save an interview's notes after it happened. `interviewers`: who ran it. `notes`: how it went, what was
    asked, what they said about the role, the process and the next steps (replaces the old notes: include them).
    `checks`: [{claim, verdict, correction}] with verdict right / wrong / unclear / unchecked; a wrong one needs
    its `correction` (what was actually true). Only the user's facts. Corrections become facts for every later
    prep and rehearsal of this application."""
    return interviews.save(company, step, interviewers, notes, checks)


@action("interview.notes.suggest")
def interview_notes_suggest(company: str, step: str):
    """Let the AI check the interview's assumptions against its notes (and its recording, if uploaded). Its
    verdicts are saved as suggestions for the user to confirm; the user's own verdicts are kept."""
    return interviews.suggest(company, step)


@action("flashcards.get")
def flashcards_get(company: str, step: str):
    """An interview's flashcard deck (written with its prep: prep.start with `step`): each card's `area` (company,
    role, technical, behavioral), `topic`, `question`, expected `answer`, `key_points`, `basis` (where the answer
    comes from; "guess" = an assumption) and its latest `review` (verdict knew / partly / missed, by self or ai).
    `readiness`: how ready the user is for this interview (score 0-100 = share of the deck known, per area and
    topic, `review_first`: the weakest topics; `carried`: cards counted as known from another deck). Each card's
    `elsewhere`: the latest answer to the same concept in another deck (state, fresh, company or step_name, at), and
    `credited`: a foundation card counted as known from it until answered here. To quiz the user: ask one card's
    question at a time (weakest topics and unanswered cards first, credited cards last), wait for their answer, then
    flashcards.check it (or flashcards.mark if they say they knew it or not), show the expected answer and the
    feedback."""
    return flashcards.deck(company, step)


@action("flashcards.mark")
def flashcards_mark(company: str, step: str, card: str, verdict: Literal["knew", "partly", "missed"]):
    """The user's own verdict on a flashcard (`card`: its number `n` or its question): knew it, partly, missed.
    Returns the deck with the new readiness score."""
    return flashcards.mark(company, step, card, verdict)


@action("flashcards.check")
def flashcards_check(company: str, step: str, card: str, answer: str):
    """Let the AI check the user's typed answer to a flashcard against its expected answer and key points: verdict
    knew / partly / missed, short feedback, the key points missed. Saved as the card's latest answer."""
    return flashcards.check(company, step, card, answer)


@action("flashcards.rate")
def flashcards_rate(company: str, step: str, card: str, rating: Optional[Literal["up", "down"]] = None,
                    reasons: list[str] = [], comment: str = ""):
    """The user's thumbs up/down on a flashcard itself (card: its number or question); rating null removes it. A
    thumbs down (reasons: card_irrelevant, card_wrong_answer, card_badly_asked, card_wrong_level, card_duplicate)
    takes the card out of the readiness score and goes to the review queue. Hidden from the assistant and MCP."""
    return flashcards.rate(company, step, card, rating, reasons, comment)


@action("cards.saved")
def cards_saved():
    """The user's saved flashcards: the good cards kept from all their interview decks (👍, answered more than once,
    or asked in a real interview), due ones first. Each: id, question, answer, key_points, topic, company, state
    (learnt / weak), asked, due. To quiz the user on them: ask one due card at a time, wait for their answer, compare
    it with the answer and key points, then cards.saved.mark it."""
    return saved_cards.library()


@action("cards.search")
def cards_search(query: str, company: str = "", kind: Literal["", "card", "question"] = "", limit: int = 10):
    """Search every flashcard (saved cards and every interview's deck) and every likely question of the user's
    interview preps by keywords, best first. Use it to quiz the user on a field across all their applications ("quiz
    me on SQL"), to explain a concept with an expected answer already written, or to find what was prepared for a
    question. Each result: kind (card or question), question, answer (for a question: how to answer it), key_points,
    topic, layer, company, step_name, state (learnt / weak / new), asked (in a real interview), saved_id (mark it with
    cards.saved.mark). An "applied" card states one company's facts: never reuse them for another company.
    `company`: only that application's."""
    return card_index.search(query, company, kind, limit)


@action("cards.saved.mark")
def cards_saved_mark(id: str, verdict: Literal["knew", "partly", "missed"]):
    """The user's answer to a saved card (by its id): knew, partly or missed. Sets when it comes back."""
    return saved_cards.mark(id, verdict)


@action("cards.saved.update")
def cards_saved_update(id: str, asked: Optional[bool] = None, removed: Optional[bool] = None):
    """Mark a saved card as asked in a real interview (asked), or take it out of the library (removed: true) or
    bring it back (removed: false)."""
    return saved_cards.update(id, asked, removed)


@action("flashcards.asked")
def flashcards_asked(company: str, step: str, card: str, asked: bool = True):
    """After an interview: a card of its deck (number or question) was asked in it (asked: false undoes it). The
    card is saved. Returns the deck's questions marked asked."""
    return saved_cards.set_asked(company, step, card, asked)


@action("research.start")
def research_start(company: str, topic: str, context: str = "", step: str = "", language: str = ""):
    """Research a field the user doesn't master yet, for one application (premium; Codex on the server, web search):
    what the field is, where it fits in the company's product, the field as a new domain of the job's map (a
    syllabus of single concepts), assumptions to check, and 15-25 flashcards (mostly the field's general concepts,
    a few in the company's situation) for the user to approve. `topic`: the field ("reinforcement learning").
    `context`: what made them ask (an excerpt of a talk, a rehearsal or a chat they pasted). `step`: the interview
    whose deck gets the cards (default: the next one). Runs in the background (often 10-20 min; one Codex run at a
    time, so it may wait behind a prep): returns the job at once (`status` queued or running). When it ends, the
    conversation that started it gets a [job note]."""
    return research.start(company, topic, context, step, language)


@action("research.get")
def research_get(id: str):
    """One research job: `status` (queued, running, done, error), `progress` (stage: what it is doing now, web
    searches so far, recent steps), `waiting_behind` (queued: the runs before it), `minutes` running, and when done:
    `field_summary`, `fit` (where it fits in the company), `domain`, `assumptions`, `cards` (each with `decision`
    pending, approved or rejected; numbered from 1), `counts`."""
    return research.get(id)


@action("research.list")
def research_list(company: str = "", active: bool = False):
    """Research jobs, newest first (of one application, or all). `active`: only those queued, running, or with
    cards still to review."""
    return research.list_jobs(company, active)


@action("research.decide")
def research_decide(id: str, decision: str, cards: Optional[list[int]] = None, reasons: Optional[list[str]] = None,
                    comment: str = ""):
    """Approve, reject or reset ("pending") proposed cards of a research job, by number (from 1; none = every card
    still to review). Approved cards join the interview's deck and its readiness score, and the domain joins the
    application's domain map. Only when the user asks: they review the cards themselves. `reasons` for a
    rejection: card_irrelevant, card_wrong_answer, card_badly_asked, card_wrong_level, card_duplicate."""
    return research.decide(id, decision, cards, reasons, comment)


@action("research.edit_card")
def research_edit_card(id: str, card: int, question: str = "", answer: str = "", key_points: Optional[list[str]] = None):
    """Change a proposed research card (number from 1) before approving it: its question, answer or key points."""
    return research.edit_card(id, card, question, answer, key_points)


@action("research.add_domain")
def research_add_domain(id: str, added: bool = True):
    """Add a research job's domain to the application's domain map, so the next preps build on it (added: false
    takes it out; approved cards stay)."""
    return research.add_domain(id, added)


@action("research.dismiss")
def research_dismiss(id: str, dismissed: bool = True):
    """Set a research proposal aside (its approved cards stay), or bring it back (dismissed: false)."""
    return research.dismiss(id, dismissed)


@action("background.list")
def background_list():
    """The long background work right now, for "where is it?": the Codex run going on (what, since when) and the
    queue behind it, plus your research jobs queued, running or with cards to review (stage, minutes, what each
    waits behind). Preps in progress show in prep.get / interview.list too."""
    snap = background.codex.snapshot()
    me = users.current()
    mine = lambda j: j and j.get("user", "") == me  # noqa: E731
    return {"running": ({k: snap["running"][k] for k in ("id", "label", "since")} if mine(snap["running"]) else
                        "another account's run" if snap["running"] else None),
            "queue": [{"id": j["id"], "label": j["label"]} if mine(j) else "another account's run"
                      for j in snap["waiting"]],
            "research": research.list_jobs(active=True)}


@action("flashcards.reset")
def flashcards_reset(company: str, step: str):
    """Forget every answer of an interview's deck (start the self-check again from 0)."""
    return flashcards.reset(company, step)


@action("rehearsal.prompt")
def rehearsal_prompt(company: str, step: str, channel: Literal["voice", "text"] = "text", language: str = "",
                     session: str = ""):
    """A mock-interview prompt for one interview (e.g. a phone screen with a recruiter), filled with the job, the
    CV, the stories, the preps and what earlier interviews showed. Paste it in ChatGPT or Claude (voice or text);
    the assistant can also run it itself in the chat: play the interviewer, then give the feedback, dig for the
    missing real facts, propose a redo, and end with the final thread, pitch and why-us (save the pitch with
    prep.set_pitch once the user agrees). `session`: the training session it is for (training.get): its subject and
    questions are used, and the feedback names the weakest subjects for training.complete."""
    return rehearsal.prompt(company, step, channel, language, session)


@action("practice.record")
def practice_record(company: str, exercise: str, score: int, missed: list[str] = [], feedback: str = "",
                    topic: str = "", kind: str = "", capability: str = "", session: str = "", story: str = ""):
    """Log a graded practice answer: `exercise` is the prep exercise's number or title, `score` out of 10
    (from the rubric), `missed` the rubric points the answer missed, `feedback` one or two lines. For an
    exercise that isn't in the prep, also give its topic, kind and capability (the broad skill: SQL, Statistics,
    System design…). In a study session, give its id as `session`. For a story question, give the story the
    user told as `story` (id or title). Call it after every graded answer.
    `learning` in the result says what it changed: the session completed and what comes next (a check, a 3rd
    check, or learned), or checks suggested for a new notion: tell the user."""
    attempt = practice.record(company, exercise, score, missed, feedback, topic, kind, capability, story)
    return {**attempt.model_dump(mode="json"), "learning": learning.on_attempt(attempt, session)}


# --------------------------------------------------------------------- mail

@action("mail.status")
def mail_status():
    """The user's email connection: whether the server can read email (`configured`), which mailboxes are
    connected (`accounts`: read-only Gmail and/or Outlook, each with its address, last check and error). Connecting happens
    in the app (Profile → Email): it needs the user's Google or Microsoft sign-in, which you can't do for them."""
    return mail.status()


@action("mail.check")
def mail_check():
    """Look at the emails received since the last check now (it also runs by itself every few minutes). Only
    emails naming one of the user's applications are read; each becomes a proposed update."""
    return mail.check()


@action("mail.inbox")
def mail_inbox():
    """News found in the user's email: `proposed` updates waiting for them (application, what happened, a
    one-line summary, interview date/time/place, and `action`: what applying it does), and recent ones applied or
    dismissed."""
    return mail.inbox()


@action("mail.apply")
def mail_apply(update: str):
    """Apply a proposed email update (its id from mail.inbox) when the user agrees: closes the application for a
    rejection, plans the interview step for an invite with a date, marks Applied for a confirmation, and logs the
    news from the company."""
    return mail.apply(update)


@action("mail.dismiss")
def mail_dismiss(update: str, reason: str = ""):
    """Dismiss a proposed email update: nothing changes. `reason`: wrong_application, wrong_kind, not_news,
    already_done or other (it tells the monitor what went wrong)."""
    return mail.dismiss(update, reason)


@action("company.heard")
def company_heard(company: str, channel: Literal["email", "call", "in_person", "linkedin", "other"], step: str = ""):
    """How the user heard of news they entered themselves (asked after they change a step): email, call, in_person,
    linkedin or other. For email, `mail` says whether Ezri had caught it (found), missed it, or not_connected."""
    return mail.heard(company, channel, step)


@action("mail.find_missed")
def mail_find_missed(company: str):
    """The user's recent emails that may be the one Ezri missed for this application, likeliest first (sender,
    subject, date, the email's preview), for the user to pick."""
    return mail.find_missed(company)


@action("mail.diagnose")
def mail_diagnose(company: str, message: str):
    """Why Ezri missed this email (`message`: its id from mail.find_missed): not checked yet, the filter didn't see
    the application's name, or the AI misread it; with the fixes the user can make."""
    return mail.diagnose(company, message)


@action("mail.fix_filter")
def mail_fix_filter(company: str, message: str, name: str = "", domain: str = ""):
    """Add another name (as emails write it) or email domain to an application, so emails like `message` are
    caught from now on. `works` says whether that email now would be."""
    return mail.fix_filter(company, message, name, domain)


@action("mail.correct")
def mail_correct(company: str, message: str, kind: str):
    """The AI misread this email: what it really was (application_received, rejection, interview_invite,
    next_step, offer, recruiter_message). Recorded to improve Ezri; only the kind, not the email."""
    return mail.correct(company, message, kind)


@action("mail.share", confirm=True)
def mail_share(message: str, note: str = ""):
    """Only when the user asks: share this one email (sender, subject, text) with the server's owner, to improve
    Ezri. Never call it on your own."""
    return mail.share(message, note)


@action("mail.disconnect", confirm=True)
def mail_disconnect(account: str = ""):
    """Stop reading one of the user's mailboxes (`account`: its id from mail.status; may be left out when only one
    is connected): forgets the access (Gmail: also asks Google to revoke it; Outlook: the user removes Ezri on their
    Microsoft account's consent page, `remove_access_at`)."""
    return mail.disconnect(account)


# ------------------------------------------------------------------ stories

@action("story.list")
def story_list():
    """The user's story bank: their true stories for "tell me about a time…" questions (Situation, Task, Action,
    Result, lesson), each with the competencies it answers, the master CV achievements it tells, the STAR parts
    still `missing` and its practice scores; `coverage`: the common competencies and the stories that answer
    each; `gaps`: common competencies with no story yet (what to write next)."""
    return stories.overview()


@action("story.get")
def story_get(story: str):
    """One story (id or title) with its achievements and practice."""
    s = stories.resolve(story)
    return stories.view(s, attempts=[a for a in practice.store.load().attempts if a.story_id == s.id])


@action("story.add")
def story_add(title: str, situation: str = "", task: str = "", action: str = "", result: str = "", lesson: str = "",
              competencies: list[str] = [], achievements: list[str] = []):
    """Save a new story in the bank. Only the user's own facts, in their words tidied up: never add a fact, number
    or outcome they didn't give. `title`: a short name they'll recognise. `situation` (context, 1-2 sentences),
    `task` (what was at stake, their responsibility), `action` (what THEY did, with "I"), `result` (outcome, with
    numbers when they have them), `lesson` (what they learned or would do differently). `competencies`: the
    questions it answers (see story.list's `coverage`; usually 2-3). `achievements`: ids of the master CV
    achievements it tells (from cv.master.get)."""
    return stories.view(stories.add(title, situation, task, action, result, lesson, competencies, achievements))


@action("story.update")
def story_update(story: str, title: Optional[str] = None, situation: Optional[str] = None,
                 task: Optional[str] = None, action: Optional[str] = None, result: Optional[str] = None,
                 lesson: Optional[str] = None, competencies: Optional[list[str]] = None,
                 achievements: Optional[list[str]] = None):
    """Change a story (id or title): only the fields given; lists replace the previous ones. Same rule as
    story.add: only facts the user gave."""
    return stories.view(stories.update(story, title=title, situation=situation, task=task, action=action,
                                       result=result, lesson=lesson, competencies=competencies,
                                       achievements=achievements))


@action("story.delete", confirm=True)
def story_delete(story: str):
    """Delete a story from the bank (id or title). Its practice answers stay in the practice log."""
    return stories.delete(story)


@action("learning.agenda")
def learning_agenda(days: int = 7):
    """Study sessions planned from now to `days` ahead (today's, then upcoming), checks suggested for new
    notions, and sessions just moved because they were missed (they move to the next free slot by themselves).
    `training`: the sessions booked to prepare an interview, those missed, those with no slot yet
    (`unscheduled`: training.slots), and proposals to offer (training.get)."""
    return learning.agenda(days)


@action("learning.courses")
def learning_courses(company: Optional[str] = None):
    """Courses (topics to learn, each a teach session then spaced checks), all or one application's: state
    (proposed, suggested, scheduled, done), outcome (learned, needs_work), sessions with times and scores."""
    return learning.courses(company)


@action("learning.session")
def learning_session(session: str):
    """How to run a study session: the topic, the exercise (teach) or the points the user missed last time
    (check: ask NEW questions that cover them), and step-by-step `instructions` to follow."""
    return learning.session_brief(session)


@action("learning.propose")
def learning_propose(company: str, exercises: Optional[list[str]] = None):
    """Propose study slots for an application's interview prep: one course per exercise (or the given exercise
    titles), each a teach session (estimated time) then check 1 (1-2 days later) and check 2 (3-4 days after
    check 1), in the user's free study time between now and the interview. Nothing is booked until
    learning.accept: show the proposal and ask first."""
    return learning.propose(company, exercises)


@action("learning.accept")
def learning_accept(company: Optional[str] = None, courses: Optional[list[str]] = None):
    """Book proposed courses (all of an application's, or the given course ids) or suggested checks (by course
    id): their sessions go on Today and in the calendar feed."""
    return learning.accept(company, courses)


@action("learning.decline")
def learning_decline(company: Optional[str] = None, courses: Optional[list[str]] = None):
    """Drop an application's proposed courses, or the given courses (proposed, suggested or scheduled): their
    planned sessions are freed."""
    return learning.decline(company, courses)


@action("learning.move")
def learning_move(session: str, start: Optional[str] = None):
    """Move a planned study session to `start` (YYYY-MM-DDTHH:MM, local time) or, without it, to the next free
    slot. Later checks of the course move too if they'd come too soon."""
    return learning.move(session, start)


@action("learning.complete")
def learning_complete(session: str, score: int, missed: list[str] = []):
    """Mark a study session done without a practice answer (practice.record with `session` does it by itself):
    score /10 and the rubric points missed."""
    return learning.complete(session, score, missed)


# ================================================================== training

@action("training.get")
def training_get(company: str, step: str):
    """The series of sessions that prepares one interview: flashcards (kind shock), a rehearsal, then flashcards
    again (check), with the length of each, its slot and its result. `proposals`: what the results call for
    (skip_check: session 1 was almost perfect; another_interview: a rehearsal wasn't passed; `existing` names the
    interview already available on the subject, "" = Codex has to write it). `subjects`: what else the job needs that
    no rehearsal is on. Before it is scheduled, the ids of the three sessions are shock, rehearsal and check."""
    return training.get(company, step)


@action("training.slots")
def training_slots(company: str, step: str, picks: dict[str, str] = {}):
    """Slots for each session still to do, in order, in the user's study hours before the interview: `start` (the one
    proposed) and `options`. `picks`: session id -> start (YYYY-MM-DDTHH:MM) the user already chose; the sessions
    after it follow, and `changed` says why a pick didn't fit. Books nothing. The app can't see the user's calendar."""
    return training.slots(company, step, picks)


@action("training.schedule")
def training_schedule(company: str, step: str, starts: dict[str, str]):
    """Book the slots the user chose: `starts` is session id -> start (YYYY-MM-DDTHH:MM, local time; any time, also
    outside the study hours). Also moves a session already booked. They show on Today and in the calendar feed."""
    return training.schedule(company, step, starts)


@action("training.calendar")
def training_calendar(company: str, step: str):
    """An interview's booked training sessions still to come, as calendar events (title, start/end, description), to
    add to the user's calendar. The app offers Google Calendar and .ics (Apple, Outlook) links on its Schedule tab."""
    return training.calendar_events(company, step)


@action("training.start")
def training_start(session: str):
    """Start or resume a training session. Flashcards: `todo` gives the numbers of the cards left to ask
    (flashcards.get, then flashcards.check or flashcards.mark each one). Rehearsal: call rehearsal.prompt with this
    `session`. Then training.complete."""
    return training.start(session)


@action("training.complete")
def training_complete(session: str, verdict: Literal["", "yes", "maybe", "no"] = "", weak: list[str] = [], notes: str = ""):
    """Finish a training session. Flashcards: scored from the answers given in it (a card not answered counts as not
    known). Rehearsal: `verdict`, would this interviewer pass the user (yes, maybe, no), the `weak` subjects, worst
    first, and `notes` in a line or two. Returns the plan: tell the user what its `proposals` offer."""
    return training.complete(session, verdict, weak, notes)


@action("training.add_interview")
def training_add_interview(company: str, step: str, subject: str, because: str = "", instead_of: str = ""):
    """Add a rehearsal on one subject (a domain or a keyword of the job) to an interview's training, to schedule next.
    Uses an interview on it the user hasn't had yet; when there is none, Codex writes one in the background (premium;
    often 5-15 min). Only when the user asks or agrees. `because`: the id of the rehearsal not passed that led to it.
    `instead_of`: the id of a session it replaces (the check, when session 1 was almost perfect)."""
    return training.add_interview(company, step, subject, because, instead_of)


@action("training.rewrite")
def training_rewrite(session: str):
    """Have Codex write new questions for a rehearsal on a subject, still to do: the last run failed, or the user
    wants other questions (premium, in the background)."""
    return training.rewrite(session)


@action("training.skip")
def training_skip(session: str, skipped: bool = True):
    """Skip a training session still to do, freeing its slot (skipped: false brings it back, to schedule again)."""
    return training.skip(session, skipped)


@action("training.dismiss")
def training_dismiss(company: str, step: str, proposal: str):
    """Turn down a proposal of training.get (its `key`): it isn't shown again."""
    return training.dismiss(company, step, proposal)


@action("training.cancel", confirm=True)
def training_cancel(company: str, step: str):
    """Delete an interview's training plan: its slots and its results (the flashcard answers stay)."""
    return training.cancel(company, step)


@action("practice.capabilities")
def practice_capabilities():
    """Progress per capability (SQL, Statistics, System design…): level now and at the start (average of the
    last / first 3 answers), change, best score, target and gap, and every answer over time. Furthest from
    target (or weakest) first. For "am I improving in X?" or "what should I work on?"."""
    return practice.capabilities()


@action("practice.set_target")
def practice_set_target(capability: str, target: Optional[int] = None):
    """Set the score /10 the user aims for on a capability (e.g. SQL: 8 before onsite interviews); no target
    removes it. New preps then focus on the capabilities furthest from their target."""
    return practice.set_target(capability, target)


@action("practice.rename_capability", confirm=True)
def practice_rename_capability(capability: str, to: str):
    """Rename a capability, or merge it into an existing one (e.g. "Stats" into "Statistics"): its answers,
    target and prep exercises move to `to`. A merge can't be undone."""
    return practice.rename(capability, to)


@action("practice.classify")
def practice_classify():
    """Sort practice answers that have no capability yet (logged before capabilities existed) into
    capabilities: by keywords, then the cheap model for the rest. Returns how many were sorted."""
    return practice.classify()


@action("practice.profile")
def practice_profile():
    """The user's training profile from their practice log: totals, scores by topic (weakest first), exercises
    done, and `to_review` (exercises whose last score is below 7, weakest first, with the points missed). Use it
    for "what should I review?", and to avoid repeating exercises already done well."""
    return practice.profile()


@action("practice.history")
def practice_history(company: Optional[str] = None):
    """Practice attempts, newest first (one application's if `company` is given): exercise, score /10, missed
    points, feedback, date."""
    return [a.model_dump(mode="json") for a in practice.history(company)]


@action("prep.status")
def prep_status():
    """Whether the 'Prepare interview' button can run here: premium account, Codex installed and signed in."""
    if not users.is_premium():
        return {"premium": False, "available": False, "reason": "Interview prep is for premium accounts."}
    return {"premium": True, **prep.codex_status(), "model": config.PREP_MODEL, "effort": config.PREP_EFFORT}


@action("prep.start")
def prep_start(company: str, exercises: int = 5, language: str = "", step: str = ""):
    """Start writing the interview prep for an application on the server (Codex with a strong model and web
    search; premium accounts only). Runs in the background for several minutes: check prep.get for the result.
    Replaces the previous prep (its file is archived). `language`: the language of the prep's text (e.g. Hebrew
    for an HR round in Hebrew). `step`: prepare that interview only (a phone screen, an HR or a manager
    interview…): its pitch, likely questions and sensitive points, built on the shared prep."""
    return _prep_view(prep.start(company, max(1, min(exercises, 10)), language, step=step))


@action("prep.brief")
def prep_brief(company: str, exercises: int = 5, language: str = "", step: str = ""):
    """For an AI client writing the prep itself (e.g. Codex or Claude through MCP): the coaching instructions,
    the application and CV context, and the JSON schema to fill. Follow the instructions (research with web
    search), then call prep.save with the JSON object. `step`: one interview's prep instead (save it with the
    same `step`)."""
    if step:
        return prep.step_brief(company, step, language)
    return prep.brief(company, max(1, min(exercises, 10)), language)


@action("prep.save")
def prep_save(company: str, result: dict, by: str = "assistant via MCP", step: str = ""):
    """Save an interview prep written from prep.brief: `result` must match the brief's output_schema. Replaces
    the previous prep (its file is archived) and writes Interview_Prep.md in the company folder. `step`: the
    interview it prepares, when the brief was for one."""
    if step:
        return _prep_view(prep.save_step(company, step, result, by))
    return _prep_view(prep.save(company, result, by))


# ================================================================ recordings

@action("recording.list")
def recording_list(company: str = ""):
    """An application's interview recordings (upload them in the app), or every application's without `company`
    (latest interview first; long, so name the company when only one matters): status, length, estimated and actual
    costs, speakers, `steps` (which are done, running, failed or next), and the debrief once analyzed (`score`: the
    average of its graded answers; overall_score: the verdict on the whole interview;
    timeline of strong and weak stretches, moments that went right or wrong,
    questions with graded answers, to improve, to revise, pathos, thank-you email)."""
    return [recordings.view(r) for r in recordings.list_for(company)] if company else recordings.everywhere()


@action("recording.get")
def recording_get(id: str):
    """One recording (see recording.list)."""
    return recordings.view(recordings.get(id))


@action("recording.transcript")
def recording_transcript(id: str):
    """The full transcript of a recording, each turn with its time, and [CANDIDATE] / [INTERVIEWER] labels when known."""
    return recordings.transcript(id)


@action("recording.process")
def recording_process(id: str, language: Optional[str] = None):
    """Do everything for a recording in the background: transcript, debrief, then flow map and comparison with the
    prep (billed: see the `cost` left in its `steps`). It stops once for the user to pick their voice
    (recording.choose_speaker), then goes on by itself. After a failure, or when a step is missing, it resumes there:
    finished steps are not paid again.
    `language`: the debrief's language ("" = the user's, from their profile; "interview" = the interview's)."""
    return recordings.view(recordings.process(id, language))


@action("recording.transcribe")
def recording_transcribe(id: str, language: str = ""):
    """Transcribe an uploaded recording (OpenAI, billed per minute: see its estimate_usd first), in the
    background. Then the user picks their voice (recording.choose_speaker), and the debrief and the map follow.
    `language`: the debrief's language ("" = the user's, from their profile; "interview" = the interview's)."""
    return recordings.view(recordings.transcribe(id, language))


@action("recording.choose_speaker")
def recording_choose_speaker(id: str, me: str):
    """Say which speaker label (A, B…) is the user, then write the debrief, grade the answers and map the
    conversation (background)."""
    return recordings.view(recordings.choose_speaker(id, me))


@action("recording.reanalyze")
def recording_reanalyze(id: str, language: Optional[str] = None):
    """Write the debrief again (e.g. in another language); replaces its graded answers in the practice log. The
    flow map is redone only when there is none in that language."""
    return recordings.view(recordings.reanalyze(id, language))


@action("recording.flow")
def recording_flow(id: str):
    """Map a debriefed interview's conversation (background, a few cents: estimate_usd.flow): its subjects, which one
    brought up which, who steered, each with the average score of the debrief's questions asked during it.
    The debrief doesn't change. Read it in recording.get (`flow`)."""
    return recordings.view(recordings.map_flow(id))


@action("recording.compare")
def recording_compare(id: str):
    """Compare a debriefed interview with its prep (background, a few cents: estimate_usd.prep). Read it in
    recording.get: `prep_check` says for each question whether it was prepared (coverage: prepared = a card, likely
    question or exercise asked the same; subject = only its subject was; new = not prepared), which subjects came up
    and what was not asked; `next_note` is the note for the next interview (kept if the user edited it)."""
    return recordings.view(recordings.compare_prep(id))


@action("recording.save_note")
def recording_save_note(id: str, text: str):
    """Save the user's version of the note for the next interview at that company (markdown). Later preps read it."""
    return recordings.view(recordings.save_note(id, text))


@action("recording.delete", confirm=True)
def recording_delete(id: str):
    """Delete a recording, its audio file and the practice answers graded from it."""
    recordings.delete(id)
    return {"deleted": id}


# ===================================================================== today

@action("today.get")
def today_get():
    """What to do now: interviews in the next 14 days (with prep status, readiness 0-100, and `to_schedule`: has
    flashcards but no training planned, offer training.slots) and the one to train for first, applications not
    applied yet (oldest first), follow-ups due and "probably no answer" (rules by stage: see services/rules.py),
    interviews to debrief, recordings waiting for the user, what came back recently, what to review, the week in
    numbers."""
    return today.summary()


@action("today.snooze")
def today_snooze(company: str, days: int = rules.SNOOZE_DAYS):
    """Hide an application's nudges on Today (follow-up, probably no answer, still interested?) for `days` days
    (0 = show them again)."""
    c = companies.resolve(company)
    until = rules.snooze_until(max(1, min(days, 90))) if days > 0 else None
    return companies.update_company(c.id, snooze_until=until).view()


# ================================================================== calendar

@action("calendar.event")
def calendar_event(company: str, step: str):
    """A scheduled step as a calendar event (title, start/end, all_day, location, description), to add it to
    the user's calendar. The app offers Google Calendar and .ics (Apple, Outlook) buttons on the step."""
    c, n = calendar.for_step(company, step)
    return calendar.event(c, n)


@action("calendar.upcoming")
def calendar_upcoming():
    """Upcoming scheduled interviews (open applications), soonest first: company, step, date, time, location."""
    return [{"company_id": c.id, "company": c.name, "step_id": n.id, "step": n.name, "date": n.date, "time": n.time,
             "duration_min": n.duration_min, "location": n.location} for c, n in calendar.upcoming()]


# ============================================================= notifications

@action("push.key")
def push_key():
    """The server's public key, for a browser to subscribe to notifications."""
    return {"public_key": push.public_key()}


@action("push.subscribe")
def push_subscribe(subscription: dict, timezone: str = "UTC", device: str = "", replaces: str = ""):
    """Register this device for notifications (prep ready, debrief ready, interview and follow-up reminders);
    turns them on for the person. `replaces`: the device's previous endpoint, when its browser changed it."""
    return push.subscribe(subscription, timezone, device, replaces)


@action("push.unsubscribe")
def push_unsubscribe(endpoint: str = "", everywhere: bool = False):
    """Stop notifications on one device, or (`everywhere`) turn them off for the person on every device."""
    return push.unsubscribe(endpoint, everywhere)


@action("push.status")
def push_status(endpoint: str = ""):
    """Whether the person has notifications on, how many devices get them, and whether this device does."""
    return push.status(endpoint)


@action("push.devices")
def push_devices():
    """The devices that receive this person's notifications."""
    return push.devices()


@action("push.test")
def push_test():
    """Send a test notification to this person's devices."""
    return {"sent": push.notify("Notifications are on", "You'll get interview reminders and prep/debrief alerts here.",
                                "/#/", tag="test")}


# ===================================================================== costs

@action("usage.report")
def usage_report(days: int = 30):
    """AI costs from the usage the providers reported, at list prices: this month and last month, by provider,
    feature and model, per day, the latest calls, and (owner, several users) per person. Codex preps are $0
    (ChatGPT plan). Estimates: the providers' bills are the reference."""
    return usage.report(max(1, min(days, 365)))


@action("usage.averages")
def usage_averages():
    """Average cost per use of the main AI features, from this person's history (for estimates)."""
    names = ["chat.send", "chat.resolve", "cv.import.parse", "cv.keywords.match_job", "cv.summary.review",
             "cv.variant.draft", "workflow.new_application", "recording.transcribe", "recording.analyze", "recording.flow"]
    return {n: a for n in names if (a := usage.average_cost(n))}


# ============================================================== applications

def _app(c) -> dict:
    return {"id": c.id, "name": c.name, "position": c.position, "status": c.status,
            "stage": c.process.stage(), "days_since_update": c.days_since_update()}


@action("application.find")
def application_find(query: str):
    """Find applications by company name and/or position ("nimbus", "Nimbus AI scientist", "applied ai").
    Returns id, name, position, status and stage, best match first. Process tools also accept the name directly."""
    return [_app(c) for c in companies.find_applications(query)]


@action("application.save_job_description")
def application_save_job_description(company: str):
    """Write (or refresh) Job_Description.md in the company's folder from the stored job description.
    Done automatically when the description is set; use this to re-save it on demand."""
    c = companies.save_job_description(company)
    return {"company": c.name, "file": c.job_description_file, "saved_at": c.job_description_saved_at}


@action("cv.summary.review")
def cv_summary_review(company: str, summary: Optional[str] = None, facts: str = ""):
    """Check whether the CV summary fits an application's job description: verdict + score, strengths,
    requirements the summary misses (`missing_but_in_cv`: the CV has evidence; `gaps`: it doesn't), and a
    suggested rewrite using only facts from the CV (or `facts` the user gave). Reviews the application's tailored
    summary if it has one, else the master summary; or pass `summary` to review a draft. Saves nothing: when the
    summary doesn't fit, the rewrite comes back in `proposals` (in the chat: already shown for the user's approval,
    for this application only)."""
    review = summary_service.review_summary(company, summary, facts)
    return {**review, **summary_service.proposal_from_review(review)}


@action("company.set_cv_summary", confirm=True)
def company_set_cv_summary(company: str, summary: str):
    """Use this summary in this application's CVs only (the master CV summary is unchanged).
    An empty summary goes back to the master one. Regenerate the CV afterwards to apply it."""
    c = summary_service.set_summary(company, summary)
    return {"company": c.name, "cv_summary": c.cv_summary or "(master CV summary)"}


@action("company.set_cv_include")
def company_set_cv_include(company: str, bullet_id: str, include: bool = True):
    """Force an achievement (bullet id) into this application's CVs, never cut to fit the page (include=false
    stops forcing it). For this application only: the master CV's pin is unchanged. Regenerate the CV to apply."""
    c = companies.resolve(company)
    master_cv._find_bullet(master_cv.get_master(), bullet_id)  # NotFound for an unknown id
    ids = [i for i in c.cv_include if i != bullet_id] + ([bullet_id] if include else [])
    c = companies.update_company(c.id, cv_include=ids)
    return {"company": c.name, "cv_include": c.cv_include}


@action("company.set_cv_title", confirm=True)
def company_set_cv_title(company: str, title: str):
    """Use this title under the name in this application's CVs instead of the job's title (which CVs use by
    default); the master CV is unchanged. An empty title goes back to the job's title. Regenerate the CV afterwards."""
    c = companies.resolve(company)
    c = companies.update_company(c.id, cv_title=" ".join(title.split())[:80])
    return {"company": c.name, "cv_title": c.cv_title or "(master CV title)"}


@action("analytics.summary")
def analytics_summary():
    """Job search analytics: totals (applied, responses, interviews, technical interviews, offers, closed),
    rates, funnel, at which step closed applications stopped, timing (days searching, to first response,
    to offer, to close), weekly applications, and results by source and work model."""
    return analytics.summary()


# ================================================================= process
# `company`: application id, or company name / position. `step`: step id, or step name.

def _step_changed(c) -> dict:
    """After a step change: a technical interview just scheduled starts its interview prep (see prep.auto_start)."""
    prep.auto_start(c)
    return _process_view(c)


def _process_view(c) -> dict:
    return {**_app(c), "outline": c.process.outline(), "nodes": c.process.nodes, "edges": c.process.edges}


@action("process.get")
def process_get(company: str):
    """An application's process graph: an `outline` (one line per step: state, name, date, next steps, id),
    plus the raw nodes and edges. Every step also leads to the Rejected/Closed node. Status and stage are derived."""
    return _process_view(companies.resolve(company))


@action("process.add_step")
def process_add_step(company: str, name: str, after: Optional[str] = None, before: Optional[str] = None,
                     state: NodeState = "todo", date: Optional[str] = None, notes: str = "",
                     kind: Literal["step", "offer"] = "step", time: Optional[str] = None, location: str = "",
                     duration_min: int = 60):
    """Add a step. With `after` and `before` (two linked steps): inserted between them. With only `after`: right
    after it. With only `before`: right before it. With neither: at the end. state: todo (off), planned
    (scheduled, give a date), done. kind "offer": reaching this step means an offer. For a scheduled interview
    also give `time` ("14:30", local), `duration_min` and `location` (address or video link): it can then be
    added to the user's calendar."""
    c, _ = companies.add_step(company, name, after=after, before=before, state=state, date=date, notes=notes, kind=kind,
                              time=time, location=location, duration_min=duration_min)
    return _step_changed(c)


@action("process.add_branch")
def process_add_branch(company: str, from_step: str, name: str, join: Optional[str] = None,
                       state: NodeState = "todo", date: Optional[str] = None, notes: str = ""):
    """Add an alternative path starting at `from_step` (e.g. a parallel take-home test). With `join`, the branch
    leads back into that step; without it, the branch is a dead end."""
    c, _ = companies.add_step(company, name, branch_from=from_step, join=join, state=state, date=date, notes=notes)
    return _step_changed(c)


@action("process.update_step")
def process_update_step(company: str, step: str, fields: StepPatch):
    """Change a step: name, state (todo/planned/done), date, time ("14:30"), duration_min, location (address or
    video link), notes, kind (step/offer), interview_format (how the interview is run: screen, high_level,
    live_coding, system_design, take_home, case_study, general; "" = guessed; its prep follows it)."""
    c, _ = companies.update_step(company, step, **_patch(fields))
    return _step_changed(c)


@action("process.set_state")
def process_set_state(company: str, step: str, state: NodeState, date: Optional[str] = None):
    """Mark a step todo (off), planned (scheduled) or done (on). Typical: process.set_state(company="Nimbus",
    step="Applied", state="done") once the user says they applied."""
    fields = {"state": state, **({"date": date} if date else {})}
    c, _ = companies.update_step(company, step, **fields)
    return _step_changed(c)


@action("process.close")
def process_close(company: str, reason: str = "", date: Optional[str] = None):
    """The job is closed for this application (rejected, withdrawn, position filled): turns the
    Rejected/Closed node on (red) and the status becomes Rejected."""
    c = companies.resolve(company)
    fields = {"state": "done", "date": date or companies.today(), **({"notes": reason} if reason else {})}
    c, _ = companies.update_step(c.id, c.process.closed.id, **fields)
    return _step_changed(c)


@action("process.reopen")
def process_reopen(company: str):
    """Undo process.close: turns the Rejected/Closed node off again."""
    c = companies.resolve(company)
    c, _ = companies.update_step(c.id, c.process.closed.id, state="todo")
    return _step_changed(c)


@action("process.move")
def process_move(company: str, status: Literal["Not applied", "Applied", "In process", "Offer", "Rejected"],
                 step: Optional[str] = None, new_step: Optional[str] = None):
    """Move an application to a status (the board's columns) by turning its steps on or off. Moving back turns
    later steps off. "In process" needs `step` (a later step that happened) or `new_step` (a name: added after
    the last done step), unless it already is. Prefer process.set_state when the user names the step."""
    c, _ = companies.move_to(company, status, step=step, new_step=new_step)
    return _step_changed(c)


@action("process.delete_step", confirm=True)
def process_delete_step(company: str, step: str):
    """Delete a step; the steps before it are reconnected to the steps after it."""
    c, _ = companies.delete_step(company, step)
    return _step_changed(c)


@action("process.reset", confirm=True)
def process_reset(company: str):
    """Replace an application's process with the default one (all steps off)."""
    c, _ = companies.reset_process(company)
    return _step_changed(c)


# ================================================================ master CV

@action("cv.master.get")
def cv_master_get():
    """The whole master CV: profile, experiences and projects with their tagged bullets, education, skills,
    languages, and `sections` (the order of the CV's sections on the page)."""
    return master_cv.get_master()


@action("cv.headline.list")
def cv_headline_list():
    """The title variants of the master CV (title + summary, one default). For each application the closest one
    to the job is used automatically; see cv.headline.for_application."""
    return [h.model_dump() for h in headlines.variants()]


@action("cv.headline.add", confirm=True)
def cv_headline_add(title: str, summary: str = "", keywords: list[str] = [], make_default: bool = False):
    """Add a title variant (e.g. "Data Scientist") with its own summary, built only from the CV's facts.
    `keywords`: hint words that point to it (e.g. "machine learning", "experimentation")."""
    return headlines.add(title, summary, keywords, make_default).model_dump()


@action("cv.headline.update", confirm=True)
def cv_headline_update(id: str, title: Optional[str] = None, summary: Optional[str] = None,
                       keywords: Optional[list[str]] = None, make_default: Optional[bool] = None):
    """Change a title variant (its title, summary, hint words), or make it the default."""
    return headlines.update(id, title, summary, keywords, make_default).model_dump()


@action("cv.headline.delete", confirm=True)
def cv_headline_delete(id: str):
    """Delete a title variant (at least one stays)."""
    return [h.model_dump() for h in headlines.delete(id)]


@action("cv.headline.for_application")
def cv_headline_for_application(company: str):
    """What an application's CV shows at the top: the title (`title_from`: the application's own, the job's title,
    or the variant's when the job has none) and the summary (the application's own, or the variant's: pinned,
    closest to the job, or default)."""
    return headlines.effective(company)


@action("company.set_cv_headline")
def company_set_cv_headline(company: str, headline_id: str = ""):
    """Use this title variant for this application's CVs ("" = the closest one, picked automatically)."""
    return headlines.pin(company, headline_id)


@action("profile.get")
def profile_get():
    """The user: name (first and last), greeting name, email, phone, location, LinkedIn, GitHub, personal website
    (the CV header), what they look for (target roles, seniority, locations,
    work models, max commute), salary expectation, notice period, start date, language, weekly goals."""
    return profile.get()


@action("profile.update")
def profile_update(first_name: Optional[str] = None, last_name: Optional[str] = None, name: Optional[str] = None,
                   preferred_name: Optional[str] = None, linkedin: Optional[str] = None,
                   github: Optional[str] = None, website: Optional[str] = None,
                   email: Optional[str] = None, phone: Optional[str] = None, location: Optional[str] = None,
                   target_roles: Optional[list[str]] = None, seniority: Optional[str] = None,
                   locations: Optional[list[str]] = None, work_models: Optional[list[WorkModel]] = None,
                   max_commute_min: Optional[int] = None, salary_expectation: Optional[str] = None,
                   notice_period: Optional[str] = None, available_from: Optional[str] = None,
                   language: Optional[str] = None, interview_language: Optional[str] = None,
                   goals: Optional[WeeklyGoals] = None,
                   study: Optional[StudyHours] = None):
    """Change the user's profile (only the fields given): first and last name, email, phone, location (where they
    live, on the CV), LinkedIn, GitHub and personal website: every CV's header (the links print after the contact
    line, LinkedIn then GitHub then website; "" removes one); the names name the CV files,
    first-last-position-company; `name` = a full name, split at the first space, prefer first_name and
    last_name), greeting name,
    what they look for (target roles, seniority, locations, work models, max commute: jobs outside get a
    warning), salary expectation (default for new applications), notice period, available from (YYYY-MM-DD),
    `language` (everything the AI writes for them comes back in it: English, French, Hebrew…), interview_language
    (preps and rehearsals, "" = the same), weekly goals (applications, practice answers), and `study`: `free`, the hours
    they can study on each day of the week, {"mon": ["07:00-08:30", "19:00-22:00"], ..., "sun": []} (only the days
    given change; [] = never that day; any other hour is never proposed), and `max_per_day_min`."""
    return profile.update(first_name=first_name, last_name=last_name, name=name, linkedin=linkedin,
                          github=github, website=website, email=email, phone=phone, location=location,
                          preferred_name=preferred_name, target_roles=target_roles,
                          seniority=seniority, locations=locations, work_models=work_models,
                          max_commute_min=max_commute_min, salary_expectation=salary_expectation,
                          notice_period=notice_period, available_from=available_from,
                          language=language, interview_language=interview_language, goals=goals, study=study)


@action("company.referral")
def company_referral(company: str, referee: Optional[str] = None, asked: bool = True,
                     outcome: Optional[Literal["referred", "no_answer"]] = None):
    """Referral tracking for an application: set who refers you (`referee`), and/or record that you asked them
    now (asked=true; 24 hours later without applying, a notification and Today ask whether they answered).
    asked=false clears it. Once you know: outcome="referred" (they referred you: marks Applied done and notes
    the referral) or outcome="no_answer" (keeps them in referees_tried and clears the referee, to find a new one;
    then apply directly with process.set_state, or set the next referee)."""
    c = companies.resolve(company)
    if outcome:
        if not c.referee.strip():
            raise ValueError("This application has no referee")
        if outcome == "no_answer":
            companies.update_company(c.id, fetch_logo=False, referee="", referral_asked_at=None,
                                     referees_tried=[*c.referees_tried, c.referee.strip()])
            companies.log_update(c.id, by="me", note=f"No answer from {c.referee.strip()} about the referral")
            return companies.get_company(c.id).view()
        source = {"source_type": "Referral / network"} if not c.source_type else {}
        source.update({"source_detail": c.referee.strip()} if not c.source_detail else {})
        if source:
            companies.update_company(c.id, fetch_logo=False, **source)
        step = rules.applied_step(c)
        if step and step.state != "done":
            c, _ = companies.update_step(c.id, step.id, state="done", date=companies.today())
            _step_changed(c)
        companies.log_update(c.id, by="me", note=f"Referred by {c.referee.strip()}")
        return companies.get_company(c.id).view()
    fields = {"referee": " ".join(referee.split())} if referee is not None else {}
    if asked and not (fields.get("referee") or c.referee):
        raise ValueError("Add the referee's name first")
    fields["referral_asked_at"] = datetime.now().isoformat(timespec="seconds") if asked else None
    c = companies.update_company(c.id, **fields)
    if asked:
        companies.log_update(c.id, by="me", note=f"Asked {c.referee} for a referral")
    return companies.get_company(c.id).view()


@action("cv.profile.update", confirm=True)
def cv_profile_update(fields: ProfilePatch):
    """Update the CV header/profile (first_name and last_name: `name` follows them; contacts). For name, contacts
    and links prefer profile.update (the Profile page, where the user edits them; same data).
    The title and summary are title variants (cv.headline.*):
    a title/summary given here changes the default variant."""
    changes = _patch(fields)
    title, summary = changes.pop("title", None), changes.pop("summary", None)
    if title is not None or summary is not None:
        d = headlines.default()
        if d:
            headlines.update(d.id, title, summary)
        else:
            headlines.add(title or "Title", summary or "", make_default=True)
    return master_cv.update_profile(**changes) if changes else master_cv.get_master().profile


@action("cv.experience.add")
def cv_experience_add(company: str, role: str = "", location: str = "", start: str = "",
                      end: str = "", position: Optional[int] = None):
    """Add a job/experience to the master CV (bullets are added separately with cv.bullet.add)."""
    return master_cv.add_experience(company, role, location, start, end, position)


@action("cv.experience.update")
def cv_experience_update(id: str, fields: ExperiencePatch):
    """Update an experience's company, role, location or dates."""
    return master_cv.update_experience(id, **_patch(fields))


@action("cv.experience.delete", confirm=True)
def cv_experience_delete(id: str):
    """Delete an experience and all its bullets."""
    master_cv.delete_experience(id)
    return {"deleted": id}


@action("cv.experience.move")
def cv_experience_move(id: str, offset: int):
    """Reorder experiences (-1 = up, +1 = down)."""
    master_cv.move_experience(id, offset)
    return {"moved": id}


@action("cv.project.add")
def cv_project_add(name: str, role: str = "", link: str = "", start: str = "", end: str = "",
                   position: Optional[int] = None):
    """Add a project to the master CV's Projects section: important work done outside a company (personal,
    academic, freelance, open source). `role` = optional role or context ("Master's thesis", "Maintainer"),
    `link` = optional URL (repository, demo, paper). Its bullets are added with cv.bullet.add (experience_id =
    the project's id) and work like an experience's: keywords, wordings, matching, one-page trimming."""
    return master_cv.add_project(name, role, link, start, end, position)


@action("cv.project.update")
def cv_project_update(id: str, fields: ProjectPatch):
    """Update a project's name, role/context, link or dates."""
    return master_cv.update_project(id, **_patch(fields))


@action("cv.project.delete", confirm=True)
def cv_project_delete(id: str):
    """Delete a project and all its bullets."""
    master_cv.delete_project(id)
    return {"deleted": id}


@action("cv.project.move")
def cv_project_move(id: str, offset: int):
    """Reorder projects (-1 = up, +1 = down)."""
    master_cv.move_project(id, offset)
    return {"moved": id}


@action("cv.sections.set")
def cv_sections_set(sections: list[str]):
    """Set the order of the CV's sections below the header, e.g. ["summary", "skills", "projects", "experience",
    "education", "languages"] to put Projects above Professional Experience. Names: summary, skills, experience,
    projects, education, languages: give all six. Every generated CV follows it (default: Projects right under
    Professional Experience); a section left out goes back right after the one it follows by default; an empty
    section is not printed."""
    return master_cv.set_sections(sections)


@action("cv.font.list")
def cv_font_list():
    """The CV's font (`current`) and the fonts that can be chosen (`fonts`: installed where the PDFs are made)."""
    from .cv_templates import fonts
    return {"current": master_cv.get_master().font, "default": fonts.DEFAULT_FONT, "fonts": fonts.available()}


@action("cv.font.set")
def cv_font_set(font: str):
    """Change the font of every CV (one of cv.font.list's fonts; default STIX Two Text). Lines are measured in the
    new font, so the one-page fit stays right."""
    return master_cv.set_font(font)


@action("cv.bullet.add", confirm=True)
def cv_bullet_add(experience_id: str, text: str, keywords: list[str] = [], pinned: bool = False,
                  priority: int = 0, lead: str = "", group: str = "", parts: Optional[BulletParts] = None):
    """Add a bullet point under an experience or a project (`experience_id` = either one's id).
    `keywords` tag it for matching job descriptions;
    `pinned` bullets are always included; higher `priority` bullets are kept longer when trimming to one page.
    Optional `lead` is a bold label shown before the text ("Copilot:"); `group` puts the bullet under a
    project sub-heading inside the experience. `parts` keeps the What / How / Result facts it was built from
    (cv.bullet.compose)."""
    return master_cv.add_bullet(experience_id, text, keywords, pinned, priority, lead, group, parts)


@action("cv.bullet.update", confirm=True)
def cv_bullet_update(id: str, fields: BulletPatch):
    """Update a bullet's text, keywords, pinned flag, priority or `parts` (its What / How / Result facts)."""
    return master_cv.update_bullet(id, **_patch(fields))


@action("cv.variant.add", confirm=True)
def cv_variant_add(bullet_id: str, text: str, lead: Optional[str] = None, keywords: Optional[list[str]] = None):
    """Add another wording to an achievement (same facts, different keywords). A CV uses at most one wording
    per achievement: the one covering most of the job's keywords. Lead defaults to the main wording's;
    keywords default to the known keywords written in the text."""
    return master_cv.add_variant(bullet_id, text, lead, keywords)


@action("cv.variant.update", confirm=True)
def cv_variant_update(id: str, fields: VariantPatch):
    """Update a wording's text, lead or keywords."""
    return master_cv.update_variant(id, **_patch(fields))


@action("cv.variant.delete", confirm=True)
def cv_variant_delete(id: str):
    """Delete one wording of an achievement (the main wording stays)."""
    master_cv.delete_variant(id)
    return {"deleted": id}


@action("cv.variant.draft")
def cv_variant_draft(bullet_id: str, keywords: list[str] = [], count: int = 3, facts: str = ""):
    """Ask the AI for new wordings of an achievement built AROUND `keywords` (the job's words), changing as little
    as possible. Nothing is saved: show the drafts to the user; save the ones they accept with cv.variant.add.
    Every draft returned uses a target keyword (`covers`); drafts that don't, or that add numbers not in the
    original (or in `facts`, extra true details from the user), are rejected automatically. Each draft has
    `edit` ("swap": only the keyword's phrase changed, "restructure": reworded) and `swaps` (other words the user
    may swap 1-to-1). No draft = the keyword can't be said truthfully there: say so."""
    return draft_runs.traced("variants", f"Variant with {', '.join(keywords) or 'other words'}",
                             lambda: wording.draft_variants(bullet_id, keywords, count, facts),
                             bullet_id=bullet_id, keywords=keywords, count=count, facts=facts)


@action("cv.bullet.compose")
def cv_bullet_compose(what: str, how: str = "", result: str = "", lead: str = "", keywords: list[str] = [],
                      owner_id: str = ""):
    """Write an achievement from the user's facts with the What / How / Result method: `what` they did (action
    verb + the thing), `how` (methods, tools, scale: "by …-ing"), `result` (numbers, or the goal it served).
    Returns 3 drafts (how-led, result-first, compact) working in `keywords` where the facts support them. Only the
    user's facts: drafts adding numbers are rejected. Nothing is saved: show the drafts; save the chosen one with
    cv.bullet.add (experience_id = `owner_id`, parts = the facts) or as a wording with cv.variant.add."""
    return draft_runs.traced("compose", f"New bullet: {what}"[:200],
                             lambda: bullet_builder.compose(what, how, result, lead, keywords, owner_id),
                             what=what, how=how, result=result, lead=lead, keywords=keywords, owner_id=owner_id)


@action("cv.keywords.place")
def cv_keywords_place(keywords: list[str]):
    """For a job's words the user confirms are true for them (e.g. gaps), find the existing achievements where
    each can be written by changing a few words, and draft those wordings (built around the word). Returns
    `placements` (achievement, keywords, drafts) and `no_slot` (keywords no achievement truthfully says: a new
    achievement is needed, cv.bullet.compose with the user's facts). Nothing is saved: keep with cv.variant.add."""
    return draft_runs.traced("placement", f"Where {', '.join(keywords)} fit", lambda: bullet_builder.place(keywords),
                             keywords=keywords)


@action("cv.drafts.feedback")
def cv_drafts_feedback(run_id: str, rating: Optional[Literal["up", "down"]] = None, reasons: list[str] = [],
                       comment: str = ""):
    """The user's thumbs up/down on AI drafts of CV wordings (the `run_id` returned by cv.variant.draft,
    cv.keywords.place or cv.bullet.compose); rating null removes it. A thumbs down (reasons: ids of
    telemetry.flags.USER_REASONS) goes to the review queue. Hidden from the assistant and MCP: the user's own rating."""
    return draft_runs.feedback(run_id, rating, reasons, comment)


@action("cv.bullet.delete", confirm=True)
def cv_bullet_delete(id: str):
    """Delete a bullet point."""
    master_cv.delete_bullet(id)
    return {"deleted": id}


@action("cv.education.set", confirm=True)
def cv_education_set(items: list[Education]):
    """Replace the education list."""
    return master_cv.set_education([i.model_dump() for i in items])


@action("cv.languages.set", confirm=True)
def cv_languages_set(languages: list[str]):
    """Replace the spoken languages list, e.g. ["French (Native)", "English (Fluent)"]."""
    return master_cv.set_languages(languages)


@action("cv.skills.set", confirm=True)
def cv_skills_set(groups: list[SkillGroup]):
    """Replace the skill groups (e.g. {name: 'Languages', items: ['Python', 'SQL']})."""
    return master_cv.set_skills([g.model_dump() for g in groups])


# =================================================================== import

@action("cv.import.parse")
def cv_import_parse(file_path: Optional[str] = None, text: Optional[str] = None):
    """Read an existing CV (.docx, .pdf, .txt: give `file_path`, or paste `text`) and structure it
    with the LLM into a draft master CV (profile, experiences and projects with keyword-tagged bullets,
    education, skills; a "Projects" section lands in projects). Nothing is saved: review the draft, then call
    cv.import.apply."""
    if not (file_path or text):
        raise ValueError("Give file_path or text")
    if file_path:
        path = Path(file_path).expanduser().resolve()
        if users.current() and not path.is_relative_to(users.data_dir().resolve()):  # friends: own files only
            raise ValueError("Upload the file first: only your own uploaded files can be read")
    draft = cv_import.parse_cv(text or cv_import.extract_text(path))
    return {"draft": draft, "stats": {
        "experiences": len(draft.experiences),
        "projects": len(draft.projects),
        "bullets": sum(len(e.bullets) for e in draft.bullet_owners()),
        "education": len(draft.education),
        "skills": sum(len(g.items) for g in draft.skills)}}


@action("cv.import.apply", confirm=True)
def cv_import_apply(draft: MasterCV, mode: ImportMode = "merge"):
    """Save a draft from cv.import.parse into the master CV. `merge` adds what is new and fills empty
    profile fields; `replace` overwrites profile, experiences, projects, education and skills."""
    return cv_import.apply_import(draft, mode)


# ================================================================= keywords

@action("cv.keywords.list")
def cv_keywords_list():
    """All keywords known to the master CV (bullet tags, skills and extra keywords)."""
    return master_cv.keyword_vocabulary()


@action("cv.keywords.match_job")
def cv_keywords_match_job(text: str, use_ai: bool = True, company: Optional[str] = None):
    """Best way to pick CV keywords: match a job description against the master CV. Returns `matches`
    (job requirement -> terms written in your CV that cover it, via exact words, synonym groups and,
    if an OpenAI key is set, AI mapping: same thing, synonym or concrete instance only), `reword` (gaps
    fixable with a variant: the CV says it with OTHER words, but an ATS searches the job's word or a form of it,
    so each needs a wording of one of its `reword_bullets` that uses the job's word: cv.variant.draft), `gaps`
    (outright gaps: nothing in your CV says it) and `keywords` (ready to pass to cv.generate).
    A LinkedIn page pasted whole is reduced to the job.
    Give `company` when `text` is that application's job description: the requirements are kept for its
    match score (cv.match_score)."""
    text = jobs.clean_posting(text, companies.resolve(company).job_url if company else "")
    result = jd_match.match_job_description(text, use_ai)
    if company:
        cv_score.remember(companies.resolve(company).id, text, result)
    return result


@action("cv.match_score")
def cv_match_score(company: str, use_ai: bool = False):
    """Match score of the application's latest generated CV: `score` = % of the job's requirements written in
    that CV (required ones weigh double), `best` = % your master CV covers (the most tailoring can reach), and
    the requirements `covered`, `cut` (in your master CV but left out of this CV, usually to fit one page) and
    `missing` (nothing in your CV covers them: don't claim them). use_ai=true reads the requirements with AI
    (better, costs a call; then kept). Computed automatically each time a CV is generated."""
    return cv_score.for_company(company, use_ai)


@action("cv.keywords.suggest")
def cv_keywords_suggest(word: str):
    """Closest terms written in your CV for a typed keyword (fixes typos and spelling variants)."""
    return jd_match.suggest(word)


@action("cv.keywords.detect")
def cv_keywords_detect(text: str, lead: str = ""):
    """Known keywords that appear in a bullet's text: use them as the bullet's tags."""
    return master_cv.detect_keywords(text, lead)


@action("cv.keywords.missing")
def cv_keywords_missing():
    """Bullet tags that are not written in the bullet's text (they never match: rewrite or remove)."""
    return master_cv.missing_tags()


@action("cv.synonyms.set", confirm=True)
def cv_synonyms_set(groups: list[list[str]]):
    """Replace the synonym groups, e.g. [["LLM", "Large Language Model"], ["RAG", "Retrieval-Augmented Generation"]].
    A job description using any term of a group selects bullets containing any other term of it."""
    return master_cv.set_synonyms(groups)


@action("cv.keywords.set_extra", confirm=True)
def cv_keywords_set_extra(keywords: list[str]):
    """Replace the list of extra keywords to watch for in job descriptions."""
    return master_cv.set_extra_keywords(keywords)


@action("cv.keywords.extract")
def cv_keywords_extract(text: str):
    """Find which known keywords appear in a job description (most frequent first)."""
    return master_cv.extract_keywords(text)


# =============================================================== generation

@action("cv.preview")
def cv_preview(keywords: list[str], keep_unmatched_roles: bool = True, template: Optional[str] = None,
               required: list[str] = [], company: Optional[str] = None, include: list[str] = []):
    """Dry run: every achievement in the wording that best fits these keywords, and which would be cut to
    fit one page (those matching no keyword go first). `required` keywords (must-haves) weigh double. With `company`,
    that application's tailored summary and forced achievements (cv_include) are used. `include`: more achievement
    ids forced in (`forced`, never cut)."""
    c = companies.resolve(company) if company else None
    cv = cv_builder.select_bullets(keywords, keep_unmatched_roles, required,
                                   include=[*(c.cv_include if c else []), *include])
    cv_builder.use_summary(cv, c)
    cv_builder.fit_estimate(cv, template)
    return cv


@action("cv.generate_general")
def cv_generate_general(template: Optional[str] = None):
    """Generate a general CV (Word + PDF), not tailored to any job: e.g. for a headhunter or networking.
    All achievements in their main wording, cut to one page by priority. Saved in the "Master CV" folder."""
    return cv_builder.generate_general(template)


@action("cv.generate_full")
def cv_generate_full(template: Optional[str] = None):
    """Generate the WHOLE master CV (Word + PDF) to proofread it: every achievement in its main wording and every
    project, nothing cut, several pages if needed. Not for sending: use cv.generate_general for a one-page CV.
    Saved in the "Master CV" folder with "-Full" in its name."""
    return cv_builder.generate_full(template)


@action("cv.keywords.importance")
def cv_keywords_importance(limit: int = 30):
    """The keywords the user's applications asked for most (`applications` = how many jobs asked for it,
    `required` = how many required it), `strong` ones (asked often: they decide which project achievements are kept
    on a CV), and `missing`: often asked for but written nowhere in the master CV (gaps worth an achievement or a
    wording, if the user truly has that experience)."""
    return keyword_stats.report(limit)


@action("trends.history")
def trends_history(keyword: Optional[str] = None, limit: int = 12):
    """The user's stored keyword snapshots (one a week): their applications by role family and the keywords those
    jobs asked for, plus how many public job board postings mention each of their keywords. With `keyword`: that
    keyword over time (applications asking for it, market postings and share)."""
    return keyword_trends.history(keyword, limit)


@action("trends.snapshot")
def trends_snapshot():
    """Store today's snapshot of the user's interests (applications by role family, keywords asked for) now, without
    reading the job boards (that runs weekly in the background)."""
    return keyword_trends.snapshot(None).model_dump(mode="json")


@action("cv.generate")
def cv_generate(keywords: list[str], company_id: Optional[str] = None, company_name: Optional[str] = None,
                template: Optional[str] = None, export_pdf: bool = True, keep_unmatched_roles: bool = True,
                required: list[str] = [], include: list[str] = []):
    """Build a full one-page CV: every achievement in its most relevant wording (`required` keywords weigh
    double), cutting the least relevant only if it doesn't fit.
    Saved as Word + PDF in <output>/<Company>/ and attached to the company. The application's forced achievements
    (company.set_cv_include) and `include` (more achievement ids) are never cut."""
    result = cv_builder.generate_cv(keywords, company_id, company_name, template, export_pdf, keep_unmatched_roles,
                                    required, include=include)
    return {**result, **summary_service.proposal_after_cv(result.get("company_id"), result)}


# ===================================================================== web

@action("job.remember_board")
def job_remember_board(url: str, platform: Literal["greenhouse", "lever", "ashby", "smartrecruiters"], account: str):
    """Remember that a company's site publishes its jobs through a job board account (e.g. orbitex.com uses
    Greenhouse "orbitexlabs"): its job links are then read through the board's public API."""
    jobs.remember(url, platform, account)
    return {"site": jobs.site_of(url), "platform": platform, "account": account}


@action("job.clean_text")
def job_clean_text(text: str, url: str = "", title: str = ""):
    """The job alone from a page's text sent from the user's browser or pasted: on LinkedIn, the top card,
    "About the job" and "Requirements added by the job poster", without the site's buttons, counts and
    similar jobs. Other text comes back unchanged."""
    return {"text": jobs.clean_posting(text, url, title), "linkedin": jobs.is_linkedin(text, url)}


@action("job.fetch_url")
def job_fetch_url(url: str):
    """Read a job posting from a link and return its text (to then match it or create the company): through the
    job board's official API when possible (Greenhouse, Lever, Ashby, SmartRecruiters), else the page. Some
    sites refuse automated reading or need a login (e.g. LinkedIn): then don't retry; ask the user to send the
    job from their own browser (select the text → Share → Ezri on a phone, the “Send to Ezri” bookmark on a
    computer) or to paste the text."""
    return jobs.read(url)


# ================================================================= linkedin
# From LinkedIn's own data export (no API exists for your network): the user uploads the zip in the app.

@action("linkedin.status")
def linkedin_status():
    """Whether a LinkedIn export was imported: number of contacts, profile, when, and `export_url` (the LinkedIn
    page where the user requests a new export: Connections + Profile, it arrives by email in ~10 minutes, then
    they upload the zip on the Profile page with "Update my LinkedIn contacts")."""
    return linkedin.status()


@action("linkedin.contacts")
def linkedin_contacts(company: str):
    """For an application: your 1st-degree LinkedIn contacts at that company (recruiters first, then those in a
    role close to the job, then the most recent), and LinkedIn `search` links for people there: `second_degree`
    (a contact of yours can introduce you: ask them), `first_degree` (also catches people who joined since the
    export) and `recruiters`. Use it to suggest a referee (then company.referral) and draft the message."""
    return linkedin.for_application(company)


@action("linkedin.find")
def linkedin_find(query: str):
    """Search your LinkedIn contacts by name, company or position words (e.g. "Dana", "Northwind", "recruiter")."""
    return linkedin.find(query)


@action("linkedin.profile")
def linkedin_profile():
    """Your LinkedIn profile from the last import (headline, summary, positions with descriptions, education,
    skills): e.g. to compare its wording with the master CV or suggest a better headline/summary."""
    p = linkedin.get_profile()
    if p is None:
        raise ValueError("No LinkedIn profile imported yet: ask the user to import their LinkedIn data export.")
    return p


@action("linkedin.check")
def linkedin_check():
    """Differences between the LinkedIn profile and the master CV: experiences or schools on one side only,
    dates and job titles that differ, CV skills missing from LinkedIn, headline vs CV titles. severity "fix"
    = recruiters will notice; "info" = may be on purpose. LinkedIn can't be edited from here: suggest the
    exact text to paste on LinkedIn, or (with the user's OK) fix the master CV."""
    return linkedin.check()


# ================================================================ workflows

@action("workflow.new_application")
def workflow_new_application(name: str, job_description: str = "", position: str = "",
                             location: str = "", website: str = "", seniority: str = "",
                             qualities: list[str] = [], contact: Optional[Contact] = None, referee: str = "",
                             keywords: list[str] = [], work_model: WorkModel = "", address: str = "",
                             job_url: str = "", source_type: SourceType = "", source_detail: str = "",
                             salary_expectation: str = "", salary_posted: str = "",
                             generate_cv: bool = True):
    """One-shot for agents: create the application (or reuse it when it is the same job: same company and the same
    position or posting link; another job at a company already tracked is a new application), store the job
    description,
    match it against the master CV (cv.keywords.match_job, merged with `keywords`), and generate the tailored CV.
    Returns the company, `fit_warnings` (tell the user each one: outside their areas or work models, a title
    above their level), `covered` requirements, `reword` (gaps fixable with a variant: the CV says it with other
    words, an ATS misses them; propose a wording with the job's word, cv.variant.draft on one of its bullets),
    `gaps` (outright gaps: nothing in the CV says it) and the CV files. A LinkedIn page pasted whole is reduced to the job.
    Fill work_model, job_url (the posting link), salary_posted and the source when you know them; the job
    description is saved as Job_Description.md next to the CV. Never marks the application as applied.
    When the CV's summary doesn't fit the job, it is reviewed and its rewrite comes back in `proposals` (in the
    chat: already shown to the user for approval)."""
    job_description = jobs.clean_posting(job_description, job_url)
    match = jd_match.match_job_description(job_description) if job_description else None
    merged = list(dict.fromkeys([*keywords, *(match["keywords"] if match else [])]))
    details = dict(position=position, location=location, website=website, seniority=seniority,
                   qualities=qualities, contact=contact, referee=referee,
                   job_description=job_description, keywords=merged, work_model=work_model, address=address,
                   job_url=job_url, source_type=source_type, source_detail=source_detail,
                   salary_expectation=salary_expectation, salary_posted=salary_posted)
    company = companies.find_same_job(name, position, job_url)
    others = [c for c in companies.list_companies() if c.name.strip().lower() == name.strip().lower()
              and (company is None or c.id != company.id)]
    if company:
        given = {k: v for k, v in details.items() if v not in ("", [], None)}
        company = companies.update_company(company.id, **given)
    else:
        company = companies.create_company(name=name, **{**details, "contact": contact or Contact()})
    if match:
        cv_score.remember(company.id, job_description, match)
    warnings = profile.fit(company)
    if word := profile.seniority_above(company.position):
        warnings.append(f"'{word}' in the title: above what the user's experience shows. Say so, and propose "
                        f"company.set_cv_title with a title without it (the CV's title is the job's by default)")
    # the warnings first: a long result's first lines are the ones the model reads and tells the user
    result = {"fit_warnings": warnings} if warnings else {}
    result.update({"company": company.view(), "keywords": merged})
    if others:  # the user should know this job sits next to them, not in place of them
        result["other_applications_here"] = [{"id": c.id, "position": c.position, "status": c.status}
                                             for c in others]
    if match:
        result["covered"] = [{"requirement": m.jd_term, "cv_terms": m.keywords} for m in match["matches"]
                             if not m.reword]
        result["reword"] = [{"requirement": m.jd_term, "cv_terms": m.keywords, "required": m.must_have,
                             "bullets": m.reword_bullets} for m in match["reword"]]
        result["gaps"] = [{"requirement": g.jd_term, "required": g.must_have} for g in match["gaps"]]
    if generate_cv:
        required = [k for m in (match["matches"] if match else []) if m.must_have for k in m.keywords]
        result["cv"] = cv_builder.generate_cv(merged, company_id=company.id, required=required)
        result.update(summary_service.proposal_after_cv(company.id, result["cv"]))
    return result


# ========================================================= browser extension
# The extension (extension/) reads the page in the user's browser and sends its text here. Not assistant tools.

@action("browser.lookup")
def browser_lookup(url: str):
    """Applications this page belongs to: `job` (same job posting, whatever the link's tracking parameters) and
    `company` (a page of a tracked company's own website), each with status, stage, next step and latest CV."""
    return browser.lookup(url)


@action("browser.match")
def browser_match(text: str, url: str = "", use_ai: bool = True):
    """The page's job against the master CV, before any CV: `best` (% of the requirements your CV says, required
    ones weigh double), `covered`, `reword` (said with other words: a variant fixes it), `gaps`, `keywords`."""
    return browser.match(text, url, use_ai)


@action("browser.company_facts")
def browser_company_facts(text: str, url: str, company: str):
    """What a page of the company's own website says about it (what they do, products, customers, size, funding,
    values, tech, news), next to what the application already has (`current`). Nothing is saved: the user picks,
    then company.set_info."""
    return browser.company_facts(text, url, company)


@action("browser.answers")
def browser_answers(company: str, questions: list[str]):
    """Draft answers to an application form's own questions (e.g. "Why do you want to work here?", "Notice
    period?") from the CV, profile, stories, job and what was saved about the company. Each: `answer`, or empty
    with `needs_you` (what only the user can say). Nothing is sent: the extension fills the form for review."""
    return browser.answers(company, questions)


@action("browser.applied")
def browser_applied(url: str, company: str = ""):
    """A "thank you for applying" page was shown: mark that application Applied (this job's page, else `company`)
    if it wasn't yet. Returns the application, whether it `changed`, and its `previous` status (to undo)."""
    return browser.applied(url, company)


@action("browser.add_job")
def browser_add_job(text: str, url: str, title: str = "", company: str = "", position: str = "",
                    generate_cv: bool = True):
    """Create (or update) the application from a job page read in the browser, like the assistant does, and make
    its tailored CV: the job alone is kept, its facts read (company, position, location, work model, salary…),
    then workflow.new_application. `company` / `position` typed by the user win over what is read."""
    text = jobs.clean_posting(text, url, title)
    found = browser.facts(text, url, title, company, position)
    if not found["company"]:
        raise ValueError("Which company is it? Type its name.")
    board = browser.board_name(url)
    result = workflow_new_application(
        name=found["company"], job_description=text, position=found["position"], location=found["location"],
        website=found["website"], seniority=found["seniority"], qualities=found["qualities"],
        work_model=found["work_model"], job_url=url, salary_posted=found["salary_posted"],
        source_type="Job board" if board else "Company website", source_detail=board, generate_cv=generate_cv)
    return {**result, "facts": found}


# ==================================================================== chat
# The chat assistant uses every action above as a tool (except chat.* itself).

@action("chat.send")
def chat_send(message: str, chat_id: Optional[str] = None):
    """Send a message to the assistant (new chat if no chat_id). Returns the whole chat."""
    return assistant.send(message, chat_id)


@action("chat.list")
def chat_list():
    """Previous conversations, most recent first."""
    return assistant.list_chats()


@action("chat.get")
def chat_get(id: str):
    """One conversation with all its messages and tool events."""
    return assistant.get_chat(id)


@action("chat.resolve")
def chat_resolve(chat_id: str, event_id: str, approve: bool):
    """Approve or reject an action the assistant proposed (deletes/overwrites), then let it continue."""
    return assistant.resolve(chat_id, event_id, approve)


@action("chat.rename")
def chat_rename(id: str, title: str):
    """Rename a conversation (the assistant also renames its own chat to "<Company> · <stage>")."""
    return assistant.rename_chat(id, title)


@action("chat.feedback")
def chat_feedback(chat_id: str, turn_id: str, rating: Optional[Literal["up", "down"]] = None,
                  reasons: Optional[list[str]] = None, comment: str = ""):
    """The user's thumbs up/down on an assistant reply (the reply's turn_id); rating null removes it. A thumbs down
    takes reasons (misunderstood, unfinished, wrong, wrong_change, tone, slow, other) and an optional comment."""
    return assistant.give_feedback(chat_id, turn_id, rating, reasons, comment)


@action("chat.archive")
def chat_archive(id: str, archived: bool = True):
    """Archive a conversation (out of the main list, kept and reopenable), or bring it back with archived=false."""
    return assistant.archive_chat(id, archived)


@action("chat.compact")
def chat_compact(id: str):
    """Compact a long conversation: the assistant continues from a short summary of it (cheaper, faster replies).
    The messages stay visible. Also typed as /compact in the chat."""
    return assistant.compact(id)


@action("chat.delete")
def chat_delete(id: str):
    """Delete a conversation for good."""
    assistant.delete_chat(id)
    return {"deleted": id}
