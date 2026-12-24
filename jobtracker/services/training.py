"""Interview training: the series of sessions that prepares one interview, adapted to how each one goes.

  1. shock      the interview's flashcards, all of them, fast: what do I know today?
  2. rehearsal  a mock interview as long as the real one, then a wrap-up (feedback, redo the weak answers)
  3. check      the flashcards again, then a wrap-up on what is still missed

The plan follows the results:
- session 1 almost perfect (SKIP_FROM): propose skipping session 3, for a rehearsal on another subject or for nothing;
- a rehearsal not passed (any verdict but "yes"): propose one more on the same subject. Its questions are a mock
  interview not used yet, else exercises of a prep never practised, else a new one written by Codex;
- other subjects the job needs: the user can ask for a rehearsal on each, found or written the same way.
Nothing is added, skipped or written before the user says so.

The user picks every slot: slots() proposes them in order (free hours of the Profile, a night between two sessions,
before the interview), schedule() books the choice. The app can't read the user's calendar: it only uses the
hours they left free, and avoids their interviews and the sessions planned here.
"""
from __future__ import annotations

import copy
import math
import threading
import time as clock
from datetime import datetime, time, timedelta

from .. import config, telemetry, users
from ..logs import log
from ..models import Domain, MockInterview, MockInterviewResult, TrainingBook, TrainingPlan, TrainingSession
from ..models_base import new_id
from ..process import FORMATS
from ..storage import UserDocument
from . import background, companies, flashcards, interviews, learning, master_cv, practice, prep, profile, push, usage

store = UserDocument("training.json", TrainingBook)

# ---- the numbers to adjust
SECONDS_PER_CARD = {"foundation": 30, "applied": 60}  # read it, answer out loud, flip it, mark it
SHORTEST_MIN = 10      # a flashcard session is never planned shorter
ROUND_TO_MIN = 5       # flashcard lengths are rounded up to this
WRAP_UP_MIN = 30       # after the rehearsal, and after the check
SKIP_FROM = 90         # session 1 at this % or more: session 3 can be skipped
NIGHTS_BETWEEN = 1     # nights between two sessions, when there is room
MAX_OPTIONS = 10       # slots offered per session (at most 2 a day)
# questions of one mock interview: (fewest to call it one, most used), by interview format
QUESTIONS = {"live_coding": (1, 2), "system_design": (1, 1), "case_study": (1, 1), "take_home": (1, 1)}
CONVERSATION = (2, 6)  # the other formats

CALENDAR_NOTE = ("Ezri can't see your calendar: it only uses the free hours of your Profile, and avoids your "
                 "interviews and the sessions planned here.")
PASSED = "yes"


# ------------------------------------------------------------------ lengths

def cards_minutes(cards: list) -> int:
    """Minutes to go through the cards once."""
    seconds = sum(SECONDS_PER_CARD[c.layer] for c in cards)
    return max(SHORTEST_MIN, math.ceil(seconds / 60 / ROUND_TO_MIN) * ROUND_TO_MIN)


def _deck(company_id: str, step_id: str) -> list:
    """The interview's cards, without those the user flagged."""
    return flashcards._kept(flashcards.all_cards(company_id, step_id), flashcards._ratings(company_id, step_id))


def _minutes(kind: str, cards: list, node) -> int:
    if kind == "shock":
        return cards_minutes(cards)
    if kind == "check":
        return cards_minutes(cards) + WRAP_UP_MIN
    return (node.duration_min or 60) + WRAP_UP_MIN


# ------------------------------------------------------------------ plans

def _draft(company, node) -> TrainingPlan:
    """The three sessions, not saved: each one's id is its kind until the plan is."""
    return TrainingPlan(company_id=company.id, company=company.name, step=node.id, step_name=node.name,
                        sessions=[TrainingSession(id=k, kind=k) for k in ("shock", "rehearsal", "check")])


def _find(book: TrainingBook, company_id: str, step_id: str) -> TrainingPlan | None:
    return next((p for p in book.plans if p.company_id == company_id and p.step == step_id), None)


def _saved(book: TrainingBook, company, node) -> TrainingPlan:
    """The interview's plan in `book`, added to it if there is none yet."""
    plan = _find(book, company.id, node.id)
    if plan is None:
        plan = _draft(company, node)
        for s in plan.sessions:
            s.id = new_id()
        book.plans.append(plan)
    return plan


def _session(book: TrainingBook, session_id: str) -> tuple[TrainingPlan, TrainingSession]:
    for p in book.plans:
        for s in p.sessions:
            if s.id == session_id:
                return p, s
    raise companies.NotFound(f"No training session {session_id!r}")


def _interview(company: str, step: str):
    c = companies.resolve(company)
    return c, interviews.step_node(c, step)


def _need_deck(company, node) -> list:
    cards = _deck(company.id, node.id)
    if not cards:
        raise ValueError(f"“{node.name}” has no flashcards yet: prepare this interview first, then schedule it.")
    return cards


def _end(s: TrainingSession) -> datetime | None:
    if s.state == "done":
        return learning._dt(s.done_at)
    start = learning._dt(s.start)
    return start + timedelta(minutes=s.duration_min) if start else None


