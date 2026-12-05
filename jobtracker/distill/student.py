"""The student: any GGUF model behind a llama.cpp server (`llama-server`), asked for JSON that fits a schema.

llama-server turns the JSON schema into a grammar, so the output always parses. It also reports its own timings
(prompt and generation tokens per second), measured on the server's CPU: the numbers the benchmark keeps.
"""
from __future__ import annotations

import json
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel

S = TypeVar("S", bound=BaseModel)


@dataclass
class Student:
    url: str                    # e.g. http://127.0.0.1:8090 (an SSH tunnel to the home server)
    name: str = ""              # label for reports (the GGUF's repo and quantization)
    max_tokens: int = 700
    timeout: float = 300.0
    calls: list[dict] = field(default_factory=list)   # timings of every call, for the benchmark
    cache: bool = True          # reuse llama.cpp's cached prompt prefix (off for a cold measurement)

    def info(self) -> dict:
        with urllib.request.urlopen(f"{self.url.rstrip('/')}/props", timeout=10) as r:
            return json.loads(r.read())

    def structured(self, instructions: str, text: str, schema: type[S]) -> S:
        body = {
            "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": text}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}},
            "max_tokens": self.max_tokens, "temperature": 0.2, "cache_prompt": self.cache,
            "chat_template_kwargs": {"enable_thinking": False},   # Qwen3: answer directly
        }
        req = urllib.request.Request(f"{self.url.rstrip('/')}/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        start = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            out = json.loads(r.read())
        wall_ms = (time.perf_counter() - start) * 1000
        t = out.get("timings", {})
        self.calls.append({"schema": schema.__name__, "wall_ms": wall_ms, "prompt_n": t.get("prompt_n"),
                           "prompt_ms": t.get("prompt_ms"), "prompt_tps": t.get("prompt_per_second"),
                           "gen_n": t.get("predicted_n"), "gen_ms": t.get("predicted_ms"),
                           "gen_tps": t.get("predicted_per_second"), "cached_n": t.get("cache_n")})
        return schema.model_validate_json(out["choices"][0]["message"]["content"])


@contextmanager
def drafting_with(student: Student, fact_check: bool = False):
    """Run the production drafting code (wording.draft_for, its code checks and retry) with the student in place of
    the API model. The fact check is a separate step the student doesn't do: by default every draft passes it, so
    what is measured is the student's drafting alone."""
    from jobtracker.services import llm, wording
    saved = llm.structured, wording.fact_check
    llm.structured = student.structured
    if not fact_check:
        wording.fact_check = lambda original, keywords, drafts, notes=None: [
            wording._Verdict(draft=i, true=True, natural=True, why="not checked (student benchmark)")
            for i in range(1, len(drafts) + 1)]
    try:
        yield
    finally:
        llm.structured, wording.fact_check = saved
