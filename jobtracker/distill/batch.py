"""Claude's Message Batches API (50% off, results within hours) for the dataset's labels, without rewriting the
production code that makes them.

The trick is replay. `rounds()` runs a function (e.g. wording.draft_for, with its checks, fact check and retry) over
every item with a stand-in for the model call: it answers from a cache of earlier results and records each call it
doesn't have yet (raising NeedCall to stop that item there). All the recorded calls go out as one batch; their
answers fill the cache; the items are replayed and each gets one call further. draft_for needs at most 4 rounds
(draft → fact check → retry → fact check). Same prompts, same checks, same retry logic as the app, at half the price.

Resumable: the cache (cache.jsonl) and the batches in flight (batches.json) live in the dataset folder; a restarted
run polls its batches instead of sending them again.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from .budget import Ledger

EST_USD_PER_CALL = 0.004    # reserved per request against the cap before a batch is sent (Sonnet high ≈ $0.002)
EST_USD_PER_CALL_BY_MODEL = {"haiku": 0.001}   # cheaper models reserve less (Haiku low ≈ $0.0004 in batch)
MAX_ATTEMPTS = 2            # a request that errors twice fails its item
MAX_ROUNDS = 6
CHUNK = 5_000               # requests per batch (the API takes up to 100k / 256 MB)


class NeedCall(Exception):
    """The item needs a model call that isn't in the cache yet."""


class CallFailed(RuntimeError):
    pass


def key(instructions: str, text: str, schema) -> str:
    return hashlib.sha256(f"{schema.__name__}\0{instructions}\0{text}".encode()).hexdigest()[:40]


class Cache:
    def __init__(self, path: Path):
        self.path, self.data, self.failures = path, {}, {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    if "error" in r:
                        self._fail(r["key"], r["error"])
                    else:
                        self.data[r["key"]] = r["out"]

    def add(self, k: str, out: dict | None = None, error: str = "") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"key": k, "out": out} if not error else {"key": k, "error": error[:300]}) + "\n")
        if error:
            self._fail(k, error)
        else:
            self.data[k] = out

    def _fail(self, k: str, error: str) -> None:
        # a refusal is final: the same request would be refused again, so it is never retried
        self.failures[k] = MAX_ATTEMPTS if error.startswith("refusal") else self.failures.get(k, 0) + 1


class Replay:
    """Stands in for llm.structured / Teacher.structured: cached answers, or record the call and stop the item."""

    def __init__(self, cache: Cache):
        self.cache, self.missing = cache, {}

    def structured(self, instructions: str, text: str, schema):
        k = key(instructions, text, schema)
        if k in self.cache.data:
            return schema.model_validate(self.cache.data[k])
        if self.cache.failures.get(k, 0) >= MAX_ATTEMPTS:
            raise CallFailed(f"{schema.__name__} call failed {MAX_ATTEMPTS} times")
        self.missing[k] = (instructions, text, schema)
        raise NeedCall(k)


