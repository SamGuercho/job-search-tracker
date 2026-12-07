"""distill.db: everything a distillation run produces that the monitor shows (stdlib sqlite3, WAL).

  runs         one row per run (bench, teacher, gen, train, eval): config, status, budget caps
  metrics      time series per run (train/loss, val/loss, kl, eval/*, bench/*): what the live charts draw
  costs        every paid unit: Claude tokens or GPU seconds, in USD (the budget ledger writes them)
  examples     dataset rows: input, the teacher's target, tags (role family, difficulty), split
  predictions  a run's output for an example, with code checks, judge scores and latency
  annotations  the owner's ok / bad on a prediction (the tagger in the monitor writes them)
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from pathlib import Path

from .. import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, phase TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', status TEXT NOT NULL,
  config_json TEXT NOT NULL DEFAULT '{}', config_hash TEXT NOT NULL DEFAULT '', data_version TEXT NOT NULL DEFAULT '',
  caps_json TEXT NOT NULL DEFAULT '{}', started_ns INTEGER NOT NULL, ended_ns INTEGER, note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS metrics (
  run_id TEXT NOT NULL, step INTEGER NOT NULL, ts_ns INTEGER NOT NULL, name TEXT NOT NULL, value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS metrics_run ON metrics(run_id, name, step);
CREATE TABLE IF NOT EXISTS costs (
  id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, ts_ns INTEGER NOT NULL, phase TEXT NOT NULL, source TEXT NOT NULL,
  model TEXT NOT NULL DEFAULT '', input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
  cached_tokens INTEGER NOT NULL DEFAULT 0, gpu_seconds REAL NOT NULL DEFAULT 0, usd REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS costs_run ON costs(run_id);
CREATE TABLE IF NOT EXISTS examples (
  example_id TEXT PRIMARY KEY, dataset_version TEXT NOT NULL, task TEXT NOT NULL, split TEXT NOT NULL,
  role_family TEXT NOT NULL DEFAULT '', difficulty TEXT NOT NULL DEFAULT '', tags_json TEXT NOT NULL DEFAULT '[]',
  input_json TEXT NOT NULL, target_json TEXT, checks_json TEXT NOT NULL DEFAULT '{}', source TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS predictions (
  id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, example_id TEXT NOT NULL, output_json TEXT NOT NULL,
  checks_json TEXT NOT NULL DEFAULT '{}', judge_json TEXT NOT NULL DEFAULT '{}', latency_ms REAL, ts_ns INTEGER NOT NULL,
  UNIQUE(run_id, example_id)
);
CREATE TABLE IF NOT EXISTS annotations (
  id INTEGER PRIMARY KEY, prediction_id INTEGER NOT NULL, verdict TEXT NOT NULL, reasons_json TEXT NOT NULL DEFAULT '[]',
  note TEXT NOT NULL DEFAULT '', ts_ns INTEGER NOT NULL, by TEXT NOT NULL DEFAULT 'owner', UNIQUE(prediction_id)
);
"""

PHASES = ("bench", "teacher", "lexicon", "gen", "train", "eval")
VERDICTS = ("ok", "bad")
# The draft 👎 reasons of the app (telemetry/flags.py), so tags mean the same thing everywhere
REASONS = {"not_true": "Not true", "clumsy": "Clumsy", "too_different": "Too different",
           "missed_word": "Missed the word", "nothing_found": "Should have found one", "should_be_empty": "Should be empty",
           "wrong_bullet": "Wrong achievement", "missed_fit": "A gap, but one fits", "should_be_gap": "Should be a gap"}
# What each reason means when tagging (the tagger's guidelines)
REASON_HELP = {
    "not_true": "A draft claims something the original doesn't show: a bigger role, scope or result, a tool not used.",
    "clumsy": "True, but it reads badly: the keyword wedged in as a label, an awkward word order, a repeated word.",
    "too_different": "True, but it rewrites more than the keyword needs: a recruiter wouldn't recognise the original.",
    "missed_word": "The draft leaves the keyword out, or uses a different word (a synonym) instead. A form of the "
                   "keyword (plural, verb form) counts as using it.",
    "nothing_found": "No draft, but a fair and clearly true draft existed, one you'd put on your own CV. When unsure, "
                     "“no draft” is OK.",
    "should_be_empty": "A draft, but nothing true could be said with this keyword: it should have been no draft.",
    "wrong_bullet": "A keyword sits on an achievement that doesn't show it, or a clearly better one was there.",
    "missed_fit": "A keyword was left as a gap, but one of the achievements truly shows it.",
    "should_be_gap": "A keyword was placed, but none of the achievements shows it: it should have been a gap.",
}

