"""Phase 1: how fast and how good each candidate student is, as served on the home server's CPU.

Speed: the production drafting prompt (long instructions + guide) and a short prompt like the one a fine-tuned
student gets, each a few times, cold then warm (llama.cpp reuses the cached prefix). llama-server's own timings
give prompt and generation tokens per second.

Quality (zero-shot, production prompts): the production drafting code with the student in place of the API model
(wording.draft_for: same code checks, same retry), on the real eval cases (evals/local/drafting, never trained on)
and the generic seed cases of other professions (distill/seeds). Placement: the PLACE prompt on the seed CVs.
`--judge` adds the drafting eval's grader (natural / minimal / truthful) through the app's LLM layer: paid, so it
goes through the budget ledger.
"""
from __future__ import annotations

import json
import statistics
import time

from .. import config
from . import journal, notify, store
from .budget import BudgetExceeded, Ledger, load_caps
from .student import PlainRewriter, Student, drafting_with

DATASET = "bench-v1"
REAL_CASES = config.ROOT / "evals" / "local" / "drafting" / "cases.json"


def real_cases_path():
    """The owner's eval cases (never trained on, git-ignored): the repo's evals/local, or on the server, where the
    image has none, distill/local/drafting_cases.json in the distill data folder (survives updates)."""
    for path in (REAL_CASES, config.DISTILL_DIR / "local" / "drafting_cases.json"):
        if path.exists():
            return path
    return None
SHORT_INSTRUCTIONS = ("Rewrite the CV achievement so it contains the target keyword, changing as little as possible "
                      "and only if it is true. Return JSON drafts with evidence (exact words of the original the "
                      "keyword names), lead, text, edit (swap|restructure) and swaps. Return no drafts if untrue.")


def load_cases(sources: tuple[str, ...] = ("real", "seed")) -> list[dict]:
    cases = []
    if "real" in sources and (path := real_cases_path()):
        cases += [{**c, "source": "real", "role": c.get("role", "owner")} for c in json.loads(path.read_text())]
    if "seed" in sources:
        cases += [{**c, "source": "seed"} for c in
                  json.loads((config.DISTILL_DIR / "seeds" / "drafting.json").read_text(encoding="utf-8"))]
    return cases


def load_placement() -> list[dict]:
    return json.loads((config.DISTILL_DIR / "seeds" / "placement.json").read_text(encoding="utf-8"))


def _median(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 1) if values else None


def _p95(values):
    values = sorted(v for v in values if v is not None)
    return round(values[min(len(values) - 1, int(0.95 * (len(values) - 1) + 0.5))], 1) if values else None


def speed(student: Student, repeats: int = 3) -> dict:
    """Tokens per second for the long production prompt and a short fine-tuned-style prompt."""
    from jobtracker import guides
    from jobtracker.services import wording
    from jobtracker.services.master_cv import Bullet
    case = load_cases(("seed",))[0]
    if isinstance(student, PlainRewriter):
        student.case = case
    bullet = Bullet(text=case["text"], lead=case.get("lead", ""))
    user = wording._prompt(bullet, case["keywords"], "")
    out = {}
    for label, instructions in (("long", wording.INSTRUCTIONS.format(count=2) + guides.read("bullets")),
                                ("short", SHORT_INSTRUCTIONS)):
        student.calls.clear()
        for i in range(repeats):
            student.cache = i > 0   # the first call is really cold: no cached prefix from an earlier run
            student.structured(instructions, user + ("" if i == 0 else f"\n(run {i})"), wording._Drafts)
        calls = list(student.calls)
        out[label] = {"prompt_tokens": calls[0]["prompt_n"], "gen_tokens": _median([c["gen_n"] for c in calls]),
                      "prompt_tps_cold": calls[0]["prompt_tps"], "gen_tps": _median([c["gen_tps"] for c in calls]),
                      "wall_ms_cold": round(calls[0]["wall_ms"]), "wall_ms_warm": _median([c["wall_ms"] for c in calls[1:]])}
    student.calls.clear()
    student.cache = True
    return out