def _late(s: TrainingSession, now: datetime) -> bool:
    end = _end(s)
    return s.state == "planned" and bool(end) and end + learning.GRACE < now


def _first(plan: TrainingPlan, kind: str) -> TrainingSession | None:
    return next((s for s in plan.sessions if s.kind == kind and s.state != "skipped"), None)


def _needs(plan: TrainingPlan, s: TrainingSession) -> TrainingSession | None:
    """The session that must come before this one: the flashcards, then the first rehearsal, then the rest."""
    if s.kind == "shock":
        return None
    first = _first(plan, "rehearsal")
    return first if first and first is not s else _first(plan, "shock")


def _label(s: TrainingSession) -> str:
    if s.kind == "rehearsal":
        return f"Rehearsal: {s.subject}" if s.mock_id else "Rehearsal"
    return "Flashcards" if s.kind == "shock" else "Flashcards check"


# ------------------------------------------------------------------ slots

def _due(node) -> datetime | None:
    return learning._dt(f"{node.date[:10]}T{node.time}" if node.time else node.date[:10]) if node.date else None


def busy(ignore: set[str] = frozenset()) -> list[tuple[datetime, int]]:
    """(start, minutes) of every session booked, for the planners."""
    return [(learning._dt(s.start), s.duration_min) for p in store.load().plans for s in p.sessions
            if s.state == "planned" and s.start and s.id not in ignore]


def _starts(planner: learning.Planner, minutes: int, earliest: datetime, latest: datetime | None) -> list[datetime]:
    """Free starts from `earliest`, ending by `latest`: the first and the last possible of each day."""
    earliest = max(learning._round_up(earliest), planner.now)
    last_day = (latest or earliest + timedelta(days=learning.SEARCH_DAYS)).date()
    out, day = [], earliest.date()
    while day <= last_day and len(out) < MAX_OPTIONS:
        found = []
        # a session longer than the daily maximum may have a day to itself
        if planner.used[day] + minutes <= max(planner.h.max_per_day_min, minutes):
            for s, e in learning._subtract(learning.windows(day, planner.h), planner.busy):
                e = min(e, latest) if latest else e
                first = learning._round_up(max(s, earliest))
                last = (e - timedelta(minutes=minutes)).replace(second=0, microsecond=0)
                last -= timedelta(minutes=last.minute % learning.STEP_MIN)
                if first <= last:
                    found += [first, last]
        if found:
            out += sorted({min(found), max(found)})
        day += timedelta(days=1)
    return out[:MAX_OPTIONS]


def _options(planner: learning.Planner, s: TrainingSession, minutes: int, previous: datetime | None,
             due: datetime | None) -> list[datetime]:
    """Slots for a session: a night after the previous one and before the interview; else as soon as possible after
    the previous one; a check may also come after the interview, as a last resort."""
    day_before, last_call = learning._deadlines(due.isoformat(timespec="minutes") if due else None)
    limit = last_call if s.kind == "check" else day_before
    rested = (datetime.combine(previous.date() + timedelta(days=NIGHTS_BETWEEN), time(0)) if previous else planner.now)
    return (_starts(planner, minutes, rested, limit)
            or _starts(planner, minutes, previous or planner.now, last_call)
            or (_starts(planner, minutes, max(rested, due), None) if due and s.kind == "check" else []))


def _problem(s: TrainingSession, start: datetime, minutes: int, now: datetime, after: TrainingSession | None,
             taken: list[tuple[datetime, datetime]], due: datetime | None) -> str:
    """Why a session can't be at `start` ("" when it can)."""
    end = start + timedelta(minutes=minutes)
    if start < now:
        return "is in the past"
    if after is not None:
        if not _end(after):
            return f"needs “{_label(after)}” scheduled first"
        if start < _end(after):
            return f"must come after “{_label(after)}”"
    if any(start < b and a < end for a, b in taken):
        return "overlaps an interview (30 min are kept free around it) or another session"
    if due and s.kind != "check" and end > due:
        return "ends after the interview starts"
    return ""


def _parse(value: str) -> datetime:
    try:
        return datetime.strptime(value[:16], "%Y-%m-%dT%H:%M")
    except (TypeError, ValueError):
        raise ValueError(f"Give each start as YYYY-MM-DDTHH:MM (got {value!r})") from None


