"""The cost ledger of a run: every paid step asks it first (`check`) and records what it really cost.

Caps come from distill/budget.toml and are copied into the run when it starts, so a run is judged against the caps
it was started with. Claude costs use jobtracker/prices.py (list prices); batch requests cost half. GPU costs are
GPU-seconds times the hourly rate in budget.toml.
"""
from __future__ import annotations

import time
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import config, prices
from . import store

BATCH_DISCOUNT = 0.5   # Message Batches API: half the list price, input and output


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Caps:
    max_usd_claude: float = 0.0
    max_usd_gpu: float = 0.0
    max_hours: float = 72.0
    max_usd_claude_total: float = float("inf")   # all runs together, ever: the Claude credits there are
    gpu_usd_per_hour: dict[str, float] = field(default_factory=dict)


def load_caps(path: Path | None = None) -> Caps:
    path = Path(path or config.DISTILL_DIR / "budget.toml")
    if not path.exists():
        return Caps()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return Caps(**{k: float(v) for k, v in data.get("caps", {}).items()},
                gpu_usd_per_hour={k: float(v) for k, v in data.get("gpu_usd_per_hour", {}).items()})


def claude_usd(model: str, input_tokens: int = 0, output_tokens: int = 0, cached_tokens: int = 0,
               cache_write_tokens: int = 0, batch: bool = False) -> float:
    usd = prices.token_cost("anthropic", model, input_tokens, output_tokens, cached_tokens, cache_write_tokens)
    if usd is None:
        raise ValueError(f"No price for anthropic/{model}: add it to jobtracker/prices.py")
    return usd * (BATCH_DISCOUNT if batch else 1.0)


def claude_spent_ever(conn) -> float:
    """What every distill run has spent on Claude (the credits), all phases."""
    return float(conn.execute("SELECT COALESCE(SUM(usd), 0) FROM costs WHERE source = 'api' AND"
                              " (model LIKE 'anthropic/%' OR model LIKE 'claude%')").fetchone()[0])


class Ledger:
    """One run's spending. `source` is "api" (LLM APIs: the Claude teacher, judges) or "gpu" (Modal)."""

    def __init__(self, conn, run_id: str, phase: str, caps: Caps):
        self.conn, self.run_id, self.phase, self.caps = conn, run_id, phase, caps
        row = conn.execute("SELECT started_ns FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        self.started_ns = row[0] if row else time.time_ns()

    @classmethod
    def start(cls, conn, phase: str, name: str, cfg: dict, caps: Caps | None = None, data_version: str = ""):
        caps = caps or load_caps()
        run_id = store.start_run(conn, phase, name, cfg, asdict(caps), data_version)
        return cls(conn, run_id, phase, caps)

    def cap(self, source: str) -> float:
        return {"api": self.caps.max_usd_claude, "gpu": self.caps.max_usd_gpu}[source]

    def spent(self, source: str | None = None) -> float:
        return store.spent(self.conn, self.run_id, source)

    def hours(self) -> float:
        return (time.time_ns() - self.started_ns) / 3.6e12

    def check(self, source: str, more_usd: float = 0.0) -> None:
        """Refuse a step that would take this run over a cap (or past its time limit)."""
        if self.hours() > self.caps.max_hours:
            raise BudgetExceeded(f"Run {self.run_id} is past its {self.caps.max_hours:g} h time cap.")
        if source == "api":
            ever = claude_spent_ever(self.conn) + more_usd
            if ever > self.caps.max_usd_claude_total + 1e-9:
                raise BudgetExceeded(
                    f"Claude spend of all distill runs would reach ${ever:.2f}, over the"
                    f" ${self.caps.max_usd_claude_total:.2f} ceiling (max_usd_claude_total in distill/budget.toml).")
        total, cap = self.spent(source) + more_usd, self.cap(source)
        if total > cap + 1e-9:
            raise BudgetExceeded(
                f"{source} spend would reach ${total:.2f}, over the ${cap:.2f} cap of run {self.run_id}"
                f" (${self.spent(source):.2f} spent, ${more_usd:.2f} more asked). Raise the cap in distill/budget.toml"
                " for a new run if this is expected.")

    def record_claude(self, model: str, input_tokens: int = 0, output_tokens: int = 0, cached_tokens: int = 0,
                      cache_write_tokens: int = 0, batch: bool = False) -> float:
        usd = claude_usd(model, input_tokens, output_tokens, cached_tokens, cache_write_tokens, batch)
        store.log_cost(self.conn, self.run_id, self.phase, "api", usd, model, input_tokens + cache_write_tokens,
                       output_tokens, cached_tokens)
        return usd

    def record_usage(self, entries) -> float:
        """Calls made through the app's own LLM layer (jobtracker/services/usage.py tallies), e.g. the drafting
        eval's grader: their measured cost, whatever the provider."""
        total = 0.0
        for e in entries:
            usd = e.cost_usd or 0.0
            store.log_cost(self.conn, self.run_id, self.phase, "api", usd, f"{e.provider}/{e.model}",
                           e.input_tokens + e.cache_write_tokens, e.output_tokens, e.cached_tokens)
            total += usd
        return total

    def gpu_usd(self, gpu: str, seconds: float) -> float:
        rate = self.caps.gpu_usd_per_hour.get(gpu)
        if rate is None:
            raise ValueError(f"No hourly rate for GPU {gpu!r} in distill/budget.toml")
        return seconds / 3600 * rate

    def record_gpu(self, gpu: str, seconds: float) -> float:
        usd = self.gpu_usd(gpu, seconds)
        store.log_cost(self.conn, self.run_id, self.phase, "gpu", usd, gpu, gpu_seconds=seconds)
        return usd
