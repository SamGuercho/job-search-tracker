"""What came up in a recorded interview against what was prepared for it, and the note for the next interview.

prepared() lists what the user had before the interview: the interview's own prep (else nothing of it), the shared
prep, the approved research cards. A version written after the interview is left out: it already knows what was asked.
compare() makes one call: the model only links questions to the listed items, by number; whether a question was
prepared is decided here, in code (coverage()). It never grades: the scores shown are the debrief's.
"""
from __future__ import annotations

from pydantic import BaseModel

from ..models import Debrief, Domain, PreparedItem, PrepCheck, PrepMatch
from . import interviews, llm, prep, research

COMPARE = """Below are the questions a candidate was asked in a job interview, numbered, then what they had prepared
for it: subjects (S1, S2…, each with its concepts) and items (P1, P2…: flashcards, likely questions, exercises).

matches: every question of the interview, once, by its number:
- items: the numbers of the prepared items that ask the same thing, in other words or another language: someone who
  knew the item's answer had most of the answer to the question. Usually 0 to 2. Sharing a subject or a word is not
  enough: when in doubt, leave it out.
- subject: the number of the prepared subject the question belongs to, "" when it belongs to none of them.
- concept: the concept of that subject it is about, copied exactly, "" when it is none of them.

next_note: a note the candidate reads before their next interview at this company, in {language} whatever language
the rest is in, 60 to 150 words, as short bullet points under three bold labels: what they said comes next (format,
people, dates, what to prepare); what to fix first, from the weakest answers; what they may ask about again, and why.
Address the candidate as "you". Use only what is below, and leave out a part with nothing to say: never invent."""


class _Match(BaseModel):
    question: int
    items: list[str]
    subject: str
    concept: str


class _Comparison(BaseModel):
    matches: list[_Match]
    next_note: str


def _key(text: str) -> str:
    return " ".join(text.lower().split())


def _before(company_id: str, step: str, cutoff: str):
    """The last version of a prep finished before the interview."""
    done = [p for p in prep.versions(company_id, step)
            if p.status == "done" and (p.finished_at or p.requested_at) <= cutoff]
    return done[-1] if done else None


def prepared(company_id: str, step: str, cutoff: str) -> tuple[list[PreparedItem], list[Domain]]:
    """The items and the subjects the user had prepared by `cutoff` (an ISO time) for this interview."""
    items: list[PreparedItem] = []
    domains: list[Domain] = []
    own = _before(company_id, step, cutoff) if step else None
    if own and own.step_result:
        r = own.step_result
        domains += r.domains
        items += [PreparedItem(kind="flashcard", text=c.question, topic=c.topic) for c in r.flashcards]
        items += [PreparedItem(kind="question", text=q.question) for q in r.likely_questions + r.sensitive_points]
        items += [PreparedItem(kind="exercise", text=f"{e.title}: {e.prompt}"[:300], topic=e.topic) for e in r.exercises]
    jobs = [j for j in research.store.load().jobs if j.company_id == company_id and (j.finished_at or "9") <= cutoff]
    if step:
        items += [PreparedItem(kind="flashcard", text=x.card.question, topic=x.card.topic) for j in jobs if j.step == step
                  for x in j.cards if x.decision == "approved"]
    shared = _before(company_id, "", cutoff)
    if shared and shared.result:
        domains += shared.result.domains
        items += [PreparedItem(kind="story" if e.category == "story" else "exercise", topic=e.topic,
                               text=(e.prompt if e.category == "story" else f"{e.title}: {e.prompt}")[:300])
                  for e in shared.result.exercises]
    domains += [j.domain for j in jobs if j.domain_added and j.domain]
    return (list({_key(i.text): i for i in reversed(items)}.values())[::-1],
            list({_key(d.name): d for d in reversed(domains)}.values())[::-1])