def slots(company: str, step: str, picks: dict[str, str] | None = None) -> dict:
    """Slots for every session still to do, one after the other: the `start` proposed (the user's pick when it still
    fits, else the slot already booked, else the first free one) and the other `options`. Books nothing."""
    c, node = _interview(company, step)
    cards = _need_deck(c, node)
    plan = _find(store.load(), c.id, node.id) or _draft(c, node)
    picks = {k: _parse(v) for k, v in (picks or {}).items() if v}
    h, now, due = profile.settings().study, datetime.now(), _due(node)
    if due and due < now:
        raise ValueError(f"“{node.name}” is already past: give it its new date first.")
    base = learning.Planner(h, now, ignore={s.id for s in plan.sessions})
    todo = [s for s in plan.sessions if s.state == "planned"]
    wanted, booked = {}, {}
    for s in todo:
        booked[s.id] = None if _late(s, now) else learning._dt(s.start)
        wanted[s.id] = picks.get(s.id) or booked[s.id]
        s.duration_min = _minutes(s.kind, cards, node)
        s.start = None
    out = []
    for i, s in enumerate(todo):
        planner = copy.copy(base)
        planner.busy, planner.used = list(base.busy), base.used.copy()
        for other in todo[:i]:
            if other.start:
                planner.book(learning._dt(other.start), other.duration_min)
        for other in todo[i + 1:]:
            if wanted[other.id]:
                planner.book(wanted[other.id], other.duration_min)
        before = [_end(x) for x in plan.sessions[:plan.sessions.index(s)] if x.state != "skipped" and _end(x)]
        options = _options(planner, s, s.duration_min, max(before, default=None), due)
        start, why = wanted[s.id], ""
        if start:
            earliest = start if start == booked[s.id] else now  # a slot already booked may have begun
            why = _problem(s, start, s.duration_min, earliest, _needs(plan, s), planner.busy, due)
            if why:
                start = None
        start = start or (options[0] if options else None)
        s.start = learning._fmt(start) if start else None
        out.append({"id": s.id, "kind": s.kind, "label": _label(s), "duration_min": s.duration_min, "start": s.start,
                    "options": [learning._fmt(o) for o in options],
                    "changed": f"{learning._fmt(wanted[s.id]).replace('T', ' ')} {why}" if why else "",
                    "after_interview": bool(start and due and start >= due),
                    "same_day": bool(start and before and start.date() == max(before).date())})
    hours = learning.hours_set(h)
    return {"company_id": c.id, "step": node.id, "sessions": out, "hours_set": hours,
            "unplaced": sum(1 for x in out if not x["start"]), "note": CALENDAR_NOTE}


def schedule(company: str, step: str, starts: dict[str, str]) -> dict:
    """Book the slots the user chose: `starts` is session id -> start (ids from get or slots). Sessions not named keep
    their slot. All or nothing: a slot that can't work is an error that says why."""
    c, node = _interview(company, step)
    cards = _need_deck(c, node)
    chosen = {k: _parse(v) for k, v in starts.items() if v}
    if not chosen:
        raise ValueError("Choose at least one slot.")
    h, now, due = profile.settings().study, datetime.now(), _due(node)
    with store.transaction() as book:
        known = _find(book, c.id, node.id)
        plan = _saved(book, c, node)
        if known is None:  # the draft's ids are the kinds
            chosen = {next((s.id for s in plan.sessions if s.kind == k), k): v for k, v in chosen.items()}
        todo = [s for s in plan.sessions if s.state == "planned"]
        unknown = set(chosen) - {s.id for s in todo}
        if unknown:
            raise ValueError(f"Not a session still to do: {', '.join(sorted(unknown))}")
        taken = learning.Planner(h, now, ignore={s.id for s in plan.sessions}).busy
        chosen = {k: v for k, v in chosen.items() if learning._fmt(v) != next(s.start for s in todo if s.id == k)}
        for s in todo:
            if s.id in chosen:
                s.start, s.duration_min = learning._fmt(chosen[s.id]), _minutes(s.kind, cards, node)
        for s in todo:
            if not s.start or (s.id not in chosen and _late(s, now)):
                continue
            start = learning._dt(s.start)
            others = [(learning._dt(x.start), _end(x)) for x in todo if x is not s and x.start]
            # a session already running is not "in the past": only a new choice is checked for it
            why = _problem(s, start, s.duration_min, now if s.id in chosen else start, _needs(plan, s), taken + others, due)
            if why:
                raise ValueError(f"{_label(s)} on {start:%a %d %b at %H:%M} {why}.")
        order = {s.id: {"done": (0, s.done_at), "planned": (1, s.start or "9"), "skipped": (2, "")}[s.state]
                 for s in plan.sessions}
        plan.sessions.sort(key=lambda s: order[s.id])
    return get(c.id, node.id)


# ------------------------------------------------------------------ the subjects of the job

def _domains(company_id: str, step_id: str) -> list[Domain]:
    """What the job needs: the interview's domain map, the shared prep's, then the fields the user researched."""
    from . import research
    own, shared = prep.get(company_id, step=step_id), prep.get(company_id)
    out: dict[str, Domain] = {}
    for d in [*(own.step_result.domains if own and own.step_result else []),
              *(shared.result.domains if shared and shared.result else []), *research.added_domains(company_id)]:
        out.setdefault(d.name.lower(), d)
    return list(out.values())


def _mentions(word: str, *texts: str) -> bool:
    return bool(word.strip()) and any(master_cv.keyword_pattern(word).search(t) for t in texts)


def _covered(plan: TrainingPlan, domains: list[Domain]) -> set[str]:
    """The subjects a rehearsal is already on. The whole interview counts for the job's first domain."""
    out = {s.subject.lower() for s in plan.sessions if s.kind == "rehearsal" and s.state != "skipped" and s.subject}
    return out | ({domains[0].name.lower()} if domains else set())


