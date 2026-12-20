"""Domain research: a field the user found they need for one company, turned into a new domain and flashcards.

A concept comes up in a rehearsal, a talk or a chat, and the user feels they don't master it. They (or the
assistant, for them) start a research job: Codex with the prep model and web search, in the background, one Codex
run at a time (background.codex). In one run it explains the field, says where it likely fits in the company's
product, writes it as a domain of the job's map (a syllabus of single concepts), assumptions to check in the
interviews, and flashcards: mostly the field's general concepts, then a few in the situation of a company like this.

Nothing joins the prep by itself: the user approves, edits or rejects each card. Approved cards join the interview's
deck and its readiness score; the domain joins the application's domain map (the next preps build on it) once the
user adds it, or with the first approved card. A rejected card goes to the review queue like a 👎 on a card.

While it runs, `progress` says what it is doing (from Codex's events); when it ends, the conversation that started it
gets a note (assistant.post_note) and the user a notification.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from .. import config, telemetry, users
from ..logs import log
from ..models import Domain, DomainResearch, Flashcard, ResearchBook, ResearchCard, ResearchResult
from ..process import FORMATS
from ..storage import UserDocument
from . import background, companies, interviews, prep, push, usage

store = UserDocument("research.json", ResearchBook)
CARDS = "15 to 25"

INSTRUCTIONS = """You are an expert teacher of {topic} and a senior practitioner who has applied it in industry.
A candidate preparing interviews at {company} wants to master a field they don't know well yet: {topic}.
Research it with web search ({company}'s website, engineering blog, talks and papers; textbooks and courses for the
field), then return:

1. field_summary: what the field is, in plain words, for someone who never studied it: the problem it solves, its
   core idea, and the few words everyone in it uses. 5 to 10 sentences (markdown).
2. fit: where the field likely fits in {company}'s product and work: which problem it would solve there, in which
   part of the product, and how sure you are. Name what {company} says publicly; mark a guess as one (markdown,
   short paragraphs or bullets).
3. domain: the field as one domain of the job's map. `name`: 1 to 4 words. `priority` for this job: must,
   important or nice. `why`: what in the research or the candidate's note points to it. `syllabus`: 8 to 15 of the
   field's own concepts, whatever the company, most important first, each ONE concept in 1 to 4 words, never two
   joined with "and" or a comma (for survival analysis: "censoring", "hazard rate", "Kaplan-Meier estimator",
   "Cox model"...).
4. assumptions: 2 to 5 checkable statements about how {company} uses the field, to check in the interviews, each
   with its basis (a source, or "guess").
5. flashcards: {cards} cards, area "technical", topic = the domain's name. One concept per card.
   - About three in four are layer "foundation": the field's general knowledge, whatever the company. Plain
     "what is X" and "X vs Y" cards first, for the syllabus's main concepts, then how to tell which applies, common
     pitfalls, how to evaluate it.
   - The rest are layer "applied": one concept in the situation of a business like {company}'s (its type of
     product and decisions, not company trivia). E.g. for survival analysis and a subscription bakery: "When a
     customer is still subscribed today, what does censoring mean for their data?"
   - Vary the question stems. Answers: 1 to 3 plain sentences. key_points: 2 to 4 short phrases a good answer
     must contain. basis: a source URL, or "general knowledge".
   - Don't repeat a card of the existing deck (listed below) or a concept the candidate already knows well.
6. sources: the URLs you used.