class AnthropicBatches:
    """The real service. A fake with the same three methods stands in for it in the tests."""

    def __init__(self, spec: str):
        from jobtracker.services import claude

        from .teacher import Teacher
        t = Teacher(spec)
        self.model, self.effort = t.model, t.effort
        self.est_usd_per_call = next((v for k, v in EST_USD_PER_CALL_BY_MODEL.items() if k in self.model),
                                     EST_USD_PER_CALL)
        # one client for the whole run: a throwaway client is closed by Python while its results still stream
        self.client = claude.client()

    def _params(self, instructions: str, text: str, schema) -> dict:
        from jobtracker.services.prep import strict_schema
        config = {"format": {"type": "json_schema", "schema": strict_schema(schema)}}
        if self.effort:
            config["effort"] = self.effort
        return {"model": self.model, "max_tokens": 16_000, "thinking": {"type": "adaptive"}, "output_config": config,
                # the instructions are the same for thousands of requests: cached after the first
                "system": [{"type": "text", "text": instructions, "cache_control": {"type": "ephemeral"}}],
                "messages": [{"role": "user", "content": text}]}

    def submit(self, requests: dict[str, tuple]) -> str:
        batch = self.client.messages.batches.create(requests=[
            {"custom_id": k, "params": self._params(*req)} for k, req in requests.items()])
        return batch.id

    def ended(self, batch_id: str) -> tuple[bool, dict]:
        b = self.client.messages.batches.retrieve(batch_id)
        c = b.request_counts
        return b.processing_status == "ended", {"processing": c.processing, "succeeded": c.succeeded,
                                                "errored": c.errored, "expired": c.expired}

    def results(self, batch_id: str) -> Iterable[tuple[str, str | None, dict, str]]:
        """(custom_id, text or None, usage, model or error)."""
        for r in self.client.messages.batches.results(batch_id):
            if r.result.type != "succeeded":   # keep the API's message (a suspended model, an invalid request)
                err = getattr(getattr(getattr(r.result, "error", None), "error", None), "message", "")
                yield r.custom_id, None, {}, f"{r.result.type}: {err}" if err else r.result.type
                continue
            msg = r.result.message
            if msg.stop_reason == "refusal":   # final: the same request would be refused again
                details = getattr(msg, "stop_details", None)
                yield r.custom_id, None, {}, f"refusal: {getattr(details, 'category', '')}"
                continue
            u = msg.usage
            text = next((b.text for b in msg.content if b.type == "text"), "")
            yield r.custom_id, text, {"input_tokens": u.input_tokens or 0, "output_tokens": u.output_tokens or 0,
                                      "cached_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
                                      "cache_write_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0}, msg.model


def send(service, requests: dict[str, tuple], cache: Cache, ledger: Ledger, state: Path, progress, label: str,
         poll_s: float = 60.0, lock=None) -> None:
    """Send the requests in batches (or pick up those already in flight), wait, and fill the cache."""
    import contextlib
    lock = lock or contextlib.nullcontext()
    flight = json.loads(state.read_text()) if state.exists() else {}
    in_flight = {k for keys in flight.values() for k in keys}
    todo = {k: v for k, v in requests.items() if k not in in_flight and k not in cache.data}
    schemas = {k: v[2] for k, v in requests.items()}
    items = list(todo.items())
    for i in range(0, len(items), CHUNK):
        chunk = dict(items[i:i + CHUNK])
        with lock:
            ledger.check("api", getattr(service, "est_usd_per_call", EST_USD_PER_CALL) * len(chunk))
        bid = service.submit(chunk)
        flight[bid] = list(chunk)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps(flight))
        progress(f"  {label}: batch {bid} sent ({len(chunk)} requests)")
    for bid in list(flight):
        while True:
            ended, counts = service.ended(bid)
            if ended:
                break
            progress(f"  {label}: batch {bid[-8:]} · {counts}")
            time.sleep(poll_s)
        for k, text, usage, model in service.results(bid):
            schema = schemas.get(k)
            if text is None or schema is None:
                cache.add(k, error=model if text is None else "unknown request")
                continue
            try:
                a, b = text.find("{"), text.rfind("}")
                out = schema.model_validate_json(text[a:b + 1] if a >= 0 else text).model_dump(mode="json")
                cache.add(k, out)
            except Exception as e:
                cache.add(k, error=f"{type(e).__name__}: {e}")
            if usage:
                with lock:
                    ledger.record_claude(model, usage["input_tokens"], usage["output_tokens"], usage["cached_tokens"],
                                         usage["cache_write_tokens"], batch=True)
        del flight[bid]
        state.write_text(json.dumps(flight))


def rounds(items: list, fn: Callable, service, cache: Cache, ledger: Ledger, state: Path, progress, label: str,
           poll_s: float = 60.0, lock=None) -> list[tuple]:
    """Replay fn(item, structured) over the items until each is done or failed. Returns [(item, result)] of the
    finished ones, in item order."""
    done: dict[int, object] = {}
    failed: set[int] = set()
    for n in range(1, MAX_ROUNDS + 1):
        replay = Replay(cache)
        for i, item in enumerate(items):
            if i in done or i in failed:
                continue
            try:
                done[i] = fn(item, replay.structured)
            except NeedCall:
                pass
            except Exception as e:   # a call that failed twice, a result the code rejects: the item is dropped
                failed.add(i)
                progress(f"  {label}: dropped one ({type(e).__name__}: {str(e)[:100]})")
        progress(f"  {label}: round {n}: {len(done)} done, {len(failed)} dropped, {len(replay.missing)} calls to make")
        if not replay.missing:
            break
        send(service, replay.missing, cache, ledger, state, progress, f"{label} round {n}", poll_s, lock)
    return [(items[i], done[i]) for i in sorted(done)]

