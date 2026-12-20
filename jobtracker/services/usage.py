"""Usage and costs: every AI call is logged with what the provider reported (tokens, or audio seconds) and its
cost at list prices (prices.py). Codex runs are logged too, at $0: they use the owner's ChatGPT plan.

These are estimates from measured usage; the providers' bills are the reference (they can differ slightly:
taxes, rounding, price changes). Each person's usage is in their own usage.json; the owner also sees everyone's
(they pay for it). The feature is the user-facing action that caused the call (chat.send, recording.analyze…).

The source keeps the distill experiment apart from the app: its CLI runs inside `source("distill")`, so its calls
are marked and left out of the app's totals. The experiment's spend is read from its own ledger (the costs table
of distill.db: API calls and GPU time), so the cost tab shows the two side by side, neither inflating the other.
"""
from __future__ import annotations

import bisect
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import config, prices, users
from ..logs import log
from ..models import UsageBook, UsageEntry
from ..storage import JsonDocument, UserDocument

store = UserDocument("usage.json", UsageBook)
MAX_ENTRIES = 20_000
_feature: ContextVar[str] = ContextVar("usage_feature", default="")
_tallies: ContextVar[tuple] = ContextVar("usage_tallies", default=())
_source: ContextVar[str] = ContextVar("usage_source", default="app")


@contextmanager
def source(name: str):
    """Mark the AI calls made inside as `name`'s ("distill": the experiment's CLI) instead of the app's."""
    token = _source.set(name)
    try:
        yield
    finally:
        _source.reset(token)


@contextmanager
def tally():
    """Collect the entries recorded inside (also in nested tallies): `with tally() as t: …; sum_cost(t)`."""
    entries: list[UsageEntry] = []
    token = _tallies.set(_tallies.get() + (entries,))
    try:
        yield entries
    finally:
        _tallies.reset(token)


def sum_cost(entries: list[UsageEntry]) -> float:
    return round(sum(e.cost_usd or 0 for e in entries), 6)


def current_feature() -> str:
    """The feature the AI calls being made are billed to ("" when none is set)."""
    return _feature.get()


@contextmanager
def feature(name: str):
    """Attribute the AI calls made inside to `name`, unless an outer feature is already set (a chat that runs
    tools stays "chat.send")."""
    token = _feature.set(name) if not _feature.get() else None
    try:
        yield
    finally:
        if token is not None:
            _feature.reset(token)


ARCHIVE = "usage-archive.jsonl"


def _archive(old: list[UsageEntry]) -> None:
    """The oldest entries leave usage.json (it is rewritten on every AI call, so it stays small) but are kept,
    one JSON line each, in usage-archive.jsonl next to it: appended, never rewritten."""
    with (store.path.parent / ARCHIVE).open("a", encoding="utf-8") as f:
        for e in old:
            f.write(e.model_dump_json() + "\n")


def _add(entry: UsageEntry) -> UsageEntry:
    entry.source = _source.get()
    for collected in _tallies.get():
        collected.append(entry)
    try:
        with store.transaction() as book:
            book.entries.append(entry)
            if len(book.entries) > MAX_ENTRIES:
                _archive(book.entries[:-MAX_ENTRIES])
                book.entries = book.entries[-MAX_ENTRIES:]
    except Exception as e:  # never let bookkeeping break the feature itself
        log.warning("Could not record usage: %s", e)
    return entry


def record_openai(response, model: str) -> None:
    """A Responses API call: usage.input_tokens (includes cached), output_tokens (includes reasoning)."""
    u = getattr(response, "usage", None)
    if u is None:
        return
    details = getattr(u, "input_tokens_details", None)
    cached = getattr(details, "cached_tokens", 0) or 0
    fresh = max((u.input_tokens or 0) - cached, 0)
    model = getattr(response, "model", None) or model
    _add(UsageEntry(provider="openai", model=model, feature=_feature.get(), input_tokens=fresh,
                    cached_tokens=cached, output_tokens=u.output_tokens or 0,
                    cost_usd=prices.token_cost("openai", model, fresh, u.output_tokens or 0, cached)))


def record_embedding(response, model: str) -> None:
    """An OpenAI embeddings call: input tokens only."""
    u = getattr(response, "usage", None)
    if u is None:
        return
    tokens = getattr(u, "prompt_tokens", 0) or getattr(u, "total_tokens", 0) or 0
    _add(UsageEntry(provider="openai", model=model, feature=_feature.get(), input_tokens=tokens,
                    cost_usd=prices.token_cost("openai", model, tokens)))


def record_deepseek(response, model: str) -> None:
    """A DeepSeek Chat Completions call: prompt_cache_hit_tokens / prompt_cache_miss_tokens split the input;
    completion_tokens includes the reasoning."""
    u = getattr(response, "usage", None)
    if u is None:
        return
    cached = getattr(u, "prompt_cache_hit_tokens", 0) or 0
    fresh = getattr(u, "prompt_cache_miss_tokens", None)
    fresh = max((u.prompt_tokens or 0) - cached, 0) if fresh is None else fresh
    out = u.completion_tokens or 0
    _add(UsageEntry(provider="deepseek", model=model, feature=_feature.get(), input_tokens=fresh,
                    cached_tokens=cached, output_tokens=out,
                    cost_usd=prices.token_cost("deepseek", model, fresh, out, cached)))