def _drafting_checks(case: dict, result: dict) -> dict:
    kept = len(result["drafts"])
    ok = (kept == 0) if case["expect"] == "none" else (kept > 0)
    return {"expect": case["expect"], "kept": kept, "rejected": len(result["rejected"]), "correct": ok,
            "reasons": [r["reason"] for r in result["rejected"]]}


def quality(student: Student, conn, ledger: Ledger, cases: list[dict], judge: bool = False,
            progress=print, raw_instructions: str = "") -> tuple[dict, list[dict]]:
    from jobtracker.services import wording
    from jobtracker.services.bullet_builder import PLACE, _Slots
    from jobtracker.services.master_cv import Bullet
    store.add_examples(conn, [{"example_id": f"{DATASET}:draft:{c['source']}:{c['id']}", "dataset_version": DATASET,
                               "task": "draft", "split": "test", "role_family": c.get("role", ""),
                               "difficulty": c.get("difficulty", ""), "source": c["source"],
                               "input": {k: c[k] for k in ("lead", "text", "keywords") if k in c},
                               "target": {"expect": c["expect"]}} for c in cases])
    rows, samples = [], []
    for n, case in enumerate(cases, 1):
        student.calls.clear()
        if isinstance(student, PlainRewriter):
            student.case = case
        start = time.perf_counter()
        try:
            with drafting_with(student):
                result = wording.draft_for(Bullet(text=case["text"], lead=case.get("lead", "")), case["keywords"], 2,
                                           raw_instructions=raw_instructions)
            error = None
        except BudgetExceeded:   # the cap stops the run; it is not the model's mistake
            raise
        except Exception as e:  # a model that can't follow the schema at all is a result, not a crash
            result, error = {"original": case["text"], "drafts": [], "rejected": []}, f"{type(e).__name__}: {e}"
        wall = (time.perf_counter() - start) * 1000
        checks = {**_drafting_checks(case, result), "error": error, "calls": len(student.calls),
                  "prompt_tokens": sum(c["prompt_n"] or 0 for c in student.calls),
                  "gen_tokens": sum(c["gen_n"] or 0 for c in student.calls)}
        grades = {}
        if judge and result["drafts"]:
            grades = _judge(ledger, result["original"], case["keywords"], result["drafts"], judge)
        example_id = f"{DATASET}:draft:{case['source']}:{case['id']}"
        store.add_prediction(conn, ledger.run_id, example_id, {"drafts": result["drafts"], "rejected": result["rejected"]},
                             checks, grades, wall)
        rows.append({"source": case["source"], "expect": case["expect"], "wall_ms": wall, **checks,
                     "natural": grades.get("natural"), "truthful": grades.get("truthful")})
        samples.append({"case": case["id"], "source": case["source"], "keywords": case["keywords"],
                        "original": result["original"], "drafts": [f"{d['lead']} {d['text']}".strip()
                                                                   for d in result["drafts"]],
                        "checks": checks, "grades": grades})
        store.log_metrics(conn, ledger.run_id, n, {"bench/draft_wall_ms": wall,
                                                   "bench/draft_correct": float(checks["correct"])})
        progress(f"  [{n}/{len(cases)}] {case['id']}: {'ok' if checks['correct'] else 'WRONG'}"
                 f" ({checks['kept']} kept, {wall / 1000:.1f} s){' ' + error if error else ''}")

    # placement
    place_rows = []
    for case in load_placement():
        listing = "\n".join(f"[{a['id']}] ({a['owner']}) {a['text']}" for a in case["achievements"])
        student.calls.clear()
        start = time.perf_counter()
        try:
            out = student.structured(PLACE, f"KEYWORDS: {', '.join(case['keywords'])}\n\nACHIEVEMENTS:\n{listing}",
                                     _Slots)
            got = {s.keyword.strip().lower(): s.bullet_id for s in out.slots}
        except BudgetExceeded:
            raise
        except Exception:
            got = {}
        wall = (time.perf_counter() - start) * 1000
        for k, want in case["expected"].items():
            place_rows.append({"want": want, "got": got.get(k.lower(), None), "wall_ms": wall})
        example_id = f"{DATASET}:place:seed:{case['id']}"
        store.add_examples(conn, [{"example_id": example_id, "dataset_version": DATASET, "task": "place",
                                   "split": "test", "role_family": case["role"], "source": "seed",
                                   "input": {"keywords": case["keywords"], "achievements": case["achievements"]},
                                   "target": case["expected"]}])
        store.add_prediction(conn, ledger.run_id, example_id, {"slots": got},
                             {"correct": sum(got.get(k.lower()) == v for k, v in case["expected"].items()),
                              "of": len(case["expected"])}, {}, wall)
    return summarize(rows, place_rows), samples


