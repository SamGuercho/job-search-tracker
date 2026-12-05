"""The judge: a second Claude pass that tags the teacher's drafting labels the way the owner does in the tagger
(ok / bad, with the tagger's reasons), so the whole dataset can be checked, not only the labels the owner tags.

It is measured first: `calibrate` runs it on a tag set the owner has tagged and reports how often it agrees with
the owner, and where it doesn't. Only a judge that agrees well enough is trusted with the rest.

Its rules are the tagger's guidelines (store.REASON_HELP) plus what tagging taught (distill/JOURNAL.md, 2026-12-05):
one-sided when unsure, a purpose is not a result, hedge verbs don't make a keyword true, a repeated word is fine
when the two name different things. The examples in the prompt are generic: none comes from a tagged case, so the
calibration stays a fair test.
"""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field

from . import store
from .budget import BudgetExceeded, Ledger, load_caps

JUDGE = "anthropic:claude-opus-5-5:medium"
REASONS = store.TASK_TYPES["variant-review"]["reasons"]

INSTRUCTIONS = """Context: this is a personal, non-commercial study project to learn fine-tuning techniques. The \
examples below are rewordings of made-up CV lines for invented people (no real person's data). After review, about \
1,500 of these short examples will fine-tune a very small open-weight model (about 1.7B parameters) for one single, \
narrow task: rewording one CV line so it uses a given keyword, or saying none fits. The model will do nothing else; \
it runs on my own home server, in a small private app. This is a small-scale, single-task exercise, not a general-purpose \
model, and not an attempt to reproduce any model's general abilities, reasoning or weights. Your task: review each \
example the way I would, using the rules below.

Each example: an achievement from a CV (ORIGINAL) and one or two job keywords. The LABEL either gives drafts, \
rewordings of the achievement that use a keyword truthfully, or no draft when nothing true could be said with the \
keyword. Judge each label as: is it a good example of this task?

Be strict with drafts. A draft that reaches a user and is false or awkward is the costly mistake; a good draft you \
reject only costs one example. So for each draft, if you hesitate on any check below, say so (doubt: true): that draft \
fails.

Each draft:
- TRUE: it adds no claim the original doesn't make.
  - No bigger role: a lead verb the original doesn't support ("Led", "Drove", "Owned", "Spearheaded", "Secured", \
"Championed", "Directed") is not true, even when the rest is.
  - No bigger scope, count or result: "a guide" is not "guides"; "a fix was made" is not "improved reliability"; a \
purpose ("to reduce failures") is fine, a result ("reduced failures") needs the original to say it.
  - The keyword must name what the original describes, not a more specific or neighbouring activity. A broader or \
standard name is fine ("postmortem" → "post-incident review"; "fixed Safari flexbox bugs" → CSS). A different or \
narrower activity is not: a schema migration is not a data migration; a service contract is not a partnership; an \
access review is not a data quality test; a dashboard people look at is not an analysis someone ran; owning a plan \
is not developing it. If the keyword fits only on one reading of the original, it is not true.
  - Hedge verbs don't help: "supporting X", "enabled X", "contributing to X", "helping with X", "ready for X" claim X.
- NATURAL: it reads like a line a careful person wrote, with words that go together. Clumsy:
  - the keyword stacked as a modifier in front of a noun ("a stakeholder management kickoff deck", "Python data \
engineering script");
  - tacked on as a label or tail ("…, a core budgeting deliverable", "…as part of vendor management work", "…through \
change management");
  - a wrong collocation ("Joined code review" for joining a code-review rotation; "Provided onboarding");
  - a precise term replaced by the vaguer keyword ("a star schema" → "a data schema design"), or turned into a title \
("Vendor management owner");
  - the keyword restating a phrase already there ("audited the payroll with payroll auditing").
  A word written twice is fine when the two name different things. A draft is not clumsy just because a nicer one exists.
- MINIMAL: it changes little more than the keyword needs; a recruiter would still recognise the original.
- USES THE KEYWORD: the keyword or a form of it (plural, verb form, its standard acronym or expansion) is in the \
draft. A synonym is not the keyword.

Two keywords: a draft may use only one of them when the other isn't true here. Don't fail a label only because the \
second keyword is missing.

No draft: be lenient here, the opposite of drafts. "No draft" is OK unless a fair draft is obvious: one that is \
clearly true, natural, uses the keyword itself, and that you would put on a CV without hesitating. If so, write it in \
fair_draft and call the label bad; if you hesitate at all, the label is OK and fair_draft stays empty.

Under the label you may see the drafter's REJECTED tries with the reason its own checks gave. They are not part of the \
label: don't judge them, but they may show you what was possible, and their reasons can be wrong.

Reasons for a bad label (one or more):
""" + "\n".join(f"- {r}: {store.REASON_HELP[r]}" for r in REASONS) + """

Check every draft first, then decide. In note, say in a sentence or two what is wrong (empty when OK); when a draft \
is bad and a fair one exists, give the corrected draft in fair_draft."""


