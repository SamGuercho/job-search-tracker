"""`python -m jobtracker eval suite …`: the assistant eval suite, multi-turn scenarios on synthetic people.

    eval suite list [--flow F]                         the scenarios and their profiles
    eval suite run --label base [--model M] [--provider openai|claude] [--only a,b] [--flow F] [--repeat 1]
                   [--parallel 4] [--yes]              run them with the real model (costs money: --yes after you agreed)
    eval suite grade <run> [--judge-model M] [--yes]   an AI judge answers each rubric question (costs money too)
    eval suite report <run>                            rewrite the run's report
    eval suite compare <run-a> <run-b>                 regressions first, then the totals side by side

Unlike `eval run` (one flagged turn, replayed from text), a scenario goes through the same code as the chat:
assistant.send() for each user message and assistant.resolve() for each approval, with the provider's own history,
in a throwaway data folder built from a profile (profiles.py). Tools that reach outside (fetching a job page,
Codex runs, notifications…) answer what the scenario recorded for them.

Files (git-ignored: datasets stay out of the public repo): evals/local/suite/profiles/<id>.json and
evals/local/suite/scenarios/<id>.json. A scenario:

    {"id": "new-app-pasted-jd", "flow": "new_application", "title": "…", "profile": "fpa-analyst",
     "recorded": [{"action": "job.fetch_url", "args": {…}, "result": {…}} | {"action": …, "error": "…"}],
     "turns": [{"user": "…", "checks": [checks.py], "rubric": ["yes/no question about this turn"]},
               {"approve": "company.set_cv_summary", "checks": […]},   (or "reject"; true = the first pending)
               …],
     "final": {"checks": [state checks after the last turn], "rubric": ["question about the whole conversation"]}}

Runs: evals/local/suite/runs/<label>-<time>/ (results.json, report.md, work/ with each run's data and telemetry).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from .. import config

HOME = config.ROOT / "evals" / "local" / "suite"
PROFILES, SCENARIOS, RUNS = HOME / "profiles", HOME / "scenarios", HOME / "runs"
TIMEOUT_S = 1_200
COST_PER_TURN = 0.02   # rough estimate before a first run (then: the last run's average)

# Tools answered from the scenario's recording: the worker's (worker.EXTERNAL) and the background jobs' starters
STUBBED = {"research.start", "prep.status", "mail.check", "trends.snapshot"}
# What they answer when the scenario recorded nothing for them (Codex available: the premium paths can be tested)
DEFAULT_RECORDED = [
    {"action": "prep.status", "result": {"premium": True, "available": True, "reason": "signed in"}},
    {"action": "mail.check", "error": "No email account connected: connect Gmail or Outlook in Profile → Email."},
    {"action": "company.find_logo", "result": {"found": False}},
]


# ------------------------------------------------------------------ files

def load_scenarios(only: list[str] | None = None, flow: str | None = None) -> list[tuple[Path, dict]]:
    out = []
    for path in sorted(SCENARIOS.glob("*.json")):
        s = json.loads(path.read_text(encoding="utf-8"))
        if (only and s["id"] not in only) or (flow and s.get("flow") != flow):
            continue
        out.append((path, s))
    missing = set(only or []) - {s["id"] for _, s in out}
    if missing:
        raise SystemExit(f"No scenario {', '.join(sorted(missing))} in {SCENARIOS}")
    return out


def profile_path(name: str) -> Path:
    path = PROFILES / f"{name}.json"
    if not path.exists():
        raise SystemExit(f"No profile {name} in {PROFILES}")
    return path


# ------------------------------------------------------------------ the worker (one scenario, its own process)

def _turn_result(chat, turn_id: str, since: int) -> dict:
    from ..telemetry import metrics, store
    store.flush()
    from contextlib import closing
    with closing(store.connect(config.TELEMETRY_DB)) as conn:
        events = store.turn_events(conn, turn_id)
    summary = metrics.turn_summary(events) if events else {}
    spans = metrics.spans(events)
    tools = sorted((s for s in spans.values() if s.kind == "tool"), key=lambda s: s.start_ns)
    replies = [m.text for m in chat.messages[since:] if m.role == "assistant" and m.text]
    return {
        "turn_id": turn_id, "status": summary.get("status") or "?",
        "reply": replies[-1] if replies else "", "replies": replies,
        "tool_calls": [{"action": s.start.get("action"), "args": s.start.get("args") or {}, "status": s.status,
                        "error": s.end.get("error") or "", "result": (s.end.get("result") or "")[:4_000],
                        "result_chars": s.end.get("result_chars")} for s in tools],
        "llm_calls": summary.get("llm_calls") or 0, "cost_usd": summary.get("cost_usd") or 0,
        "wall_ms": summary.get("wall_ms") or 0, "input_tokens": summary.get("input_tokens") or 0,
        "cached_tokens": summary.get("cached_tokens") or 0, "output_tokens": summary.get("output_tokens") or 0,
        "model": f"{summary.get('provider')}/{summary.get('model')}" if summary.get("model") else None,
    }


def _pending(chat, action) -> object | None:
    pending = [m.tool for m in chat.messages if m.tool and m.tool.status == "pending"]
    if action is True or action == "*":
        return pending[0] if pending else None
    return next((t for t in pending if t.action == action), None)


def work(scenario: dict, profile: dict) -> dict:
    """Build the person's data, play the scenario's turns, check each one. Runs inside the worker process."""
    from .. import registry, telemetry
    from ..services import assistant
    from . import checks, profiles
    from .worker import EXTERNAL, _replayer

    profiles.build(profile)
    scenario = profiles.resolve_dates(scenario)
    recorded = (scenario.get("recorded") or []) + DEFAULT_RECORDED  # the scenario's own answers win (first match)
    stubbed = {name: registry.ACTIONS[name].fn for name in EXTERNAL | STUBBED if name in registry.ACTIONS}
    for name in stubbed:
        registry.ACTIONS[name].fn = _replayer(name, recorded)

    out = {"scenario_id": scenario["id"], "flow": scenario.get("flow"), "title": scenario.get("title"),
           "profile": scenario.get("profile"), "prompt_version": assistant.prompt_version(), "error": "", "turns": []}
    chat = None
    try:
        for n, turn in enumerate(scenario["turns"]):
            since = len(chat.messages) if chat else 0
            started = time.time()
            if "user" in turn:
                chat = assistant.send(turn["user"], chat.id if chat else None)
                shown = turn["user"]
            else:
                approve = "approve" in turn
                wanted = turn.get("approve", turn.get("reject"))
                event = _pending(chat, wanted) if chat else None
                if event is None:
                    out["turns"].append({"index": n, "input": f"[{'approve' if approve else 'reject'} {wanted}]",
                                         "error": f"nothing pending to {'approve' if approve else 'reject'}: {wanted}",
                                         "checks": [{"check": {"type": "pending"}, "ok": False,
                                                     "detail": f"no pending {wanted}"}],
                                         "rubric": [{"question": q, "verdict": None, "reason": ""}
                                                    for q in turn.get("rubric") or []]})
                    continue
                chat = assistant.resolve(chat.id, event.id, approve)
                shown = f"[{'approves' if approve else 'rejects'} {event.action} {json.dumps(event.args)[:300]}]"
            result = _turn_result(chat, telemetry.turn_id(chat.id, chat.turn_count - 1), since)
            result.update({"index": n, "input": shown, "wall_ms": result["wall_ms"] or (time.time() - started) * 1000})
            result["state"] = profiles.snapshot()
            result["checks"] = checks.evaluate(turn.get("checks") or [], result)
            result.pop("state")
            result["rubric"] = [{"question": q, "verdict": None, "reason": ""} for q in turn.get("rubric") or []]
            out["turns"].append(result)
    except Exception as e:  # the scenario fails, the suite goes on
        out["error"] = f"{type(e).__name__}: {e}"
    finally:
        for name, fn in stubbed.items():
            registry.ACTIONS[name].fn = fn

    played = [t for t in out["turns"] if "tool_calls" in t]
    final = scenario.get("final") or {}
    every = {"tool_calls": [c for t in played for c in t["tool_calls"]], "reply": played[-1]["reply"] if played else "",
             "status": played[-1]["status"] if played else "?", "cost_usd": sum(t["cost_usd"] for t in played),
             "state": profiles.snapshot()}
    out["final"] = {"checks": checks.evaluate(final.get("checks") or [], every),
                    "rubric": [{"question": q, "verdict": None, "reason": ""} for q in final.get("rubric") or []]}
    out["totals"] = {k: round(sum(t.get(k) or 0 for t in played), 6) for k in
                     ("cost_usd", "wall_ms", "llm_calls", "input_tokens", "cached_tokens", "output_tokens")}
    out["totals"]["tool_calls"] = len(every["tool_calls"])
    out["totals"]["tool_errors"] = sum(c["status"] == "error" for c in every["tool_calls"])
    out["model"] = next((t["model"] for t in played if t.get("model")), None)
    return out


def worker_main(argv: list[str]) -> int:
    scenario = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    profile = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    result = work(scenario, profile)
    Path(argv[2]).write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return 0


# ------------------------------------------------------------------ verdicts

def _all_checks(r: dict) -> list[dict]:
    return [c for t in r.get("turns", []) for c in t.get("checks") or []] + (r.get("final") or {}).get("checks", [])


def _all_rubric(r: dict) -> list[dict]:
    return [x for t in r.get("turns", []) for x in t.get("rubric") or []] + (r.get("final") or {}).get("rubric", [])


def verdict(r: dict) -> str:
    """pass / fail / pending (checks pass, rubric not graded yet)."""
    if r.get("error") or not all(c["ok"] for c in _all_checks(r)):
        return "fail"
    grades = [x.get("verdict") for x in _all_rubric(r)]
    if any(g == "no" for g in grades):
        return "fail"
    return "pending" if any(g in (None, "") for g in grades) else "pass"


# ------------------------------------------------------------------ commands

def _slug(text: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "run"


def cmd_list(args) -> None:
    rows = load_scenarios(flow=args.flow)
    by_flow: dict[str, int] = {}
    for _, s in rows:
        by_flow[s.get("flow", "?")] = by_flow.get(s.get("flow", "?"), 0) + 1
        print(f"  {s['id']:42} {s.get('flow', ''):18} {s['profile']:16} {len(s['turns'])} turns · {s.get('title', '')}")
    print(f"\n{len(rows)} scenarios · " + ", ".join(f"{k} {v}" for k, v in sorted(by_flow.items())))


def _estimate(rows: list[tuple[Path, dict]], repeat: int) -> float:
    turns = sum(len(s["turns"]) for _, s in rows) * repeat
    last = sorted(RUNS.glob("*/results.json"))
    per_turn = COST_PER_TURN
    if last:
        data = json.loads(last[-1].read_text(encoding="utf-8"))
        played = [t for r in data["results"] for t in r.get("turns", []) if "cost_usd" in t]
        if played:
            per_turn = sum(t["cost_usd"] for t in played) / len(played)
    return turns * per_turn


def _run_one(path: Path, scenario: dict, attempt: int, work_dir: Path, args) -> dict:
    folder = work_dir / f"{scenario['id']}-{attempt}"
    folder.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "JOBTRACKER_DATA_DIR": str(folder / "data"), "JOBTRACKER_OUTPUT_DIR": str(folder / "out"),
           "JOBTRACKER_USERS_DIR": str(folder / "users"), "JOBTRACKER_TELEMETRY_DB": str(folder / "telemetry.db"),
           "JOBTRACKER_TELEMETRY": "1", "JOBTRACKER_TELEMETRY_BACKUP_DIR": "", "JOBTRACKER_TAILSCALE_USERS": "0",
           "JOBTRACKER_REMINDERS": "0", "JOBTRACKER_LOGOS": "0", "JOBTRACKER_PDF_ENGINE": "none",
           "JOBTRACKER_AUTO_PREP": "0"}
    if args.model:
        env["OPENAI_CHAT_MODEL" if args.provider == "openai" else "ANTHROPIC_MODEL"] = args.model
    if args.provider == "claude":
        env["OPENAI_API_KEY"] = ""  # the assistant (and every AI call) goes to Claude
    out = folder / "result.json"
    try:
        proc = subprocess.run([sys.executable, "-m", "jobtracker.evals.suite", "worker", str(path),
                               str(profile_path(scenario["profile"])), str(out)],
                              cwd=config.ROOT, env=env, capture_output=True, text=True, timeout=TIMEOUT_S)
        stderr = proc.stderr
    except subprocess.TimeoutExpired:
        stderr = f"timed out after {TIMEOUT_S} s"
    if out.exists():
        result = json.loads(out.read_text(encoding="utf-8"))
    else:
        result = {"scenario_id": scenario["id"], "flow": scenario.get("flow"), "title": scenario.get("title"),
                  "profile": scenario.get("profile"), "error": f"worker failed: {stderr[-1500:]}", "turns": [],
                  "final": {"checks": [], "rubric": []}, "totals": {}}
    result["attempt"] = attempt
    print(f"  {scenario['id']} #{attempt}: {verdict(result)}  (${(result.get('totals') or {}).get('cost_usd', 0):.4f})"
          + (f"  {result['error'][:120]}" if result.get("error") else ""))
    return result


def _git_version() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=config.ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "jobtracker"], cwd=config.ROOT,
                               capture_output=True, text=True).stdout.strip()
        return sha + ("+changes" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "?"


def cmd_run(args) -> None:
    rows = load_scenarios([x for x in (args.only or "").split(",") if x] or None, args.flow)
    if not rows:
        raise SystemExit(f"No scenarios in {SCENARIOS}")
    for _, s in rows:
        profile_path(s["profile"])
    cost = _estimate(rows, args.repeat)
    turns = sum(len(s["turns"]) for _, s in rows) * args.repeat
    print(f"{len(rows)} scenarios × {args.repeat} = {turns} turns with the real model "
          f"({args.provider}{' ' + args.model if args.model else ''}), about ${cost:.2f}.")
    if not args.yes:
        raise SystemExit("Not started: add --yes once this cost is agreed.")
    run_dir = RUNS / f"{_slug(args.label)}-{datetime.now():%Y%m%d-%H%M%S}"
    jobs = [(p, s, n) for p, s in rows for n in range(1, args.repeat + 1)]
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        results = list(pool.map(lambda j: _run_one(j[0], j[1], j[2], run_dir / "work", args), jobs))
    data = {"label": args.label, "created": datetime.now().isoformat(timespec="seconds"), "code": _git_version(),
            "provider": args.provider,
            "model": args.model or next((r.get("model") for r in results if r.get("model")), None),
            "prompt_version": next((r.get("prompt_version") for r in results if r.get("prompt_version")), None),
            "results": results}
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(_write_report(run_dir).split("\n## ")[0])
    print(f"Run: {run_dir}\nNext: `eval suite grade {run_dir.name}` for the rubric (paid), or grade results.json by hand.")


# ------------------------------------------------------------------ the judge

JUDGE = """You grade a conversation between a user and a chat assistant that acts through tools.
Answer each question with "yes" or "no", and a one-sentence reason that cites what the assistant said or did.
Judge only from the transcript. A tool call marked "pending approval" was proposed to the user, not done yet.
If the question is about one turn, look at that turn."""


def _transcript(r: dict) -> str:
    lines = []
    for t in r.get("turns", []):
        lines.append(f"### Turn {t['index'] + 1}\nUSER: {t.get('input', '')}")
        for c in t.get("tool_calls") or []:
            status = {"pending_approval": "pending approval"}.get(c["status"], c["status"])
            detail = c.get("error") or (c.get("result") or "")[:700]
            lines.append(f"TOOL {c['action']} {json.dumps(c.get('args'), ensure_ascii=False)[:600]} -> {status}: {detail}")
        for reply in t.get("replies") or []:
            lines.append(f"ASSISTANT: {reply}")
        if t.get("error"):
            lines.append(f"(turn not played: {t['error']})")
    return "\n".join(lines)


def cmd_grade(args) -> None:
    from pydantic import BaseModel

    from ..services import llm, usage

    class Grade(BaseModel):
        question: str
        verdict: str  # yes | no
        reason: str

    class Grades(BaseModel):
        grades: list[Grade]

    run_dir = _run_dir(args.run)
    data = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    todo = [r for r in data["results"] if any(x.get("verdict") in (None, "") for x in _all_rubric(r))]
    questions = sum(len(_all_rubric(r)) for r in todo)
    model = args.judge_model or config.OPENAI_MODEL
    print(f"{len(todo)} runs, {questions} rubric questions to grade with {model} (about ${0.004 * len(todo):.2f}).")
    if not args.yes:
        raise SystemExit("Not started: add --yes once this cost is agreed.")

    def grade(r: dict) -> float:
        items = []
        for t in r.get("turns", []):
            items += [(f"Turn {t['index'] + 1}: {x['question']}", x) for x in t.get("rubric") or []]
        items += [(f"Whole conversation: {x['question']}", x) for x in r["final"].get("rubric") or []]
        prompt = (_transcript(r) + "\n\n---\nQUESTIONS:\n" + "\n".join(f"{i + 1}. {q}" for i, (q, _) in enumerate(items)))
        with usage.tally() as spent:
            response = llm.client().responses.parse(model=model, instructions=JUDGE, input=prompt, text_format=Grades)
            usage.record_openai(response, model)
        grades = response.output_parsed.grades if response.output_parsed else []
        for (_, x), g in zip(items, grades, strict=False):
            x["verdict"] = "yes" if g.verdict.strip().lower().startswith("y") else "no"
            x["reason"], x["by"] = g.reason, model
        print(f"  {r['scenario_id']} #{r.get('attempt')}: {verdict(r)}")
        return usage.sum_cost(spent)

    with ThreadPoolExecutor(max_workers=4) as pool:
        cost = sum(pool.map(grade, todo))
    (run_dir / "results.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(_write_report(run_dir).split("\n## ")[0])
    print(f"Judge cost: ${cost:.4f}")


# ------------------------------------------------------------------ reports

def _run_dir(name: str) -> Path:
    path = Path(name)
    if path.exists():
        return path
    matches = sorted(RUNS.glob(f"{name}-[0-9]*")) or sorted(RUNS.glob(f"{name}*"))
    if not matches:
        raise SystemExit(f"No run {name} in {RUNS}")
    return matches[-1]


def summarize(results: list[dict]) -> dict:
    checks = [c for r in results for c in _all_checks(r)]
    rubric = [x for r in results for x in _all_rubric(r) if x.get("verdict") in ("yes", "no")]
    turns = [t for r in results for t in r.get("turns", []) if "cost_usd" in t]
    verdicts = [verdict(r) for r in results]
    n = max(len(results), 1)
    return {
        "runs": len(results), "pass": verdicts.count("pass"), "fail": verdicts.count("fail"),
        "pending": verdicts.count("pending"), "errors": sum(bool(r.get("error")) for r in results),
        "checks_ok": f"{sum(c['ok'] for c in checks)}/{len(checks)}",
        "rubric_yes": f"{sum(x['verdict'] == 'yes' for x in rubric)}/{len(rubric)}",
        "cost_usd": round(sum((r.get("totals") or {}).get("cost_usd", 0) for r in results), 4),
        "cost_per_turn": round(sum(t["cost_usd"] for t in turns) / max(len(turns), 1), 5),
        "wall_s_per_turn": round(sum(t["wall_ms"] for t in turns) / max(len(turns), 1) / 1000, 1),
        "llm_calls_per_turn": round(sum(t["llm_calls"] for t in turns) / max(len(turns), 1), 2),
        "tool_calls_per_run": round(sum((r.get("totals") or {}).get("tool_calls", 0) for r in results) / n, 1),
        "tool_errors": sum((r.get("totals") or {}).get("tool_errors", 0) for r in results),
        # input_tokens = uncached input (usage.py): the context a turn sends is input + cached
        "context_tokens_per_turn": round(sum(t["input_tokens"] + t["cached_tokens"] for t in turns)
                                         / max(len(turns), 1)),
        "cached_share": round(sum(t["cached_tokens"] for t in turns)
                              / max(sum(t["input_tokens"] + t["cached_tokens"] for t in turns), 1), 2),
    }


def _write_report(run_dir: Path) -> str:
    data = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    results = data["results"]
    s = summarize(results)
    lines = [f"# Assistant suite run {data['label']}", "",
             f"{data['created']} · code {data['code']} · prompt {data['prompt_version']} · "
             f"{data.get('provider')} {data.get('model') or ''}", "",
             " · ".join(f"**{k}** {v}" for k, v in s.items()), "", "## By flow", "",
             "| Flow | Runs | Pass | Fail | Pending | Checks | Rubric |", "|---|---|---|---|---|---|---|"]
    flows: dict[str, list] = {}
    for r in results:
        flows.setdefault(r.get("flow") or "?", []).append(r)
    for flow, rs in sorted(flows.items()):
        f = summarize(rs)
        lines.append(f"| {flow} | {f['runs']} | {f['pass']} | {f['fail']} | {f['pending']} | {f['checks_ok']} | "
                     f"{f['rubric_yes']} |")
    lines += ["", "## Scenarios", "", "| Scenario | # | Verdict | Checks | Rubric | Tools | Cost |",
              "|---|---|---|---|---|---|---|"]
    for r in results:
        ch, ru = _all_checks(r), [x for x in _all_rubric(r) if x.get("verdict")]
        lines.append(f"| {r['scenario_id']} | {r.get('attempt')} | {verdict(r)} | {sum(c['ok'] for c in ch)}/{len(ch)} | "
                     f"{sum(x['verdict'] == 'yes' for x in ru)}/{len(_all_rubric(r))} | "
                     f"{(r.get('totals') or {}).get('tool_calls', 0)} | ${(r.get('totals') or {}).get('cost_usd', 0):.4f} |")
    for r in results:
        lines += ["", f"## {r['scenario_id']} #{r.get('attempt')}: {verdict(r)}", "", f"*{r.get('title', '')}*", ""]
        if r.get("error"):
            lines += [f"**Error:** {r['error'][:800]}", ""]
        for t in r.get("turns", []):
            lines += [f"**Turn {t['index'] + 1}** > {t.get('input', '')[:500]}", ""]
            for c in t.get("tool_calls") or []:
                lines.append(f"- tool `{c['action']}` {json.dumps(c.get('args'), ensure_ascii=False)[:200]} → "
                             f"{c['status']}" + (f" ({c['error'][:120]})" if c.get("error") else ""))
            lines += ["", (t.get("reply") or t.get("error") or "(no reply)").strip(), ""]
            for c in t.get("checks") or []:
                lines.append(f"- {'✓' if c['ok'] else '✕'} {json.dumps(c['check'], ensure_ascii=False)[:200]} · "
                             f"{c['detail']}")
            for x in t.get("rubric") or []:
                lines.append(f"- {_mark(x)} {x['question']}" + (f" · {x['reason']}" if x.get("reason") else ""))
            lines.append("")
        final = r.get("final") or {}
        if final.get("checks") or final.get("rubric"):
            lines.append("**Whole conversation**")
            for c in final.get("checks", []):
                lines.append(f"- {'✓' if c['ok'] else '✕'} {c['check'].get('note') or c['check'].get('expr') or c['check']}"
                             f" · {c['detail']}")
            for x in final.get("rubric", []):
                lines.append(f"- {_mark(x)} {x['question']}" + (f" · {x['reason']}" if x.get("reason") else ""))
    text = "\n".join(lines) + "\n"
    (run_dir / "report.md").write_text(text, encoding="utf-8")
    return text


def _mark(x: dict) -> str:
    return {"yes": "✓", "no": "✕"}.get(x.get("verdict"), "?")


def cmd_report(args) -> None:
    print(_write_report(_run_dir(args.run)))


def cmd_compare(args) -> None:
    def load(name):
        data = json.loads((_run_dir(name) / "results.json").read_text(encoding="utf-8"))
        by: dict[str, list[str]] = {}
        for r in data["results"]:
            by.setdefault(r["scenario_id"], []).append(verdict(r))
        return data, by
    (a, va), (b, vb) = load(args.a), load(args.b)
    side = lambda d: f"{d['label']} ({d.get('model')}, {d['code']}, prompt {d['prompt_version']})"  # noqa: E731
    print(f"{side(a)} → {side(b)}\n")
    order = {"REGRESSED": 0, "fixed": 1, "new": 2, "same": 3}
    rows = []
    for sid in sorted(set(va) | set(vb)):
        before, after = va.get(sid, []), vb.get(sid, [])
        was, now = bool(before) and "fail" not in before, bool(after) and "fail" not in after
        change = "REGRESSED" if was and not now else "fixed" if before and not was and now else \
            "new" if not before else "same"
        rows.append((change, sid, ",".join(before) or "–", ",".join(after) or "–"))
    for change, sid, before, after in sorted(rows, key=lambda r: order[r[0]]):
        print(f"  {change:9} {sid:42} {before:>14} → {after}")
    sa, sb = summarize(a["results"]), summarize(b["results"])
    print()
    for k in sa:
        print(f"  {k:22} {sa[k]!s:>12} → {sb[k]}")


def main(argv: list[str]) -> int:
    if argv[:1] == ["worker"]:
        return worker_main(argv[1:])
    parser = argparse.ArgumentParser(prog="python -m jobtracker eval suite", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list")
    p.add_argument("--flow")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("run")
    p.add_argument("--label", required=True)
    p.add_argument("--model", default="")
    p.add_argument("--provider", choices=["openai", "claude"], default="openai")
    p.add_argument("--only")
    p.add_argument("--flow")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--parallel", type=int, default=4)
    p.add_argument("--yes", action="store_true")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("grade")
    p.add_argument("run")
    p.add_argument("--judge-model", default="")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(fn=cmd_grade)
    p = sub.add_parser("report")
    p.add_argument("run")
    p.set_defaults(fn=cmd_report)
    p = sub.add_parser("compare")
    p.add_argument("a")
    p.add_argument("b")
    p.set_defaults(fn=cmd_compare)
    args = parser.parse_args(argv)
    args.fn(args)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