def compare(debrief: Debrief, items: list[PreparedItem], domains: list[Domain], language: str) -> tuple[PrepCheck, str]:
    """The questions linked to what was prepared, and the note for the next interview."""
    asked = "\n".join(f"{i}. {q.question}\n   Answer ({q.score}/10): {q.answer_summary} "
                      f"Missing: {'; '.join(q.missed) or '-'}"
                      for i, q in enumerate(debrief.questions, 1))
    subjects = "\n".join(f"S{i}. {d.name}: {'; '.join(d.syllabus)}" for i, d in enumerate(domains, 1))
    listed = "\n".join(f"P{i}. ({x.kind}) {x.text}" for i, x in enumerate(items, 1))
    revise = "; ".join(f"{t.topic} ({t.why})" for t in debrief.to_revise)
    text = (f"QUESTIONS ASKED\n{asked or '- none'}\n\nPREPARED SUBJECTS\n{subjects or '- none'}\n\n"
            f"PREPARED ITEMS\n{listed or '- none'}\n\nHOW IT WENT\n{debrief.summary}\n"
            f"To improve: {'; '.join(debrief.to_improve) or '-'}\nTo revise: {revise or '-'}\n"
            f"Said about the role: {debrief.about_the_role or '-'}\nNext steps: {debrief.next_steps or 'not mentioned'}")
    out = llm.structured(COMPARE.format(language=language), text, _Comparison, effort="medium")
    by_item = {f"P{i}": i - 1 for i in range(1, len(items) + 1)}
    by_subject = {f"S{i}": d for i, d in enumerate(domains, 1)}
    matches: dict[int, PrepMatch] = {}
    for m in out.matches:  # only numbers that exist count
        if not 1 <= m.question <= len(debrief.questions) or m.question - 1 in matches:
            continue
        domain = by_subject.get(m.subject.strip().upper())
        concept = next((c for c in domain.syllabus if _key(c) == _key(m.concept)), "") if domain else ""
        found = [by_item[k] for x in m.items if (k := x.strip().upper()) in by_item]
        matches[m.question - 1] = PrepMatch(question=m.question - 1, items=list(dict.fromkeys(found)),
                                            domain=domain.name if domain else "", concept=concept)
    return (PrepCheck(items=items, domains=domains, matches=sorted(matches.values(), key=lambda m: m.question)),
            out.next_note.strip())


def coverage(m: PrepMatch | None) -> str:
    """prepared: an item asked the same thing; subject: only its subject was prepared; new: neither; "": the model
    skipped the question, so nothing is claimed about it."""
    return "" if m is None else "prepared" if m.items else "subject" if m.domain else "new"


def view(check: PrepCheck, debrief: Debrief) -> dict:
    """For the page: each question's coverage, what came up of each subject, and the items nobody asked about."""
    by_question = {m.question: m for m in check.matches}
    questions = []
    for i in range(len(debrief.questions)):
        m = by_question.get(i)
        questions.append({"question": i, "coverage": coverage(m), "domain": m.domain if m else "",
                          "concept": m.concept if m else "",
                          "items": [check.items[x].model_dump() for x in m.items] if m else []})
    used = {x for m in check.matches for x in m.items}
    return {"has_prep": bool(check.items or check.domains), "questions": questions,
            "domains": [{"name": d.name, "priority": d.priority, "syllabus": d.syllabus,
                         "questions": [m.question for m in check.matches if m.domain == d.name],
                         "concepts": list(dict.fromkeys(m.concept for m in check.matches
                                                        if m.domain == d.name and m.concept))}
                        for d in check.domains],
            "not_asked": [x.model_dump() for i, x in enumerate(check.items) if i not in used]}


def next_interview(company, step: str):
    """The interview that follows `step` in the process (None: not known yet). Without a step: the first one to come."""
    order = company.process.order()
    at = next((i for i, n in enumerate(order) if n.id == step), None)
    later = order[at + 1:] if at is not None else [n for n in order if n.state != "done"]
    return next((n for n in later if interviews.is_interview(n)), None)