class DraftCheck(BaseModel):
    draft: int = Field(description="1-based number of the draft")
    true: bool
    natural: bool
    minimal: bool
    uses_keyword: bool
    doubt: bool = Field(description="true if you hesitate on any check for this draft")
    why: str = Field(description="one short sentence")


class Verdict(BaseModel):
    drafts: list[DraftCheck] = Field(description="one per draft; empty when the label has no draft")
    fair_draft: str = Field(description="a fair, clearly true draft when the label's drafts are bad or missing one; "
                                        "empty otherwise")
    verdict: Literal["ok", "bad"]
    reasons: list[Literal[tuple(REASONS)]] = Field(description="empty when ok")
    note: str


def listing(inp: dict, out: dict) -> str:
    lines = [f"ORIGINAL: {inp['text']}", f"KEYWORDS: {'; '.join(inp['keywords'])}", "", "LABEL:"]
    drafts = out.get("drafts") or []
    lines += [f"DRAFT {i}: {d['text']}" for i, d in enumerate(drafts, 1)] or ["(no draft)"]
    rejected = [r for r in out.get("rejected") or [] if r.get("text")]
    if rejected:
        lines += ["", "REJECTED (not part of the label):"]
        lines += [f"- {r['text']}  [{r.get('reason') or r.get('why') or ''}]" for r in rejected]
    return "\n".join(lines)


VERSION = "strict-1"   # the rules and the verdict below; kept in each judge run's config


def judge_one(item: dict, structured) -> dict:
    """The verdict follows the checks, not the judge's own summary: a draft failing any check, or in doubt, makes
    the label bad (strict on drafts); a "no draft" label is bad only with a fair draft written out (lenient)."""
    v = structured(INSTRUCTIONS, listing(item["input"], item["output"]), Verdict)
    reasons = set(v.reasons)
    if item["output"].get("drafts"):
        for d in v.drafts:
            reasons |= {r for r, failed in (("not_true", not d.true or d.doubt), ("clumsy", not d.natural),
                                            ("too_different", not d.minimal), ("missed_word", not d.uses_keyword))
                        if failed}
        reasons.discard("nothing_found")
        bad = bool(reasons) or v.verdict == "bad"
    else:
        bad = v.verdict == "bad" and bool(v.fair_draft.strip())
        reasons = {"nothing_found"} if bad else set()
    v.verdict = "bad" if bad else "ok"
    v.reasons = sorted(r for r in reasons if r in REASONS) if bad else []
    if bad and not v.reasons:
        v.reasons = ["not_true"]
    return v.model_dump(mode="json")


def _items(conn, tag_run: str, owner_tagged: bool = False, drafts_only: bool = False) -> list[dict]:
    """The labels of a tag set; owner_tagged: only those the owner tagged (to measure the judge, nothing else);
    drafts_only: only the labels with a draft (the judge is lenient on "no draft" and rarely fails one, so
    judging them costs much and filters little)."""
    only = (" AND p.id IN (SELECT prediction_id FROM annotations WHERE by = 'owner')" if owner_tagged else "")
    rows = conn.execute("SELECT p.id, p.example_id, p.output_json, e.input_json FROM predictions p"
                        f" JOIN examples e USING (example_id) WHERE p.run_id = ?{only} ORDER BY p.id",
                        (tag_run,)).fetchall()
    items = [{"pid": pid, "example_id": eid, "output": json.loads(out), "input": json.loads(inp)}
             for pid, eid, out, inp in rows]
    return [i for i in items if i["output"].get("drafts")] if drafts_only else items


