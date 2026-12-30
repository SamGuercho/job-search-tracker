"""Interview notes: after each interview (a process step), what happened, and whether what the preps assumed was
right. A wrong assumption gets a correction: every later prep (shared or per interview) and every rehearsal treats
it as a fact, and the app shows it next to the assumption it corrects.

Each interview's note checks the assumptions of its own prep, plus the shared prep's assumptions that no other
interview settled yet (a shared assumption checked once is settled for the whole application).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from ..models import AssumptionCheck, InterviewNote, InterviewNoteBook
from ..process import Node
from ..storage import UserDocument
from . import companies, llm, profile

store = UserDocument("interview_notes.json", InterviewNoteBook)

INTERVIEW_TYPES = {"hr", "technical", "interview"}
_INTERVIEW_NAME = re.compile(r"interview|call|screen|meet|phone|onsite|on-site|panel|final", re.IGNORECASE)


def is_interview(node: Node) -> bool:
    return node.kind == "step" and (node.type() in INTERVIEW_TYPES or bool(_INTERVIEW_NAME.search(node.name)))


def interview_steps(company) -> list[Node]:
    """The application's interviews, in process order."""
    return [n for n in company.process.order() if is_interview(n)]


def step_node(company, ref: str) -> Node:
    node = company.process.node(ref)
    if node.kind != "step":
        raise ValueError(f"{node.name!r} is not an interview step")
    return node


# ------------------------------------------------------------------ assumptions

def _prep_assumptions(company_id: str, step_id: str) -> list[tuple[str, str]]:
    """(claim, origin) pairs: the step's own prep, then the shared prep's."""
    from . import prep  # (prep imports this module)
    out = []
    sp = prep.get(company_id, step=step_id)
    if sp and sp.step_result:
        out += [(a.claim, step_id) for a in sp.step_result.assumptions]
    cp = prep.get(company_id)
    if cp and cp.result:
        out += [(a.claim, "company") for a in cp.result.assumptions]
    from . import research  # (it imports this module)
    out += [(claim, origin) for claim, origin in research.added_assumptions(company_id) if origin in (step_id, "company")]
    return out


def _all_notes(company_id: str) -> list[InterviewNote]:
    return [n for n in store.load().notes if n.company_id == company_id]


def _key(claim: str) -> str:
    return " ".join(claim.lower().split())


def settled(company_id: str) -> dict[str, AssumptionCheck]:
    """Every checked assumption of the application (latest check wins), by normalised claim."""
    out: dict[str, AssumptionCheck] = {}
    for note in sorted(_all_notes(company_id), key=lambda n: n.updated_at):
        for c in note.checks:
            if c.verdict != "unchecked":
                out[_key(c.claim)] = c
    return out


def _checks_for(company_id: str, step_id: str, note: InterviewNote | None) -> list[AssumptionCheck]:
    """The note's checks, plus the prep assumptions not in it yet (unchecked). Shared assumptions settled in another
    interview's note are left out."""
    mine = list(note.checks) if note else []
    have = {_key(c.claim) for c in mine}
    elsewhere = {k for n in _all_notes(company_id) if n.step != step_id
                 for k, c in ((_key(c.claim), c) for c in n.checks) if c.verdict != "unchecked"}
    for claim, origin in _prep_assumptions(company_id, step_id):
        k = _key(claim)
        if k in have or (origin == "company" and k in elsewhere):
            continue
        mine.append(AssumptionCheck(claim=claim, origin=origin))
        have.add(k)
    return mine


# ------------------------------------------------------------------------ notes

def _find(company_id: str, step_id: str) -> InterviewNote | None:
    return next((n for n in store.load().notes if n.company_id == company_id and n.step == step_id), None)


def get(company: str, step: str) -> dict:
    """An interview's note (empty if none yet) with every assumption to check."""
    c = companies.resolve(company)
    node = step_node(c, step)
    note = _find(c.id, node.id) or InterviewNote(company_id=c.id, step=node.id, step_name=node.name, updated_at="")
    data = note.model_dump(mode="json")
    data["checks"] = [x.model_dump(mode="json") for x in _checks_for(c.id, node.id, _find(c.id, node.id))]
    data["step_name"] = node.name
    data["date"] = node.date
    data["state"] = node.state
    from . import recordings  # (it imports this module)
    data["previous"] = recordings.note_for(c.id, node.id)
    return data


def save(company: str, step: str, interviewers: str | None = None, notes: str | None = None,
         checks: list[dict] | None = None) -> dict:
    """Save what happened and the assumption checks. `checks`: [{claim, verdict, correction}], matched by claim;
    a check given by the user is confirmed (no longer `suggested`)."""
    c = companies.resolve(company)
    node = step_node(c, step)
    with store.transaction() as book:
        note = next((n for n in book.notes if n.company_id == c.id and n.step == node.id), None)
        if note is None:
            note = InterviewNote(company_id=c.id, step=node.id, step_name=node.name)
            book.notes.append(note)
        note.step_name = node.name
        if interviewers is not None:
            note.interviewers = interviewers.strip()
        if notes is not None:
            note.notes = notes.strip()
        if checks is not None:
            note.checks = _merge(_checks_for(c.id, node.id, note), checks, suggested=False)
        note.updated_at = datetime.now().isoformat(timespec="seconds")
    return get(c.id, node.id)