def _judge(ledger: Ledger, original: str, keywords: list[str], drafts: list[dict], judge=True) -> dict:
    """`judge` True: the app's own LLM grades; a model object (teacher.Teacher): that model grades."""
    from jobtracker.evals.drafting import _grade
    from jobtracker.services import llm, usage
    ledger.check("api", 0.05)
    saved = llm.structured
    if hasattr(judge, "structured"):
        llm.structured = judge.structured
    try:
        with usage.tally() as spent:
            grades = _grade(original, keywords, drafts)
    finally:
        llm.structured = saved
    ledger.record_usage(spent)
    if not grades:
        return {}
    return {"natural": statistics.mean(g.natural for g in grades), "minimal": statistics.mean(g.minimal for g in grades),
            "truthful": statistics.mean(float(g.truthful) for g in grades), "notes": [g.note for g in grades]}


def summarize(rows: list[dict], place_rows: list[dict]) -> dict:
    def group(rs):
        if not rs:
            return {}
        expect_draft = [r for r in rs if r["expect"] == "draft"]
        expect_none = [r for r in rs if r["expect"] == "none"]
        natural = [r["natural"] for r in rs if r.get("natural") is not None]
        truthful = [r["truthful"] for r in rs if r.get("truthful") is not None]
        return {"cases": len(rs), "accuracy": round(sum(r["correct"] for r in rs) / len(rs), 3),
                "found_when_expected": round(sum(r["correct"] for r in expect_draft) / len(expect_draft), 3)
                if expect_draft else None,
                "empty_on_traps": round(sum(r["correct"] for r in expect_none) / len(expect_none), 3)
                if expect_none else None,
                "schema_errors": sum(1 for r in rs if r["error"]),
                "wall_s_p50": round((_median([r["wall_ms"] for r in rs]) or 0) / 1000, 1),
                "wall_s_p95": round((_p95([r["wall_ms"] for r in rs]) or 0) / 1000, 1),
                "natural": round(statistics.mean(natural), 2) if natural else None,
                "truthful": round(statistics.mean(truthful), 2) if truthful else None}

    slots = [r for r in place_rows if r["want"]]
    gaps = [r for r in place_rows if not r["want"]]
    return {"drafting": {"all": group(rows), "real": group([r for r in rows if r["source"] == "real"]),
                         "seed": group([r for r in rows if r["source"] == "seed"])},
            "placement": {"keywords": len(place_rows),
                          "slot_accuracy": round(sum(r["got"] == r["want"] for r in slots) / len(slots), 3)
                          if slots else None,
                          "gap_accuracy": round(sum(r["got"] in ("", None) for r in gaps) / len(gaps), 3)
                          if gaps else None,
                          "wall_s_p50": round((_median([r["wall_ms"] for r in place_rows]) or 0) / 1000, 1)}}