def _subjects(company, node, plan: TrainingPlan, domains: list[Domain]) -> list[dict]:
    """What a rehearsal could still be on: the job's other domains (must-have first, then the least known in the
    flashcards), then its required keywords that no domain covers."""
    done = _covered(plan, domains)
    known = flashcards.readiness(_deck(company.id, node.id), flashcards._latest(company.id, node.id))["by_topic"]
    rank = {"must": 0, "important": 1, "nice": 2}
    out = [{"subject": d.name, "priority": d.priority, "why": d.why,
            "score": known[d.name]["score"] if known.get(d.name, {}).get("reviewed") else None}
           for d in domains if d.name.lower() not in done]
    out.sort(key=lambda x: (rank[x["priority"]], 101 if x["score"] is None else x["score"]))
    if company.job_match:
        words = [w for d in domains for w in (d.name, *d.syllabus)]
        for r in company.job_match.requirements:
            if r.required and r.term.lower() not in done and \
                    not any(_mentions(w, r.term) or _mentions(r.term, w) for w in words):
                out.append({"subject": r.term, "priority": "keyword", "why": "required in the job description",
                            "score": None})
    return out


# ------------------------------------------------------------------ mock interviews

def _limits(node) -> tuple[int, int]:
    return QUESTIONS.get(node.format(), CONVERSATION)


def _available(company, node, subject: str, domains: list[Domain]) -> MockInterview | None:
    """An interview on the subject the user hasn't had yet: one already written, else a prep's exercises on it never
    practised, this application's first. None: it has to be written."""
    book = store.load()
    used = {s.mock_id for p in book.plans for s in p.sessions if s.mock_id and s.state != "skipped"}
    fewest, most = _limits(node)
    ready = [m for m in book.mocks if m.status == "done" and m.id not in used and m.subject.lower() == subject.lower()]
    ready.sort(key=lambda m: m.company_id != company.id)
    if ready:
        return ready[0]
    practised = {a.exercise for a in practice.store.load().attempts}
    practised |= {e.title for m in book.mocks if m.id in used for e in m.exercises}
    syllabus = next((d.syllabus for d in domains if d.name.lower() == subject.lower()), [])
    names = {c.id: c.name for c in companies.list_companies()}
    for cid in sorted(names, key=lambda x: x != company.id):
        steps = [""] + [n.id for n in interviews.interview_steps(companies.resolve(cid))
                        if (cid, n.id) != (company.id, node.id)]  # its own exercises are for the main rehearsal
        found = {}
        for sid in steps:
            p = prep.get(cid, step=sid)
            r = p and p.status == "done" and (p.step_result if sid else p.result)
            for e in (r.exercises if r else []):
                if e.category == "technical" and e.title not in practised and \
                        any(_mentions(w, e.title, e.topic) for w in [subject, *syllabus]):
                    found.setdefault(e.title, e)
        if len(found) >= fewest:
            level = {"easy": 0, "medium": 1, "hard": 2}
            chosen = sorted(list(found.values())[:most], key=lambda e: level[e.difficulty])
            return MockInterview(company_id=company.id, subject=subject, source="prep", origin=names[cid],
                                 title=f"{subject}: exercises from your {names[cid]} prep", exercises=chosen)
    return None


INSTRUCTIONS = """You are a senior interviewer. Write ONE mock interview on {subject} for the role below: {format}, \
{minutes} minutes.

1. `title`: the interview in 3 to 8 words.
2. `exercises`: {count} on {subject}, from easy to hard, that fit together in {minutes} minutes. The first ones check
   the field's own notions, the next ones use them in a situation like this company's. E.g. for food safety in a
   restaurant chain: first "What is cross-contamination?", later "A fridge failed overnight: how do you decide what to
   throw away?" Each one: `category` "technical", `kind`, `difficulty`, `capability` (the broad skill), `topic`,
   `why` (what it shows the interviewer), `prompt` (as the interviewer would say it), `solution` (complete and
   correct), `rubric` (points adding up to 10, precise enough for a simpler model to grade fairly), `strong_answer`,
   `common_mistakes`, `estimated_min`, `competency` "" and `stories` [].
3. When weak points are listed below, at least half of the exercises must need them. Never repeat an exercise listed
   below, even reworded.

Use web search only to check a fact or how such interviews are run. Write in {language}. Do not run shell commands or
edit files. Your final message must be the JSON object matching the given schema.
"""


def _task(company, node, plan: TrainingPlan, subject: str, domains: list[Domain]) -> dict:
    """What Codex needs to write a mock interview on the subject."""
    domain = next((d for d in domains if d.name.lower() == subject.lower()), None)
    shared = prep.get(company.id)
    lines = [f"Company: {company.name}", f"Role: {company.position or 'unknown'}"
             + (f" ({company.seniority})" if company.seniority else "")]
    if shared and shared.result:
        lines.append(f"What the company does: {shared.result.one_liner or shared.result.company_summary[:1_500]}")
    if domain:
        lines.append(f"\nThe subject ({domain.priority}): {domain.why}\nIts concepts: {'; '.join(domain.syllabus)}")
    if company.job_description.strip():
        lines.append(f"\nJob description:\n{company.job_description.strip()[:6_000]}")
    past = [s for s in plan.sessions if s.kind == "rehearsal" and s.state == "done" and s.verdict != PASSED]
    weak = [w for s in past for w in [*s.weak, *([s.notes] if s.notes else [])]]
    if weak:
        lines.append("\nWeak points in the candidate's last rehearsals:\n" + "\n".join(f"- {w[:600]}" for w in weak))
    own = prep.get(company.id, step=node.id)
    seen = [e.title for p in (shared, own) if p for e in getattr(p.result or p.step_result, "exercises", [])]
    seen += [e.title for m in store.load().mocks for e in m.exercises]
    if seen:
        lines.append("\nExercises already prepared (don't repeat):\n" + "\n".join(f"- {t}" for t in dict.fromkeys(seen)))
    most = _limits(node)[1]
    return {"kind": "mock", "model": MockInterviewResult, "company": company.name, "subject": subject,
            "instructions": INSTRUCTIONS.format(
                subject=subject, format=FORMATS[node.format()], minutes=node.duration_min or 60,
                count=f"{most} questions or exercises" if most > 1 else "1 exercise", language=prep._default_language()),
            "context": "\n".join(lines), "output_schema": prep.strict_schema(MockInterviewResult)}


