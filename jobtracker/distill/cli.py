"""python -m jobtracker distill <command>   (see distill/README.md)

  status                         runs so far, their status and spend; the budget caps
  estimate [--plan pilot|standard]   what a data-generation + training run should cost, step by step (sends nothing)
  bench --url URL --model NAME [--seed-only] [--speed-only] [--judge] [--short-prompt] [--plain]
                                 Phase 1: speed and zero-shot quality of a student served by llama-server at URL
  teacher [--models SPEC,SPEC] [--seed-only] [--no-judge] [--smoke]
                                 Phase 2: the teacher bake-off (paid: needs max_usd_claude in distill/budget.toml);
                                 SPEC = provider:model[:effort], e.g. anthropic:claude-sonnet-5-5:medium; --smoke
                                 sends one tiny call per teacher to check they answer
  gen [--pilot N] [--personas-per-family N] [--stop-after postings|cases] [--cap USD] [--batch]
                                 Phase 3: the synthetic dataset from real job-board postings (paid: see gen.py);
                                 --pilot N labels only N drafting cases; --batch labels through the Message
                                 Batches API (half price, hours); resumable, run it again to continue
  watch [RUN_ID] [--every SECONDS]   wait for a run (default: the running one) to end, then push a notification
  tag [--type T] [--n N]         new tag sets of the teacher's labels in the monitor's Tag tab (free): T is
                                 variant-review (80) or placement-review (20); both by default.
                                 --retire RUN_ID takes a set off the tab (its tags are kept)
  pretag RUN_ID                  pre-tag the easy cases of a tag run ok (easy traps with no draft)
  relabel --repeats [--dry-run]  label again the "no draft" labels a repeated word wrongly emptied (batch, cap $2)
                                 --run RUN_ID: the examples of an earlier relabel run
  trial SPEC TAG_RUN [--cap N]   another teacher (e.g. deepseek:deepseek-flash:high) labels the cases of a tag set;
                                 its labels become a new tag set (identical labels keep the owner's tag)
  judge TAG_RUN [--cap N]        a judge tags the labels of a tag set as the owner would (cap $2), then compares
                                 with the owner's tags. --spec SPEC: another judge than Opus (e.g.
                                 deepseek:deepseek-v4-pro:high); --owner-tagged: only the labels the owner tagged;
                                 --limit N; --drafts-only: only labels with a draft; labels an earlier run
                                 of the same judge already judged are skipped (--again: judge them anyway);
                                 --compare JUDGE_RUN TAG_RUN redoes the compare
  label-all SPEC [--cap N] [--resume RUN_ID]
                                 another teacher labels every drafting case into a run of its own (cap $5);
                                 --resume continues a stopped one
  export LABEL_RUN               the student's training files from a label run: drafts the judge passed, "no draft"
                                 labels (subsampled to 45%), owner tags override (see export.py);
                                 --tag-set [--n 50]: a tag set of random training examples instead
  train [--gpu L4] [--epochs N] [--lr X] [--rank N] [--cap USD]
                                 Phase 4: a LoRA adapter trained on Modal from the export (needs MODAL_TOKEN_ID/
                                 MODAL_TOKEN_SECRET and max_usd_gpu); output in distill/adapters/<run id>
  grade RUN_ID [--spec SPEC]     grade the drafts of a bench/teacher run with a judge (default astra via Codex);
                                 resumable after a quota stop
  efficiency [--json]            where the money went: in the training data, exploration, or wasted (unusable,
                                 redone, lost); labels made vs kept
  import PATH                    merge the runs of another distill.db (e.g. made from a laptop) into this one
"""
from __future__ import annotations

import json
from pathlib import Path

from ..services import usage
from . import store
from .budget import load_caps


def _arg(argv: list[str], name: str, default: str | None = None) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def status() -> dict:
    conn = store.connect()
    try:
        runs = [dict(r) for r in conn.execute(
            "SELECT r.run_id, r.phase, r.name, r.status, r.started_ns, r.ended_ns,"
            " COALESCE((SELECT SUM(usd) FROM costs c WHERE c.run_id = r.run_id), 0) AS usd"
            " FROM runs r ORDER BY r.started_ns")]
        return {"caps": load_caps().__dict__, "spent_usd": round(store.spent(conn), 4), "runs": runs}
    finally:
        conn.close()


def main(argv: list[str]) -> int:
    """Every AI call a distill command makes is the experiment's spend, not the app's: usage.json marks it so
    (the cost tab keeps it apart from the app's own usage)."""
    with usage.source("distill"):
        return _main(argv)