def record_anthropic(response) -> None:
    """A Messages API call: input_tokens excludes cache reads/writes, which are reported separately."""
    u = getattr(response, "usage", None)
    if u is None:
        return
    model = getattr(response, "model", "") or ""
    cached = getattr(u, "cache_read_input_tokens", 0) or 0
    written = getattr(u, "cache_creation_input_tokens", 0) or 0
    _add(UsageEntry(provider="anthropic", model=model, feature=_feature.get(), input_tokens=u.input_tokens or 0,
                    cached_tokens=cached, cache_write_tokens=written, output_tokens=u.output_tokens or 0,
                    cost_usd=prices.token_cost("anthropic", model, u.input_tokens or 0, u.output_tokens or 0,
                                               cached, written)))


def record_audio(model: str, seconds: float) -> None:
    _add(UsageEntry(provider="openai", model=model, feature=_feature.get(), seconds=round(seconds, 1),
                    cost_usd=prices.audio_cost("openai", model, seconds)))


def record_plan(model: str, seconds: float) -> None:
    """A Codex run on the owner's ChatGPT plan: no per-use cost."""
    _add(UsageEntry(provider="codex", model=model, feature=_feature.get(), seconds=round(seconds, 1),
                    cost_usd=0.0, covered_by_plan=True))


# ------------------------------------------------------------------ estimates

def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters per token in English; Hebrew uses more tokens per character)."""
    return max(1, len(text) // 3)


def estimate_text(model: str, input_tokens: int, output_tokens: int, provider: str = "openai") -> float | None:
    return prices.token_cost(provider, model, input_tokens, output_tokens)


def average_cost(feature_name: str) -> dict | None:
    """Average cost per use of a feature from this person's history (per user action, not per AI call)."""
    entries = [e for e in store.load().entries if e.feature == feature_name and e.cost_usd is not None]
    if not entries:
        return None
    # calls within 3 minutes of each other belong to the same use (a chat message runs several calls)
    uses, last = 0, None
    for e in entries:
        at = datetime.fromisoformat(e.at)
        if last is None or at - last > timedelta(minutes=3):
            uses += 1
        last = at
    total = sum(e.cost_usd for e in entries)
    return {"feature": feature_name, "uses": uses, "average_usd": round(total / uses, 5), "total_usd": round(total, 4)}


# --------------------------------------------------------------------- report

def _all_books() -> dict[str, UsageBook]:
    """Everyone's usage (for the owner): "" is the owner, other keys are Tailscale logins (folder names)."""
    books = {"": JsonDocument(config.DATA_DIR / "usage.json", UsageBook).load()}
    if config.USERS_DIR.exists():
        for folder in sorted(config.USERS_DIR.iterdir()):
            path: Path = folder / "data" / "usage.json"
            if path.exists():
                books[folder.name] = JsonDocument(path, UsageBook).load()
    return books


# Entries logged before the source field: a call with no feature that the distill ledger also recorded (same
# model, within this many seconds) was the experiment's.
LEGACY_MATCH_SECONDS = 600


def _ledger_times(path: Path) -> dict[str, list[float]]:
    """Per model (provider prefix dropped), the sorted local timestamps of the distill ledger's API rows."""
    times: dict[str, list[float]] = defaultdict(list)
    for model, ts_ns in _ledger_rows(path, "SELECT model, ts_ns FROM costs WHERE source = 'api'"):
        times[model.split("/", 1)[-1]].append(ts_ns / 1e9)
    for t in times.values():
        t.sort()
    return times


def _ledger_rows(path: Path, sql: str) -> list[tuple]:
    if not path.exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        log.warning("Could not read the distill ledger: %s", e)
        return []


def split(entries: list[UsageEntry]) -> tuple[list[UsageEntry], list[UsageEntry]]:
    """(the app's entries, the distill experiment's), by each entry's source; entries from before the source
    field are matched against the distill ledger."""
    app, distill, times = [], [], None
    for e in entries:
        is_distill = e.source == "distill"
        if not e.source and not e.feature:
            times = _ledger_times(config.DISTILL_DB) if times is None else times
            at = datetime.fromisoformat(e.at).timestamp()
            ts = times.get(e.model.split("/", 1)[-1], [])
            i = bisect.bisect_left(ts, at - LEGACY_MATCH_SECONDS)
            is_distill = i < len(ts) and ts[i] <= at + LEGACY_MATCH_SECONDS
        (distill if is_distill else app).append(e)
    return app, distill


