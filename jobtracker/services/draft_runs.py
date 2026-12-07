"""Drafting CV wordings (variants, placements of a job's words, new bullets) recorded in telemetry as runs.

Each request is a one-turn conversation `<kind>:<id>` (telemetry.run): the monitor shows its LLM calls (instructions,
input, output) and a `drafts.result` event with the drafts kept and the ones the code guards or the fact check threw
away (with why). The user's 👍/👎 on the drafts (`feedback`) becomes a flag in the review queue, like a chat reply's.
Inside a chat turn (the assistant drafting through a tool) nothing extra is recorded: the calls are in that turn.
"""
from __future__ import annotations

from collections.abc import Callable

from .. import telemetry

KINDS = {"variants": "Variant", "placement": "Where the job's words fit", "compose": "New bullet"}


def traced(kind: str, text: str, work: Callable[[], dict], **payload) -> dict:
    """Run `work` (it returns the drafts) as a recorded run; the result gets `run_id` ("" inside a chat turn)."""
    with telemetry.run(kind, text, **payload) as run_id:
        out = work()
        if run_id:
            drafts = out.get("drafts", []) + [d for p in out.get("placements", []) for d in p.get("drafts", [])]
            rejected = out.get("rejected", [])
            telemetry.emit("drafts.result", original=out.get("original", ""), keywords=out.get("keywords", []),
                           drafts=[_brief(d) for d in drafts], rejected=rejected,
                           placements=[{"original": p.get("original"), "keywords": p.get("keywords"), "why": p.get("why"),
                                        "drafts": [_brief(d) for d in p.get("drafts", [])]}
                                       for p in out.get("placements", [])],
                           no_slot=out.get("no_slot", []), drafter=out.get("drafter", ""))
            title = f"{KINDS[kind]}: {out.get('original') or text}"
            telemetry.set_turn("completed" if drafts else "no_drafts", title=title[:120], drafts=len(drafts),
                               rejected=len(rejected))
    return {**out, "run_id": run_id}


def _brief(d: dict) -> dict:
    return {k: d.get(k) for k in ("lead", "text", "edit", "order", "evidence", "covers") if d.get(k) is not None}


def feedback(run_id: str, rating: str | None, reasons: list[str] | None = None, comment: str = "") -> dict:
    """The user's 👍/👎 on the drafts of a run (rating None removes it); a 👎 becomes a flag per reason."""
    conversation_id, _, index = run_id.rpartition(":")
    if conversation_id.partition(":")[0] not in KINDS or index != "0":
        raise ValueError(f"Not a drafting run: {run_id!r}")
    reasons = [r for r in (reasons or []) if r in telemetry.flags.USER_REASONS] if rating == "down" else []
    comment = comment.strip()[:2000] if rating == "down" else ""
    telemetry.emit("feedback.given", conversation_id=conversation_id, turn_id=run_id, rating=rating or "",
                   reasons=reasons, comment=comment)
    return {"run_id": run_id, "rating": rating, "reasons": reasons, "comment": comment}
