"""Background work: the long Codex runs (interview preps, domain research) and how the chat follows them.

- `codex`: the queue of Codex runs. One runs at a time on the server (they share one ChatGPT plan's limits); the
  others wait their turn in order, and a job can say what it waits behind.
- `Progress`: what a running job is doing, read from Codex's event stream (searching the web for…, writing…), so
  "where is it?" gets a real answer.
- `current_chat`: the conversation whose assistant started a job, so the job can post a note in it when it ends
  (assistant.post_note): the assistant reads it on the next message, like a task notification.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime

current_chat: ContextVar[str] = ContextVar("jobtracker_chat", default="")  # set during an assistant turn


class CodexQueue:
    """First come, first served: one Codex run at a time."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self.running: dict | None = None    # {"id", "label", "user", "since"}
        self.waiting: list[dict] = []

    @contextmanager
    def turn(self, job_id: str, label: str, user: str = ""):
        job = {"id": job_id, "label": label, "user": user, "since": datetime.now().isoformat(timespec="seconds")}
        with self._cond:
            self.waiting.append(job)
            while self.running is not None or self.waiting[0] is not job:
                self._cond.wait()
            self.waiting.pop(0)
            job["since"] = datetime.now().isoformat(timespec="seconds")
            self.running = job
        try:
            yield
        finally:
            with self._cond:
                self.running = None
                self._cond.notify_all()

    def behind(self, job_id: str) -> list[str]:
        """What a waiting job waits behind (the running run first); [] when it runs or is unknown."""
        with self._cond:
            ids = [j["id"] for j in self.waiting]
            if job_id not in ids:
                return []
            ahead = self.waiting[:ids.index(job_id)]
            return ([self.running["label"]] if self.running else []) + [j["label"] for j in ahead]

    def snapshot(self) -> dict:
        with self._cond:
            return {"running": dict(self.running) if self.running else None, "waiting": [dict(j) for j in self.waiting]}


codex = CodexQueue()


class Progress:
    """A running Codex job's progress, from its JSON events (`codex exec --json`). `save` is called (at most every
    few seconds) with the new stage, so the job's record shows it."""

    KEEP = 8  # recent steps kept

    def __init__(self, save=None, every_s: float = 5.0) -> None:
        self.stage = "starting"
        self.searches = 0
        self.steps: list[str] = []
        self._save, self._every, self._last = save, every_s, 0.0

    def _step(self, text: str) -> None:
        text = " ".join(text.split())[:200]
        if text:
            self.stage = text
            self.steps = (self.steps + [text])[-self.KEEP:]

    def on_event(self, event: dict) -> None:
        kind, item = event.get("type", ""), event.get("item") or {}
        if kind == "turn.started":
            self._step("thinking")
        elif kind in ("item.started", "item.completed") and item.get("type") == "web_search":
            if kind == "item.completed":
                self.searches += 1
            action = item.get("action") or {}
            what = action.get("url") or item.get("query") or action.get("query") or ""
            if what:
                self._step(f"{'reading' if action.get('url') else 'searching the web for'} {what}")
            elif kind == "item.started":
                self._step("searching the web")
        elif kind == "item.completed" and item.get("type") == "agent_message":
            text = item.get("text", "").strip()
            if text and not text.startswith("{"):  # its commentary, not the final JSON answer
                self._step(text)
            elif text:
                self._step("writing the result")
        elif kind == "item.completed" and item.get("type") == "reasoning":
            self._step("thinking")
        self.flush()

    def flush(self, force: bool = False) -> None:
        if self._save and (force or time.monotonic() - self._last >= self._every):
            self._last = time.monotonic()
            self._save(self)

    def view(self) -> dict:
        return {"stage": self.stage, "searches": self.searches, "steps": list(self.steps)}
