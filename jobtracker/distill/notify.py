"""Tell the owner on their phone when a distill run ends (the app's Web Push: jobtracker/services/push.py).

Runs that call `finished` themselves (bench) notify at the end; for a run started by older code, or from another
machine, `watch` polls distill.db and notifies once its status leaves "running". Never raises.
"""
from __future__ import annotations

import os
import time

from ..logs import log
from . import store

# Where the phone opens the monitor (over Tailscale); empty → the notification opens the app
MONITOR_PUBLIC_URL = os.environ.get("JOBTRACKER_MONITOR_PUBLIC_URL", "").rstrip("/")


def message(run: dict, summary: str = "") -> tuple[str, str, str]:
    mins = ((run.get("ended_ns") or time.time_ns()) - run["started_ns"]) / 6e10
    ok = run["status"] == "done"
    title = f"{'✅' if ok else '⚠️'} Distill {run['phase']} {'finished' if ok else run['status']}: {run['name']}"
    body = summary or (run.get("note") or "")
    body = f"{body} · {mins:.0f} min".lstrip(" ·")
    url = f"{MONITOR_PUBLIC_URL}/#/distill/r/{run['run_id']}" if MONITOR_PUBLIC_URL else "/"
    return title, body[:180], url


def finished(conn, run_id: str, summary: str = "") -> int:
    """Push 'run ended' to the owner's devices. Returns how many got it."""
    try:
        row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            return 0
        from ..services import push
        title, body, url = message(dict(row), summary)
        # "" is the owner inside the app (their data is DATA_DIR); their login would be a separate, empty space
        return push.notify_user("", title, body, url, tag=f"distill-{run_id}")
    except Exception as e:  # a notification must never break a run
        log.warning("Distill notification failed: %s", e)
        return 0


def watch(run_id: str | None = None, every: float = 30.0, progress=print) -> int:
    """Wait for a run (default: the latest running one) to end, then notify. Returns devices reached."""
    conn = store.connect()
    try:
        if not run_id:
            row = conn.execute("SELECT run_id FROM runs WHERE status = 'running' ORDER BY started_ns DESC").fetchone()
            if not row:
                progress("No running run to watch.")
                return 0
            run_id = row[0]
        progress(f"Watching {run_id} (every {every:.0f} s)…")
        while True:
            row = conn.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                progress(f"No run {run_id}.")
                return 0
            if row[0] != "running":
                sent = finished(conn, run_id)
                progress(f"{run_id} is {row[0]}: notified {sent} device(s).")
                return sent
            time.sleep(every)
    finally:
        conn.close()
