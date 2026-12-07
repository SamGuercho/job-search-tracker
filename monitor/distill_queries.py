"""Queries over distill.db for the monitor's Distill pages (runs, live curves, costs, the tagger's queue)."""
from __future__ import annotations

import json
import sqlite3
import time

from jobtracker.distill import store
from jobtracker.distill.budget import load_caps

MAX_POINTS = 400   # per curve: longer series are thinned evenly (the last point is always kept)


def _loads(text: str):
    """json.loads, with Infinity/NaN (an unlimited cap Python saved) read as null: a response can't carry them."""
    return json.loads(text, parse_constant=lambda _: None)


def _cost_by_run(conn: sqlite3.Connection) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in conn.execute("SELECT run_id, source, SUM(usd) AS usd FROM costs GROUP BY run_id, source"):
        out.setdefault(r["run_id"], {"api": 0.0, "gpu": 0.0})[r["source"]] = round(r["usd"], 4)
    return out


MODEL_ROLES = (("model", "student"), ("teacher", "teacher"), ("extractor", "keywords"), ("writer", "personas"),
               ("judge", "judge"))


def models(cfg: dict) -> list[dict]:
    """The models a run uses, from its config: [{role, model}]."""
    return [{"role": role, "model": str(cfg[key])} for key, role in MODEL_ROLES if cfg.get(key)]


def last_call(conn: sqlite3.Connection, run_id: str) -> dict | None:
    """The run's latest paid call: which model, how long ago (what is working right now)."""
    r = conn.execute("SELECT model, ts_ns FROM costs WHERE run_id = ? ORDER BY ts_ns DESC LIMIT 1", (run_id,)).fetchone()
    return {"model": r["model"], "seconds_ago": round((time.time_ns() - r["ts_ns"]) / 1e9)} if r else None


def overview(conn: sqlite3.Connection) -> dict:
    caps = load_caps()
    costs = _cost_by_run(conn)
    runs = []
    for r in conn.execute("SELECT * FROM runs ORDER BY started_ns DESC"):
        run = dict(r)
        run["caps"] = _loads(run.pop("caps_json") or "{}")
        run["config"] = _loads(run.pop("config_json") or "{}")
        run["cost"] = costs.get(run["run_id"], {"api": 0.0, "gpu": 0.0})
        run["hours"] = round(((run["ended_ns"] or time.time_ns()) - run["started_ns"]) / 3.6e12, 2)
        run["models"] = models(run["config"])
        if run["status"] == "running":
            run["last_call"] = last_call(conn, run["run_id"])
        run["predictions"] = conn.execute("SELECT COUNT(*) FROM predictions WHERE run_id = ?",
                                          (run["run_id"],)).fetchone()[0]
        runs.append(run)
    total = {"api": round(sum(c["api"] for c in costs.values()), 4), "gpu": round(sum(c["gpu"] for c in costs.values()), 4)}
    todo = conn.execute("SELECT COUNT(*) FROM predictions p LEFT JOIN annotations a ON a.prediction_id = p.id"
                        " WHERE a.id IS NULL").fetchone()[0]
    return {"caps": {"api": caps.max_usd_claude, "gpu": caps.max_usd_gpu, "hours": caps.max_hours},
            "spent": total, "runs": runs, "running": any(r["status"] == "running" for r in runs), "to_tag": todo}


def _thin(points: list[list[float]]) -> list[list[float]]:
    if len(points) <= MAX_POINTS:
        return points
    step = len(points) / MAX_POINTS
    return [points[int(i * step)] for i in range(MAX_POINTS - 1)] + [points[-1]]


def run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if not row:
        return None
    out = dict(row)
    out["caps"] = _loads(out.pop("caps_json") or "{}")
    out["config"] = _loads(out.pop("config_json") or "{}")
    series: dict[str, list] = {}
    for m in conn.execute("SELECT name, step, value FROM metrics WHERE run_id = ? ORDER BY name, step, ts_ns",
                          (run_id,)):
        series.setdefault(m["name"], []).append([m["step"], m["value"]])
    out["series"] = {k: _thin(v) for k, v in series.items()}
    out["costs"] = [dict(r) for r in conn.execute(
        "SELECT phase, source, model, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,"
        " SUM(cached_tokens) AS cached_tokens, SUM(gpu_seconds) AS gpu_seconds, SUM(usd) AS usd, COUNT(*) AS items"
        " FROM costs WHERE run_id = ? GROUP BY phase, source, model ORDER BY usd DESC", (run_id,))]
    out["cost"] = {"api": round(sum(c["usd"] for c in out["costs"] if c["source"] == "api"), 4),
                   "gpu": round(sum(c["usd"] for c in out["costs"] if c["source"] == "gpu"), 4)}
    out["hours"] = round(((out["ended_ns"] or time.time_ns()) - out["started_ns"]) / 3.6e12, 2)
    out["models"] = models(out["config"])
    out["last_call"] = last_call(conn, run_id) if out["status"] == "running" else None
    preds = [dict(r) for r in conn.execute(
        "SELECT p.checks_json, p.latency_ms, e.task, e.source FROM predictions p JOIN examples e USING (example_id)"
        " WHERE p.run_id = ?", (run_id,))]
    out["predictions"] = {"n": len(preds),
                          "correct": sum(1 for p in preds if _loads(p["checks_json"]).get("correct") is True)}
    return out


