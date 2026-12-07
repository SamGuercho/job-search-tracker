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

COUNT = 2   # the labels were drafted with up to 2 drafts

# The fine-tuned student's system prompt, verbatim as in its training files (export.py writes them): it must be
# served with exactly this text, and no guide appended.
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


# A public rewriter (e.g. vsr9awc/resume-optimizer, Qwen2.5-1.5B): plain text in its own prompt format, no JSON, no
# evidence, no "no draft". Benched through the same production drafting code: its one answer becomes one draft.
PLAIN_PROMPT = ("Rewrite the resume entry so it aligns with the given job description.\n\n"
                "Resume Entry:\n{entry}\n\nJob Description:\n{job}\n\nRESPONSE:")


@dataclass
class PlainRewriter(Student):
    """`case` is set by the bench before each drafting call (the production prompt is not what this model reads).
    The job description is one sentence naming the target keywords, like the model card's example. Its draft cites
    the whole original as evidence: it can't cite words, so the grounding check doesn't apply to it; the other code
    checks (keyword used, no invented numbers, no repeats) do."""
    case: dict | None = None
    max_tokens: int = 160

    def complete(self, prompt: str) -> str:
        body = {"prompt": prompt, "n_predict": self.max_tokens, "temperature": 0.2, "cache_prompt": self.cache,
                "stop": ["\n\n", "<|im_end|>", "<|endoftext|>", "Resume Entry:", "Job Description:"]}
        req = urllib.request.Request(f"{self.url.rstrip('/')}/completion", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        start = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            out = json.loads(r.read())
        t = out.get("timings", {})
        self.calls.append({"schema": "plain", "wall_ms": (time.perf_counter() - start) * 1000,
                           "prompt_n": t.get("prompt_n"), "prompt_ms": t.get("prompt_ms"),
                           "prompt_tps": t.get("prompt_per_second"), "gen_n": t.get("predicted_n"),
                           "gen_ms": t.get("predicted_ms"), "gen_tps": t.get("predicted_per_second"),
                           "cached_n": t.get("cache_n")})
        return (out.get("content") or "").strip().lstrip("-•* ").strip()

    def structured(self, instructions: str, text: str, schema: type[S]) -> S:
        from jobtracker.services import wording
        if schema is not wording._Drafts or not self.case:
            raise ValueError("a plain rewriter only drafts")
        original = f"{self.case.get('lead', '')} {self.case['text']}".strip()
        job = f"Seeking a candidate with experience in {', '.join(self.case['keywords'])}."
        answer = self.complete(PLAIN_PROMPT.format(entry=original, job=job))
        drafts = [{"evidence": original, "lead": "", "text": answer, "edit": "restructure", "swaps": []}] if answer else []
        return schema.model_validate({"drafts": drafts})
