"""How efficient was the experiment: where every dollar of the distill runs ended up.

    python -m jobtracker distill efficiency

Each cost row (run x model) gets one category:
  used        its output is in the training files (or made them: the filter)
  decision    exploration whose answer still stands (a choice made, a baseline measured, a judge calibrated)
  unusable    tested something that could not be used in the end (a Claude teacher, once Claude's outputs were
              blocked for training)
  redone      made, then thrown away and made again (wrong sampling, a teacher that was replaced, relabels)
  lost        paid for, but nothing saved (a budget stop before results were saved, a refused batch)
Rules are written by hand below, from the journal: a run not covered falls in "unclassified" so the report shows
what is missing. DeepSeek is recorded at peak prices; the real cost is half off-peak (weekends, and weekdays
outside 01:00–04:00 and 06:00–10:00 UTC), computed from each cost row's time.

Also counted: labels made against labels kept (from the export report) and the owner's tags.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import UTC, datetime

from . import store
from .gen import ddir

CATEGORIES = ("used", "decision", "unusable", "redone", "lost", "unclassified")

# (run id pattern, model pattern, category, what it was) — the first match wins
RULES = [
    (r"teacher-gpt-5-4-mini", r"", "decision", "Baseline to beat: gpt-5.4-mini scored on the bench (Opus judging)"),
    (r"teacher-gpt-6-2-astra", r"", "decision", "astra tested as a teacher (no placement); later the bench judge"),
    (r"teacher-claude-", r"", "unusable", "Claude teachers compared (Haiku, Sonnet, Opus); Claude's outputs then "
                                          "blocked for training"),
    (r"173743-gen-synth-v1-pilot", r"haiku", "used", "Keywords of 912 real postings (Haiku)"),
    (r"173743-gen-synth-v1-pilot", r"opus", "used", "133 personas, 1,064 achievements (Opus)"),
    (r"173743-gen-synth-v1-pilot", r"embedding", "used", "Embeddings of keywords and achievements"),
    (r"173743-gen-synth-v1-pilot", r"sonnet", "redone", "Pilot labels on cases v1 (72% traps): sampling redone"),
    (r"v2-sampling-check", r"", "decision", "Sampling v2 check: similarity alone can't fix the trap share"),
    (r"v3-screen-and-check", r"haiku", "used", "Support screen: the basis of cases v3"),
    (r"v3-screen-and-check", r"sonnet", "decision", "Cases v3 checked on 60 labels"),
    (r"185544-gen-synth-v1-pilot", r"opus|haiku", "used", "4 cut-off personas made again"),
    (r"gen-synth-v1", r"embedding", "used", "Embeddings of keywords and achievements"),
    (r"185544-gen-synth-v1-pilot|gen-synth-v1-full", r"sonnet", "redone",
     "Sonnet labels and placements (1,494 + 540): replaced by DeepSeek Flash labels (kept, usable if Anthropic agrees)"),
    (r"gen-synth-v1-relabel", r"", "redone", "Sonnet labels relabeled twice after check fixes, then replaced"),
    (r"eval-judge", r"codex/", "decision", "astra measured as a judge on the owner's tags ($0, ChatGPT plan)"),
    (r"eval-judge", r"claude-opus", "lost", "Opus judge: refused by Anthropic, nothing returned"),
    (r"173058-gen-variant-review---deepseek-v4-pro-trial", r"", "lost", "Pro trial: budget stop before labels "
                                                                        "were saved (fixed after: save as you go)"),
    (r"deepseek-flash-trial", r"", "decision", "Flash tried as teacher on the 80 tagged cases: chosen"),
    (r"deepseek-v4-pro-trial", r"", "decision", "Pro tried as teacher on the 80 tagged cases: not chosen"),
    (r"18(2722|2948|3206)-eval-judge", r"", "decision", "Judge v1 measured on owner tags: too lenient"),
    (r"18(4110|4324|4626)-eval-judge", r"", "decision", "Strict judge measured on owner tags: kept"),
    (r"gen-labels---deepseek-flash", r"", "used", "DeepSeek Flash labels, all 1,494 cases"),
    (r"eval-judge---20261205-185706", r"", "used", "Strict judge on Flash's 972 drafts: the training filter"),
    (r"train-", r"", "used", "LoRA training on Modal"),
]


def _off_peak(ts_ns: int) -> bool:
    t = datetime.fromtimestamp(ts_ns / 1e9, UTC)
    return t.weekday() >= 5 or not (1 <= t.hour < 4 or 6 <= t.hour < 10)


def real_usd(model: str, usd: float, ts_ns: int) -> float:
    return usd / 2 if model.startswith("deepseek/") and _off_peak(ts_ns) else usd


def classify(run_id: str, model: str) -> tuple[str, str]:
    for run_pat, model_pat, cat, what in RULES:
        if re.search(run_pat, run_id) and re.search(model_pat, model or ""):
            return cat, what
    return "unclassified", f"{run_id} · {model}"


def report(conn) -> dict:
    by_cat: dict[str, float] = defaultdict(float)
    items: dict[tuple[str, str], dict] = {}
    providers: dict[str, float] = defaultdict(float)
    for run_id, model, usd, ts in conn.execute("SELECT run_id, model, usd, ts_ns FROM costs"):
        real = real_usd(model or "", usd, ts)
        cat, what = classify(run_id, model or "")
        by_cat[cat] += real
        m = model or "?"
        providers[m.split("/")[0] if "/" in m else ("anthropic" if m.startswith("claude") else m)] += real
        it = items.setdefault((cat, what), {"category": cat, "what": what, "usd": 0.0, "runs": set()})
        it["usd"] += real
        it["runs"].add(run_id)
    total = sum(by_cat.values())
    rows = sorted(({**v, "usd": round(v["usd"], 2), "runs": len(v["runs"])} for v in items.values()),
                  key=lambda r: (CATEGORIES.index(r["category"]), -r["usd"]))
    # zero-cost runs that produced nothing (wrong arguments, a quota hit): time, not money
    empty = [r for (r,) in conn.execute(
        "SELECT run_id FROM runs r WHERE status IN ('retired', 'error') AND NOT EXISTS"
        " (SELECT 1 FROM costs c WHERE c.run_id = r.run_id)")]
    tags = dict(conn.execute("SELECT by, COUNT(*) FROM annotations GROUP BY by").fetchall())
    export = ddir() / "export" / "report.json"
    data = None
    if export.exists():
        rep = json.loads(export.read_text(encoding="utf-8"))
        c = rep.get("counts", {})
        kept = {s: v["examples"] for s, v in rep.get("splits", {}).items()}
        made = sum(v for k, v in c.items() if k.startswith(("draft_", "none_ok", "none_bad", "none_dropped"))) \
            + c.get("dropped_listed", 0)
        data = {"labels_made": made, "kept": kept, "kept_total": sum(kept.values()),
                "dropped": {"judge_failed_drafts": c.get("draft_bad_by_judge", 0),
                            "owner_failed": c.get("draft_bad_by_owner", 0) + c.get("none_bad_by_owner", 0),
                            "no_draft_tries_rejected": c.get("none_dropped_tried", 0),
                            "keyword_in_original": c.get("dropped_listed", 0),
                            "no_draft_rebalanced": sum(v for k, v in c.items() if k.startswith("none_subsampled"))}}
    return {"total_usd": round(total, 2),
            "by_category": {k: {"usd": round(by_cat.get(k, 0.0), 2),
                                "share": round(by_cat.get(k, 0.0) / total, 3) if total else 0} for k in CATEGORIES},
            "by_provider": {k: round(v, 2) for k, v in sorted(providers.items(), key=lambda x: -x[1])},
            "items": rows, "empty_runs": len(empty), "owner_tags": tags.get("owner", 0),
            "auto_tags": tags.get("auto", 0), "data": data}


def markdown(r: dict) -> str:
    names = {"used": "In the training data", "decision": "Exploration that informed a decision",
             "unusable": "Tested, could not be used", "redone": "Made, then thrown away and redone",
             "lost": "Paid for, nothing saved", "unclassified": "Not classified"}
    out = [f"# Distill experiment: efficiency\n\nTotal real spend: **${r['total_usd']:.2f}** "
           "(DeepSeek at its off-peak price where it ran off-peak).\n",
           "| Where the money went | $ | Share |", "|---|---|---|"]
    out += [f"| {names[k]} | {v['usd']:.2f} | {v['share']:.0%} |" for k, v in r["by_category"].items() if v["usd"]]
    out += ["", "| Category | What | $ | Runs |", "|---|---|---|---|"]
    out += [f"| {names[i['category']]} | {i['what']} | {i['usd']:.2f} | {i['runs']} |" for i in r["items"]]
    out += ["", "By provider: " + ", ".join(f"{k} ${v:.2f}" for k, v in r["by_provider"].items()) + "."]
    if (d := r["data"]):
        dr = d["dropped"]
        out += ["", f"**Labels:** {d['labels_made']} made by the final teacher, {d['kept_total']} kept "
                f"({d['kept_total'] / d['labels_made']:.0%}): " + ", ".join(f"{k} {v}" for k, v in d["kept"].items())
                + f". Dropped: judge-failed drafts {dr['judge_failed_drafts']}, owner-failed {dr['owner_failed']}, "
                f"\"no draft\" with all tries rejected {dr['no_draft_tries_rejected']}, keyword already in the "
                f"original {dr['keyword_in_original']}, rebalanced {dr['no_draft_rebalanced']}."]
    out += [f"\n**Owner tags:** {r['owner_tags']} (plus {r['auto_tags']} automatic). **Runs that produced nothing "
            f"at no cost** (wrong arguments, a quota hit): {r['empty_runs']}."]
    return "\n".join(out) + "\n"


def run() -> dict:
    conn = store.connect()
    try:
        return report(conn)
    finally:
        conn.close()