def _can_write() -> None:
    if not users.is_premium():
        raise PermissionError("Writing a new mock interview is for premium accounts (JOBTRACKER_PREMIUM).")
    status = prep.codex_status()
    if not status["available"]:
        raise prep.PrepUnavailable(status["reason"])


def _update(mock_id: str, **changes) -> None:
    with store.transaction() as book:
        book.mocks = [m.model_copy(update=changes) if m.id == mock_id else m for m in book.mocks]


def _write(mock: MockInterview, task: dict, step_id: str) -> None:
    """Have Codex write the mock interview in the background (one Codex run at a time)."""
    threading.Thread(target=_run, args=(users.current(), mock.id, mock.company_id, step_id, task), daemon=True,
                     name=f"mock-{mock.id}").start()


def _run(user: str, mock_id: str, company_id: str, step_id: str, task: dict) -> None:
    label = f"a {task['company']} mock interview on {task['subject']}"
    url = f"/#/company/{company_id}/prep/{step_id}?tab=plan"
    now = lambda: datetime.now().isoformat(timespec="seconds")
    with users.acting_as(user), usage.feature("training.add_interview"), background.codex.turn(mock_id, label, user), \
            telemetry.run("mock", label, background=True, company=task["company"], topic=task["subject"]):
        telemetry.set_turn(title=f"Mock interview: {task['subject']}"[:120])
        _update(mock_id, status="running", progress={"stage": "starting", "searches": 0, "steps": []})
        progress = background.Progress(save=lambda p: _update(mock_id, progress=p.view()))
        try:
            started = clock.monotonic()
            result = prep.run_codex(task, on_event=progress.on_event)
            usage.record_plan(config.PREP_MODEL, clock.monotonic() - started)
            if not result.exercises:
                raise ValueError("The mock interview has no questions")
            _update(mock_id, status="done", title=result.title, exercises=result.exercises, finished_at=now())
            push.notify("Mock interview ready", f"{task['company']}: {task['subject']}, {len(result.exercises)} questions.",
                        url, tag=f"mock:{mock_id}")
            telemetry.set_turn("completed")
        except Exception as e:  # recorded on the mock interview, shown in the app
            log.warning("Mock interview failed for %s: %s", task["company"], e)
            telemetry.set_turn("error", error=str(e)[:500])
            _update(mock_id, status="error", error=str(e)[:2_000], finished_at=now())
            push.notify("Mock interview failed", f"{task['company']}: {task['subject']}: open the plan to retry.",
                        url, tag=f"mock:{mock_id}")


def _interrupted(m: MockInterview) -> MockInterview:
    """Mark a lost run as failed, unless it ended since `m` was read (it leaves the queue once its result is saved)."""
    with store.transaction() as book:
        current = next((x for x in book.mocks if x.id == m.id), m)
        if current.status in ("queued", "running"):
            current.status, current.error = "error", "Interrupted (the server restarted?). Try again."
        return current


def _mock_view(m: MockInterview | None) -> dict | None:
    if m is None:
        return None
    if m.status in ("queued", "running"):
        snap = background.codex.snapshot()
        alive = {j["id"] for j in snap["waiting"]} | ({snap["running"]["id"]} if snap["running"] else set())
        if m.id not in alive and (datetime.now() - datetime.fromisoformat(m.requested_at)).total_seconds() > 60:
            m = _interrupted(m)
    return {"id": m.id, "title": m.title, "source": m.source, "origin": m.origin, "status": m.status, "error": m.error,
            "stage": m.progress.get("stage", ""), "questions": len(m.exercises),
            "waiting_behind": background.codex.behind(m.id) if m.status == "queued" else []}


