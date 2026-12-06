"""The training files for the student: one chat example per drafting label kept.

    python -m jobtracker distill export LABEL_RUN

- Labels: the predictions of LABEL_RUN (e.g. `distill label-all` with DeepSeek Flash).
- Filter: a label with a draft is kept when the judge passed it (every judge run of the current judge version on
  LABEL_RUN counts); "no draft" labels are kept as they are. The owner's tag on an identical label (any tag set)
  overrides the judge, either way.
- "No draft" labels where the teacher wrote tries and its checks rejected them all are dropped (unless the owner
  tagged them): the owner found 14 of 26 such labels wrong, against 0 of 31 where the teacher wrote nothing.
- Dropped: DROP (the keyword is already in the original in another form; the case filter misses these).
- Balance: in each split, "no draft" labels are subsampled to at most NONE_SHARE_MAX of the examples.
- Splits: train and val are for training; test and test-unseen are written too, for evaluation only.
- Format: JSONL, {"messages": [system, user, assistant]}. The user text is the production drafting prompt
  (`wording._prompt`), the assistant text the JSON the drafting schema expects. The system text is SYSTEM, short:
  the student learns the rules from the examples; it must be served with the same SYSTEM.
- Also written: negatives.jsonl (drafts the judge or the owner failed, with the reasons: for DPO later) and
  report.json (counts).
"""
from __future__ import annotations

import json
import random
from collections import Counter

from . import store
from .gen import CASES, DATASET, _load, _same, ddir

NONE_SHARE_MAX = 0.45
COUNT = 2   # the labels were drafted with up to 2 drafts
DROP = {f"{DATASET}:draft:p0132:5:style guides", f"{DATASET}:draft:p0064:6:a/b testing",
        f"{DATASET}:draft:p0007:0:onboarding"}
FIELDS = ("evidence", "lead", "text", "edit", "swaps")

SYSTEM = f"""Rewrite ONE achievement of a CV so it uses the TARGET KEYWORDS, in up to {COUNT} drafts, as JSON \
{{"drafts": [{{"evidence", "lead", "text", "edit", "swaps"}}]}}.
- Each draft contains a target keyword verbatim or as a close form of the word.
- Same facts only: no new tools, numbers, scope, results, roles or responsibilities. The keyword must name \
something the original says; evidence copies those exact words of the ORIGINAL (or USER FACTS).
- Change as little as possible: draft 1 replaces only the phrase the keyword stands for (edit "swap"); \
"restructure" only when needed. One natural sentence, at most 20% longer, never the keyword bolted on next to \
words that already say it.
- lead: keep the bold label as it is, "" if none. swaps: up to 3 other words of the draft with 2-4 one-to-one \
replacements (phrase copied exactly), [] if none.
- If no truthful, natural draft can use the keyword, return {{"drafts": []}}."""


def _user(text: str, keywords: list[str]) -> str:
    from jobtracker.services import wording
    from jobtracker.services.master_cv import Bullet
    return wording._prompt(Bullet(text=text, lead=""), keywords, "")


def _assistant(output: dict) -> str:
    return json.dumps({"drafts": [{k: d.get(k, [] if k == "swaps" else "") for k in FIELDS}
                                  for d in output.get("drafts") or []]}, ensure_ascii=False)


def judge_runs(conn, label_run: str) -> list[str]:
    from .judge import VERSION
    return [r for (r,) in conn.execute(
        "SELECT run_id FROM runs WHERE phase = 'eval' AND status != 'retired'"
        " AND json_extract(config_json, '$.tag_run') = ? AND json_extract(config_json, '$.version') = ?"
        " ORDER BY started_ns", (label_run, VERSION))]


def owner_tags(conn) -> dict[str, list[tuple[dict, str, list[str]]]]:
    """example_id -> [(the label the owner tagged, verdict, reasons)], from every tag set."""
    out: dict[str, list] = {}
    for eid, o, v, r in conn.execute(
            "SELECT p.example_id, p.output_json, a.verdict, a.reasons_json FROM predictions p"
            " JOIN annotations a ON a.prediction_id = p.id WHERE a.by = 'owner'"):
        out.setdefault(eid, []).append((json.loads(o), v, json.loads(r or "[]")))
    return out


