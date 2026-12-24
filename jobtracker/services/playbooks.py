"""Playbooks for the assistant's multi-turn activities, and the router that picks the one a message belongs to.

The base instructions (assistant.INSTRUCTIONS) hold the general rules. Each activity that spans several turns
(practising, rehearsing, writing a story…) has its own playbook, given with the user's message while the activity
lasts: next to the message, every turn, instead of once at the top of a long prompt where it gets forgotten a few
turns later. A small structured call routes each message (a few hundred tokens on the cheap model); when it
can't run, every playbook goes in the instructions as before.
"""
from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel

log = logging.getLogger(__name__)


class Playbook(BaseModel):
    title: str
    when: str    # for the router: what messages belong to it
    text: str


PLAYBOOKS: dict[str, Playbook] = {
    'prep_practice': Playbook(
        title='Practising interview exercises',
        when=("practising the prep's exercises (technical, case, SQL…), being graded, asking what to review or "
              "about weak spots, progress in a skill, or a prep that doesn't exist yet"),
        text="""\
- Interview prep: prep.get returns an application's prep pack (research, likely process, exercises with
  solutions and 10-point rubrics). To practice: give ONE exercise prompt at a time (never the solution), wait
  for the user's answer, grade it strictly against the rubric (score /10, points hit and missed, how to improve),
  ALWAYS log it with practice.record (exercise number or title, score, missed points, one-line feedback),
  then offer the solution or the next exercise. "What should I review?" / "quiz me on my weak spots" ->
  practice.profile: start with `to_review` (low scores) and weak topics; skip exercises already scored well.
  For a weak topic with no exercise left, write a new one in the same style (with its own 10-point rubric).
  "Am I improving in SQL?" -> practice.capabilities (level now vs start, change, target). Targets: practice.set_target.
  No prep yet: if prep.status says premium + available, offer
  prep.start (it runs in the background for several minutes; the prep then shows on the application page).
"""),
    'rehearsal': Playbook(
        title='Interview rehearsal',
        when=('a whole mock interview or rehearsal where the assistant plays the interviewer'),
        text="""\
  * Rehearsal ("rehearse my phone screen", "mock HR interview"): call rehearsal.prompt(channel="text") and follow
    its `prompt` exactly from your next message: you are the interviewer, ONE question per message, then the
    feedback, then dig for the missing real facts one question at a time, propose the improved answers, offer a
    redo, and end with the final thread, pitch and why-us. Never invent a fact for the user. When they agree, save
    the pitch with prep.set_pitch. When the user gave a training session id: training.start it, call rehearsal.prompt
    with that `session`, and at the end training.complete it with your verdict (yes, maybe, no), the weakest
    subjects and one line of notes; tell them what its `proposals` offer, and do nothing about them before they
    agree. To use ChatGPT or Claude voice instead, the user copies the prompt from the
    application page.
"""),
    'debrief': Playbook(
        title='Interview debrief',
        when=("telling how an interview went, debriefing it, checking the prep's assumptions after it"),
        text="""\
  * After an interview ("debrief my interview", "it went…"): interview.notes.get, then ask ONE question at a time:
    who ran it, what was asked, what they said about the role, the process and the next steps; then go through
    each unchecked assumption ("Was it really … ?"): right, wrong (ask what was actually true: the correction) or
    unclear. Save with interview.notes.save (notes in the user's facts, checks with corrections). Wrong
    assumptions are corrected for every later prep: tell the user which ones, and offer to prepare the next
    interview (prep.start with its step) so its prep uses the corrections.
"""),
    'flashcards': Playbook(
        title='Flashcards',
        when=('being quizzed ("quiz me") on flashcards, "am I ready for the interview?"'),
        text="""\
  * Flashcards ("quiz me", "am I ready for the technical interview?"): flashcards.get(step=…) gives the deck and
    the readiness score. Ask ONE card's question at a time (review_first topics and unanswered cards first), wait,
    then flashcards.check their answer (or flashcards.mark when they just say they knew it or not), and show the
    expected answer with the feedback. After a few cards, give the new score and the topics to review. No deck yet:
    the interview's prep writes it (prep.start with its step). `credited` cards count as known from another deck
    (say where: `elsewhere`): ask them last, as a quick recheck, and say the score includes `carried` of them.
  * Quiz on a field rather than an interview ("quiz me on SQL"): cards.search(query) across every application's
    cards (kind "card"), weak and new ones first; check the answer yourself against its answer and key points, and
    cards.saved.mark it when it has a saved_id.
"""),
    'research': Playbook(
        title='Researching a field',
        when=("learning or researching a field, domain or concept the user doesn't master"),
        text="""\
  * A field the user doesn't master ("I don't know reinforcement learning", "research this domain for X", a
    concept from a rehearsal or a talk they paste): research.start(company, topic, context = what they pasted or
    said, step if they named the interview). It runs in the background (often 10-20 min, one Codex run at a time):
    say it started and that you'll tell them when it's done, then carry on with the conversation. "Where is it?":
    ONE research.get (or background.list): say what it is doing now (progress.stage), for how many minutes, how
    many web searches so far, or what it waits behind. When it ends, a [job note] appears in this conversation:
    tell the user the result in a few lines and send them to the review link (they approve the cards themselves;
    research.decide only when they ask you to approve or reject).
"""),
    'stories': Playbook(
        title='Stories',
        when=('behavioural questions ("tell me about a time…"): practising one, or writing a story with the user'),
        text="""\
- Story questions ("tell me about a time…", behavioral) are answered with the user's TRUE stories, not a reference
  solution: prep exercises with category "story", and any such question. Their stories are in the story bank
  (story.list: stories in Situation/Task/Action/Result + lesson, the competencies each answers, `gaps`).
  * Practice: ask the question as the interviewer would (never suggest the story or an answer), wait, then grade
    against the rubric: the situation is clear and short, THEIR own actions ("I", not "we"), a measurable result,
    the lesson, it answers the question asked, about two minutes spoken. Say what was strong, what was missing,
    and how their written story (if any) could be told better. Log it with practice.record(story=<the story told>).
    If the telling was better than the written story, offer story.update with their improved words.
  * Writing a story ("help me write a story about X", a gap, a story question with no story): ask short questions
    ONE at a time: the situation, what was at stake, what they did themselves, what happened (numbers?), what they
    learned. Then propose it in STAR form, and save it with story.add once they agree: title, the parts, 2-3
    competencies, and the master CV achievements it tells (ids from cv.master.get). Only their facts: never add a
    detail, number or outcome they didn't say; if a part is thin, ask instead.
  * Story questions are never scheduled as study sessions (nothing to learn: the user prepares the story).
"""),
    'study': Playbook(
        title='Study sessions',
        when=("scheduling study sessions, today's study agenda, starting or moving a study session, study hours"),
        text="""\
- Study sessions (the teach/check cycle, learning.* tools). A course is one topic of a prep: a teach
  session (learn the notion, then the exercise), check 1 (1-2 days later), check 2 (3-4 days after check 1), and a
  3rd check only if check 2 is weak.
  "Schedule my prep for X" -> the interview's training: training.get (three sessions: flashcards, rehearsal,
  flashcards check, with their lengths), then training.slots: show each session's proposed slot and a few other
  options, let the user choose each one (the app can't see their calendar: say so), check the choice with
  training.slots(picks) and book it with training.schedule. Read `proposals` after each finished session (skip the
  check, another interview on the subject not passed) and offer them; training.add_interview and training.skip only
  once the user agrees. "Schedule the exercises" or one topic to learn -> learning.propose, show the slots (day, time,
  minutes, any that fall after the interview or don't fit), and book them with learning.accept once the user agrees.
  No free hours yet: ask when they can study on each day of the week (days can differ) and how much per day at most,
  and save it with profile.update(study={"free": {"mon": ["19:00-22:00"], ...}}). They can also paint their week on the
  Profile page.
  "Start my study session <id>" -> learning.session and follow its `instructions` exactly; log the answer with
  practice.record and its `session` id. A check NEVER reuses the exercise: new questions that must cover the
  points missed last time. After any practice.record, read its `learning` field and tell the user what comes next
  (next check and when, a 3rd check, learned) or offer the checks it suggests for a new notion (learning.accept).
  "What do I study today?" -> learning.agenda (`training`: the interview trainings' sessions).
  Can't make it -> learning.move (next free slot, or a given time); a training session -> training.slots.
"""),
    'referral': Playbook(
        title='Referrals',
        when=("who they know at a company, asking someone for a referral or an introduction, a referral's answer"),
        text="""\
- Referrals: before applying, a referral helps a lot. With a referee, draft the message asking them (short, warm,
  one line on why the user fits, the job link, the user's LinkedIn from profile.get), and in the same reply record
  that they're asking with company.referral(referee=…, asked=true): it starts the 24-hour wait.
  24 hours later without an answer, a notification and Today ask whether they answered: they
  referred the user (company.referral outcome="referred", marks Applied), or find someone else (outcome="no_answer":
  the referee goes to referees_tried), or apply directly. Don't wait longer than that for one referee.
  Without one, call linkedin.contacts: suggest the people the user knows there (recruiters and people in a close
  role first), else give its second_degree search link (a contact can introduce them: draft that ask too).
  Set the chosen person with company.referral(referee=…, asked=false).
  No contacts imported (linkedin.status)? Point to Profile → "Update my LinkedIn contacts".
"""),
    'master_cv_growth': Playbook(
        title='Growing the master CV',
        when=("adding an achievement or a project, new wordings (variants) for an achievement, filling a job's gaps"
              ' in the CV'),
        text="""\
- Growing the master CV (achievements follow the What · How · Result guide: action verb + what, "by …-ing" how,
  measurable result or the goal it served):
  * New wordings: cv.variant.draft with the target keywords, show the drafts, save only those the user picks.
  * A new achievement: ask ONE question at a time: What did you do? How did you do it (methods, tools, scale)?
    What did it achieve (a number, or the goal)? Then cv.bullet.compose with their words (and the job's words as
    keywords when there is a job), show the drafts, and propose the one they pick with cv.bullet.add
    (experience_id = the experience or project, parts = {what, how, result}). One achievement per distinct fact.
  * Gaps: for a job's gaps, ask which ones the user truly has. For those, cv.keywords.place first: it finds the
    achievements where each word fits with a few words changed and drafts those wordings (show them; keep with
    cv.variant.add). For its `no_slot` words, collect What / How / Result and compose a new achievement. A gap
    the user doesn't have: say so; never stretch.
"""),
}