def run(url: str, model: str, sources: tuple[str, ...] = ("real", "seed"), judge: bool = False, threads: int = 0,
        speed_only: bool = False, progress=print, short_prompt: bool = False, plain: bool = False) -> dict:
    """short_prompt: draft with the fine-tuned student's prompt (export.SYSTEM, no guide) instead of production's.
    plain: the model is a public plain-text rewriter (student.PlainRewriter), prompted in its own format."""
    from .student import SYSTEM
    raw = SYSTEM if short_prompt else ""
    student = PlainRewriter(url=url, name=model) if plain else Student(url=url, name=model)
    conn = store.connect()
    cfg = {"model": model, "url": url, "sources": list(sources), "judge": judge, "threads": threads,
           "short_prompt": short_prompt, "plain": plain,
           "server": "home server CPU (i5-7200U, llama.cpp)", "dataset": DATASET}
    ledger = Ledger.start(conn, "bench", model, cfg, load_caps(), DATASET)
    shown = progress

    def progress(msg: str) -> None:   # the log, and the run's live line in the monitor
        shown(msg)
        store.progress(conn, ledger.run_id, f"{model} · {msg.strip()}")
    try:
        progress(f"Run {ledger.run_id}: speed…")
        sp = speed(student)
        store.log_metrics(conn, ledger.run_id, 0, {
            "bench/long_prompt_tps": sp["long"]["prompt_tps_cold"], "bench/gen_tps": sp["short"]["gen_tps"],
            "bench/long_wall_s": sp["long"]["wall_ms_cold"] / 1000,
            "bench/short_wall_s": sp["short"]["wall_ms_cold"] / 1000})
        summary, samples = ({}, []) if speed_only else quality(student, conn, ledger, load_cases(sources), judge, progress,
                                                                    raw)
        metrics = {"speed": sp, **summary, "cost_usd": round(ledger.spent(), 4)}
        flat = {f"bench/{k}": v for k, v in (summary.get("drafting", {}).get("all", {}) | {}).items()
                if isinstance(v, int | float) and v is not None}
        if flat:
            store.log_metrics(conn, ledger.run_id, 10_000, flat)
        report = _report(ledger.run_id, model, metrics)
        journal.write_report(ledger.run_id, cfg, metrics, report, samples)
        d = summary.get("drafting", {}).get("all", {})
        journal.append(ledger.run_id, f"Student benchmark: {model}",
                       "Phase 1 zero-shot benchmark on the home server CPU.",
                       f"long prompt {sp['long']['wall_ms_cold'] / 1000:.1f} s cold;"
                       f" generation {sp['short']['gen_tps']} tok/s;"
                       + (f" drafting accuracy {d.get('accuracy')} (traps {d.get('empty_on_traps')}),"
                          f" p95 {d.get('wall_s_p95')} s/bullet" if d else " speed only"),
                       ledger.spent(), config_hash=store.config_hash(cfg), data_version=DATASET)
        store.end_run(conn, ledger.run_id, "done")
        notify.finished(conn, ledger.run_id, f"accuracy {d.get('accuracy')}, traps {d.get('empty_on_traps')},"
                        f" p95 {d.get('wall_s_p95')} s/bullet" if d else "speed only")
        return {"run_id": ledger.run_id, **metrics}
    except BaseException as e:
        store.end_run(conn, ledger.run_id, "error", f"{type(e).__name__}: {e}")
        notify.finished(conn, ledger.run_id)
        raise
    finally:
        conn.close()


