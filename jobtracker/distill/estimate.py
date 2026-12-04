"""What a distillation run should cost, step by step, before anything is sent (`python -m jobtracker distill estimate`).

Every number is an assumption written here, so it can be checked against the real spend after a run (the ledger
records it) and corrected. Token counts are per call; `cached` is the part of the input served from the prompt cache
(the fixed instructions). Batch steps get the Batch API discount.
"""
from __future__ import annotations

from dataclasses import dataclass

from .budget import BATCH_DISCOUNT, claude_usd, load_caps

OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"


@dataclass
class Step:
    phase: str
    what: str
    model: str
    calls: int
    input_tokens: int      # per call, including the cached part
    cached: int            # per call, read from the prompt cache
    output_tokens: int     # per call, thinking included
    batch: bool = True

    def usd(self) -> float:
        per_call = claude_usd(self.model, self.input_tokens - self.cached, self.output_tokens, self.cached, 0,
                              self.batch)
        return per_call * self.calls


@dataclass
class GpuJob:
    what: str
    gpu: str
    hours: float


# Standard run: ~6k drafting + ~3k placement labels, two student sizes, configs C0-C5 of distill/README.md
STANDARD = [
    Step("lexicon", "keywords of ~8k real postings", HAIKU, 8000, 2000, 300, 300),
    Step("teacher", "teacher bake-off on the real cases (not batched)", SONNET, 200, 3000, 2000, 1500, batch=False),
    Step("teacher", "teacher bake-off on the real cases (not batched)", OPUS, 100, 3000, 2000, 1500, batch=False),
    Step("teacher", "teacher bake-off on the real cases (not batched)", HAIKU, 100, 3000, 2000, 1500, batch=False),
    Step("gen", "blueprints from kept / rejected / flagged drafts", OPUS, 6, 40000, 0, 12000),
    Step("gen", "personas and their job postings", OPUS, 40, 6000, 2000, 10000),
    Step("gen", "keyword cases per persona and job", SONNET, 600, 4000, 2000, 4000),
    Step("gen", "drafting labels (production prompt)", SONNET, 6000, 3000, 2200, 1500),
    Step("gen", "fact check of the drafting labels", SONNET, 6000, 800, 500, 400),
    Step("gen", "placement labels", SONNET, 3000, 2500, 800, 1200),
    Step("gen", "negatives (bad drafts on purpose)", HAIKU, 3000, 1500, 1000, 800),
    Step("gen", "judging the negatives", SONNET, 3000, 1200, 600, 400),
    Step("gen", "judging every label", SONNET, 9000, 1500, 700, 300),
    Step("gen", "Opus audit of a 5% sample", OPUS, 450, 2000, 700, 1500),
    Step("train", "judging the student's own samples (DPO pairs)", SONNET, 4000, 1200, 600, 300),
    Step("eval", "judging ~10 trained or baseline models on ~700 test cases", SONNET, 7000, 1500, 700, 300),
]
STANDARD_GPU = [
    GpuJob("LoRA of the Qwen3-32B logit teacher on Claude's labels", "H100", 2.0),
    GpuJob("logit teacher: top-50 log-probs on every label (once)", "H100", 1.0),
    GpuJob("SFT 1.7B on 25 / 50 / 100% of the data (C1, C4)", "H100", 1.5),
    GpuJob("SFT 4B (C1, C5)", "H100", 1.2),
    GpuJob("KD 1.7B, alpha 0.3 and 0.7 (C2)", "H100", 2.0),
    GpuJob("KD 4B, best alpha (C5)", "H100", 2.0),
    GpuJob("DPO on negatives, both sizes (C3)", "H100", 2.0),
    GpuJob("generating the test answers of ~10 models (vLLM)", "H100", 2.0),
    GpuJob("container start-up, downloads, checkpoints (~15%)", "H100", 2.0),
]


def _scaled(steps: list[Step], factor: float, keep: tuple[str, ...] = ("teacher",)) -> list[Step]:
    return [s if s.phase in keep else Step(s.phase, s.what, s.model, max(1, round(s.calls * factor)), s.input_tokens,
                                           s.cached, s.output_tokens, s.batch) for s in steps]


PLANS = {
    "standard": (STANDARD, STANDARD_GPU),
    # Pilot: ~1.5k labels, the 1.7B student only, C0 / C1 / C2 (one alpha) / C3
    "pilot": (_scaled(STANDARD, 0.2), [
        GpuJob("LoRA of the logit teacher + top-50 log-probs", "H100", 1.2),
        GpuJob("SFT 1.7B (C1)", "H100", 0.4),
        GpuJob("KD 1.7B, alpha 0.5 (C2)", "H100", 0.8),
        GpuJob("DPO 1.7B (C3)", "H100", 0.6),
        GpuJob("test answers, start-up, checkpoints", "H100", 1.0),
    ]),
}


def estimate(plan: str = "standard") -> dict:
    if plan not in PLANS:
        raise ValueError(f"Unknown plan {plan!r}: {', '.join(PLANS)}")
    steps, jobs = PLANS[plan]
    rates = load_caps().gpu_usd_per_hour
    claude_rows = [{"phase": s.phase, "what": s.what, "model": s.model, "calls": s.calls, "batch": s.batch,
                    "usd": round(s.usd(), 2)} for s in steps]
    gpu_rows = [{"what": j.what, "gpu": j.gpu, "hours": j.hours, "usd": round(j.hours * rates.get(j.gpu, 0), 2)}
                for j in jobs]
    by_phase: dict[str, float] = {}
    for r in claude_rows:
        by_phase[r["phase"]] = round(by_phase.get(r["phase"], 0) + r["usd"], 2)
    claude = round(sum(r["usd"] for r in claude_rows), 2)
    gpu = round(sum(r["usd"] for r in gpu_rows), 2)
    return {"plan": plan, "claude_usd": claude, "claude_by_phase": by_phase, "gpu_usd": gpu,
            "gpu_hours": round(sum(j.hours for j in jobs), 1), "total_usd": round(claude + gpu, 2),
            "batch_discount": BATCH_DISCOUNT, "claude_steps": claude_rows, "gpu_jobs": gpu_rows,
            "note": "List prices from jobtracker/prices.py and distill/budget.toml; token counts are assumptions "
                    "(jobtracker/distill/estimate.py). The ledger records the real spend."}
