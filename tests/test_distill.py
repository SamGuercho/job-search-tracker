"""Distillation: the budget ledger, the cost estimate, distill.db, the student benchmark's scoring and the monitor's
Distill pages (jobtracker/distill, monitor/distill_queries.py)."""
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from jobtracker import config
from jobtracker.distill import bench, estimate, store
from jobtracker.distill.budget import BudgetExceeded, Caps, Ledger, claude_usd
from jobtracker.distill.student import PlainRewriter, drafting_with
from jobtracker.services import llm, wording
from monitor import app as monitor
from tests.test_core import reset

TMP = Path(tempfile.mkdtemp(prefix="jobtracker-distill-tests-"))


class FakeStudent:
    """Answers like a model that only finds what is literally there: a draft when the original has the evidence
    word, none otherwise."""
    EVIDENCE = {"observability": "Prometheus metrics and Grafana dashboards", "accessibility": "usable with screen readers"}

    def __init__(self):
        self.calls = []

    def structured(self, instructions, text, schema):
        self.calls.append({"prompt_n": 100, "gen_n": 40, "wall_ms": 5.0, "prompt_tps": 50.0, "gen_tps": 10.0})
        if schema is wording._Drafts:
            kw = next((k for k in self.EVIDENCE if k in text), None)
            if not kw:
                return wording._Drafts(drafts=[])
            original = text.split("\n")[0].removeprefix("ORIGINAL: ")
            return wording._Drafts(drafts=[wording._Draft(evidence=self.EVIDENCE[kw], lead="", edit="swap", swaps=[],
                                                          text=original.replace(self.EVIDENCE[kw], kw))])
        from jobtracker.services.bullet_builder import _Slot, _Slots
        return _Slots(slots=[_Slot(keyword="observability", bullet_id="a1", why="dashboards")])


