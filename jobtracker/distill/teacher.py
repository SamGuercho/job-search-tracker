"""Phase 2: which teacher writes the labels. Each candidate drafts and places keywords on the same cases as the
student benchmark (bench.quality: the production drafting code, its code checks and retry, fact check off), and a
judge grades the drafts blind. One run per teacher, so the monitor compares them side by side.

A teacher is "provider:model[:effort]":
  openai:gpt-5.4-mini                 today's production drafting model (the reference)
  anthropic:claude-sonnet-5-5:medium  Claude, adaptive thinking at that effort
  codex:gpt-6.2-astra:high            Codex CLI on the owner's ChatGPT plan ($0, slower); needs codex signed in

Paid calls go through the budget ledger: the bake-off shares one cap (max_usd_claude), each teacher's run gets what
is left of it. Each call reserves PER_CALL_USD before it is made, so the bake-off can only pass the cap by what one
call costs above that.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from . import journal, notify, store
from .bench import DATASET, load_cases, quality
from .budget import Caps, Ledger, load_caps

S = TypeVar("S", bound=BaseModel)

DEFAULT = ("openai:gpt-5.4-mini", "anthropic:claude-haiku-5-5:medium", "anthropic:claude-sonnet-5-5:medium",
           "anthropic:claude-opus-5-5:medium", "anthropic:claude-sonnet-5-5:high", "codex:gpt-6.2-astra:high")
JUDGE = "anthropic:claude-opus-5-5:medium"
PER_CALL_USD = 0.08          # the most one call may cost, checked against the cap before it is made
CODEX_TIMEOUT_S = 600


_ds_client = None


def _deepseek_client():
    """One OpenAI-SDK client for DeepSeek's OpenAI-compatible API (key: DEEPSEEK_API_KEY in .env)."""
    global _ds_client
    if _ds_client is None:
        import os

        from openai import OpenAI
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip().strip("\"'").removeprefix("DEEPSEEK_API_KEY=").strip()
        if not key:
            raise RuntimeError("No DeepSeek key: add DEEPSEEK_API_KEY to the .env file and restart the server.")
        _ds_client = OpenAI(api_key=key, base_url="https://api.deepseek.com", timeout=600)
    return _ds_client