def _main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "status":
        print(json.dumps(status(), indent=2))
        return 0
    if cmd == "estimate":
        from .estimate import estimate
        print(json.dumps(estimate(_arg(argv, "--plan", "standard")), indent=2))
        return 0
    if cmd == "bench":
        from .bench import run
        url, model = _arg(argv, "--url", "http://127.0.0.1:8090"), _arg(argv, "--model")
        if not model:
            print("bench needs --model <name> (the GGUF the server runs, e.g. Qwen3-1.7B-Q4_K_M)")
            return 2
        sources = ("seed",) if "--seed-only" in argv else ("real", "seed")
        out = run(url, model, sources, judge="--judge" in argv, speed_only="--speed-only" in argv,
                  short_prompt="--short-prompt" in argv, plain="--plain" in argv)
        print(json.dumps(out, indent=2, default=str))
        return 0
    if cmd == "teacher":
        from . import teacher
        specs = tuple(_arg(argv, "--models").split(",")) if _arg(argv, "--models") else teacher.DEFAULT
        if "--smoke" in argv:
            print(json.dumps(teacher.smoke(specs + (teacher.JUDGE,)), indent=2))
            return 0
        sources = ("seed",) if "--seed-only" in argv else ("real", "seed")
        out = teacher.run(specs, sources, judge=None if "--no-judge" in argv else teacher.JUDGE)
        print(json.dumps(out, indent=2, default=str))
        return 0
    if cmd == "gen":
        from .. import config
        from . import gen
        companies = json.loads((config.DISTILL_DIR / "seeds" / "companies.json").read_text(encoding="utf-8"))
        pilot = _arg(argv, "--pilot")
        cap = _arg(argv, "--cap")
        out = gen.run(companies, int(_arg(argv, "--personas-per-family", "5")), int(pilot) if pilot else None,
                      cap_usd=float(cap) if cap else None, stop_after=_arg(argv, "--stop-after", "") or "",
                      mode="batch" if "--batch" in argv else "sync")
        print(json.dumps(out, indent=2, default=str))
        return 0
    if cmd == "tag":
        from . import gen, store
        conn = store.connect()
        if (old := _arg(argv, "--retire")):
            store.retire(conn, old)
            print(f"Set {old} retired: off the Tag tab, its tags kept")
            return 0
        kind, n = _arg(argv, "--type"), _arg(argv, "--n")
        for t in [kind] if kind else list(gen.TAG_DEFAULTS):
            rid = gen.tag_sample(conn, t, int(n) if n else None)
            print(f"New {t} set: {rid} (monitor #/tag/{rid})")
        return 0
    if cmd == "relabel":
        from . import gen, store
        conn = store.connect()
        if (again := _arg(argv, "--run")):   # the examples of an earlier relabel run, after another fix
            row = conn.execute("SELECT config_json FROM runs WHERE run_id = ?", (again,)).fetchone()
            ids = json.loads(row[0]).get("examples", []) if row else []
        else:
            ids = gen.repeat_victims(conn) if "--repeats" in argv else [a for a in argv[1:] if ":draft:" in a]
        conn.close()
        if not ids or "--dry-run" in argv:
            print(f"{len(ids)} labels to relabel" + "".join(f"\n  {i}" for i in ids))
            return 0
        cap = _arg(argv, "--cap")
        out = gen.relabel(ids, float(cap) if cap else 2.0, "sync" if "--sync" in argv else "batch")
        print(json.dumps(out, indent=2))
        return 0
    if cmd == "trial" and len(argv) > 2:
        from . import gen
        cap, workers = _arg(argv, "--cap"), _arg(argv, "--workers")
        print(json.dumps(gen.trial(argv[1], argv[2], float(cap) if cap else 1.0, int(workers) if workers else 8),
                         indent=2))
        return 0
    if cmd == "label-all" and len(argv) > 1:
        from . import gen
        cap, workers = _arg(argv, "--cap"), _arg(argv, "--workers")
        print(json.dumps(gen.label_all(argv[1], float(cap) if cap else 5.0, int(workers) if workers else 8,
                                       resume=_arg(argv, "--resume")), indent=2))
        return 0
    if cmd == "grade" and len(argv) > 1:
        from .bench import grade
        print(json.dumps(grade(argv[1], _arg(argv, "--spec", "codex:gpt-6.2-astra:high")), indent=2))
        return 0
    if cmd == "efficiency":
        from . import efficiency
        r = efficiency.run()
        print(json.dumps(r, indent=2) if "--json" in argv else efficiency.markdown(r))
        return 0
    if cmd == "train":
        from . import train
        cfg = {k: t(_arg(argv, f"--{k}")) for k, t in (("epochs", int), ("lr", float), ("rank", int))
               if _arg(argv, f"--{k}")}
        cap = _arg(argv, "--cap")
        print(json.dumps(train.run(_arg(argv, "--gpu", train.GPU), cfg, float(cap) if cap else None), indent=2))
        return 0
    if cmd == "export" and len(argv) > 1:
        from . import export
        if "--tag-set" in argv:
            rid = export.tag_set(argv[1], int(_arg(argv, "--n", "50")))
            print(f"New tag set: {rid} (monitor #/tag/{rid})")
            return 0
        print(json.dumps({k: v for k, v in export.run(argv[1]).items() if k != "system_prompt"}, indent=2))
        return 0
    if cmd == "judge" and len(argv) > 1:
        from . import judge, store
        if (again := _arg(argv, "--compare")):
            jrun, trun = again, argv[argv.index("--compare") + 2]
        else:
            cap, limit = _arg(argv, "--cap"), _arg(argv, "--limit")
            out = judge.run(argv[1], float(cap) if cap else 2.0, limit=int(limit) if limit else None,
                            spec=_arg(argv, "--spec", judge.JUDGE), owner_tagged="--owner-tagged" in argv,
                            drafts_only="--drafts-only" in argv, skip_judged="--again" not in argv)
            print(json.dumps(out, indent=2))
            jrun, trun = out["run_id"], argv[1]
        conn = store.connect()
        print(json.dumps(judge.compare(conn, jrun, trun), indent=2))
        conn.close()
        return 0
    if cmd == "pretag":
        from . import gen, store
        print(f"Pre-tagged {gen.pretag(store.connect(), argv[1])} easy cases of run {argv[1]}")
        return 0
    if cmd == "watch":
        from .notify import watch
        rid = argv[1] if len(argv) > 1 and not argv[1].startswith("--") else None
        watch(rid, float(_arg(argv, "--every", "30")))
        return 0
    if cmd == "import" and len(argv) > 1:
        conn = store.connect()
        try:
            print(json.dumps(store.merge(conn, Path(argv[1])), indent=2))
        finally:
            conn.close()
        return 0
    print(f"Unknown distill command {cmd!r}.\n{__doc__}")
    return 2