class DistillTests(unittest.TestCase):
    def setUp(self):
        reset()
        self._db = config.DISTILL_DB
        config.DISTILL_DB = TMP / f"{self.id().rsplit('.', 1)[-1]}.db"
        self.conn = store.connect()

    def tearDown(self):
        self.conn.close()
        config.DISTILL_DB = self._db

    def ledger(self, **caps):
        return Ledger.start(self.conn, "gen", "test", {"x": 1}, Caps(**{"max_usd_claude": 1.0, "max_usd_gpu": 2.0,
                                                                         "gpu_usd_per_hour": {"H100": 4.0}, **caps}))

    def test_claude_cost_and_batch_discount(self):
        self.assertAlmostEqual(claude_usd("claude-sonnet-5-5", input_tokens=1_000_000), 2.0)
        self.assertAlmostEqual(claude_usd("claude-sonnet-5-5", output_tokens=1_000_000, batch=True), 5.0)
        self.assertAlmostEqual(claude_usd("claude-opus-5-5", cached_tokens=1_000_000), 0.2)
        with self.assertRaises(ValueError):
            claude_usd("claude-unknown-9")

    def test_ledger_refuses_over_the_cap(self):
        ledger = self.ledger()
        ledger.check("api", 0.9)
        ledger.record_claude("claude-sonnet-5-5", input_tokens=400_000)   # $0.80
        self.assertAlmostEqual(ledger.spent("api"), 0.8)
        with self.assertRaises(BudgetExceeded):
            ledger.check("api", 0.25)
        ledger.check("gpu", 1.9)
        self.assertAlmostEqual(ledger.record_gpu("H100", 1800), 2.0)
        with self.assertRaises(BudgetExceeded):
            ledger.check("gpu", 0.01)
        with self.assertRaises(ValueError):
            ledger.record_gpu("TPU", 10)

    def test_zero_caps_block_every_paid_step(self):
        ledger = self.ledger(max_usd_claude=0.0)
        with self.assertRaises(BudgetExceeded):
            ledger.check("api", 0.001)

    def test_time_cap(self):
        ledger = self.ledger(max_hours=0.0)
        ledger.started_ns -= 10**10
        with self.assertRaises(BudgetExceeded):
            ledger.check("api", 0)

    def test_estimate(self):
        standard, pilot = estimate.estimate("standard"), estimate.estimate("pilot")
        self.assertLess(pilot["total_usd"], standard["total_usd"])
        self.assertAlmostEqual(standard["total_usd"], standard["claude_usd"] + standard["gpu_usd"], places=1)
        self.assertGreater(standard["claude_by_phase"]["gen"], standard["claude_by_phase"]["lexicon"])
        with self.assertRaises(ValueError):
            estimate.estimate("huge")

    def test_annotation_rules(self):
        run_id = store.start_run(self.conn, "eval", "x", {})
        store.add_examples(self.conn, [{"example_id": "e1", "dataset_version": "v", "task": "draft", "split": "test",
                                        "input": {"text": "t"}}])
        store.add_prediction(self.conn, run_id, "e1", {"drafts": []})
        pid = self.conn.execute("SELECT id FROM predictions").fetchone()[0]
        self.assertEqual(store.annotate(self.conn, pid, "bad", ["clumsy"])["verdict"], "bad")
        store.annotate(self.conn, pid, "ok")  # a second verdict replaces the first
        self.assertEqual(self.conn.execute("SELECT COUNT(*), verdict FROM annotations").fetchone()[:], (1, "ok"))
        with self.assertRaises(ValueError):
            store.annotate(self.conn, pid, "maybe")
        with self.assertRaises(ValueError):
            store.annotate(self.conn, pid, "bad", ["ugly"])
        with self.assertRaises(LookupError):
            store.annotate(self.conn, 999, "ok")
        with self.assertRaises(ValueError):
            store.start_run(self.conn, "dance", "x", {})

    def test_merge_another_database(self):
        other_path = TMP / "laptop.db"
        other_path.unlink(missing_ok=True)
        other = store.connect(other_path)
        run_id = store.start_run(other, "bench", "m", {"a": 1})
        store.log_metrics(other, run_id, 1, {"bench/x": 1.0})
        store.log_cost(other, run_id, "bench", "api", 0.5)
        store.add_examples(other, [{"example_id": "e1", "dataset_version": "v", "task": "draft", "split": "test",
                                    "input": {"text": "t"}}])
        store.add_prediction(other, run_id, "e1", {"drafts": []})
        store.annotate(other, other.execute("SELECT id FROM predictions").fetchone()[0], "ok")
        store.end_run(other, run_id)
        other.close()
        mine = store.start_run(self.conn, "eval", "here", {})   # already in the target: untouched
        store.add_examples(self.conn, [{"example_id": "e0", "dataset_version": "v", "task": "draft", "split": "test",
                                        "input": {"text": "t0"}}])
        store.add_prediction(self.conn, mine, "e0", {"drafts": []})   # takes prediction id 1 here
        counts = store.merge(self.conn, other_path)
        self.assertEqual((counts["runs"], counts["metrics"], counts["costs"], counts["predictions"],
                          counts["annotations"]), (1, 1, 1, 1, 1))
        pid = self.conn.execute("SELECT id FROM predictions WHERE run_id = ?", (run_id,)).fetchone()[0]
        self.assertEqual(self.conn.execute("SELECT prediction_id FROM annotations").fetchone()[0], pid)
        self.assertEqual(store.merge(self.conn, other_path)["runs"], 0)   # importing twice adds nothing
        self.assertAlmostEqual(store.spent(self.conn), 0.5)

    def test_watch_notifies_when_the_run_ends(self):
        from jobtracker.distill import notify
        from jobtracker.services import push
        sent, real = [], push.notify_user
        push.notify_user = lambda user, title, body, url="/", tag="": sent.append((user, title, body, url, tag)) or 1
        try:
            run_id = store.start_run(self.conn, "bench", "Qwen3-1.7B", {})
            store.end_run(self.conn, run_id, "error", "KeyboardInterrupt: ")
            self.assertEqual(notify.watch(every=0, progress=lambda m: None), 0)   # nothing running
            self.assertEqual(notify.watch(run_id, every=0, progress=lambda m: None), 1)
        finally:
            push.notify_user = real
        user, title, body, url, tag = sent[0]
        self.assertEqual(user, "")   # the owner
        self.assertIn("error", title)
        self.assertIn("Qwen3-1.7B", title)
        self.assertIn("KeyboardInterrupt", body)
        self.assertEqual((url, tag), ("/", f"distill-{run_id}"))

    def test_drafting_with_swaps_and_restores_the_model(self):
        before = llm.structured, wording.fact_check
        with drafting_with(FakeStudent()):
            self.assertIsNot(llm.structured, before[0])
        self.assertEqual((llm.structured, wording.fact_check), before)

    def test_bench_quality_scores_found_and_traps(self):
        cases = [c for c in bench.load_cases(("seed",)) if c["id"] in ("sre-observability", "fe-a11y", "data-eng-spark-trap")]
        ledger = self.ledger()
        summary, samples = bench.quality(FakeStudent(), self.conn, ledger, cases, progress=lambda *_: None)
        d = summary["drafting"]["all"]
        self.assertEqual((d["cases"], d["accuracy"], d["empty_on_traps"], d["schema_errors"]), (3, 1.0, 1.0, 0))
        self.assertEqual(samples[0]["drafts"][0], "Set up observability for 40 microservices, cutting incident detection"
                                                  " time from 20 to 4 minutes.")
        self.assertGreater(summary["placement"]["keywords"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0], 3 + len(bench.load_placement()))

    def test_teacher_bakeoff_shares_one_cap(self):
        import shutil

        from jobtracker.distill import teacher
        from jobtracker.services import push, usage
        work = TMP / "bakeoff"
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(config.DISTILL_DIR / "seeds", work / "seeds")
        (work / "budget.toml").write_text("[caps]\nmax_usd_claude = 1.0\nmax_usd_gpu = 0.0\nmax_hours = 1.0\n")
        fake, calls = FakeStudent(), []

        def answer(self, instructions, text, schema):   # a teacher that answers like FakeStudent, $0.30 a call
            calls.append(self.model)
            usage._add(usage.UsageEntry(provider="anthropic", model=self.model, input_tokens=100, output_tokens=50,
                                        cost_usd=0.3))
            return fake.structured(instructions, text, schema)

        saved = config.DISTILL_DIR, teacher.Teacher._anthropic, push.notify_user
        config.DISTILL_DIR, teacher.Teacher._anthropic = work, answer
        push.notify_user = lambda *a, **k: 1
        try:
            results = teacher.run(("anthropic:model-a:medium", "anthropic:model-b"), ("seed",), judge=None,
                                  progress=lambda *_: None)
        finally:
            config.DISTILL_DIR, teacher.Teacher._anthropic, push.notify_user = saved
        a, b = results
        # $1 cap, $0.08 reserved per call: the 4th call passes the check (0.90 + 0.08), the 5th is refused
        self.assertIn("BudgetExceeded", a["error"])
        self.assertEqual(calls.count("model-a"), 4)
        self.assertIn("BudgetExceeded", b["error"])        # model-b gets what is left: not enough for one call
        self.assertNotIn("model-b", calls)
        spent = self.conn.execute("SELECT SUM(usd) FROM costs").fetchone()[0]
        self.assertAlmostEqual(spent, 1.2)   # over by one call's excess over the $0.08 reserved
        self.assertIn("| anthropic:model-a:medium | error", teacher.comparison(results))
        with self.assertRaises(ValueError):
            teacher.Teacher("gemini:x")

    def test_generator_end_to_end_resumes_and_splits_by_persona(self):
        import hashlib
        import random as rnd_mod
        import re
        import shutil
        from collections import Counter

        from jobtracker.distill import gen, teacher
        from jobtracker.services import push, wording
        from jobtracker.services.bullet_builder import _Slot, _Slots
        work = TMP / "gen"
        shutil.rmtree(work, ignore_errors=True)
        (work / "data" / gen.DATASET).mkdir(parents=True)
        (work / "budget.toml").write_text("[caps]\nmax_usd_claude = 5.0\nmax_usd_claude_total = 5.0\n")
        fams = ["backend", "technical-support", "technical-writing"]
        postings = [{"id": f"{f}{i}", "company": f"co{i}", "platform": "greenhouse", "sector": "", "family": f,
                     "title": f"{f} role", "location": "", "lines": [f"Experience with {f} thing {j}" for j in range(6)],
                     "text": "x" * 500} for f in fams for i in range(3)]
        saved = (config.DISTILL_DIR, teacher.Teacher._anthropic, gen.embed, push.notify_user)
        config.DISTILL_DIR = work
        gen._save("postings.json", postings)
        calls = Counter()

        def answer(self, instructions, text, schema):
            calls[schema.__name__] += 1
            if schema is gen._Kws:
                return gen._Kws(keywords=[gen._Kw(keyword=f"kw{i}-{text[7:12]}", kind="tool", aliases=[])
                                          for i in range(14)])
            if schema is gen._Screen:
                cands = text.split("KEYWORDS:\n")[1].splitlines()
                return gen._Screen(keywords=[gen._Check(keyword=k, verdict=("supported", "near_miss", "unrelated")[i % 3])
                                             for i, k in enumerate(cands)])
            if schema is gen._Personas:
                n = int(re.search(r"dataset: (\d+)", instructions).group(1))
                return gen._Personas(personas=[gen._Persona(
                    title="t", seniority="mid", company_type="startup",
                    achievements=[f"Did distinct thing number {k} for persona {rnd_mod.random():.6f} carefully"
                                  for k in range(8)]) for _ in range(n)])
            if schema is wording._Drafts:
                kw = text.split("KEYWORDS:")[-1].split("\n")[0].strip().split(",")[0] if "KEYWORDS:" in text else ""
                original = text.split("\n")[0].removeprefix("ORIGINAL: ")
                if "number 1 " in original or not kw:
                    return wording._Drafts(drafts=[])
                return wording._Drafts(drafts=[wording._Draft(evidence="thing", lead="", edit="swap", swaps=[],
                                                              text=original.replace("thing", kw))])
            if schema is wording._Verdicts:
                return wording._Verdicts(verdicts=[wording._Verdict(draft=1, true=True, natural=True, why="ok")])
            return _Slots(slots=[_Slot(keyword="kw0", bullet_id="a1", why="w"), _Slot(keyword="kw1", bullet_id="",
                                                                                     why="gap")])

        def fake_embed(texts, ledger=None):
            out = []
            for t in texts:
                r = rnd_mod.Random(hashlib.md5(t.encode()).hexdigest())
                out.append([r.gauss(0, 1) for _ in range(16)])
            return out

        teacher.Teacher._anthropic, gen.embed = answer, fake_embed
        push.notify_user = lambda *a, **k: 1
        try:
            first = gen.run([], personas_per_family=2, label_limit=None, place_per_persona=1, progress=lambda *_: None)
            again = gen.run([], personas_per_family=2, label_limit=None, place_per_persona=1, progress=lambda *_: None)
        finally:
            config.DISTILL_DIR, teacher.Teacher._anthropic, gen.embed, push.notify_user = saved
        self.assertEqual(first["status"], "done")
        self.assertEqual(first["personas"], 6)
        self.assertGreater(first["draft_examples"], 0)
        self.assertEqual(first["place_examples"], 6)
        self.assertEqual(again["draft_examples"], first["draft_examples"])   # resumed: nothing paid twice
        self.assertEqual(calls["_Personas"], 3)
        self.assertEqual(calls["_Screen"], 48)                              # once per achievement, not again
        self.assertTrue({"close", "near"} <= set(first["bands"]))
        rows = self.conn.execute("SELECT split, role_family, tags_json FROM examples WHERE dataset_version = ?",
                                 (gen.DATASET,)).fetchall()
        by_persona = {}
        for split, family, tags in rows:
            persona = next(t for t in json.loads(tags) if t.startswith("persona:"))
            by_persona.setdefault(persona, set()).add(split)
            if family == "technical-writing":
                self.assertEqual(split, "test-unseen")
        self.assertTrue(all(len(s) == 1 for s in by_persona.values()))   # one persona, one split
        self.assertIn("gate", first)

    def test_batch_replay_matches_direct_calls_and_resumes(self):
        import shutil

        from jobtracker.distill import batch, gen
        from jobtracker.services import wording
        student = FakeStudent()

        def answer(instructions, text, schema):   # FakeStudent's drafts, and a fact check that passes them
            if schema is wording._Verdicts:
                n = text.count("DRAFT ")
                return wording._Verdicts(verdicts=[wording._Verdict(draft=i, true=True, natural=True, why="ok")
                                                   for i in range(1, n + 1)])
            return student.structured(instructions, text, schema)

        class FakeBatches:
            def __init__(self):
                self.batches, self.sent = {}, 0

            def submit(self, requests):
                self.sent += len(requests)
                bid = f"b{len(self.batches)}"
                self.batches[bid] = requests
                return bid

            def ended(self, bid):
                return True, {}

            def results(self, bid):
                for k, (instructions, text, schema) in self.batches[bid].items():
                    out = answer(instructions, text, schema)
                    yield k, out.model_dump_json(), {"input_tokens": 1000, "output_tokens": 200, "cached_tokens": 0,
                                                     "cache_write_tokens": 0}, "claude-sonnet-5-5"

        cases = [{"id": c["id"], "text": c["text"], "keywords": c["keywords"], "split": "train", "family": "x",
                  "band": "close", "persona": "p0", "similarity": 0.5}
                 for c in bench.load_cases(("seed",)) if c["id"] in ("sre-observability", "fe-a11y", "data-eng-spark-trap")]
        direct = [gen._label(c, answer) for c in cases]
        work = TMP / "batch"
        shutil.rmtree(work, ignore_errors=True)
        service, ledger, lines = FakeBatches(), self.ledger(), []
        cache = batch.Cache(work / "cache.jsonl")
        done = batch.rounds(cases, gen._label, service, cache, ledger, work / "flight.json", lines.append, "labels",
                            poll_s=0)
        self.assertEqual([row for _, row in done], direct)                 # same labels as calling the model directly
        self.assertEqual(len(service.batches), 2)                          # round 1 drafts, round 2 fact checks
        self.assertEqual(service.sent, 3 + 2)                              # 3 drafts, 2 fact checks (the trap has none)
        per_call = 1000 * 2.00 / 1e6 + 200 * 10.00 / 1e6
        self.assertAlmostEqual(ledger.spent(), 5 * per_call / 2)           # half price
        again = batch.rounds(cases, gen._label, service, batch.Cache(work / "cache.jsonl"), ledger,
                             work / "flight.json", lines.append, "labels", poll_s=0)
        self.assertEqual(len(again), 3)
        self.assertEqual(service.sent, 5)                                  # resumed from the cache: nothing sent

    def test_seed_cases_are_well_formed(self):
        cases = bench.load_cases(("seed",))
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        self.assertGreaterEqual(len({c["role"] for c in cases}), 15)   # many professions, not the owner's
        for c in cases:
            self.assertIn(c["expect"], ("draft", "none"))
            self.assertTrue(c["keywords"])
        for p in bench.load_placement():
            ids = {a["id"] for a in p["achievements"]} | {""}
            self.assertEqual(set(p["expected"]), set(p["keywords"]))
            self.assertTrue(set(p["expected"].values()) <= ids)


    def test_tag_sample_queues_teacher_labels_for_the_tagger(self):
        from jobtracker.distill import gen
        work = TMP / "tag"
        (work / "data" / gen.DATASET).mkdir(parents=True, exist_ok=True)
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        try:
            cases = [{"id": f"p{i}:0:kw{i}", "band": band} for i, band in enumerate(["close"] * 6 + ["near"] * 3 + ["far"] * 2)]
            gen._save(gen.CASES, cases)
            rows = [{"example_id": f"{gen.DATASET}:draft:{c['id']}", "dataset_version": gen.DATASET, "task": "draft",
                     "split": "train", "tags": [c["band"], "draft", "swap", "persona:p"], "input": {"text": "t", "keywords": ["Kafka"]},
                     "target": {"drafts": [{"lead": "", "text": "Ran Kafka", "edit": "swap", "evidence": "t", "swaps": []}]},
                     "checks": {"rejected": [{"text": "r", "reason": "x"}]}}
                    for c in cases]
            rows.append({"example_id": f"{gen.DATASET}:draft:old", "dataset_version": gen.DATASET, "task": "draft",
                         "split": "train", "tags": ["close", "none"], "input": {}, "target": {"drafts": []}, "checks": {}})
            rows += [{"example_id": f"{gen.DATASET}:place2:p{i}:0", "dataset_version": gen.DATASET, "task": "place",
                      "split": "train", "tags": [], "input": {"achievements": [{"id": "a1", "text": "x"}]},
                      "target": {"slots": {"k": "a1"}, "why": {"k": "w"}}} for i in range(3)]
            store.add_examples(self.conn, rows)
            variants = gen.tag_sample(self.conn, "variant-review", 5)
            places = gen.tag_sample(self.conn, "placement-review", 2)
        finally:
            config.DISTILL_DIR = saved
        preds = lambda rid: self.conn.execute("SELECT example_id, output_json, checks_json FROM predictions"  # noqa: E731
                                              " WHERE run_id = ?", (rid,)).fetchall()
        v, p = preds(variants), preds(places)
        self.assertTrue(all(":draft:" in x[0] for x in v) and len(v) >= 3)   # one kind of task per set
        self.assertNotIn(f"{gen.DATASET}:draft:old", [x[0] for x in v])        # only labels of the current cases
        self.assertEqual(len(p), 2)
        self.assertTrue(all(":place2:" in x[0] for x in p))
        draft = json.loads(v[0][1])
        self.assertEqual(draft["rejected"][0]["reason"], "x")                  # the teacher's rejected tries
        self.assertIn("spans", draft["drafts"][0])                             # where the keywords are written
        self.assertEqual(json.loads(v[0][2])["task_type"], "variant-review")
        cfg = json.loads(self.conn.execute("SELECT config_json FROM runs WHERE run_id = ?", (places,)).fetchone()[0])
        self.assertEqual(cfg["task_type"], "placement-review")
        store.retire(self.conn, places)
        self.assertEqual(self.conn.execute("SELECT status FROM runs WHERE run_id = ?", (places,)).fetchone()[0], "retired")
        with self.assertRaises(ValueError):
            gen.tag_sample(self.conn, "nonsense")

    def test_relabel_redoes_labels_a_repeated_word_emptied_and_refreshes_the_tag_set(self):
        from jobtracker.distill import gen
        work = TMP / "relabel"
        (work / "data" / gen.DATASET).mkdir(parents=True, exist_ok=True)
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        saved_labels = gen.stage_labels
        try:
            cases = [{"id": f"c{i}", "band": "close"} for i in range(4)]
            gen._save(gen.CASES, cases)
            rej = lambda w: {"rejected": [{"text": "t", "reason": f"repeats '{w}': the keyword is bolted on"}]}  # noqa: E731
            spec = [("clinical data analysis", [], rej("data")),        # a non-head word: the old check's victim
                    ("demand forecasting", [], rej("forecasting")),      # the head word: rightly rejected
                    ("clinical data analysis", [{"lead": "", "text": "d", "edit": "swap", "evidence": "", "swaps": []}],
                     rej("data")),                                       # has a draft: nothing to redo
                    ("SQL", [], {"rejected": [{"text": "t", "reason": "not true here"}]})]
            store.add_examples(self.conn, [
                {"example_id": f"{gen.DATASET}:draft:c{i}", "dataset_version": gen.DATASET, "task": "draft",
                 "split": "train", "tags": ["close", "none"], "input": {"text": "orig", "keywords": [k]},
                 "target": {"drafts": d}, "checks": c} for i, (k, d, c) in enumerate(spec)])
            victims = gen.repeat_victims(self.conn)
            self.assertEqual(victims, [f"{gen.DATASET}:draft:c0"])
            rid = store.start_run(self.conn, "gen", "tag", {"task_type": "variant-review"})
            store.add_prediction(self.conn, rid, victims[0], {"drafts": [], "rejected": []}, {"teacher_label": True})
            pid = self.conn.execute("SELECT id FROM predictions WHERE run_id = ?", (rid,)).fetchone()[0]
            store.annotate(self.conn, pid, "bad", ["nothing_found"], note="should have found one")

            def fake_labels(todo, ledger, limit, mode, **kw):   # the teacher, with the fixed check: a draft now
                self.assertEqual([c["id"] for c in todo], ["c0"])
                store.add_examples(ledger.conn, [{
                    "example_id": f"{gen.DATASET}:draft:c0", "dataset_version": gen.DATASET, "task": "draft",
                    "split": "train", "tags": ["close", "draft", "restructure"],
                    "input": {"text": "orig", "keywords": ["clinical data analysis"]},
                    "target": {"drafts": [{"lead": "", "text": "Ran clinical data analysis of the registry data.",
                                           "edit": "restructure", "evidence": "orig", "swaps": []}]},
                    "checks": {"rejected": []}}])
                return 1
            gen.stage_labels = fake_labels
            out = gen.relabel(victims, mode="sync")
        finally:
            config.DISTILL_DIR, gen.stage_labels = saved, saved_labels
        self.assertEqual((out["status"], out["relabeled"], out["changed"], out["tags_cleared"]), ("done", 1, 1, 1))
        shown = json.loads(self.conn.execute("SELECT output_json FROM predictions WHERE id = ?", (pid,)).fetchone()[0])
        self.assertEqual(shown["drafts"][0]["covers"], ["clinical data analysis"])   # the tagger shows the new label
        self.assertIsNone(self.conn.execute("SELECT 1 FROM annotations WHERE prediction_id = ?", (pid,)).fetchone())

    def test_deepseek_teacher_puts_the_schema_in_the_prompt_retries_a_miss_and_counts_the_cost(self):
        from types import SimpleNamespace as NS

        from jobtracker.distill import teacher as tmod
        from jobtracker.services import usage, wording
        answers = ["", '{"drafts": []}']          # a blank answer first (the API may send one), then a valid one
        sent = []

        def create(**kw):
            sent.append(kw)
            u = NS(prompt_tokens=1000, prompt_cache_hit_tokens=800, prompt_cache_miss_tokens=200, completion_tokens=300)
            return NS(choices=[NS(message=NS(content=answers.pop(0)))], usage=u)
        saved = tmod._ds_client
        tmod._ds_client = NS(chat=NS(completions=NS(create=create)))
        try:
            with usage.tally() as spent:
                out = tmod.Teacher("deepseek:deepseek-flash:high").structured("Draft.", "ORIGINAL: x", wording._Drafts)
        finally:
            tmod._ds_client = saved
        self.assertEqual(out.drafts, [])
        self.assertEqual(len(sent), 2)
        self.assertIn('"drafts"', sent[0]["messages"][0]["content"])          # the schema is in the instructions
        self.assertEqual(sent[0]["response_format"], {"type": "json_object"})
        self.assertEqual(sent[0]["reasoning_effort"], "high")
        self.assertIn("blank answer", sent[1]["messages"][-1]["content"])     # the retry says what was wrong
        self.assertAlmostEqual(sum(e.cost_usd for e in spent), 2 * (200 * 0.30 + 800 * 0.006 + 300 * 1.20) / 1e6)

    def test_trial_labels_a_tagged_set_with_another_teacher_and_keeps_tags_on_identical_labels(self):
        from jobtracker.distill import gen
        work = TMP / "trial"
        (work / "data" / gen.DATASET).mkdir(parents=True, exist_ok=True)
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        saved_make = gen._make
        try:
            cases = [{"id": f"c{i}", "text": f"orig {i}", "keywords": ["kw"], "split": "train", "family": "x",
                      "band": band, "persona": "p0", "similarity": 0.5}
                     for i, band in enumerate(["close", "close", "far"])]
            gen._save(gen.CASES, cases)
            store.add_examples(self.conn, [
                {"example_id": f"{gen.DATASET}:draft:{c['id']}", "dataset_version": gen.DATASET, "task": "draft",
                 "split": "train", "tags": [c["band"], "x"], "input": {"text": c["text"], "keywords": c["keywords"]},
                 "target": {"drafts": []}, "checks": {}} for c in cases])
            tag_run = store.start_run(self.conn, "gen", "tag", {"task_type": "variant-review"})
            before = [{"drafts": [{"text": "Same draft"}]}, {"drafts": [{"text": "Old draft"}]}, {"drafts": []}]
            for c, out in zip(cases, before, strict=True):
                store.add_prediction(self.conn, tag_run, f"{gen.DATASET}:draft:{c['id']}", out)
            pids = [r[0] for r in self.conn.execute("SELECT id FROM predictions WHERE run_id = ? ORDER BY id",
                                                    (tag_run,))]
            store.annotate(self.conn, pids[0], "ok", note="fine")
            store.annotate(self.conn, pids[1], "bad", ["clumsy"])

            new = {"c0": ["Same  draft"], "c1": ["New draft"], "c2": []}

            def fake_make(items, fn, ledger, mode, label, workers, progress, service=None, poll_s=60.0, spec="",
                          save=True):
                self.assertEqual((mode, save, spec), ("sync", False, "deepseek:deepseek-flash:high"))
                return [fn(c, None) for c in items]
            saved_label = gen._label
            gen._label = lambda c, structured: {  # noqa: E731
                "example_id": f"{gen.DATASET}:draft:{c['id']}", "input": {"text": c["text"], "keywords": c["keywords"]},
                "target": {"drafts": [{"lead": "", "text": t} for t in new[c["id"]]]}, "checks": {"rejected": []}}
            gen._make = fake_make
            out = gen.trial("deepseek:deepseek-flash:high", tag_run, progress=lambda m: None)
        finally:
            config.DISTILL_DIR, gen._make = saved, saved_make
            gen._label = saved_label
        self.assertEqual((out["status"], out["of"], out["identical"], out["tags_kept"]), ("done", 3, 2, 1))
        rows = self.conn.execute("SELECT p.example_id, a.verdict, a.by, a.note FROM predictions p LEFT JOIN annotations a"
                                 " ON a.prediction_id = p.id WHERE p.run_id = ? ORDER BY p.example_id",
                                 (out["run_id"],)).fetchall()
        self.assertEqual(rows[0][1:3], ("ok", "auto"))                  # identical (spacing aside): the tag is kept
        self.assertIn("same label", rows[0][3])
        self.assertEqual(rows[1][1], None)                              # a new draft: to tag
        self.assertEqual(rows[2][1:3], ("ok", "auto"))                  # an easy trap with no draft: pre-tagged
        cfg = json.loads(self.conn.execute("SELECT config_json FROM runs WHERE run_id = ?", (out["run_id"],)).fetchone()[0])
        self.assertEqual(cfg["task_type"], "variant-review")            # it is a tag set in the monitor

    def test_a_non_anthropic_judge_runs_directly_on_the_owner_tagged_labels_only(self):
        from jobtracker.distill import gen, judge
        store.add_examples(self.conn, [
            {"example_id": f"e{i}", "dataset_version": gen.DATASET, "task": "draft", "split": "train", "tags": ["close"],
             "input": {"text": f"orig {i}", "keywords": ["kw"]}, "target": {"drafts": []}, "checks": {}} for i in range(3)])
        tag_run = store.start_run(self.conn, "gen", "tag", {"task_type": "variant-review"})
        for i in range(3):
            store.add_prediction(self.conn, tag_run, f"e{i}", {"drafts": [{"text": f"draft {i}"}]})
        pids = [r[0] for r in self.conn.execute("SELECT id FROM predictions WHERE run_id = ? ORDER BY id", (tag_run,))]
        store.annotate(self.conn, pids[0], "bad", ["clumsy"])
        store.annotate(self.conn, pids[1], "ok", by="auto")         # not the owner's: not judged

        def structured(instructions, text, schema):
            return judge.Verdict(drafts=[judge.DraftCheck(draft=1, true=True, natural=False, minimal=True, uses_keyword=True, doubt=False, why="stuck on")], fair_draft="", verdict="ok", reasons=[], note="stuck on")
        saved = gen._make
        gen._make = lambda items, fn, ledger, mode, label, workers, progress, spec="", save=True: [  # noqa: E731
            fn(it, structured) for it in items]
        try:
            out = judge.run(tag_run, spec="deepseek:deepseek-v4-pro:high", owner_tagged=True, progress=lambda m: None)
        finally:
            gen._make = saved
        self.assertEqual((out["status"], out["judged"], out["of"]), ("done", 1, 1))
        cmp = judge.compare(self.conn, out["run_id"], tag_run)
        self.assertEqual((cmp["compared"], cmp["bad_bad"], cmp["agreement"]), (1, 1, 1.0))

    def test_label_all_labels_every_case_into_its_own_run_and_resumes(self):
        from jobtracker.distill import gen
        work = TMP / "label-all"
        (work / "data" / gen.DATASET).mkdir(parents=True, exist_ok=True)
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        saved_make, saved_label = gen._make, gen._label
        try:
            cases = [{"id": f"la{i}", "text": f"orig {i}", "keywords": ["kw"], "split": "train", "family": "x",
                      "band": "close", "persona": "p0", "similarity": 0.5} for i in range(3)]
            gen._save(gen.CASES, cases)
            store.add_examples(self.conn, [
                {"example_id": f"{gen.DATASET}:draft:{c['id']}", "dataset_version": gen.DATASET, "task": "draft",
                 "split": "train", "tags": ["close"], "input": {"text": c["text"], "keywords": c["keywords"]},
                 "target": {"drafts": [{"text": "kept as it is"}]}, "checks": {}} for c in cases])
            gen._label = lambda c, structured: {  # noqa: E731
                "example_id": f"{gen.DATASET}:draft:{c['id']}", "input": {"text": c["text"], "keywords": c["keywords"]},
                "target": {"drafts": [{"lead": "", "text": "new"}] if c["id"] != "la2" else []},
                "checks": {"rejected": []}}
            calls = []

            def fake_make(items, fn, ledger, mode, label, workers, progress, service=None, poll_s=60.0, spec="",
                          save=True):
                calls.append(len(items))
                if len(calls) == 1:                      # the first run stops on its budget after one label
                    fn(items[0], None)
                    raise gen.BudgetExceeded("cap")
                return [fn(c, None) for c in items]
            gen._make = fake_make
            first = gen.label_all("deepseek:deepseek-flash:high", progress=lambda m: None)
            again = gen.label_all("deepseek:deepseek-flash:high", progress=lambda m: None, resume=first["run_id"])
        finally:
            config.DISTILL_DIR, gen._make, gen._label = saved, saved_make, saved_label
        self.assertEqual((first["status"], first["labeled"]), ("stopped", 1))
        self.assertEqual((again["status"], again["labeled"], again["of"], again["drafts"]), ("done", 2, 2, 1))
        self.assertEqual(calls, [3, 2])                  # the resumed run skips what the first labeled
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM predictions WHERE run_id = ?",
                                           (first["run_id"],)).fetchone()[0], 3)
        targets = {json.loads(t)["drafts"][0]["text"] for (t,) in self.conn.execute(
            "SELECT target_json FROM examples WHERE example_id LIKE ?", (f"{gen.DATASET}:draft:la%",))}
        self.assertEqual(targets, {"kept as it is"})     # the examples table is untouched

    def test_the_judge_can_take_only_drafts_and_skips_labels_already_judged(self):
        from jobtracker.distill import gen, judge
        store.add_examples(self.conn, [
            {"example_id": f"d{i}", "dataset_version": gen.DATASET, "task": "draft", "split": "train", "tags": ["close"],
             "input": {"text": f"orig {i}", "keywords": ["kw"]}, "target": {"drafts": []}, "checks": {}} for i in range(3)])
        run = store.start_run(self.conn, "gen", "labels", {"task_type": "variant-labels"})
        for i in range(3):
            store.add_prediction(self.conn, run, f"d{i}", {"drafts": [{"text": f"draft {i}"}] if i < 2 else []})
        ok = judge.Verdict(drafts=[judge.DraftCheck(draft=1, true=True, natural=True, minimal=True, uses_keyword=True,
                                                    doubt=False, why="")], fair_draft="", verdict="ok", reasons=[],
                           note="")
        saved = gen._make
        gen._make = lambda items, fn, ledger, mode, label, workers, progress, spec="", save=True: [  # noqa: E731
            fn(it, lambda *a: ok) for it in items]
        try:
            first = judge.run(run, spec="deepseek:deepseek-v4-pro:high", drafts_only=True, limit=1,
                              progress=lambda m: None)
            rest = judge.run(run, spec="deepseek:deepseek-v4-pro:high", drafts_only=True, progress=lambda m: None)
            again = judge.run(run, spec="deepseek:deepseek-v4-pro:high", drafts_only=True, skip_judged=False,
                              progress=lambda m: None)
        finally:
            gen._make = saved
        self.assertEqual((first["judged"], rest["judged"], again["judged"]), (1, 1, 2))

    def test_export_keeps_passed_drafts_lets_owner_tags_override_and_caps_no_draft(self):
        from jobtracker.distill import export, gen, judge
        work = TMP / "export"
        (work / "data" / gen.DATASET).mkdir(parents=True, exist_ok=True)
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        try:
            ids = [f"x{i}" for i in range(9)]
            cases = [{"id": i, "text": f"Built report {i}", "keywords": ["reporting"], "split": "train", "family": "f",
                      "band": "close", "persona": "p", "similarity": 0.5} for i in ids]
            gen._save(gen.CASES, cases)
            eid = lambda i: f"{gen.DATASET}:draft:{i}"  # noqa: E731
            store.add_examples(self.conn, [
                {"example_id": eid(i), "dataset_version": gen.DATASET, "task": "draft", "split": "train",
                 "tags": ["close"], "input": {}, "target": {"drafts": []}, "checks": {}} for i in ids])
            d = lambda t: {"drafts": [{"lead": "", "text": t, "edit": "swap", "evidence": "report",  # noqa: E731
                                       "swaps": [], "covers": ["reporting"], "spans": []}]}
            labels = {"x0": d("ok draft"), "x1": d("bad draft"), "x2": d("judge bad, owner ok"), "x3": d("unjudged"),
                      "x4": {"drafts": []}, "x5": {"drafts": []}, "x6": {"drafts": []}, "x7": {"drafts": []},
                      "x8": {"drafts": [], "rejected": [{"text": "a try", "reason": "reads clumsily: x"}]}}
            lrun = store.start_run(self.conn, "gen", "labels", {"task_type": "variant-labels"})
            for i, o in labels.items():
                store.add_prediction(self.conn, lrun, eid(i), o)
            jrun = store.start_run(self.conn, "eval", "judge", {"tag_run": lrun, "version": judge.VERSION})
            for i, v in (("x0", "ok"), ("x1", "bad"), ("x2", "bad")):
                store.add_prediction(self.conn, jrun, eid(i), {"verdict": v, "reasons": [] if v == "ok" else ["clumsy"]})
            trun = store.start_run(self.conn, "gen", "tag", {"task_type": "variant-review"})
            store.add_prediction(self.conn, trun, eid("x2"), d("judge  bad, owner ok"))   # same label, spacing aside
            pid = self.conn.execute("SELECT id FROM predictions WHERE run_id = ?", (trun,)).fetchone()[0]
            store.annotate(self.conn, pid, "ok")
            out = export.build(self.conn, lrun)
            check = export.tag_set(lrun, n=2)
        finally:
            config.DISTILL_DIR = saved
        picked = self.conn.execute("SELECT example_id, checks_json FROM predictions WHERE run_id = ?", (check,)).fetchall()
        self.assertEqual(len(picked), 2)                             # a tag set of training examples
        self.assertTrue(all(json.loads(c)["teacher_label"] for _, c in picked))
        train = out["splits"]["train"]
        kept = {r["example_id"].rsplit(":", 1)[1] for r in train if r["draft"]}
        self.assertEqual(kept, {"x0", "x2"})                        # judge ok, and the owner overriding the judge
        self.assertEqual(sum(not r["draft"] for r in train), 1)       # 2 drafts allow 1 "no draft" under 45%
        self.assertEqual([n["example_id"][-2:] for n in out["negatives"]], ["x1"])
        self.assertEqual(out["report"]["counts"]["draft_not_judged"], 1)
        self.assertEqual(out["report"]["counts"]["none_dropped_tried"], 1)   # tried, all rejected: dropped
        msg = train[0]["messages"]
        self.assertEqual([m["role"] for m in msg], ["system", "user", "assistant"])
        self.assertIn("TARGET KEYWORDS: reporting", msg[1]["content"])
        a = json.loads(next(r for r in train if r["example_id"].endswith("x0"))["messages"][2]["content"])
        self.assertEqual(a, {"drafts": [{"evidence": "report", "lead": "", "text": "ok draft", "edit": "swap",
                                         "swaps": []}]})              # the drafting schema only, no tagger fields

    def test_lora_job_trains_only_on_the_answer_and_skips_long_examples(self):
        from jobtracker.distill import lora_job

        class Tok:
            def apply_chat_template(self, msgs, tokenize, add_generation_prompt, enable_thinking):
                self.seen = (tokenize, add_generation_prompt, enable_thinking)
                return " ".join(m["content"] for m in msgs) + " <gen>"

            def __call__(self, text, add_special_tokens):
                return {"input_ids": [len(w) for w in text.split()]}
        tok = Tok()
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "a b"},
                {"role": "assistant", "content": '{"drafts": []}'}]
        e = lora_job.encode(tok, msgs, 100)
        self.assertEqual(tok.seen, (False, True, False))                 # as llama-server: thinking off
        self.assertEqual(len(e["input_ids"]), len(e["labels"]))
        prompt_len = 4                                                   # "sys a b <gen>"
        self.assertEqual(e["labels"][:prompt_len], [-100] * prompt_len)  # the prompt is not trained on
        self.assertEqual(e["labels"][prompt_len:], e["input_ids"][prompt_len:])
        self.assertIsNone(lora_job.encode(tok, msgs, 5))

    def test_train_sends_the_export_to_the_gpu_records_the_cost_and_saves_the_adapter(self):
        from jobtracker.distill import gen, train
        work = TMP / "train"
        folder = work / "data" / gen.DATASET / "export"
        folder.mkdir(parents=True, exist_ok=True)
        (work / "budget.toml").write_text("[caps]\nmax_usd_gpu = 0.0\n[gpu_usd_per_hour]\nL4 = 0.74\n",
                                          encoding="utf-8")
        row = {"example_id": "e1", "messages": [{"role": "user", "content": "u"}, {"role": "assistant",
                                                                                   "content": '{"drafts": []}'}]}
        for name in ("train", "val"):
            (folder / f"{name}.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        (folder / "report.json").write_text(json.dumps({"label_run": "L", "counts": {}}), encoding="utf-8")
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        sent = {}

        def fake_remote(tr, va, cfg):
            sent.update(train=tr, val=va, cfg=cfg)
            return {"files": {"adapter.gguf": b"gguf", "adapter_config.json": b"{}"},
                    "metrics": {"history": [{"epoch": 0, "val_loss": 2.0}, {"epoch": 1, "train_loss": 1.5,
                                                                             "val_loss": 1.2}],
                                "best_epoch": 1, "val_json_ok": 1.0, "val_same_draft_or_none": 0.9},
                    "val_answers": [{"example_id": "e1", "json_ok": True}]}
        try:
            out = train.run("L4", {"epochs": 1}, cap_usd=5.0, progress=lambda m: None, remote=fake_remote)
        finally:
            config.DISTILL_DIR = saved
        self.assertEqual(out["status"], "done")
        self.assertEqual((len(sent["train"]), sent["cfg"]["epochs"], sent["cfg"]["base"]), (1, 1, "Qwen/Qwen3-1.7B"))
        dest = work / "adapters" / out["run_id"]
        self.assertEqual((dest / "adapter.gguf").read_bytes(), b"gguf")
        self.assertTrue((dest / "val_answers.jsonl").exists())
        gpu = self.conn.execute("SELECT source, model FROM costs WHERE run_id = ?", (out["run_id"],)).fetchall()
        self.assertEqual([tuple(r) for r in gpu], [("gpu", "L4")])

    def test_train_refuses_to_start_without_a_gpu_budget(self):
        from jobtracker.distill import gen, train
        work = TMP / "train0"
        folder = work / "data" / gen.DATASET / "export"
        folder.mkdir(parents=True, exist_ok=True)
        (work / "budget.toml").write_text("[caps]\nmax_usd_gpu = 0.0\n[gpu_usd_per_hour]\nL4 = 0.74\n",
                                          encoding="utf-8")
        for name in ("train", "val"):
            (folder / f"{name}.jsonl").write_text("", encoding="utf-8")
        (folder / "report.json").write_text("{}", encoding="utf-8")
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        called = []
        try:
            out = train.run("L4", cap_usd=0.0, progress=lambda m: None, remote=lambda *a: called.append(a))
        finally:
            config.DISTILL_DIR = saved
        self.assertEqual((out["status"], called), ("stopped", []))

    def test_the_student_drafts_with_its_short_prompt_verbatim_without_the_guide(self):
        from jobtracker.distill.export import SYSTEM
        from jobtracker.services.master_cv import Bullet
        seen = []

        def structured(instructions, text, schema):
            seen.append(instructions)
            return wording._Drafts(drafts=[])
        saved = llm.structured
        llm.structured = structured
        try:
            wording.draft_for(Bullet(text="Built dashboards in Looker", lead=""), ["BI tools"], 2,
                              raw_instructions=SYSTEM)
        finally:
            llm.structured = saved
        self.assertEqual(seen, [SYSTEM])                  # as trained: no guide appended, no formatting

    def test_grade_scores_a_runs_drafts_and_resumes_after_a_failure(self):
        from jobtracker.distill import bench
        store.add_examples(self.conn, [
            {"example_id": f"{bench.DATASET}:draft:seed:g{i}", "dataset_version": bench.DATASET, "task": "draft",
             "split": "test", "input": {"text": f"orig {i}", "keywords": ["kw"]}, "target": {"expect": "draft"}}
            for i in range(3)])
        run = store.start_run(self.conn, "bench", "student", {})
        for i in range(3):
            store.add_prediction(self.conn, run, f"{bench.DATASET}:draft:seed:g{i}",
                                 {"drafts": [{"lead": "", "text": f"d {i}"}] if i < 2 else [], "rejected": []},
                                 {"expect": "draft", "correct": i < 2})
        calls = []

        def fake_judge(ledger, original, keywords, drafts, judge):
            calls.append(original)
            if len(calls) == 1:
                raise RuntimeError("usage limit")
            return {"natural": 4.0, "minimal": 4.0, "truthful": 1.0, "notes": []}
        saved = bench._judge
        bench._judge = fake_judge
        try:
            first = bench.grade(run, "codex:gpt-6.2-astra:high", progress=lambda m: None, judge=object())
            again = bench.grade(run, "codex:gpt-6.2-astra:high", progress=lambda m: None, judge=object())
        finally:
            bench._judge = saved
        self.assertEqual((first["graded"], first["failed"], again["graded"]), (1, 1, 1))
        self.assertEqual(again["all"]["natural"], 4.0)
        self.assertEqual((again["graded_total"], again["all"]["accuracy"]), (2, round(2 / 3, 3)))

    def test_efficiency_sorts_spend_and_halves_deepseek_off_peak(self):
        from jobtracker.distill import efficiency
        sat = int(datetime(2026, 12, 5, 12, tzinfo=UTC).timestamp() * 1e9)      # a Saturday: off-peak
        tue = int(datetime(2026, 12, 8, 8, tzinfo=UTC).timestamp() * 1e9)       # a Tuesday 08:00 UTC: peak
        self.assertEqual(efficiency.real_usd("deepseek/deepseek-flash", 2.0, sat), 1.0)
        self.assertEqual(efficiency.real_usd("deepseek/deepseek-flash", 2.0, tue), 2.0)
        self.assertEqual(efficiency.real_usd("anthropic/claude-opus-5-5", 2.0, sat), 2.0)
        self.assertEqual(efficiency.classify("20261205-185706-gen-labels---deepseek-flash---1494",
                                             "deepseek/deepseek-flash")[0], "used")
        self.assertEqual(efficiency.classify("20261204-194046-gen-synth-v1-full", "claude-sonnet-5-5")[0], "redone")
        self.assertEqual(efficiency.classify("20261204-135808-teacher-claude-opus-5-5-medium",
                                             "anthropic/claude-opus-5-5")[0], "unusable")
        self.assertEqual(efficiency.classify("20261205-173058-gen-variant-review---deepseek-v4-pro-trial--",
                                             "deepseek/deepseek-v4-pro")[0], "lost")
        self.assertEqual(efficiency.classify("x-new-run", "m")[0], "unclassified")
        md = efficiency.markdown(efficiency.report(self.conn))
        self.assertIn("Total real spend", md)

    def test_the_strict_judge_verdict_follows_the_draft_checks(self):
        from jobtracker.distill import judge

        def run(output, verdict, checks=(), fair=""):
            v = judge.Verdict(drafts=[judge.DraftCheck(draft=i + 1, why="", **c) for i, c in enumerate(checks)],
                              fair_draft=fair, verdict=verdict, reasons=[], note="")
            return judge.judge_one({"input": {"text": "t", "keywords": ["k"]}, "output": output}, lambda *a: v)
        ok = {"true": True, "natural": True, "minimal": True, "uses_keyword": True, "doubt": False}
        draft = {"drafts": [{"text": "d"}]}
        self.assertEqual(run(draft, "ok", [ok])["verdict"], "ok")
        doubt = run(draft, "ok", [{**ok, "doubt": True}])                       # in doubt: a draft fails
        self.assertEqual((doubt["verdict"], doubt["reasons"]), ("bad", ["not_true"]))
        self.assertEqual(run(draft, "ok", [{**ok, "natural": False}])["reasons"], ["clumsy"])
        self.assertEqual(run({"drafts": []}, "bad")["verdict"], "ok")             # no draft: bad only with one written
        self.assertEqual(run({"drafts": []}, "bad", fair="A fair draft")["reasons"], ["nothing_found"])

    def test_a_refused_request_is_never_retried(self):
        from jobtracker.distill import batch
        path = TMP / "refusal" / "cache.jsonl"
        path.unlink(missing_ok=True)
        cache = batch.Cache(path)
        cache.add("a", error="refusal: reasoning_extraction")
        cache.add("b", error="errored: overloaded")
        for c in (cache, batch.Cache(path)):                     # also once read back from disk
            self.assertEqual(c.failures["a"], batch.MAX_ATTEMPTS)
            self.assertEqual(c.failures["b"], 1)                 # another error gets its second try

    def test_judge_tags_a_tag_set_in_batch_and_compares_with_the_owner(self):
        import shutil

        from jobtracker.distill import gen, judge
        work = TMP / "judge"
        shutil.rmtree(work, ignore_errors=True)
        (work / "data" / gen.DATASET).mkdir(parents=True, exist_ok=True)
        saved, config.DISTILL_DIR = config.DISTILL_DIR, work
        try:
            labels = [("Wrote the runbook", ["documentation"], ["Wrote the documentation runbook"]),
                      ("Ran usability sessions", ["user testing"], ["Ran user testing sessions"]),
                      ("Fixed flaky tests", ["Kubernetes"], [])]
            store.add_examples(self.conn, [
                {"example_id": f"e{i}", "dataset_version": gen.DATASET, "task": "draft", "split": "train",
                 "tags": ["close"], "input": {"text": t, "keywords": k},
                 "target": {"drafts": [{"text": d} for d in ds]}, "checks": {}} for i, (t, k, ds) in enumerate(labels)])
            tag_run = store.start_run(self.conn, "gen", "tag", {"task_type": "variant-review"})
            for i, (_, _, ds) in enumerate(labels):
                store.add_prediction(self.conn, tag_run, f"e{i}", {"drafts": [{"text": d} for d in ds],
                                     "rejected": [{"text": "Fixed flaky Kubernetes tests", "reason": "not true"}]})
            pids = [r[0] for r in self.conn.execute("SELECT id FROM predictions WHERE run_id = ? ORDER BY id",
                                                    (tag_run,))]
            store.annotate(self.conn, pids[0], "bad", ["clumsy"])
            store.annotate(self.conn, pids[1], "ok")
            store.annotate(self.conn, pids[2], "ok", by="auto")       # pre-tags are not the owner's: left out

            seen = []

            class FakeBatches:   # passes everything: misses the clumsy one
                batches = {}

                def submit(self, requests):
                    self.batches[str(len(self.batches))] = requests
                    return str(len(self.batches) - 1)

                def ended(self, bid):
                    return True, {}

                def results(self, bid):
                    for k, (_, text, _schema) in self.batches[bid].items():
                        seen.append(text)
                        v = judge.Verdict(drafts=[], fair_draft="", verdict="ok", reasons=[], note="")
                        yield k, v.model_dump_json(), {"input_tokens": 1000, "output_tokens": 200, "cached_tokens": 0,
                                                       "cache_write_tokens": 0}, "claude-opus-5-5"
            out = judge.run(tag_run, service=FakeBatches(), poll_s=0, progress=lambda m: None)
        finally:
            config.DISTILL_DIR = saved
        self.assertEqual((out["status"], out["judged"], out["of"]), ("done", 3, 3))
        self.assertGreater(out["spent_usd"], 0)
        self.assertIn("DRAFT 1: Wrote the documentation runbook", seen[0])
        self.assertIn("(no draft)", seen[2])
        self.assertIn("REJECTED (not part of the label):", seen[2])
        verdicts = [json.loads(r[0]) for r in self.conn.execute(
            "SELECT output_json FROM predictions WHERE run_id = ?", (out["run_id"],))]
        self.assertEqual({v["verdict"] for v in verdicts}, {"ok"})
        self.assertEqual(verdicts[0]["reasons"], [])                    # an ok carries no reason
        cmp = judge.compare(self.conn, out["run_id"], tag_run)
        self.assertEqual((cmp["compared"], cmp["ok_ok"], cmp["owner_bad_judge_ok"]), (2, 1, 1))
        self.assertEqual((cmp["agreement"], cmp["bad_caught"]), (0.5, 0.0))
        self.assertEqual(cmp["disagreements"][0]["example_id"], "e0")

    def test_pretag_marks_only_easy_traps_without_a_draft(self):
        from jobtracker.distill import gen
        rows = [{"example_id": f"e{i}", "dataset_version": gen.DATASET, "task": "draft", "split": "train",
                 "tags": [band, "x"], "input": {}, "target": {"drafts": drafts}, "checks": {}}
                for i, (band, drafts) in enumerate([("far", []), ("other", []), ("far", [{"text": "d"}]),
                                                    ("near", []), ("close", [{"text": "d"}])])]
        store.add_examples(self.conn, rows)
        rid = store.start_run(self.conn, "gen", "tag", {})
        for r in rows:
            store.add_prediction(self.conn, rid, r["example_id"], {"drafts": r["target"]["drafts"]}, {"teacher_label": True})
        self.assertEqual(gen.pretag(self.conn, rid), 2)            # far and other with no draft; not the far WITH one
        self.assertEqual(gen.pretag(self.conn, rid), 0)            # nothing twice
        auto = self.conn.execute("SELECT p.example_id, a.by FROM annotations a JOIN predictions p ON p.id = a.prediction_id"
                                 ).fetchall()
        self.assertEqual(sorted(a[0] for a in auto), ["e0", "e1"])
        self.assertTrue(all(a[1] == "auto" for a in auto))
        pid = self.conn.execute("SELECT id FROM predictions WHERE example_id = 'e0'").fetchone()[0]
        store.annotate(self.conn, pid, "bad", ["should_be_empty"])  # the owner's tag replaces the pre-tag
        self.assertEqual(self.conn.execute("SELECT by, verdict FROM annotations WHERE prediction_id = ?", (pid,)).fetchone()[:],
                         ("owner", "bad"))

    def test_older_database_gets_the_by_column(self):
        import sqlite3
        path = TMP / "old.db"
        path.unlink(missing_ok=True)
        old = sqlite3.connect(path)
        old.execute("CREATE TABLE annotations (id INTEGER PRIMARY KEY, prediction_id INTEGER NOT NULL, verdict TEXT NOT NULL,"
                    " reasons_json TEXT NOT NULL DEFAULT '[]', note TEXT NOT NULL DEFAULT '', ts_ns INTEGER NOT NULL,"
                    " UNIQUE(prediction_id))")
        old.execute("INSERT INTO annotations (prediction_id, verdict, ts_ns) VALUES (1, 'ok', 0)")
        old.commit()
        old.close()
        conn = store.connect(path)
        self.assertEqual(conn.execute("SELECT by FROM annotations").fetchone()[0], "owner")
        conn.close()


class PlainRewriterTests(unittest.TestCase):
    """A public plain-text rewriter goes through the production drafting code: its answer is one draft, held to the
    same code checks (keyword used, no invented numbers)."""

    def setUp(self):
        reset()

    def run_case(self, answers: list[str]) -> tuple[dict, list[str]]:
        from unittest import mock

        from jobtracker.services.master_cv import Bullet
        prompts = []
        r = PlainRewriter(url="http://x")
        r.case = {"text": "Built Grafana dashboards for 40 services.", "keywords": ["observability"]}

        def complete(prompt):
            prompts.append(prompt)
            return answers.pop(0) if answers else ""
        with mock.patch.object(r, "complete", side_effect=complete), drafting_with(r):
            out = wording.draft_for(Bullet(text=r.case["text"]), r.case["keywords"], 2)
        return out, prompts

    def test_answer_with_keyword_is_a_draft(self):
        out, prompts = self.run_case(["Built observability dashboards in Grafana for 40 services."])
        self.assertEqual([d["text"] for d in out["drafts"]], ["Built observability dashboards in Grafana for 40 services."])
        self.assertIn("Resume Entry:\nBuilt Grafana dashboards for 40 services.", prompts[0])
        self.assertIn("experience in observability.", prompts[0])

    def test_invented_number_and_missing_keyword_are_rejected(self):
        out, _ = self.run_case(["Built Grafana dashboards for 40 services, cutting MTTR by 50%.",
                                "Built Grafana dashboards for 40 services."])
        self.assertEqual(out["drafts"], [])
        self.assertTrue(any("numbers" in r["reason"] for r in out["rejected"]))


class DistillMonitorTests(unittest.TestCase):
    def setUp(self):
        reset()
        self._db = config.DISTILL_DB
        config.DISTILL_DB = TMP / f"monitor-{self.id().rsplit('.', 1)[-1]}.db"
        self.client = TestClient(monitor.app)

    def tearDown(self):
        config.DISTILL_DB = self._db

    def seed(self):
        conn = store.connect()
        run_id = store.start_run(conn, "train", "sft 1.7b", {"lr": 1e-4, "model": "Qwen3-1.7B", "judge": "opus"},
                                 {"max_usd_claude": 5, "max_usd_gpu": 10, "max_hours": 4})
        store.progress(conn, run_id, "labels · claude-sonnet-5-5:high: 25/300")
        for step in range(1, 6):
            store.log_metrics(conn, run_id, step, {"train/loss": 2.0 / step})
        store.log_cost(conn, run_id, "train", "gpu", 1.5, "H100", gpu_seconds=1350)
        store.add_examples(conn, [{"example_id": f"e{i}", "dataset_version": "v1", "task": "draft", "split": "test",
                                   "input": {"text": f"t{i}", "keywords": ["k"]}, "target": {"expect": "draft"}}
                                  for i in range(3)])
        store.add_prediction(conn, run_id, "e0", {"drafts": [], "rejected": []}, {"correct": True}, {"natural": 4})
        store.add_prediction(conn, run_id, "e1", {"drafts": [], "rejected": []}, {"correct": False})
        store.add_prediction(conn, run_id, "e2", {"drafts": [], "rejected": []}, {"correct": True}, {"natural": 2})
        conn.close()
        return run_id

    def test_tag_sets_list_teacher_samples_first_with_progress(self):
        model_run = self.seed()
        conn = store.connect()
        rid = store.start_run(conn, "gen", "synth-v1 teacher labels to tag", {})
        for eid in ("e0", "e1", "e2"):
            store.add_prediction(conn, rid, eid, {"drafts": [], "rejected": []}, {"teacher_label": True})
        pids = [r[0] for r in conn.execute("SELECT id FROM predictions WHERE run_id = ? ORDER BY id", (rid,))]
        store.annotate(conn, pids[0], "bad", ["not_true"])
        store.annotate(conn, pids[1], "ok", by="auto")
        conn.close()
        d = self.client.get("/api/distill/tagsets").json()
        by_id = {s["run_id"]: s for s in d["sets"]}
        mine, model = by_id[rid], by_id[model_run]
        self.assertEqual((mine["kind"], mine["total"], mine["owner"], mine["auto"], mine["todo"], mine["bad"]),
                         ("teacher", 3, 1, 1, 1, 1))
        self.assertEqual(model["kind"], "model")
        self.assertEqual(d["todo"], 1)                                   # only the teacher sets count for the badge
        self.assertEqual(mine["task_type"], "mixed")                     # made before task types
        self.assertEqual(model["task_type"], "model-output-review")
        self.assertIn("variant-review", d["types"])
        review = self.client.get(f"/api/distill/review?run_id={rid}&todo=false").json()
        self.assertEqual(review["run"]["name"], "synth-v1 teacher labels to tag")
        self.assertEqual(review["run"]["task_type"], "mixed")
        conn = store.connect()
        store.retire(conn, rid)
        conn.close()
        self.assertNotIn(rid, [s["run_id"] for s in self.client.get("/api/distill/tagsets").json()["sets"]])
        js = self.client.get("/shared/wordiff.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("export function diffNodes", js.text)
        self.assertEqual([x["annotation"]["by"] if x["annotation"] else None for x in review["items"]],
                         ["owner", "auto", None])                        # a teacher sample keeps its order

    def test_empty(self):
        body = self.client.get("/api/distill/overview").json()
        self.assertEqual((body["runs"], body["running"], body["to_tag"]), ([], False, 0))
        self.assertEqual(self.client.get("/api/distill/runs/nope").status_code, 404)

    def test_unlimited_cap_does_not_break_the_page(self):
        conn = store.connect()
        new = store.start_run(conn, "eval", "new", {}, {"max_usd_claude_total": float("inf"), "max_hours": 72.0})
        conn.execute("UPDATE runs SET caps_json = ? WHERE run_id = ?",         # one saved before the fix
                     ('{"max_usd_claude_total": Infinity}', store.start_run(conn, "eval", "old", {})))
        conn.commit()
        conn.close()
        r = self.client.get("/api/distill/overview")
        self.assertEqual(r.status_code, 200)
        caps = {x["name"]: x["caps"] for x in r.json()["runs"]}
        self.assertEqual(caps["new"], {"max_usd_claude_total": None, "max_hours": 72.0})
        self.assertEqual(caps["old"], {"max_usd_claude_total": None})
        self.assertEqual(self.client.get(f"/api/distill/runs/{new}").status_code, 200)

    def test_runs_curves_costs_and_tagging(self):
        run_id = self.seed()
        overview = self.client.get("/api/distill/overview").json()
        self.assertTrue(overview["running"])
        self.assertEqual(overview["runs"][0]["cost"]["gpu"], 1.5)
        self.assertEqual(overview["to_tag"], 3)
        live = overview["runs"][0]
        self.assertEqual(live["models"], [{"role": "student", "model": "Qwen3-1.7B"}, {"role": "judge", "model": "opus"}])
        self.assertEqual(live["note"], "labels · claude-sonnet-5-5:high: 25/300")   # the live line
        self.assertEqual(live["last_call"]["model"], "H100")

        run = self.client.get(f"/api/distill/runs/{run_id}").json()
        self.assertEqual([p[1] for p in run["series"]["train/loss"]], [2.0, 1.0, 2 / 3, 0.5, 0.4])
        self.assertEqual(run["cost"], {"api": 0, "gpu": 1.5})
        self.assertEqual(run["predictions"], {"n": 3, "correct": 2})

        queue = self.client.get(f"/api/distill/review?run_id={run_id}").json()
        self.assertEqual([x["example_id"] for x in queue["items"]], ["e1", "e2", "e0"])   # wrong first, then low judge
        self.assertIn("clumsy", queue["reasons"])

        first = queue["items"][0]["id"]
        ok = self.client.post("/api/distill/annotations", json={"prediction_id": first, "verdict": "bad",
                                                                 "reasons": ["not_true"], "note": " invented "})
        self.assertEqual(ok.json()["note"], "invented")
        self.assertEqual(self.client.get("/api/distill/review").json()["total"], 2)
        self.assertEqual(self.client.get("/api/distill/review?todo=false").json()["total"], 3)
        self.assertEqual(self.client.post("/api/distill/annotations", json={"prediction_id": first, "verdict": "meh"}).status_code, 422)
        self.assertEqual(self.client.post("/api/distill/annotations", json={"prediction_id": 999, "verdict": "ok"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