@dataclass
class Teacher:
    spec: str
    ledger: Ledger | None = None          # None: the caller tallies the cost (the judge, inside bench._judge)
    calls: list[dict] = field(default_factory=list)

    def __post_init__(self):
        parts = self.spec.split(":")
        if len(parts) < 2 or parts[0] not in ("openai", "anthropic", "codex", "deepseek"):
            raise ValueError(f"Teacher {self.spec!r}: expected provider:model[:effort],"
                             " provider openai|anthropic|codex|deepseek")
        self.provider, self.model = parts[0], parts[1]
        self.effort = parts[2] if len(parts) > 2 else ""

    @property
    def name(self) -> str:
        return f"{self.model}{':' + self.effort if self.effort else ''}"

    def structured(self, instructions: str, text: str, schema: type[S]) -> S:
        from jobtracker.services import usage
        if self.ledger and self.provider != "codex":
            self.ledger.check("api", PER_CALL_USD)
        start = time.perf_counter()
        with usage.tally() as spent:
            out = getattr(self, f"_{self.provider}")(instructions, text, schema)
        if self.ledger:
            self.ledger.record_usage(spent)
        self.calls.append({"schema": schema.__name__, "wall_ms": (time.perf_counter() - start) * 1000,
                           "prompt_n": sum(e.input_tokens + e.cached_tokens for e in spent),
                           "gen_n": sum(e.output_tokens for e in spent), "usd": usage.sum_cost(spent)})
        return out

    def _anthropic(self, instructions, text, schema):
        from jobtracker.services import claude, usage
        extra = {"output_config": {"effort": self.effort}} if self.effort else {}
        r = claude.client().beta.messages.parse(
            model=self.model, max_tokens=16_000, system=instructions, messages=[{"role": "user", "content": text}],
            output_format=schema, thinking={"type": "adaptive"}, **extra)
        usage.record_anthropic(r)
        if r.parsed_output is None:
            raise RuntimeError(f"{self.model}: no structured result (stop reason {r.stop_reason})")
        return r.parsed_output

    def _openai(self, instructions, text, schema):
        from jobtracker.services import llm, usage
        extra = {"reasoning": {"effort": self.effort}} if self.effort else {}
        r = llm.client().responses.parse(model=self.model, instructions=instructions, input=text, text_format=schema,
                                         **extra)
        usage.record_openai(r, self.model)
        if r.output_parsed is None:
            raise RuntimeError(f"{self.model}: no structured result")
        return r.output_parsed

    def _deepseek(self, instructions, text, schema):
        """DeepSeek's JSON mode guarantees valid JSON, not the schema: the schema goes in the prompt, the answer is
        validated, and one retry carries the error (a blank answer, which the API may return, counts as one)."""
        from pydantic import ValidationError

        from jobtracker.services import usage
        from jobtracker.services.prep import strict_schema
        system = (f"{instructions}\n\nAnswer with a single JSON object that fits this JSON schema exactly (every "
                  f"field, no others):\n{json.dumps(strict_schema(schema))}")
        messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
        extra = {"reasoning_effort": self.effort} if self.effort else {}
        for attempt in (1, 2):
            r = _deepseek_client().chat.completions.create(
                model=self.model, messages=messages, response_format={"type": "json_object"}, max_tokens=32_000,
                **extra)
            usage.record_deepseek(r, self.model)
            content = (r.choices[0].message.content or "").strip()
            try:
                if not content:
                    raise ValueError("blank answer")
                return schema.model_validate_json(content)
            except (ValidationError, ValueError) as e:
                if attempt == 2:
                    raise RuntimeError(f"{self.model}: no valid {schema.__name__} after a retry: {str(e)[:200]}") from e
                messages += [{"role": "assistant", "content": content or "(blank)"},
                             {"role": "user", "content": f"That answer doesn't fit the schema: {str(e)[:500]}\n"
                                                         "Answer again with one JSON object that fits it."}]

    def _codex(self, instructions, text, schema):
        from jobtracker import config
        from jobtracker.services import usage
        from jobtracker.services.prep import strict_schema
        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="teacher-") as tmp:
            schema_path, answer = Path(tmp) / "schema.json", Path(tmp) / "answer.json"
            schema_path.write_text(json.dumps(strict_schema(schema)), encoding="utf-8")
            cmd = [config.CODEX_BIN, "exec", "--model", self.model,
                   *(["-c", f'model_reasoning_effort="{self.effort}"'] if self.effort else []),
                   "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--color", "never",
                   "--output-schema", str(schema_path), "--output-last-message", str(answer), "-"]
            done = subprocess.run(cmd, input=f"{instructions}\n\n---\n\n{text}", capture_output=True, text=True,
                                  cwd=tmp, timeout=CODEX_TIMEOUT_S)
            if done.returncode != 0 or not answer.exists():
                log = (done.stderr or done.stdout).strip()
                errors = [ln for ln in log.splitlines() if ln.startswith("ERROR")]   # e.g. the usage limit, not warnings
                raise RuntimeError(f"codex exit {done.returncode}: {(errors[-1] if errors else log[-500:])}")
            out = answer.read_text(encoding="utf-8").strip()
        usage.record_plan(self.model, time.perf_counter() - start)
        a, b = out.find("{"), out.rfind("}")
        return schema.model_validate_json(out[a:b + 1] if a >= 0 else out)


def smoke(specs: tuple[str, ...]) -> dict:
    """One tiny structured call per teacher (cents): that the model name, effort and schema are accepted."""
    from jobtracker.services import wording
    out = {}
    for spec in specs:
        t = Teacher(spec)
        try:
            r = t.structured("Return JSON drafts. Keyword: Python. If the original doesn't support it, no drafts.",
                             "ORIGINAL: Built data pipelines in Python and SQL.\nKEYWORDS: Python", wording._Drafts)
            out[spec] = {"ok": True, "drafts": len(r.drafts), **{k: t.calls[-1][k] for k in ("wall_ms", "usd")}}
        except Exception as e:
            out[spec] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}
    return out


def _bakeoff_spent(conn, bakeoff: str) -> float:
    return float(conn.execute(
        "SELECT COALESCE(SUM(c.usd), 0) FROM costs c JOIN runs r ON r.run_id = c.run_id"
        " WHERE r.phase = 'teacher' AND json_extract(r.config_json, '$.bakeoff') = ?", (bakeoff,)).fetchone()[0])