def build(conn, label_run: str, seed: int = 7) -> dict:
    """The examples by split, the negatives and the counts (writes nothing)."""
    cases = {f"{DATASET}:draft:{c['id']}": c for c in (_load(CASES) or [])}
    labels = {eid: json.loads(o) for eid, o in conn.execute(
        "SELECT example_id, output_json FROM predictions WHERE run_id = ?", (label_run,))}
    verdicts: dict[str, dict] = {}
    for jr in judge_runs(conn, label_run):
        for eid, o in conn.execute("SELECT example_id, output_json FROM predictions WHERE run_id = ?", (jr,)):
            verdicts[eid] = json.loads(o)
    tags = owner_tags(conn)
    n = Counter()
    kept: dict[str, list] = {}
    negatives = []
    for eid, out in sorted(labels.items()):
        case = cases.get(eid)
        if case is None:
            n["no_case"] += 1
            continue
        if eid in DROP:
            n["dropped_listed"] += 1
            continue
        draft = bool(out.get("drafts"))
        owner = next(((v, r) for o, v, r in tags.get(eid, []) if _same(o, out)), None)
        if owner:
            verdict, reasons, by = owner[0], owner[1], "owner"
        elif draft:
            j = verdicts.get(eid)
            if j is None:
                n["draft_not_judged"] += 1
                continue
            verdict, reasons, by = j["verdict"], j.get("reasons", []), "judge"
        elif out.get("rejected"):   # tried, and its checks threw every try away: often a good draft was lost
            n["none_dropped_tried"] += 1
            continue
        else:
            verdict, reasons, by = "ok", [], "none"
        n[f"{'draft' if draft else 'none'}_{verdict}_by_{by}"] += 1
        user = _user(case["text"], case["keywords"])
        if verdict != "ok":
            if draft:
                negatives.append({"example_id": eid, "split": case["split"], "system": SYSTEM, "user": user,
                                  "rejected": _assistant(out), "reasons": reasons, "by": by})
            continue
        kept.setdefault(case["split"], []).append(
            {"example_id": eid, "draft": draft, "band": case["band"], "family": case["family"],
             "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user},
                          {"role": "assistant", "content": _assistant(out)}]})
    rng = random.Random(seed)
    splits = {}
    for split, rows in sorted(kept.items()):
        drafts = [r for r in rows if r["draft"]]
        nones = [r for r in rows if not r["draft"]]
        room = int(len(drafts) * NONE_SHARE_MAX / (1 - NONE_SHARE_MAX))
        if len(nones) > room:
            rng.shuffle(nones)
            n[f"none_subsampled_out_{split}"] = len(nones) - room
            nones = nones[:room]
        rows = drafts + nones
        rng.shuffle(rows)
        splits[split] = rows
    report = {"label_run": label_run, "judge_runs": judge_runs(conn, label_run), "counts": dict(sorted(n.items())),
              "splits": {s: {"examples": len(r), "drafts": sum(x["draft"] for x in r),
                             "none_share": round(sum(not x["draft"] for x in r) / len(r), 3) if r else None,
                             "bands": dict(Counter(x["band"] for x in r))} for s, r in splits.items()},
              "negatives": len(negatives)}
    return {"splits": splits, "negatives": negatives, "report": report}


def run(label_run: str) -> dict:
    conn = store.connect()
    try:
        out = build(conn, label_run)
    finally:
        conn.close()
    folder = ddir() / "export"
    folder.mkdir(parents=True, exist_ok=True)
    for split, rows in out["splits"].items():
        with open(folder / f"{split}.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps({"example_id": r["example_id"], "messages": r["messages"]}, ensure_ascii=False)
                        + "\n")
    with open(folder / "negatives.jsonl", "w", encoding="utf-8") as f:
        for r in out["negatives"]:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    report = {**out["report"], "folder": str(folder), "system_prompt": SYSTEM}
    (folder / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def tag_set(label_run: str, n: int = 50, seed: int = 11) -> str:
    """A tag set of n random training examples, as the export keeps them (the label as the teacher wrote it; the
    judge's verdict is not shown): the owner's tags measure the share of bad labels in the training data. Easy
    traps with no draft are pre-tagged as usual. Returns the set's run id."""
    from .gen import pretag
    conn = store.connect()
    try:
        train = build(conn, label_run)["splits"].get("train", [])
        picked = random.Random(seed).sample(sorted(r["example_id"] for r in train), min(n, len(train)))
        labels = {eid: json.loads(o) for eid, o in conn.execute(
            "SELECT example_id, output_json FROM predictions WHERE run_id = ?", (label_run,))}
        run_id = store.start_run(conn, "gen", f"Training data check · {len(picked)}",
                                 {"task_type": "variant-review", "n": n, "from_export_of": label_run}, data_version=DATASET)
        for eid in picked:
            store.add_prediction(conn, run_id, eid, labels[eid], {"teacher_label": True, "task_type": "variant-review"})
        done = pretag(conn, run_id)
        store.end_run(conn, run_id, "done", f"{len(picked)} to tag, {done} easy ones pre-tagged")
        return run_id
    finally:
        conn.close()