def distill_report(days: int = 30) -> dict | None:
    """The distill experiment's spend from its own ledger (distill.db costs: API calls and GPU time): this month,
    last month, ever, this month by phase and by model, per day. None when there is no ledger."""
    if not config.DISTILL_DB.exists():
        return None
    rows = _ledger_rows(config.DISTILL_DB, "SELECT ts_ns, phase, source, model, input_tokens, output_tokens,"
                                           " cached_tokens, gpu_seconds, usd FROM costs")
    today = date.today()
    month_start = today.replace(day=1).isoformat()
    last_month_start = (today.replace(day=1) - timedelta(days=1)).replace(day=1).isoformat()
    since = today - timedelta(days=days - 1)
    per_day = {(since + timedelta(days=i)).isoformat(): 0.0 for i in range(days)}
    by_phase: dict = defaultdict(lambda: {"cost_usd": 0.0, "calls": 0})
    by_model: dict = defaultdict(lambda: {"cost_usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0,
                                          "seconds": 0.0})
    this_month = last_month = ever = 0.0
    for ts_ns, phase, src, model, tin, tout, cached, gpu_s, usd in rows:
        d = datetime.fromtimestamp(ts_ns / 1e9).date().isoformat()
        ever += usd
        if d in per_day:
            per_day[d] += usd
        if last_month_start <= d < month_start:
            last_month += usd
        if d < month_start:
            continue
        this_month += usd
        by_phase[phase]["cost_usd"] += usd
        by_phase[phase]["calls"] += 1
        m = by_model[f"gpu/{model}" if src == "gpu" else model if "/" in model else f"anthropic/{model}"]
        m["cost_usd"] += usd
        m["calls"] += 1
        m["input_tokens"] += tin + cached
        m["output_tokens"] += tout
        m["seconds"] += gpu_s

    def rows_of(groups):
        return sorted(({"name": k, **{n: round(v, 4) if isinstance(v, float) else v for n, v in g.items()}}
                       for k, g in groups.items()), key=lambda g: -g["cost_usd"])

    return {"this_month_usd": round(this_month, 4), "last_month_usd": round(last_month, 4),
            "total_usd": round(ever, 4), "by_phase": rows_of(by_phase), "by_model": rows_of(by_model),
            "per_day": [{"date": d, "cost_usd": round(c, 4)} for d, c in sorted(per_day.items())]}


def report(days: int = 30) -> dict:
    """The app's own costs (the experiment's calls left out) this month, last month and over the last `days` days:
    by provider, feature and model, per day, recent calls, and (owner in multi-user mode) per person. The owner
    also gets the distill experiment's spend apart, under "distill"."""
    entries, _ = split(store.load().entries)
    today = date.today()
    month_start = today.replace(day=1)
    last_month_start = (month_start - timedelta(days=1)).replace(day=1)
    since = today - timedelta(days=days - 1)

    def total(es):
        return round(sum(e.cost_usd or 0 for e in es), 4)

    def group(es, key):
        out = defaultdict(lambda: {"cost_usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0.0})
        for e in es:
            g = out[key(e)]
            g["cost_usd"] += e.cost_usd or 0
            g["calls"] += 1
            g["input_tokens"] += e.input_tokens + e.cached_tokens + e.cache_write_tokens
            g["output_tokens"] += e.output_tokens
            g["seconds"] += e.seconds
        return sorted(({"name": k, **{n: round(v, 4) if isinstance(v, float) else v for n, v in g.items()}}
                       for k, g in out.items()), key=lambda g: -g["cost_usd"])

    day = lambda e: e.at[:10]  # noqa: E731
    this_month = [e for e in entries if day(e) >= month_start.isoformat()]
    last_month = [e for e in entries if last_month_start.isoformat() <= day(e) < month_start.isoformat()]
    recent = [e for e in entries if day(e) >= since.isoformat()]
    per_day = {(since + timedelta(days=i)).isoformat(): 0.0 for i in range(days)}
    for e in recent:
        per_day[day(e)] = per_day.get(day(e), 0.0) + (e.cost_usd or 0)

    out = {
        "prices_checked_on": prices.CHECKED_ON,
        "this_month_usd": total(this_month), "last_month_usd": total(last_month),
        "unpriced_calls": sum(1 for e in this_month if e.cost_usd is None),
        "plan_runs_this_month": sum(1 for e in this_month if e.covered_by_plan),
        "by_provider": group(this_month, lambda e: e.provider),
        "by_feature": group(this_month, lambda e: e.feature or "other"),
        "by_model": group(this_month, lambda e: f"{e.provider}/{e.model}"),
        "per_day": [{"date": d, "cost_usd": round(c, 4)} for d, c in sorted(per_day.items())],
        "recent": [e.model_dump(mode="json") for e in entries[-50:][::-1]],
        "people": None,
        "distill": distill_report(days) if users.current() == "" else None,
    }
    if users.enabled() and users.current() == "":
        out["people"] = [{"user": login or (users.owner() or "you (owner)"),
                          "this_month_usd": total([e for e in es if day(e) >= month_start.isoformat()]),
                          "last_month_usd": total([e for e in es
                                                   if last_month_start.isoformat() <= day(e) < month_start.isoformat()])}
                         for login, b in _all_books().items() for es in [split(b.entries)[0]]]
    return out