def run(specs: tuple[str, ...] = DEFAULT, sources: tuple[str, ...] = ("real", "seed"), judge: str | None = JUDGE,
        progress=print) -> list[dict]:
    conn = store.connect()
    caps = load_caps()
    bakeoff = time.strftime("%Y%m%d-%H%M%S")
    cases = load_cases(sources)
    results = []
    try:
        for spec in specs:
            left = caps.max_usd_claude - _bakeoff_spent(conn, bakeoff)
            teacher = Teacher(spec)
            cfg = {"teacher": spec, "judge": judge, "sources": list(sources), "dataset": DATASET, "bakeoff": bakeoff,
                   "fact_check": False}
            ledger = Ledger.start(conn, "teacher", teacher.name, cfg,
                                  Caps(**{**caps.__dict__, "max_usd_claude": max(left, 0.0)}), DATASET)
            teacher.ledger = ledger
            progress(f"Teacher {spec} → run {ledger.run_id} (${left:.2f} of the cap left)")

            def live(msg: str, run_id=ledger.run_id, spec=spec) -> None:
                progress(msg)
                store.progress(conn, run_id, f"{spec} · {msg.strip()}")
            try:
                summary, samples = quality(teacher, conn, ledger, cases, Teacher(judge) if judge else False, live)
                # bench.quality clears .calls per case: the teacher's own spend comes from the ledger, by model
                teacher_usd = round(float(conn.execute(
                    "SELECT COALESCE(SUM(usd), 0) FROM costs WHERE run_id = ? AND model LIKE ?",
                    (ledger.run_id, f"%{teacher.model}%")).fetchone()[0]), 4) if spec != judge else None
                metrics = {**summary, "teacher_usd": teacher_usd, "cost_usd": round(ledger.spent(), 4),
                           "calls": len(teacher.calls)}
                journal.write_report(ledger.run_id, cfg, metrics, _report(ledger.run_id, spec, judge, metrics), samples)
                store.end_run(conn, ledger.run_id, "done")
                results.append({"teacher": spec, "run_id": ledger.run_id, **metrics})
            except Exception as e:   # one teacher failing (cap, outage) doesn't lose the others
                store.end_run(conn, ledger.run_id, "error", f"{type(e).__name__}: {e}")
                progress(f"  {spec} stopped: {type(e).__name__}: {e}")
                results.append({"teacher": spec, "run_id": ledger.run_id, "error": f"{type(e).__name__}: {e}"})
        table = comparison(results)
        (journal.run_dir(f"{bakeoff}-teacher-bakeoff") / "report.md").write_text(table + "\n", encoding="utf-8")
        progress(table)
        if results:
            best = [r for r in results if "drafting" in r]
            notify.finished(conn, results[-1]["run_id"], f"Teacher bake-off done: {len(best)}/{len(results)} teachers,"
                            f" ${_bakeoff_spent(conn, bakeoff):.2f}")
        return results
    finally:
        conn.close()


def _row(r: dict) -> str:
    if "error" in r:
        return f"| {r['teacher']} | error: {r['error'][:60]} |||||||||"
    d, p = r["drafting"], r["placement"]
    a, real = d.get("all", {}), d.get("real", {})
    usd = "n/a (judge's model)" if r.get("teacher_usd") is None else f"${r['teacher_usd']:.2f}"
    return (f"| {r['teacher']} | {a.get('accuracy')} | {real.get('accuracy')} | {a.get('found_when_expected')} |"
            f" {a.get('empty_on_traps')} | {a.get('natural')} | {a.get('truthful')} | {p.get('slot_accuracy')} |"
            f" {p.get('gap_accuracy')} | {a.get('wall_s_p50')} | {usd} |")


def comparison(results: list[dict]) -> str:
    return "\n".join(["# Teacher bake-off", "",
                      "| Teacher | Accuracy | Real | Found | Traps | Natural (1-5) | Truthful | Slots | Gaps | p50 s |"
                      " Teacher $ |", "|---|---|---|---|---|---|---|---|---|---|---|", *map(_row, results)])


def _report(run_id: str, spec: str, judge: str | None, m: dict) -> str:
    return "\n".join([f"# Teacher · {spec}", "", f"Run `{run_id}`. Production prompts, fact check off, judge: {judge}.",
                      "", comparison([{"teacher": spec, **m}]).split("\n", 2)[2], "",
                      f"Calls: {m['calls']} · teacher ${m['teacher_usd'] or 0:.4f} · run total (with judge)"
                      f" ${m['cost_usd']:.4f}. Samples (may quote the owner's CV): `samples.jsonl`, not in git."])