def tag_sets(conn: sqlite3.Connection) -> dict:
    """The sets there are to tag: one per run with outputs. Samples of the teacher's labels (`distill tag`) are the
    owner's work; model outputs (benchmarks) are optional."""
    has_by = "by" in {r[1] for r in conn.execute("PRAGMA table_info(annotations)")}
    by = "COALESCE(a.by, 'owner')" if has_by else "'owner'"
    rows = conn.execute(
        "SELECT r.run_id, r.name, r.phase, r.started_ns, r.data_version, r.config_json, COUNT(p.id) AS total,"
        " SUM(instr(p.checks_json, '\"teacher_label\": true') > 0) AS teacher,"
        f" SUM(a.id IS NOT NULL AND {by} = 'owner') AS owner, SUM(a.id IS NOT NULL AND {by} != 'owner') AS auto,"
        " SUM(a.verdict = 'bad') AS bad, SUM(a.verdict = 'ok') AS ok, MAX(a.ts_ns) AS last_ns"
        " FROM predictions p JOIN runs r USING (run_id) LEFT JOIN annotations a ON a.prediction_id = p.id"
        " WHERE r.status != 'retired' GROUP BY r.run_id ORDER BY r.started_ns DESC").fetchall()
    sets = []
    for r in rows:
        d = {k: r[k] for k in r.keys()}
        cfg = _loads(d.pop("config_json") or "{}")
        for k in ("owner", "auto", "bad", "ok", "teacher"):
            d[k] = d[k] or 0
        d["kind"] = "teacher" if d["teacher"] == d["total"] else "model"
        # sets made before task types: teacher samples mixed drafting and placement
        d["task_type"] = cfg.get("task_type") or ("mixed" if d["kind"] == "teacher" else "model-output-review")
        d["todo"] = d["total"] - d["owner"] - d["auto"]
        tagged = d["owner"] + d["auto"]
        d["bad_share"] = round(d["bad"] / tagged, 3) if tagged else None
        sets.append(d)
    return {"sets": sets, "todo": sum(s["todo"] for s in sets if s["kind"] == "teacher"), "types": _types()}


def _types() -> dict:
    out = {k: {kk: v[kk] for kk in ("label", "about", "reasons") if kk in v} | {"optional": v.get("optional", False)}
           for k, v in store.TASK_TYPES.items()}
    out["mixed"] = {"label": "Mixed (older sets)", "about": "Drafting and placement labels together, made before task "
                    "types.", "reasons": list(store.REASONS), "optional": False}
    return out


def review(conn: sqlite3.Connection, run_id: str | None = None, only_todo: bool = True, limit: int = 50) -> dict:
    """Predictions to tag, the most useful first: untagged, then those the code checks found wrong, then the lowest
    judge scores (where the owner's eye matters most)."""
    where, args = ["1=1"], []
    if run_id:
        where.append("p.run_id = ?")
        args.append(run_id)
    if only_todo:
        where.append("a.id IS NULL")
    has_by = "by" in {r[1] for r in conn.execute("PRAGMA table_info(annotations)")}   # older databases: no column
    rows = conn.execute(
        "SELECT p.id, p.run_id, p.example_id, p.output_json, p.checks_json, p.judge_json, p.latency_ms,"
        " e.task, e.role_family, e.difficulty, e.source, e.input_json, e.target_json,"
        f" a.verdict, a.reasons_json, a.note, {'a.by' if has_by else 'NULL'} AS by"
        " FROM predictions p JOIN examples e USING (example_id)"
        f" LEFT JOIN annotations a ON a.prediction_id = p.id WHERE {' AND '.join(where)} ORDER BY p.id", args).fetchall()
    items = []
    for r in rows:
        checks, judge = _loads(r["checks_json"]), _loads(r["judge_json"])
        items.append({"id": r["id"], "run_id": r["run_id"], "example_id": r["example_id"], "task": r["task"],
                      "role_family": r["role_family"], "difficulty": r["difficulty"], "source": r["source"],
                      "input": _loads(r["input_json"]), "target": _loads(r["target_json"] or "null"),
                      "output": _loads(r["output_json"]), "checks": checks, "judge": judge,
                      "latency_ms": r["latency_ms"],
                      "annotation": None if r["verdict"] is None else
                      {"verdict": r["verdict"], "reasons": _loads(r["reasons_json"]), "note": r["note"],
                       "by": r["by"] or "owner"}})
    # a sample of the teacher's labels keeps its own, stable order (the tagger lists it); model outputs: most useful first
    if not (run_id and items and all(x["checks"].get("teacher_label") for x in items)):
        items.sort(key=lambda x: (x["annotation"] is not None, x["checks"].get("correct") is not False,
                                  x["judge"].get("natural", 6)))
    ann = [x["annotation"] for x in items if x["annotation"]]
    counts = {"total": len(items), "owner": sum(1 for a in ann if a["by"] == "owner"),
              "auto": sum(1 for a in ann if a["by"] != "owner"),
              "bad": sum(1 for a in ann if a["verdict"] == "bad"), "todo": len(items) - len(ann)}
    run = None
    if run_id:
        r = conn.execute("SELECT run_id, name, phase, started_ns, config_json FROM runs WHERE run_id = ?",
                         (run_id,)).fetchone()
        if r:
            run = dict(r)
            cfg = _loads(run.pop("config_json") or "{}")
            teacher = bool(items) and all(x["checks"].get("teacher_label") for x in items)
            run["task_type"] = cfg.get("task_type") or ("mixed" if teacher else "model-output-review")
    return {"items": items[:limit], "total": len(items), "counts": counts, "reasons": store.REASONS,
            "reason_help": store.REASON_HELP, "run": run, "types": _types()}