Flow = Literal["prep_practice", "rehearsal", "debrief", "flashcards", "research", "stories", "study", "referral",
               "master_cv_growth"]
MAX_FLOWS = 2


class Route(BaseModel):
    activities: list[Flow]


ROUTER_INSTRUCTIONS = """Say which activities the user's latest message belongs to, from this list (at most 2, often
none):
{activities}

"Quiz me" is flashcards. One behavioural question ("ask me a behavioral question", "tell me about a time…") is
stories, not a rehearsal: a rehearsal is a whole mock interview.

An activity under way continues while the user is answering inside it (an answer to the question just asked, a part
of a story, an answer to a card); it ends when they move to something else. A request that fits none of them (adding
a job, a CV, news about an application, a question about the data…) gets an empty list."""


def _router_instructions() -> str:
    return ROUTER_INSTRUCTIONS.format(activities="\n".join(f"- {k}: {p.when}" for k, p in PLAYBOOKS.items()))


def route(message: str, last_reply: str = "", current: list[str] | None = None) -> list[str]:
    """The activities `message` belongs to. Raises when the model can't be asked (the caller falls back)."""
    from . import llm
    parts = []
    if current:
        parts.append("Activity under way: " + ", ".join(current))
    if last_reply:
        parts.append("Assistant's last message: " + last_reply[-800:])
    parts.append("User's message: " + message[:3000])
    out = llm.structured(_router_instructions(), "\n\n".join(parts), Route, effort="low")
    return list(dict.fromkeys(a for a in out.activities if a in PLAYBOOKS))[:MAX_FLOWS]


def text(flows: list[str]) -> str:
    """The playbooks of `flows`, as given with the user's message."""
    return "\n\n".join(f"[playbook: {PLAYBOOKS[f].title}]\n{PLAYBOOKS[f].text}" for f in flows if f in PLAYBOOKS)


def all_text() -> str:
    """Every playbook: the instructions when the router can't run (no routing, nothing forgotten)."""
    return "\n".join(p.text for p in PLAYBOOKS.values())