def add_interview(company: str, step: str, subject: str, because: str = "", instead_of: str = "") -> dict:
    """Add a rehearsal on `subject` to the plan, to schedule: with an interview on it the user hasn't had yet, else
    with a new one Codex starts writing. `because`: the rehearsal not passed that led to it. `instead_of`: the session
    it replaces (skipped)."""
    c, node = _interview(company, step)
    _need_deck(c, node)
    subject = " ".join(subject.split())[:120]
    if not subject:
        raise ValueError("Say which subject the interview is on (e.g. SQL).")
    domains = _domains(c.id, node.id)
    subject = next((d.name for d in domains if d.name.lower() == subject.lower()), subject)
    mock = _available(c, node, subject, domains)
    write = mock is None
    if write:
        _can_write()
        mock = MockInterview(company_id=c.id, subject=subject, title=subject, status="queued")
    with store.transaction() as book:
        plan = _saved(book, c, node)
        at = len(plan.sessions)
        if instead_of:
            _, old = _session(book, instead_of)
            if old.state != "planned" or old not in plan.sessions:
                raise ValueError("Only a session still to do in this plan can be replaced.")
            old.state, old.start = "skipped", None
            at = plan.sessions.index(old) + 1
        if all(m.id != mock.id for m in book.mocks):
            book.mocks.append(mock)
        plan.sessions.insert(at, TrainingSession(kind="rehearsal", subject=subject, mock_id=mock.id, because=because))
        plan = plan.model_copy(deep=True)
    if write:
        _write(mock, _task(c, node, plan, subject, domains), node.id)
    return get(c.id, node.id)


def rewrite(session: str) -> dict:
    """Have Codex write a new mock interview for a rehearsal still to do: the last run failed, or the user wants other
    questions than the ones found."""
    book = store.load()
    plan, s = _session(book, session)
    if s.kind != "rehearsal" or not s.mock_id or s.state != "planned":
        raise ValueError("Only a rehearsal on a chosen subject, still to do, can get new questions.")
    current = next((m for m in book.mocks if m.id == s.mock_id), None)
    if current and current.status in ("queued", "running") and _mock_view(current)["status"] != "error":
        return get(plan.company_id, plan.step)
    _can_write()
    c, node = _interview(plan.company_id, plan.step)
    mock = MockInterview(company_id=c.id, subject=s.subject, title=s.subject, status="queued")
    with store.transaction() as book:
        book.mocks = [m for m in book.mocks if not (m.id == s.mock_id and m.status == "error")] + [mock]
        _session(book, session)[1].mock_id = mock.id
    _write(mock, _task(c, node, plan, s.subject, _domains(c.id, node.id)), node.id)
    return get(c.id, node.id)


# ------------------------------------------------------------------ doing the sessions

def _answers(plan: TrainingPlan, s: TrainingSession) -> dict:
    """The latest answer per card since the session started (or, never started, since the one before it)."""
    before = [x.done_at for x in plan.sessions if x.state == "done" and x.done_at]
    since = s.started_at or max(before, default=plan.created_at)
    return {flashcards._key(r.question): r for r in flashcards.store.load().reviews
            if r.company_id == plan.company_id and r.step == plan.step and r.at >= since}


def start(session: str) -> dict:
    """Start (or resume) a session. Flashcards: `todo`, the numbers of the cards not answered in it yet. Rehearsal: the
    subject, to run with rehearsal.prompt and this session's id."""
    with store.transaction() as book:
        plan, s = _session(book, session)
        if s.state != "planned":
            raise ValueError("This session is already done or skipped.")
        mock = next((m for m in book.mocks if m.id == s.mock_id), None)
        if mock and mock.status != "done":
            raise ValueError("This mock interview isn't written yet." if mock.status != "error" else
                             "Writing this mock interview failed: try again first.")
        s.started_at = s.started_at or datetime.now().isoformat(timespec="seconds")
        plan, s = plan.model_copy(deep=True), s.model_copy(deep=True)
    out = {"session": s.id, "company_id": plan.company_id, "step": plan.step, "kind": s.kind, "label": _label(s)}
    if s.kind == "rehearsal":
        return {**out, "subject": s.subject}
    answered = _answers(plan, s)
    kept = {flashcards._key(c.question) for c in _deck(plan.company_id, plan.step)}
    todo = [i for i, c in enumerate(flashcards.all_cards(plan.company_id, plan.step), 1)
            if flashcards._key(c.question) in kept and flashcards._key(c.question) not in answered]
    return {**out, "todo": todo, "total": len(kept)}


def complete(session: str, verdict: str = "", weak: list[str] | None = None, notes: str = "") -> dict:
    """Finish a session. Flashcards: scored from the answers given in it, a card not answered counts as not known.
    Rehearsal: `verdict` (yes, maybe, no: would this interviewer pass you?), the `weak` subjects and `notes`."""
    with store.transaction() as book:
        plan, s = _session(book, session)
        if s.state == "skipped":
            raise ValueError("This session was skipped: bring it back first.")
        if s.kind == "rehearsal":
            if verdict not in ("yes", "maybe", "no"):
                raise ValueError("Say how the rehearsal went: verdict yes, maybe or no.")
            s.verdict, s.notes = verdict, notes.strip()[:4_000]
            s.weak = list(dict.fromkeys(w.strip() for w in weak or [] if w.strip()))
        elif s.state != "done":  # (the score of a finished session never changes)
            cards, latest = _deck(plan.company_id, plan.step), _answers(plan, s)
            result = flashcards.readiness(cards, latest)
            if not result["reviewed"]:
                raise ValueError("No card answered in this session yet.")
            s.score, s.answered, s.total = result["score"], result["reviewed"], result["total"]
            s.weak = sorted((t for t, x in result["by_topic"].items() if x["score"] < flashcards.READY),
                            key=lambda t: result["by_topic"][t]["score"])
        s.state, s.done_at = "done", s.done_at or datetime.now().isoformat(timespec="seconds")
        place = (plan.company_id, plan.step)
    return get(*place)