def _report(run_id: str, model: str, m: dict) -> str:
    lines = [f"# Student benchmark · {model}", "", f"Run `{run_id}`. Zero-shot, production prompts, home server CPU.",
             "", "## Speed", "", "| Prompt | Prompt tokens | Prompt tok/s (cold) | Gen tok/s | Cold call | Warm call |",
             "|---|---|---|---|---|---|"]
    for label, s in m["speed"].items():
        lines.append(f"| {label} | {s['prompt_tokens']} | {s['prompt_tps_cold']:.1f} | {s['gen_tps']} |"
                     f" {s['wall_ms_cold'] / 1000:.1f} s | {(s['wall_ms_warm'] or 0) / 1000:.1f} s |")
    if "drafting" in m:
        lines += ["", "## Drafting (per bullet, production code checks, fact check off)", "",
                  "| Cases | n | Accuracy | Found when expected | Empty on traps | Schema errors | p50 s | p95 s"
                  " | Natural | Truthful |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for k, g in m["drafting"].items():
            if g:
                lines.append(f"| {k} | {g['cases']} | {g['accuracy']} | {g['found_when_expected']} |"
                             f" {g['empty_on_traps']} | {g['schema_errors']} | {g['wall_s_p50']} | {g['wall_s_p95']} |"
                             f" {g['natural']} | {g['truthful']} |")
        p = m["placement"]
        lines += ["", "## Placement (seed CVs)", "", f"Slot accuracy {p['slot_accuracy']}, gap accuracy {p['gap_accuracy']}"
                  f" over {p['keywords']} keywords, {p['wall_s_p50']} s per CV (p50)."]
    lines += ["", f"API cost: ${m['cost_usd']:.4f}. Samples (may quote the owner's CV): `samples.jsonl`, not in git."]
    return "\n".join(lines)


def grade(run_id: str, spec: str, progress=print, judge=None) -> dict:
    """Grade the drafts of a finished bench or teacher run with a judge (e.g. codex:gpt-6.2-astra:high): natural,
    minimal, truthful, as the bake-off did. Resumable: drafts this judge already graded are skipped, so a quota
    stop is continued by running it again. The judge's grades replace the prediction's judge field. Returns the
    drafting summary of the run (accuracy from its own checks, grades from this judge)."""
    from .teacher import Teacher
    conn = store.connect()
    judge = judge or Teacher(spec)
    ledger = Ledger.start(conn, "eval", f"grade · {run_id[:15]} · {spec.split(':')[1]}",
                          {"graded_run": run_id, "judge": spec, "dataset": DATASET}, load_caps(), DATASET)
    graded = failed = 0
    status, note = "done", ""
    try:
        rows = conn.execute("SELECT p.id, p.example_id, p.output_json, p.judge_json, e.input_json FROM predictions p"
                            " JOIN examples e USING (example_id) WHERE p.run_id = ? AND e.task = 'draft' ORDER BY p.id",
                            (run_id,)).fetchall()
        todo = [r for r in rows if json.loads(r[2]).get("drafts") and json.loads(r[3] or "{}").get("judge") != spec]
        progress(f"{len(todo)} of {len(rows)} labels to grade with {spec}")
        streak = 0
        for pid, eid, out, _, inp in todo:
            o, i = json.loads(out), json.loads(inp)
            original = f"{i.get('lead', '')} {i['text']}".strip()
            try:
                g = _judge(ledger, original, i["keywords"], o["drafts"], judge)
                streak = 0
            except BudgetExceeded:
                raise
            except Exception as e:   # a quota hit or a bad answer: left for the next run
                failed += 1
                streak += 1
                progress(f"  {eid}: not graded ({type(e).__name__}: {str(e)[:120]})")
                if streak >= 3:
                    note = "stopped after 3 failures in a row (quota?): run again later"
                    break
                continue
            conn.execute("UPDATE predictions SET judge_json = ? WHERE id = ?", (json.dumps({**g, "judge": spec}), pid))
            conn.commit()
            graded += 1
            progress(f"  [{graded}/{len(todo)}] {eid}: natural {g.get('natural')}, truthful {g.get('truthful')}")
        summary = run_summary(conn, run_id, spec)
        store.log_metrics(conn, ledger.run_id, 0, {f"grade/{k}": v for k, v in summary["all"].items()
                                                   if isinstance(v, int | float) and v is not None})
        note = f"{graded} graded, {failed} failed" + (f"; {note}" if note else "")
    except BaseException as e:
        status, note = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        store.end_run(conn, ledger.run_id, status, note)
        conn.close()
    return {"run_id": ledger.run_id, "graded_run": run_id, "graded": graded, "failed": failed, "note": note,
            **summary}


def run_summary(conn, run_id: str, spec: str | None = None) -> dict:
    """The drafting summary of a run from its stored predictions: accuracy from the checks, grades from `spec`'s
    judge (or whatever judge field is stored)."""
    rows = []
    for eid, checks, jj, ms in conn.execute(
            "SELECT p.example_id, p.checks_json, p.judge_json, p.latency_ms FROM predictions p JOIN examples e"
            " USING (example_id) WHERE p.run_id = ? AND e.task = 'draft'", (run_id,)):
        c, j = json.loads(checks or "{}"), json.loads(jj or "{}")
        if spec and j.get("judge") not in (None, spec):
            j = {}
        rows.append({"source": eid.split(":")[2], "expect": c.get("expect"), "correct": bool(c.get("correct")),
                     "error": c.get("error"), "wall_ms": ms or 0, "natural": j.get("natural"),
                     "truthful": j.get("truthful")})
    d = summarize(rows, [])["drafting"]
    graded = [r for r in rows if r["natural"] is not None]
    return {**d, "graded_total": len(graded)}