Write in {language}. Do not run shell commands or edit files. Your final message must be the JSON object matching
the given schema.
"""


class ResearchUnavailable(RuntimeError):
    pass


# ------------------------------------------------------------------ brief

def _context(company, node, topic: str, note: str) -> str:
    c = company
    lines = [f"Company: {c.name}", f"Website: {c.website or 'unknown'}", f"Position: {c.position or 'unknown'}",
             f"Field to research: {topic}"]
    if note.strip():
        lines.append(f"\nWhat made the candidate ask (their note, or an excerpt of a talk, a rehearsal or a chat):\n"
                     f"{note.strip()[:8_000]}")
    shared = prep.get(c.id)
    if shared and shared.result:
        r = shared.result
        lines += ["", f"What {c.name} does: {r.one_liner or ''}", r.company_summary[:4_000],
                  "", "The job's domain map so far:", prep.domains_text(r.domains + added_domains(c.id)) or "none"]
    elif c.job_description.strip():
        lines.append(f"\nJob description:\n{c.job_description.strip()[:6_000]}")
    if node:
        lines.append(f"\nThe interview these cards are for: {node.name} ({FORMATS[node.format()]})")
        from . import flashcards  # (it reads this module)
        deck = flashcards.all_cards(c.id, node.id)
        if deck:
            lines.append("Existing deck (don't repeat):\n" + "\n".join(f"- {x.question}" for x in deck))
    from . import saved_cards
    learnt = [x.question for x in saved_cards.store.load().cards if not x.removed and saved_cards.state(x) == "learnt"]
    if learnt:
        lines.append("\nCards the candidate already knows well:\n" + "\n".join(f"- {q}" for q in learnt[:40]))
    return "\n".join(lines)


def _target_step(company, step: str):
    """The interview whose deck gets the cards: the one given, else the next one to come."""
    if step:
        return interviews.step_node(company, step)
    today = datetime.now().date().isoformat()
    steps = interviews.interview_steps(company)
    return (next((n for n in steps if n.state == "planned" and (not n.date or n.date[:10] >= today)), None)
            or next((n for n in steps if n.state != "done"), None))


def brief(company: str, topic: str, context: str = "", step: str = "", language: str = "") -> dict:
    c = companies.resolve(company)
    node = _target_step(c, step)
    instructions = INSTRUCTIONS.format(topic=topic.strip(), company=c.name, cards=CARDS,
                                       language=language.strip() or prep._default_language())
    return {"company_id": c.id, "company": c.name, "step": node.id if node else "",
            "step_name": node.name if node else "", "kind": "research", "topic": topic.strip(), "model": ResearchResult,
            "instructions": instructions, "context": _context(c, node, topic, context),
            "output_schema": prep.strict_schema(ResearchResult)}


# ------------------------------------------------------------------ store

def _find(job_id: str) -> DomainResearch:
    job = next((j for j in store.load().jobs if j.id == job_id), None)
    if job is None:
        raise ValueError(f"No research job {job_id!r}")
    return job


def _update(job_id: str, **changes) -> DomainResearch:
    with store.transaction() as book:
        for i, j in enumerate(book.jobs):
            if j.id == job_id:
                book.jobs[i] = j.model_copy(update=changes)
                return book.jobs[i]
    raise ValueError(f"No research job {job_id!r}")


def _stale(job: DomainResearch) -> bool:
    """Queued or running, yet not in the Codex queue: the server restarted and the run is lost."""
    if job.status not in ("queued", "running"):
        return False
    snap = background.codex.snapshot()
    ids = {j["id"] for j in snap["waiting"]} | ({snap["running"]["id"]} if snap["running"] else set())
    return job.id not in ids and (datetime.now() - datetime.fromisoformat(job.requested_at)).total_seconds() > 60


def view(job: DomainResearch) -> dict:
    """A job as the app and the assistant see it: status, what it does or waits behind, how long it has run."""
    if _stale(job):
        job = _update(job.id, status="error", error="Interrupted (the server restarted?). Start it again.")
    out = job.model_dump(mode="json", exclude={"context"})
    out["context"] = job.context[:300]
    since = job.started_at or job.requested_at
    end = datetime.fromisoformat(job.finished_at) if job.finished_at else datetime.now()
    out["minutes"] = round((end - datetime.fromisoformat(since)).total_seconds() / 60, 1)
    out["waiting_behind"] = background.codex.behind(job.id) if job.status == "queued" else []
    out["counts"] = {d: sum(1 for x in job.cards if x.decision == d) for d in ("pending", "approved", "rejected")}
    out["company"] = companies.resolve(job.company_id).name
    return out


def get(job_id: str) -> dict:
    return view(_find(job_id))


def list_jobs(company: str = "", active: bool = False) -> list[dict]:
    """Research jobs, newest first: of one application, or all; `active`: only those queued, running, or with cards
    still to review."""
    cid = companies.resolve(company).id if company else ""
    out = []
    for j in reversed(store.load().jobs):
        if cid and j.company_id != cid:
            continue
        if active and not (j.status in ("queued", "running") or
                           (j.status == "done" and not j.dismissed and any(x.decision == "pending" for x in j.cards))):
            continue
        out.append(view(j))
    return out


# ------------------------------------------------------------------ run

def start(company: str, topic: str, context: str = "", step: str = "", language: str = "") -> dict:
    """Start a research job in the background (premium accounts; Codex signed in on the server)."""
    if not topic.strip():
        raise ValueError("Say which field to research (e.g. reinforcement learning).")
    if not users.is_premium():
        raise PermissionError("Domain research is for premium accounts (JOBTRACKER_PREMIUM).")
    status = prep.codex_status()
    if not status["available"]:
        raise ResearchUnavailable(status["reason"])
    task = brief(company, topic, context, step, language)
    same = next((j for j in store.load().jobs if j.company_id == task["company_id"] and j.status in ("queued", "running")
                 and j.topic.strip().lower() == topic.strip().lower()), None)
    if same:
        return view(same)
    job = DomainResearch(company_id=task["company_id"], step=task["step"], step_name=task["step_name"],
                         topic=topic.strip()[:200], context=context.strip()[:8_000], chat_id=background.current_chat.get(),
                         by=f"codex {config.PREP_MODEL} ({config.PREP_EFFORT})")
    with store.transaction() as book:
        book.jobs.append(job)
    threading.Thread(target=_run, args=(users.current(), job.id, task), daemon=True, name=f"research-{job.id}").start()
    return view(job)


def _run(user: str, job_id: str, task: dict) -> None:
    label = f"the {task['company']} research on {task['topic']}"
    with users.acting_as(user), usage.feature("research.start"), background.codex.turn(job_id, label, user), \
            telemetry.run("research", label, background=True, company=task["company"], topic=task["topic"]):
        telemetry.set_turn(title=f"Research: {task['topic']}"[:120])
        job = _update(job_id, status="running", started_at=datetime.now().isoformat(timespec="seconds"),
                      progress={"stage": "starting", "searches": 0, "steps": []})
        progress = background.Progress(save=lambda p: _update(job_id, progress=p.view()))
        try:
            started = time.monotonic()
            result = prep.run_codex(task, on_event=progress.on_event)
            usage.record_plan(config.PREP_MODEL, time.monotonic() - started)
            job = _finish(job_id, result, progress)
            text = (f"Research on **{job.topic}** for {task['company']} is ready: a new domain "
                    f"(“{job.domain.name}”, {len(job.domain.syllabus)} concepts) and {len(job.cards)} flashcards to "
                    f"approve. [Review them](#/company/{job.company_id}/prep/research?job={job.id})")
            push.notify("Research ready", f"{task['company']}: {job.topic}: {len(job.cards)} cards to approve.",
                        f"/#/company/{job.company_id}/prep/research?job={job.id}", tag=f"research:{job.id}")
            log.info("Domain research done for %s: %s", task["company"], job.topic)
            telemetry.set_turn("completed")
        except Exception as e:  # recorded on the job, shown in the app
            log.warning("Domain research failed for %s: %s", task["company"], e)
            telemetry.set_turn("error", error=str(e)[:500])
            job = _update(job_id, status="error", error=str(e)[:2_000], progress=progress.view(),
                          finished_at=datetime.now().isoformat(timespec="seconds"))
            text = f"Research on **{job.topic}** for {task['company']} failed: {job.error[:300]}"
            push.notify("Research failed", f"{task['company']}: {job.topic}: open the prep page to retry.",
                        f"/#/company/{job.company_id}/prep/research?job={job.id}", tag=f"research:{job.id}")
        if job.chat_id:
            from . import assistant  # (assistant imports the actions, which import this module)
            assistant.post_note(job.chat_id, text, job=job.id)


def _finish(job_id: str, result: ResearchResult, progress) -> DomainResearch:
    name = result.domain.name.strip()
    cards = [ResearchCard(card=c.model_copy(update={"area": "technical", "topic": name})) for c in result.flashcards]
    return _update(job_id, status="done", finished_at=datetime.now().isoformat(timespec="seconds"),
                   progress={**progress.view(), "stage": "done"}, field_summary=result.field_summary,
                   fit=result.fit, domain=result.domain.model_copy(update={"name": name}),
                   assumptions=result.assumptions, sources=result.sources, cards=cards)


# ------------------------------------------------------------------ review

def _numbers(job: DomainResearch, cards: list[int] | None) -> list[int]:
    if not cards:  # all the cards still to review
        return [i for i, x in enumerate(job.cards, 1) if x.decision == "pending"]
    bad = [n for n in cards if not 1 <= n <= len(job.cards)]
    if bad:
        raise ValueError(f"The proposal has {len(job.cards)} cards (got {bad})")
    return list(dict.fromkeys(cards))


def decide(job_id: str, decision: str, cards: list[int] | None = None, reasons: list[str] | None = None,
           comment: str = "") -> dict:
    """Approve, reject or reset ("pending") cards of a proposal, by number (1-based; none = every card still to
    review). Approving adds the domain to the map if it isn't there yet. A rejection goes to the review queue."""
    if decision not in ("approved", "rejected", "pending"):
        raise ValueError("decision must be approved, rejected or pending")
    job = _find(job_id)
    if job.status != "done":
        raise ValueError("The research isn't finished yet")
    picked = _numbers(job, cards)
    rejected_now = [n for n in picked if decision == "rejected" and job.cards[n - 1].decision != "rejected"]
    updated = [x.model_copy(update={"decision": decision}) if i in picked else x for i, x in enumerate(job.cards, 1)]
    job = _update(job_id, cards=updated, **({"domain_added": True} if decision == "approved" and picked else {}))
    for n in rejected_now:
        _flag(job, n, reasons or ["card_irrelevant"], comment)
    if decision == "approved" and picked:
        from . import card_index  # it reads the research jobs
        card_index.warm()
    return view(job)