def skip(session: str, skipped: bool = True) -> dict:
    """Skip a session still to do (its slot is freed), or bring it back (to schedule again)."""
    with store.transaction() as book:
        plan, s = _session(book, session)
        if s.state == "done":
            raise ValueError("This session is already done.")
        s.state, s.start, s.started_at = "skipped" if skipped else "planned", None, None
        place = (plan.company_id, plan.step)
    return get(*place)


def dismiss(company: str, step: str, proposal: str) -> dict:
    """Turn a proposal down (its `key`): it isn't shown again."""
    c, node = _interview(company, step)
    with store.transaction() as book:
        plan = _saved(book, c, node)
        plan.dismissed = list(dict.fromkeys([*plan.dismissed, proposal]))
    return get(c.id, node.id)


def cancel(company: str, step: str) -> dict:
    """Delete the interview's plan, with its results. The flashcard answers stay."""
    c, node = _interview(company, step)
    with store.transaction() as book:
        book.plans = [p for p in book.plans if not (p.company_id == c.id and p.step == node.id)]
    return get(c.id, node.id)


# ------------------------------------------------------------------ what the results call for

def _proposals(company, node, plan: TrainingPlan, domains: list[Domain], subjects: list[dict]) -> list[dict]:
    def source(subject: str) -> str:
        found = _available(company, node, subject, domains)
        return found.title if found else ""   # "": Codex has to write one

    out = []
    rehearsals = [s for s in plan.sessions if s.kind == "rehearsal" and s.state != "skipped"]
    failed = [s for s in rehearsals if s.state == "done" and s.verdict != PASSED]
    for s in failed:
        key = f"again:{s.id}"
        if key in plan.dismissed or any(x.because == s.id for x in rehearsals):
            continue
        subject = s.weak[0] if s.weak else s.subject or (domains[0].name if domains else company.position or node.name)
        out.append({"key": key, "kind": "another_interview", "session": s.id, "subject": subject,
                    "existing": source(subject), "verdict": s.verdict})
    shock = _first(plan, "shock")
    check = next((s for s in plan.sessions if s.kind == "check" and s.state == "planned" and not s.started_at), None)
    if shock and check and not failed and shock.state == "done" and (shock.score or 0) >= SKIP_FROM:
        key = f"skip:{check.id}"
        if key not in plan.dismissed:
            other = subjects[0]["subject"] if subjects else ""
            out.append({"key": key, "kind": "skip_check", "session": check.id, "score": shock.score, "subject": other,
                        "existing": source(other) if other else ""})
    return out


# ------------------------------------------------------------------ reading

def _view(plan: TrainingPlan, s: TrainingSession, n: int, minutes: int, book: TrainingBook, due: datetime | None,
          now: datetime) -> dict:
    begin = learning._dt(s.start)
    return {**s.model_dump(mode="json", exclude={"mock_id", "duration_min"}), "n": n, "label": _label(s),
            "duration_min": s.duration_min or minutes, "late": _late(s, now),
            "passed": s.verdict == PASSED if s.verdict else None,
            "after_interview": bool(begin and due and begin >= due and s.state == "planned"),
            "mock": _mock_view(next((m for m in book.mocks if m.id == s.mock_id), None))}


def get(company: str, step: str) -> dict:
    """The interview's plan: its sessions with their lengths and results, what the results call for (`proposals`), and
    the other `subjects` the job needs. Not scheduled yet: the three sessions, with their kind as id."""
    c, node = _interview(company, step)
    book, cards, now, due = store.load(), _deck(c.id, node.id), datetime.now(), _due(node)
    plan = _find(book, c.id, node.id)
    saved = plan is not None
    plan = plan or _draft(c, node)
    domains = _domains(c.id, node.id)
    subjects = _subjects(c, node, plan, domains)
    layers = [x.layer for x in cards]
    return {"company_id": c.id, "company": c.name, "step": node.id, "step_name": node.name, "saved": saved,
            "interview": {"date": node.date, "time": node.time, "duration_min": node.duration_min or 60,
                          "past": bool(due and due < now)},
            "deck": {"cards": len(cards), "foundation": layers.count("foundation"), "applied": layers.count("applied"),
                     "minutes": cards_minutes(cards) if cards else 0, "seconds_per_card": SECONDS_PER_CARD},
            "wrap_up_min": WRAP_UP_MIN, "skip_from": SKIP_FROM,
            "sessions": [_view(plan, s, i, _minutes(s.kind, cards, node), book, due, now)
                         for i, s in enumerate(plan.sessions, 1)] if cards or saved else [],
            "proposals": _proposals(c, node, plan, domains, subjects) if saved else [],
            "subjects": subjects, "domains": [d.name for d in domains],
            "hours_set": learning.hours_set(profile.settings().study), "note": CALENDAR_NOTE,
            "can_write": users.is_premium()}