def _merge(current: list[AssumptionCheck], changes: list[dict], suggested: bool) -> list[AssumptionCheck]:
    by_key = {_key(x.claim): x for x in current}
    for ch in changes:
        claim = str(ch.get("claim", "")).strip()
        if not claim:
            continue
        verdict = ch.get("verdict", "unchecked")
        if verdict not in ("unchecked", "right", "wrong", "unclear"):
            raise ValueError(f"verdict must be right, wrong, unclear or unchecked (got {verdict!r})")
        if verdict == "wrong" and not str(ch.get("correction", "")).strip():
            raise ValueError(f"A wrong assumption needs its correction (what was actually true): {claim!r}")
        existing = by_key.get(_key(claim))
        if existing is None:
            existing = AssumptionCheck(claim=claim, origin=str(ch.get("origin", "")))
            current.append(existing)
            by_key[_key(claim)] = existing
        elif suggested and not existing.suggested and existing.verdict != "unchecked":
            continue  # never overwrite the user's own verdict with a suggestion
        existing.verdict = verdict
        existing.correction = str(ch.get("correction", "")).strip()
        existing.suggested = suggested and verdict != "unchecked"
    return current


# --------------------------------------------------------------- AI suggestion

class _Verdict(BaseModel):
    claim: str
    verdict: Literal["right", "wrong", "unclear", "unchecked"]
    correction: str


class _Verdicts(BaseModel):
    checks: list[_Verdict]


SUGGEST_INSTRUCTIONS = """Below are assumptions made before a job interview, then what is known about how the
interview actually went (the candidate's notes, and the debrief or transcript of its recording when there is one).
For each assumption, return it unchanged in `claim` with a verdict:
- right: the notes confirm it;
- wrong: the notes contradict it; `correction` says what was actually true, in one sentence, from the notes only;
- unclear: partly right, or the notes are ambiguous; `correction` says what is known;
- unchecked: the notes don't say.
Use only what the notes say; never guess. `correction` is "" for right and unchecked.
Write `correction` in {language}, whatever language the notes are in."""


def _recording_text(company_id: str, step_id: str) -> str:
    from . import recordings
    parts = []
    for r in recordings.store.load().recordings:
        if r.company_id != company_id or r.step != step_id:
            continue
        if r.debrief:
            d = r.debrief
            parts += [f"Debrief: {d.summary}", f"About the role: {d.about_the_role}", f"Next steps: {d.next_steps}",
                      "Questions asked: " + "; ".join(q.question for q in d.questions)]
        elif r.segments:
            parts.append("Transcript: " + " ".join(s.text for s in r.segments)[:20_000])
    return "\n".join(parts)


def suggest(company: str, step: str) -> dict:
    """Ask the cheap model to check the assumptions against the notes (and the step's recording). Its verdicts are
    saved as suggestions; the user's own verdicts are never overwritten."""
    c = companies.resolve(company)
    node = step_node(c, step)
    current = get(c.id, node.id)
    told = "\n\n".join(x for x in [
        f"Interviewers: {current['interviewers']}" if current["interviewers"] else "",
        f"Candidate's notes:\n{current['notes']}" if current["notes"] else "",
        _recording_text(c.id, node.id)] if x)
    if not told:
        raise ValueError("Write a few notes about the interview first (or upload its recording).")
    open_ = [x for x in current["checks"] if x["verdict"] == "unchecked" or x["suggested"]]
    if not open_:
        return current
    text = "Assumptions:\n" + "\n".join(f"- {x['claim']}" for x in open_) + f"\n\nThe interview ({node.name}):\n{told}"
    out = llm.structured(SUGGEST_INSTRUCTIONS.format(language=profile.language()), text, _Verdicts)
    with store.transaction() as book:
        note = next((n for n in book.notes if n.company_id == c.id and n.step == node.id), None)
        if note is None:
            note = InterviewNote(company_id=c.id, step=node.id, step_name=node.name)
            book.notes.append(note)
        known = {_key(x["claim"]) for x in open_}
        note.checks = _merge(_checks_for(c.id, node.id, note),
                             [v.model_dump() for v in out.checks if _key(v.claim) in known and
                              (v.verdict != "wrong" or v.correction.strip())], suggested=True)
        note.updated_at = datetime.now().isoformat(timespec="seconds")
    return get(c.id, node.id)


# ------------------------------------------------------------------- for preps

def summary_for_prep(company_id: str) -> str:
    """What the real interviews showed, for every later prep and rehearsal: the corrections are facts."""
    lines = []
    for note in sorted(_all_notes(company_id), key=lambda n: n.updated_at):
        checked = [c for c in note.checks if c.verdict != "unchecked"]
        if not (note.notes or note.interviewers or checked):
            continue
        lines.append(f"Interview \"{note.step_name}\" ({note.updated_at[:10]})"
                     + (f", with {note.interviewers}" if note.interviewers else "") + ":")
        if note.notes:
            lines.append(note.notes[:4_000])
        for ch in checked:
            if ch.verdict == "right":
                lines.append(f"- Confirmed: {ch.claim}")
            elif ch.verdict == "wrong":
                lines.append(f"- WRONG: {ch.claim} → actually: {ch.correction}")
            else:
                lines.append(f"- Unclear: {ch.claim}" + (f" → known: {ch.correction}" if ch.correction else ""))
        lines.append("")
    return "\n".join(lines).strip()