# Kinds of tagging work. A tag set (a run of predictions, `distill tag`) has one type: it decides how the tagger
# shows an item, which reasons it offers and which guidelines apply.
TASK_TYPES = {
    "variant-review": {
        "label": "Variant review", "task": "draft",
        "about": "The teacher's CV variants: is each draft true, natural and minimal, and is “no draft” right when it "
                 "gives none?",
        "reasons": ["not_true", "clumsy", "too_different", "missed_word", "nothing_found", "should_be_empty"]},
    "placement-review": {
        "label": "Placement review", "task": "place",
        "about": "Which achievement each job keyword goes on: is each keyword on an achievement that shows it, and "
                 "is each gap right?",
        "reasons": ["wrong_bullet", "missed_fit", "should_be_gap"]},
    "model-output-review": {
        "label": "Model outputs", "task": "any", "optional": True,
        "about": "What the small models wrote in the benchmarks. Their scores come from the code checks and the "
                 "judge: tagging them is optional.",
        "reasons": list(REASONS)},
}


def _migrate(conn) -> None:
    """Columns added after a database was made."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(annotations)")}
    if "by" not in cols:   # who tagged: the owner, or "auto" (an easy case pre-tagged by a rule)
        conn.execute("ALTER TABLE annotations ADD COLUMN by TEXT NOT NULL DEFAULT 'owner'")
        conn.commit()


def connect(path: Path | None = None, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path or config.DISTILL_DB)
    if readonly:
        if not path.exists():
            connect(path).close()  # the monitor may open it before the first run
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
    conn.row_factory = sqlite3.Row
    return conn


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()[:12]


def new_run_id(phase: str, name: str) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:40]
    return f"{stamp}-{phase}-{slug}" if slug else f"{stamp}-{phase}"


def start_run(conn, phase: str, name: str, cfg: dict, caps: dict | None = None, data_version: str = "",
              run_id: str | None = None) -> str:
    if phase not in PHASES:
        raise ValueError(f"Unknown phase {phase!r}: one of {', '.join(PHASES)}")
    if not run_id:
        run_id = base = new_run_id(phase, name)
        n = 2
        while conn.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone():   # two runs in one second
            run_id, n = f"{base}-{n}", n + 1
    conn.execute("INSERT INTO runs (run_id, phase, name, status, config_json, config_hash, data_version, caps_json,"
                 " started_ns) VALUES (?,?,?,?,?,?,?,?,?)",
                 (run_id, phase, name, "running", json.dumps(cfg, default=str), config_hash(cfg), data_version,
                  json.dumps({k: v if not isinstance(v, float) or math.isfinite(v) else None
                              for k, v in (caps or {}).items()}),
                  time.time_ns()))
    conn.commit()
    return run_id


def end_run(conn, run_id: str, status: str = "done", note: str = "") -> None:
    conn.execute("UPDATE runs SET status = ?, ended_ns = ?, note = ? WHERE run_id = ?",
                 (status, time.time_ns(), note, run_id))
    conn.commit()


def progress(conn, run_id: str, text: str) -> None:
    """What a running run is doing now (stage, model, count): the monitor shows it live. end_run's note replaces it."""
    conn.execute("UPDATE runs SET note = ? WHERE run_id = ? AND status = 'running'", (text.strip()[:300], run_id))
    conn.commit()


def log_metrics(conn, run_id: str, step: int, values: dict[str, float]) -> None:
    now = time.time_ns()
    conn.executemany("INSERT INTO metrics (run_id, step, ts_ns, name, value) VALUES (?,?,?,?,?)",
                     [(run_id, step, now, k, float(v)) for k, v in values.items() if v is not None])
    conn.commit()


def log_cost(conn, run_id: str, phase: str, source: str, usd: float, model: str = "", input_tokens: int = 0,
             output_tokens: int = 0, cached_tokens: int = 0, gpu_seconds: float = 0.0) -> None:
    conn.execute("INSERT INTO costs (run_id, ts_ns, phase, source, model, input_tokens, output_tokens, cached_tokens,"
                 " gpu_seconds, usd) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (run_id, time.time_ns(), phase, source, model, input_tokens, output_tokens, cached_tokens,
                  gpu_seconds, usd))
    conn.commit()


def spent(conn, run_id: str | None = None, source: str | None = None) -> float:
    sql, args = "SELECT COALESCE(SUM(usd), 0) FROM costs WHERE 1=1", []
    if run_id:
        sql, args = sql + " AND run_id = ?", [*args, run_id]
    if source:
        sql, args = sql + " AND source = ?", [*args, source]
    return float(conn.execute(sql, args).fetchone()[0])