def summary(company_id: str, step_id: str) -> dict | None:
    """The next session of an interview's plan and how many are left (None: no plan)."""
    plan = _find(store.load(), company_id, step_id)
    if plan is None:
        return None
    left = [s for s in plan.sessions if s.state == "planned"]
    coming = next((s for s in left if s.start), None)
    following = coming and {"label": _label(coming), "start": coming.start, "late": _late(coming, datetime.now())}
    return {"left": len(left), "done": sum(1 for s in plan.sessions if s.state == "done"), "next": following}


def to_schedule(company_id: str, node) -> bool:
    """Whether to offer planning this interview: it has flashcards, is still to come, and has no plan yet."""
    due = _due(node)
    return (_find(store.load(), company_id, node.id) is None and not (due and due < datetime.now())
            and bool(_deck(company_id, node.id)))


def _open_plans() -> list[tuple[TrainingPlan, object, object]]:
    """(plan, company, step) of the applications still open."""
    known = {c.id: c for c in companies.list_companies() if c.status != "Rejected"}
    out = []
    for p in store.load().plans:
        c = known.get(p.company_id)
        node = c and next((n for n in c.process.nodes if n.id == p.step), None)
        if node:
            out.append((p, c, node))
    return out


def agenda(days: int = 7) -> dict:
    """For Today: the sessions booked in the coming days, those missed (to give a new slot), the interviews with
    sessions that have no slot yet (`unscheduled`), and what the results call for."""
    now = datetime.now()
    sessions, missed, unscheduled, proposals = [], [], [], []
    for p, c, node in _open_plans():
        base = {"company_id": c.id, "company": c.name, "step": node.id, "step_name": node.name}
        for s in p.sessions:
            if s.state != "planned" or not s.start:
                continue
            row = {**base, "id": s.id, "kind": s.kind, "label": _label(s), "start": s.start, "duration_min": s.duration_min}
            if _late(s, now):
                missed.append(row)
            elif learning._dt(s.start) <= now + timedelta(days=days):
                sessions.append(row)
        domains = _domains(c.id, node.id)
        due = _due(node)
        if not (due and due < now):
            waiting = [_label(s) for s in p.sessions if s.state == "planned" and not s.start]
            if waiting:
                unscheduled.append({**base, "labels": waiting})
            proposals += [{**base, **x} for x in _proposals(c, node, p, domains, _subjects(c, node, p, domains))]
    sessions.sort(key=lambda s: s["start"])
    today = now.date().isoformat()
    return {"today": [s for s in sessions if s["start"][:10] <= today],
            "upcoming": [s for s in sessions if s["start"][:10] > today], "missed": missed,
            "unscheduled": unscheduled, "proposals": proposals}


def _event(s: TrainingSession, c, node, app_url: str = "") -> dict:
    icon = "🎤" if s.kind == "rehearsal" else "🃏"
    link = f" Start it here: {app_url.rstrip('/')}/#/company/{c.id}/prep/{node.id}?tab=plan" if app_url else ""
    return {"uid": f"training-{s.id}@ezri", "title": f"{icon} {_label(s)} ({c.name})", "start": s.start,
            "end": learning._fmt(_end(s)), "all_day": False, "location": "", "alarms": ["-PT10M"],
            "description": f"To prepare: {node.name} at {c.name}.{link}"}


def events(app_url: str = "") -> list[dict]:
    """The sessions booked, as calendar events (for the calendar feed)."""
    out = []
    for p, c, node in _open_plans():
        for s in p.sessions:
            begin = learning._dt(s.start)
            if s.state != "planned" or not begin or begin < datetime.now() - timedelta(days=7):
                continue
            out.append(_event(s, c, node, app_url))
    return out


def calendar_events(company: str, step: str, app_url: str = "") -> list[dict]:
    """One interview's booked sessions still to come, as calendar events, soonest first."""
    c, node = _interview(company, step)
    plan = _find(store.load(), c.id, node.id)
    now = datetime.now()
    coming = [s for s in plan.sessions if s.state == "planned" and s.start and _end(s) > now] if plan else []
    return [_event(s, c, node, app_url) for s in sorted(coming, key=lambda s: s.start)]


def rehearsal_focus(session: str) -> str:
    """What a rehearsal prompt adds for this session: its subject and questions, and what the feedback must name."""
    book = store.load()
    plan, s = _session(book, session)
    if s.kind != "rehearsal":
        raise ValueError("This session is a flashcard session, not a rehearsal.")
    mock = next((m for m in book.mocks if m.id == s.mock_id), None)
    if mock and mock.status != "done":
        raise ValueError("This mock interview isn't written yet.")
    lines = ["# This session"]
    if mock:
        lines.append(f"The whole interview is on {s.subject}. Ask these questions, in this order, instead of the ones "
                     "prepared further down and of the usual opening questions. Never show a rubric before part 2.")
        for i, e in enumerate(mock.exercises, 1):
            lines.append(f"\n## Question {i}\n{e.prompt}\nRubric (10 points): "
                         + "; ".join(f"{p.point} ({p.points})" for p in e.rubric))
    lines.append(f"\nAfter the interview, parts 2 and 3 take about {WRAP_UP_MIN} minutes in all: keep to the answers that "
                 "matter most.")
    names = [d.name for d in _domains(plan.company_id, plan.step)]
    if names:
        lines.append(f"With the verdict, name the candidate's weakest subjects among: {'; '.join(names)}.")
    return "\n".join(lines) + "\n\n"
