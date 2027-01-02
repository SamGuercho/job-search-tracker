"""The interviews to come, as announced in an interview: each one becomes a step of the application's process.

The debrief lists what was said about the rest of the process (Debrief.upcoming: name, what to prepare), and a small
call says which step each one is, if it is already there, and its format (link()). The model only reads; what happens
to the process is decided here, always the same way:
- a stage that isn't in the process yet is added after the previous one: off ("todo"), without a date, with its type,
  format and notes;
- a stage already there keeps its name, state, date and the user's notes: what was said is added under the notes, and
  its format is set only when the user hadn't chosen one. One that took place is left alone;
- writing the debrief again replaces what it had added, never what the user changed, and never brings back a step the
  user deleted.
The step's notes are what its prep reads first (prep.py).
"""
from __future__ import annotations

from pydantic import BaseModel

from ..logs import log
from ..models import Recording, UpcomingInterview, UpcomingStep
from ..process import FORMATS, InterviewFormat, Node, Process
from . import companies, interviews, llm

LINK = """Below are the interviews a company announced to a candidate, numbered in the order they will happen, and the
steps already in the candidate's own list (L1, L2…), often written before knowing the details.

steps: every step of the list, once, by its label, with `can_be`: the numbers of all the announced interviews this step
can stand for, [] when none. Don't choose between them. The names often differ: what counts is who runs it and the kind
of test. A general name can stand for every precise one of its kind: "Technical interview" or "Skills test" for any
announced test, case, exercise or technical talk, whatever the trade; "Manager interview" for a talk with any manager,
head or director; "Team interview" for a talk with future colleagues; "Final interview" for the last one only. A step
that names a person or a precise test stands only for that one.

formats: every announced interview, once, by its number, with its format:
  - screen: a first call with a recruiter or HR, never with someone of the trade;
  - high_level: questions on the field, its methods and the candidate's practice, whoever asks them, no live exercise;
  - live_coding: writing code in front of the interviewer, never another practical test;
  - system_design: designing a system out loud;
  - take_home: an exercise done at home, even if presented later;
  - case_study: a business case or a practical test of the trade, done with the interviewer;
  - general: a manager, the team or a founder, on how the candidate works and the fit;
  - "": what is said doesn't tell."""

TYPES = {"screen": "hr", "general": "interview", "high_level": "technical", "live_coding": "technical",
         "system_design": "technical", "take_home": "technical", "case_study": "technical"}


def _key(text: str) -> str:
    return " ".join(text.lower().split())


def later_steps(process: Process, step: str) -> list[Node]:
    """The steps that can be the ones announced in the interview `step`: those after it (without one: those not done)."""
    order = process.order()
    at = next((i for i, n in enumerate(order) if n.id == step), None)
    later = order[at + 1:] if at is not None else [n for n in order if n.state != "done"]
    return [n for n in later if n.kind == "step" and
            (interviews.is_interview(n) or n.type() not in ("applied", "response", "reference"))]


class Link(BaseModel):
    step: str = ""
    format: InterviewFormat = ""


class _Step(BaseModel):
    step: str
    can_be: list[int]


class _Format(BaseModel):
    number: int
    format: InterviewFormat


class _Links(BaseModel):
    steps: list[_Step]
    formats: list[_Format]


def link(found: list[UpcomingInterview], process: Process, step: str) -> dict[int, Link]:
    """For each announced interview (its index): the step it already is (its id) and its format. Without an answer, the
    names alone decide (_add)."""
    if not found:
        return {}
    steps = {f"L{i}": n for i, n in enumerate(later_steps(process, step), 1)}
    text = ("ANNOUNCED\n" + "\n".join(f"{i}. {x.name}: {x.notes or '-'}" for i, x in enumerate(found, 1))
            + "\n\nLIST\n" + ("\n".join(f"{k}. {n.name}" for k, n in steps.items()) or "- empty"))
    try:
        out = llm.structured(LINK, text, _Links, effort="medium")
    except Exception as e:  # noqa: BLE001  (the debrief is paid for: it goes on with the names)
        log.warning("Interviews to come not matched with the process: %s", e)
        return {}
    formats = {f.number: f.format for f in out.formats}
    links = {i: Link(format=formats.get(i + 1, "")) for i in range(len(found))}
    can_be = {x.step.strip().upper(): x.can_be for x in reversed(out.steps)}
    for label, node in steps.items():  # in process order, each takes the first announced interview still free
        i = next((n - 1 for n in sorted(can_be.get(label, [])) if n - 1 in links and not links[n - 1].step), None)
        if i is not None:
            links[i].step = node.id
    return links