def add_examples(conn, rows: list[dict]) -> int:
    conn.executemany(
        "INSERT OR REPLACE INTO examples (example_id, dataset_version, task, split, role_family, difficulty, tags_json,"
        " input_json, target_json, checks_json, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(r["example_id"], r["dataset_version"], r["task"], r["split"], r.get("role_family", ""),
          r.get("difficulty", ""), json.dumps(r.get("tags", [])), json.dumps(r["input"]),
          None if r.get("target") is None else json.dumps(r["target"]), json.dumps(r.get("checks", {})),
          r.get("source", "")) for r in rows])
    conn.commit()
    return len(rows)


def add_prediction(conn, run_id: str, example_id: str, output: dict, checks: dict | None = None,
                   judge: dict | None = None, latency_ms: float | None = None) -> None:
    conn.execute("INSERT OR REPLACE INTO predictions (run_id, example_id, output_json, checks_json, judge_json,"
                 " latency_ms, ts_ns) VALUES (?,?,?,?,?,?,?)",
                 (run_id, example_id, json.dumps(output), json.dumps(checks or {}), json.dumps(judge or {}),
                  latency_ms, time.time_ns()))
    conn.commit()


def retire(conn, run_id: str) -> None:
    """Take a tag set off the Tag tab (its predictions and tags stay in the database)."""
    conn.execute("UPDATE runs SET status = 'retired' WHERE run_id = ?", (run_id,))
    conn.commit()


def annotate(conn, prediction_id: int, verdict: str, reasons: list[str] = (), note: str = "",
             by: str = "owner") -> dict:
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
    unknown = [r for r in reasons if r not in REASONS]
    if unknown:
        raise ValueError(f"Unknown reason(s): {', '.join(unknown)}")
    if not conn.execute("SELECT 1 FROM predictions WHERE id = ?", (prediction_id,)).fetchone():
        raise LookupError("No such prediction")
    conn.execute("INSERT INTO annotations (prediction_id, verdict, reasons_json, note, ts_ns, by) VALUES (?,?,?,?,?,?)"
                 " ON CONFLICT(prediction_id) DO UPDATE SET verdict = excluded.verdict,"
                 " reasons_json = excluded.reasons_json, note = excluded.note, ts_ns = excluded.ts_ns,"
                 " by = excluded.by",
                 (prediction_id, verdict, json.dumps(list(reasons)), note, time.time_ns(), by))
    conn.commit()
    return {"prediction_id": prediction_id, "verdict": verdict, "reasons": list(reasons), "note": note, "by": by}


def merge(conn, source: Path) -> dict:
    """Copy another distill.db's runs into this one (e.g. runs made from a laptop into the server's database).
    Runs already present (same run_id) are skipped whole; examples are upserted; prediction ids are renumbered and
    annotations follow their prediction."""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    have = {r[0] for r in conn.execute("SELECT run_id FROM runs")}
    runs = [dict(r) for r in src.execute("SELECT * FROM runs") if r["run_id"] not in have]
    new = [r["run_id"] for r in runs]
    counts = {"runs": 0, "metrics": 0, "costs": 0, "examples": 0, "predictions": 0, "annotations": 0}
    marks = ",".join("?" * len(new))

    def insert(table: str, rows: list[dict]) -> None:
        if rows:
            cols = list(rows[0])
            conn.executemany(f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [tuple(r[c] for c in cols) for r in rows])
            counts[table] += len(rows)

    insert("runs", runs)
    if new:
        insert("metrics", [dict(r) for r in src.execute(f"SELECT * FROM metrics WHERE run_id IN ({marks})", new)])
        insert("costs", [{k: v for k, v in dict(r).items() if k != "id"}
                         for r in src.execute(f"SELECT * FROM costs WHERE run_id IN ({marks})", new)])
        preds = [dict(r) for r in src.execute(f"SELECT * FROM predictions WHERE run_id IN ({marks})", new)]
        examples = {p["example_id"] for p in preds}
        insert("examples", [dict(r) for r in src.execute("SELECT * FROM examples") if r["example_id"] in examples])
        notes = {r["prediction_id"]: dict(r) for r in src.execute("SELECT * FROM annotations")}
        for p in preds:
            old = p.pop("id")
            cur = conn.execute(f"INSERT INTO predictions ({', '.join(p)}) VALUES ({', '.join('?' * len(p))})",
                               tuple(p.values()))
            counts["predictions"] += 1
            if old in notes:
                a = {k: v for k, v in notes[old].items() if k != "id"} | {"prediction_id": cur.lastrowid}
                insert("annotations", [a])
    conn.commit()
    src.close()
    return counts
