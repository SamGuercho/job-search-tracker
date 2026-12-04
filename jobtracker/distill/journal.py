"""The written record of the work: distill/JOURNAL.md (one entry per run, newest last) and distill/runs/<run_id>/.

JOURNAL.md is what a new session reads to know what was tried and decided; runs/<id>/report.md has the details.
Samples that may quote the owner's CV (the real test cases) go to runs/<id>/samples.jsonl, which git ignores.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .. import config


def run_dir(run_id: str) -> Path:
    path = config.DISTILL_DIR / "runs" / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_report(run_id: str, cfg: dict, metrics: dict, report_md: str, samples: list[dict] = ()) -> Path:
    d = run_dir(run_id)
    (d / "config.json").write_text(json.dumps(cfg, indent=2, default=str) + "\n", encoding="utf-8")
    (d / "metrics.json").write_text(json.dumps(metrics, indent=2, default=str) + "\n", encoding="utf-8")
    (d / "report.md").write_text(report_md.rstrip() + "\n", encoding="utf-8")
    if samples:
        with (d / "samples.jsonl").open("w", encoding="utf-8") as f:
            for s in samples:
                f.write(json.dumps(s, ensure_ascii=False, default=str) + "\n")
    return d


def append(run_id: str, title: str, what: str, results: str, cost_usd: float, decision: str = "", next_step: str = "",
           config_hash: str = "", data_version: str = "") -> None:
    """One entry in distill/JOURNAL.md. `decision` and `next_step` may be filled in later by hand."""
    path = config.DISTILL_DIR / "JOURNAL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = [f"\n## {time.strftime('%Y-%m-%d')} · {title}",
             f"- **Run:** `{run_id}` (config `{config_hash or '–'}`, data `{data_version or '–'}`)"
             f" · report: `distill/runs/{run_id}/report.md`",
             f"- **What:** {what}",
             f"- **Results:** {results}",
             f"- **Cost:** ${cost_usd:.2f}",
             f"- **Decision:** {decision or '_to fill in_'}",
             f"- **Next:** {next_step or '_to fill in_'}"]
    with path.open("a", encoding="utf-8") as f:
        f.write("\n".join(entry) + "\n")