def _new_node(name: str, fmt: InterviewFormat, notes: str) -> Node:
    node = Node(name=name, notes=notes, interview_format=fmt)
    guessed = node.type()
    node.category = TYPES.get(fmt) or (guessed if guessed in interviews.INTERVIEW_TYPES else "interview")
    return node


def _add(process: Process, step: str, source: str, found: list[UpcomingInterview],
         links: dict[int, Link], before: list[UpcomingStep]) -> list[UpcomingStep]:
    later = {n.id: n for n in later_steps(process, step)}
    done = [n for n in process.order() if n.state == "done"]
    anchor = next((n for n in process.steps if n.id == step), None) or (done[-1] if done else None)
    written = {u.step: u for u in before}
    here = {n.id for n in process.nodes}
    deleted = {_key(u.name): u for u in before if u.created and u.step not in here}
    out: dict[str, UpcomingStep] = {}
    for i, x in enumerate(found):
        to = links.get(i) or Link()
        name = " ".join(x.name.split())[:80]
        if not name:
            continue
        if _key(name) in deleted:
            gone = deleted[_key(name)]
            out[gone.step] = gone  # remembered, so that it stays deleted next time too
            continue
        notes = f"{source}: {x.notes.strip()}" if x.notes.strip() else ""
        free = [n for n in later.values() if n.id not in out]
        node = next((n for n in free if n.id == to.step), None) or \
            next((n for n in free if _key(n.name) == _key(name)), None)
        if node is None:
            node = _new_node(name, to.format, notes)
            if anchor:
                process.insert_after(anchor.id, node)
            else:
                process.append(node)
            out[node.id] = UpcomingStep(step=node.id, name=name, created=True, notes=notes)
            anchor = node
            continue
        mine = written.get(node.id)
        kept = mine.notes if mine else ""
        if node.state != "done":
            if notes and kept and kept in node.notes:
                node.notes = node.notes.replace(kept, notes, 1)
                kept = notes
            elif notes and not kept:  # (written before and changed by the user since: theirs)
                node.notes = "\n\n".join(t for t in (node.notes.strip(), notes) if t)
                kept = notes
            if to.format and not node.interview_format:
                node.interview_format = to.format
        out[node.id] = UpcomingStep(step=node.id, name=node.name, created=bool(mine and mine.created), notes=kept)
        ids = [n.id for n in process.order()]
        if anchor is None or ids.index(node.id) > ids.index(anchor.id):
            anchor = node
    for u in before:  # not mentioned this time: still ours to recognise next time
        out.setdefault(u.step, u)
    return list(out.values())


def add(rec: Recording, found: list[UpcomingInterview], links: dict[int, Link], held: str) -> list[UpcomingStep]:
    """Put the announced interviews in the process of the recording's application. Returns what came from it."""
    company = companies.get_company(rec.company_id)
    if not found or company.process.closed.state == "done":
        return rec.upcoming_steps
    source = f"Said in {rec.step_name or 'an interview'} ({held})"
    return companies.edit_process(company.id, lambda p: _add(p, rec.step, source, found, links, rec.upcoming_steps))[1]


def view(rec: Recording, company) -> list[dict]:
    """The steps this debrief added or completed, as they are now, in process order."""
    mine = {u.step: u for u in rec.upcoming_steps}
    return [{"id": n.id, "name": n.name, "created": mine[n.id].created, "format": FORMATS[n.format()],
             "state": n.state, "date": n.date, "notes": mine[n.id].notes}
            for n in company.process.order() if n.id in mine] if company else []
