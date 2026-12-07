"""Who writes the wording drafts: the fine-tuned student on a llama.cpp server when one answers, else the API model.

JOBTRACKER_STUDENT_URLS lists the student's servers, tried in order: the GPU PC first (fast, on only when it is
awake), then the home server's CPU (always on, ~20 s a call), e.g.
    JOBTRACKER_STUDENT_URLS=http://gpu-pc:8080,http://slm-lora:8080
Empty (the default): drafting stays on the API model, as before.

Before a server is used, its /health is asked with a short timeout, so a sleeping PC costs ~2 s, not a long hang;
the answer is remembered for a minute. A server that fails mid-call is skipped for a minute and the next one is
tried; when none answers, the API model drafts with the production prompt. The student gets its own short prompt
(distill.student.SYSTEM, verbatim as trained); only the drafting call moves: the fact check stays on the API model.
"""
from __future__ import annotations

import logging
import os
import time
import urllib.request
from typing import TypeVar
from urllib.parse import urlparse

from pydantic import BaseModel

from . import llm

log = logging.getLogger(__name__)
S = TypeVar("S", bound=BaseModel)

HEALTH_TIMEOUT = 2.0   # seconds: a sleeping PC on the VPN doesn't answer at all
REMEMBER = 60.0        # seconds a server's up/down state is trusted

_state: dict[str, tuple[bool, float]] = {}   # url -> (up, when checked)


def urls() -> list[str]:
    return [u.strip().rstrip("/") for u in os.environ.get("JOBTRACKER_STUDENT_URLS", "").split(",") if u.strip()]


def name(url: str) -> str:
    """'student@gpu-pc', for the monitor (which server drafted)."""
    return f"student@{urlparse(url).hostname or url}"


def _set(url: str, up: bool) -> None:
    _state[url] = (up, time.monotonic())


def _up(url: str) -> bool:
    known = _state.get(url)
    if known and time.monotonic() - known[1] < REMEMBER:
        return known[0]
    try:   # llama-server: 200 once the model is loaded, 503 while loading
        with urllib.request.urlopen(f"{url}/health", timeout=HEALTH_TIMEOUT) as r:
            up = r.status == 200
    except Exception:
        up = False
    _set(url, up)
    return up


def draft(api_instructions: str, text: str, schema: type[S]) -> tuple[S, str]:
    """One drafting call: (answer, who wrote it). The first student server that answers, else the API model with
    `api_instructions` (the production prompt and guide)."""
    from ..distill.student import SYSTEM, Student
    timeout = float(os.environ.get("JOBTRACKER_STUDENT_TIMEOUT", "120"))
    for url in urls():
        if not _up(url):
            continue
        try:
            return Student(url=url, timeout=timeout).structured(SYSTEM, text, schema), name(url)
        except Exception as e:   # down, timed out or a broken answer: the next one in the chain
            log.warning("Drafting: %s failed (%s), trying the next drafter", name(url), e)
            _set(url, False)
    return llm.structured(api_instructions, text, schema), "api"