def run(tag_run: str, cap_usd: float = 2.0, progress=print, service=None, poll_s: float = 60.0,
        spec: str = JUDGE, limit: int | None = None, owner_tagged: bool = False, workers: int = 8,
        drafts_only: bool = False, skip_judged: bool = True) -> dict:
    """Judge the labels of a tag set. An Anthropic judge goes through the Batches API (half price); any other
    (e.g. deepseek:deepseek-v4-pro:high) is called directly, in threads, each verdict saved as it comes. The
    verdicts are a run of their own (phase eval), one prediction per example, so they can be compared with the
    owner's tags and shown in the monitor."""
    from . import batch
    from .gen import DATASET, ddir
    conn = store.connect()
    caps = load_caps()
    caps.max_usd_claude = cap_usd
    items = _items(conn, tag_run, owner_tagged, drafts_only)
    if skip_judged:   # labels an earlier judge run of the same version already judged (e.g. before a budget stop)
        seen = {eid for (eid,) in conn.execute(
            "SELECT p.example_id FROM predictions p JOIN runs r USING (run_id) WHERE r.phase = 'eval'"
            " AND json_extract(r.config_json, '$.tag_run') = ? AND json_extract(r.config_json, '$.version') = ?"
            " AND json_extract(r.config_json, '$.judge') = ? AND r.status != 'retired'", (tag_run, VERSION, spec))}
        items = [i for i in items if i["example_id"] not in seen]
    items = items[:limit]
    ledger = Ledger.start(conn, "eval", f"judge · {tag_run[:15]} · {len(items)}",
                          {"judge": spec, "version": VERSION, "tag_run": tag_run, "dataset": DATASET}, caps, DATASET)
    status, note, done = "done", "", []
    try:
        if not spec.startswith("anthropic:"):
            from .gen import _lock, _make

            def judge_and_keep(item, structured):
                verdict = judge_one(item, structured)
                with _lock:
                    store.add_prediction(conn, ledger.run_id, item["example_id"], verdict,
                                         {"tag_prediction": item["pid"]})
                return item, verdict
            done = _make(items, judge_and_keep, ledger, "sync", "judge", workers, progress, spec=spec, save=False)
        else:
            state = ddir() / "batch"
            done = batch.rounds(items, judge_one, service or batch.AnthropicBatches(spec),
                                batch.Cache(state / "cache.jsonl"), ledger, state / "judge-in-flight.json", progress,
                                f"judge · {spec}", poll_s)
            for item, verdict in done:
                store.add_prediction(conn, ledger.run_id, item["example_id"], verdict,
                                     {"tag_prediction": item["pid"]})
            conn.commit()
        note = f"{len(done)} of {len(items)} labels judged"
    except BudgetExceeded as e:
        status, note = "stopped", str(e)
        progress(f"Budget stop: {e}")
    except BaseException as e:
        status, note = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        spent = ledger.spent()
        store.end_run(conn, ledger.run_id, status, note)
        conn.close()
    return {"run_id": ledger.run_id, "status": status, "judged": len(done), "of": len(items),
            "spent_usd": round(spent, 4)}


def compare(conn, judge_run: str, tag_run: str) -> dict:
    """The judge's verdicts against the owner's tags (auto pre-tags left out): agreement, and the confusion in the
    direction that matters — a bad label the judge passes would go into training."""
    owner = {eid: (v, json.loads(r)) for eid, v, r in conn.execute(
        "SELECT p.example_id, a.verdict, a.reasons_json FROM predictions p JOIN annotations a ON a.prediction_id = p.id"
        " WHERE p.run_id = ? AND a.by = 'owner'", (tag_run,))}
    judged = {eid: json.loads(out) for eid, out in conn.execute(
        "SELECT example_id, output_json FROM predictions WHERE run_id = ?", (judge_run,))}
    both = sorted(set(owner) & set(judged))
    cells = {"ok_ok": 0, "bad_bad": 0, "owner_bad_judge_ok": 0, "owner_ok_judge_bad": 0}
    disagree = []
    for eid in both:
        o, j = owner[eid][0], judged[eid]["verdict"]
        cells[{("ok", "ok"): "ok_ok", ("bad", "bad"): "bad_bad", ("bad", "ok"): "owner_bad_judge_ok",
               ("ok", "bad"): "owner_ok_judge_bad"}[(o, j)]] += 1
        if o != j:
            disagree.append({"example_id": eid, "owner": o, "owner_reasons": owner[eid][1], "judge": j,
                             "judge_reasons": judged[eid]["reasons"], "judge_note": judged[eid]["note"]})
    n = len(both)
    bad = cells["bad_bad"] + cells["owner_bad_judge_ok"]
    return {"compared": n, "agreement": round((cells["ok_ok"] + cells["bad_bad"]) / n, 3) if n else None,
            "bad_caught": round(cells["bad_bad"] / bad, 3) if bad else None,
            "false_alarms": round(cells["owner_ok_judge_bad"] / (n - bad), 3) if n - bad else None,
            **cells, "disagreements": disagree}