def edit_card(job_id: str, card: int, question: str = "", answer: str = "", key_points: list[str] | None = None) -> dict:
    """Change a proposed card's question, answer or key points before approving it."""
    job = _find(job_id)
    n = _numbers(job, [card])[0]
    x = job.cards[n - 1]
    changes = {k: v.strip() for k, v in (("question", question), ("answer", answer)) if v.strip()}
    if key_points is not None:
        changes["key_points"] = [k.strip() for k in key_points if k.strip()]
    cards = list(job.cards)
    cards[n - 1] = x.model_copy(update={"card": x.card.model_copy(update=changes), "edited": True})
    return view(_update(job_id, cards=cards))


def add_domain(job_id: str, added: bool = True) -> dict:
    """Add the researched domain to the application's domain map (or take it out: its approved cards stay)."""
    job = _find(job_id)
    if job.status != "done" or not job.domain:
        raise ValueError("The research isn't finished yet")
    return view(_update(job_id, domain_added=added))


def dismiss(job_id: str, dismissed: bool = True) -> dict:
    """Set a proposal aside (its approved cards stay), or bring it back."""
    return view(_update(job_id, dismissed=dismissed))


def _flag(job: DomainResearch, n: int, reasons: list[str], comment: str) -> None:
    """A rejected card as a one-turn run with a 👎, like a flagged deck card (the monitor shows where it came from)."""
    reasons = [r for r in reasons if r in telemetry.flags.CARD_REASONS] or ["card_irrelevant"]
    card = job.cards[n - 1].card
    company = companies.resolve(job.company_id)
    with telemetry.run("flashcard", card.question, company=company.name, step=job.step_name) as turn_id:
        if turn_id:
            telemetry.emit("flashcard.card", n=n, card=card.model_dump(mode="json"),
                           domain=job.domain.model_dump(mode="json") if job.domain else None,
                           research={"id": job.id, "topic": job.topic, "by": job.by, "finished_at": job.finished_at},
                           deck_size=len(job.cards))
            telemetry.set_turn("completed", title=f"Research card: {card.question}"[:120])
    if turn_id:
        telemetry.emit("feedback.given", conversation_id=turn_id.rpartition(":")[0], turn_id=turn_id, rating="down",
                       reasons=reasons, comment=comment.strip()[:2000])


# ------------------------------------------------------------------ what the prep reads

def approved_cards(company_id: str, step_id: str) -> list[Flashcard]:
    """The approved research cards of one interview's deck, oldest research first."""
    return [x.card for j in store.load().jobs if j.company_id == company_id and j.step == step_id
            for x in j.cards if x.decision == "approved"]


def added_domains(company_id: str) -> list[Domain]:
    """The researched domains added to the application's map (one per name, the latest wins)."""
    out: dict[str, Domain] = {}
    for j in store.load().jobs:
        if j.company_id == company_id and j.domain_added and j.domain:
            out[j.domain.name.lower()] = j.domain
    return list(out.values())


def added_assumptions(company_id: str) -> list[tuple[str, str]]:
    """(claim, origin) of the added researches' assumptions: checked after the interviews like the prep's."""
    return [(a.claim, j.step or "company") for j in store.load().jobs
            if j.company_id == company_id and j.domain_added for a in j.assumptions]
