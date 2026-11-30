"""Achievements with several wordings + coverage-based selection."""
import unittest

from jobtracker import registry
from jobtracker.services import cv_builder, master_cv
from tests.test_core import reset  # sets the temp data/output env vars first


def chosen(cv):
    return [b for e in cv.experiences for b in e.bullets]


class VariantSelectionTests(unittest.TestCase):
    def setUp(self):
        reset()
        exp = master_cv.get_master().experiences[0]
        # a clean experience with controlled achievements
        for b in list(exp.bullets):
            master_cv.delete_bullet(b.id)
        self.exp = exp
        self.a = master_cv.add_bullet(exp.id, "Built an evaluation pipeline with guardrails.", priority=1)
        self.v = master_cv.add_variant(self.a.id, "Built an evaluation pipeline in Python monitored with OpenTelemetry for observability.")
        self.b = master_cv.add_bullet(exp.id, "Shipped guardrails for compliance.")

    def test_one_wording_per_achievement(self):
        cv = cv_builder.select_bullets(["guardrails", "OpenTelemetry", "observability"])
        ids = [b.id for b in chosen(cv)]
        self.assertEqual(len(ids), len(set(ids)))

    def test_best_wording_is_chosen_for_new_coverage(self):
        cv = cv_builder.select_bullets(["OpenTelemetry", "observability", "guardrails"])
        a = next(b for b in chosen(cv) if b.id == self.a.id)
        self.assertEqual(a.variant_id, self.v.id)       # covers 2 keywords vs 1 for the main wording
        b = next(b for b in chosen(cv) if b.id == self.b.id)
        self.assertFalse(b.redundant)                   # it's the one that brings "guardrails"

    def test_redundant_bullets_are_marked_and_trimmed_first(self):
        cv = cv_builder.select_bullets(["guardrails"])
        flags = {b.id: b.redundant for b in chosen(cv) if b.experience_id == self.exp.id}
        self.assertEqual(sorted(flags.values()), [False, True])
        while (removed := cv_builder._remove_weakest(cv)).fallback:  # bullets matching nothing go first
            pass
        self.assertTrue(removed.redundant)                             # then those repeating covered keywords

    def test_required_keywords_weigh_more(self):
        master_cv.add_bullet(self.exp.id, "Led a SQL migration.", priority=5)
        cv = cv_builder.select_bullets(["SQL", "OpenTelemetry"], required=["OpenTelemetry"])
        first = max(chosen(cv), key=lambda b: b.gain)
        self.assertIn("OpenTelemetry", first.matched)

    def test_variant_crud_and_keyword_detection(self):
        self.assertIn("Python", self.v.keywords)  # known keyword auto-detected from the text
        registry.run("cv.variant.update", {"id": self.v.id, "fields": {"text": "Monitored it with OpenTelemetry."}})
        b = master_cv.get_master().experiences[0].bullets[0]
        self.assertEqual(b.variants[0].text, "Monitored it with OpenTelemetry.")
        registry.run("cv.variant.delete", {"id": self.v.id})
        self.assertEqual(master_cv.get_master().experiences[0].bullets[0].variants, [])


if __name__ == "__main__":
    unittest.main()


class DraftTests(unittest.TestCase):
    def setUp(self):
        reset()
        from jobtracker.services import wording
        self.wording = wording
        self.orig = wording.llm.structured
        exp = master_cv.get_master().experiences[0]
        self.b = master_cv.add_bullet(exp.id, "Built a GPT-based assistant used by 200 analysts.", lead="Copilot:")

    def tearDown(self):
        self.wording.llm.structured = self.orig

    def fake(self, drafts):
        def answer(instructions, text, schema):
            if schema.__name__ == "_Verdicts":  # the fact-check: every draft is true
                return schema.model_validate({"verdicts": [{"draft": i, "true": True, "natural": True, "why": ""}
                                                           for i in range(1, text.count("DRAFT ") + 1)]})
            return schema.model_validate(
                {"drafts": [{"edit": "swap", "swaps": [], "evidence": "GPT-based", **d} for d in drafts]})
        self.wording.llm.structured = answer

    def test_drafts_with_invented_numbers_are_rejected(self):
        self.fake([{"lead": "Copilot:", "text": "Built an LLM-based assistant used by 200 analysts."},
                   {"lead": "Copilot:", "text": "Built an LLM assistant that cut work by 40% for 200 analysts."},
                   {"lead": "Copilot:", "text": "Built a GPT-based assistant used by 200 analysts."}])
        r = registry.run("cv.variant.draft", {"bullet_id": self.b.id, "keywords": ["LLM"]})
        self.assertEqual([d["text"] for d in r["drafts"]], ["Built an LLM-based assistant used by 200 analysts."])
        self.assertEqual(r["drafts"][0]["covers"], ["LLM"])
        reasons = " ".join(x["reason"] for x in r["rejected"])
        self.assertIn("40", reasons)
        self.assertIn("existing", reasons)
        self.assertEqual(master_cv.get_master().experiences[0].bullets[-1].variants, [])  # nothing saved

    def test_user_facts_allow_new_numbers(self):
        self.fake([{"lead": "Copilot:", "text": "Built a GPT assistant for 200 analysts in 3 months."}])
        r = registry.run("cv.variant.draft", {"bullet_id": self.b.id, "facts": "It took 3 months."})
        self.assertEqual(len(r["drafts"]), 1)


class GeneralCvTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_general_cv_has_every_achievement_in_main_wording(self):
        exp = master_cv.get_master().experiences[0]
        b = master_cv.add_bullet(exp.id, "Main wording.", priority=1)
        master_cv.add_variant(b.id, "Other wording with Python.")
        cv = cv_builder.select_bullets([], everything=True)
        mine = next(x for x in chosen(cv) if x.id == b.id)
        self.assertEqual((mine.text, mine.variant_id), ("Main wording.", ""))
        total = sum(len(e.bullets) for e in master_cv.get_master().experiences)
        self.assertEqual(len(chosen(cv)), total)

    def test_general_cv_files_go_to_master_cv_folder(self):
        r = registry.run("cv.generate_general")
        self.assertTrue(r["docx"].startswith("Master CV/"))


class DraftRunTelemetryTests(unittest.TestCase):
    """Drafting outside the chat is recorded as a run (LLM calls in and out, kept/dropped drafts); a 👎 is a flag."""

    def setUp(self):
        import os
        import tempfile
        from pathlib import Path

        from jobtracker import config
        from jobtracker.services import llm
        reset()
        self.config, self.llm = config, llm
        self._env = os.environ.get("OPENAI_API_KEY", "")
        os.environ["OPENAI_API_KEY"] = "test"
        self._db, self._on, self._inner = config.TELEMETRY_DB, config.TELEMETRY, llm._structured
        config.TELEMETRY_DB = Path(tempfile.mkdtemp(prefix="jobtracker-drafts-")) / "telemetry.db"
        config.TELEMETRY = True
        exp = master_cv.get_master().experiences[0]
        self.b = master_cv.add_bullet(exp.id, "Built a GPT-based assistant used by 200 analysts.", lead="Copilot:")

        def answer(instructions, text, schema):  # the provider call; llm.structured around it records it
            if schema.__name__ == "_Verdicts":
                return schema.model_validate({"verdicts": [{"draft": i, "true": True, "natural": True, "why": ""}
                                                           for i in range(1, text.count("DRAFT ") + 1)]})
            return schema.model_validate({"drafts": [
                {"edit": "swap", "swaps": [], "evidence": "GPT-based", "lead": "Copilot:",
                 "text": "Built an LLM-based assistant used by 200 analysts."},
                {"edit": "swap", "swaps": [], "evidence": "GPT-based", "lead": "Copilot:",
                 "text": "Built an LLM assistant used by 900 analysts."}]})
        llm._structured = answer

    def tearDown(self):
        import os

        from jobtracker.telemetry import store
        store.flush()
        self.llm._structured = self._inner
        self.config.TELEMETRY_DB, self.config.TELEMETRY = self._db, self._on
        os.environ["OPENAI_API_KEY"] = self._env

    def db(self):
        from contextlib import closing

        from jobtracker.telemetry import store
        self.assertTrue(store.flush())
        return closing(store.connect(self.config.TELEMETRY_DB))

    def test_run_records_calls_and_result_and_thumbs_down_is_a_flag(self):
        import json
        r = registry.run("cv.variant.draft", {"bullet_id": self.b.id, "keywords": ["LLM"]})
        self.assertTrue(r["run_id"].startswith("variants:"))
        with self.db() as conn:
            events = [(e["type"], json.loads(e["payload"])) for e in
                      conn.execute("SELECT type, payload FROM events WHERE turn_id = ? ORDER BY seq", (r["run_id"],))]
            turn = dict(conn.execute("SELECT * FROM turns WHERE turn_id = ?", (r["run_id"],)).fetchone())
        types = [t for t, _ in events]
        self.assertEqual(types.count("llm_call.started"), 2)  # drafting + fact check
        inputs = [p for t, p in events if t == "llm.input"]
        self.assertIn("ORIGINAL: Copilot: Built a GPT-based assistant", inputs[0]["text"])
        self.assertTrue(inputs[0]["instructions"])
        self.assertIn("drafts", [p for t, p in events if t == "llm.output"][0]["output"])
        result = next(p for t, p in events if t == "drafts.result")
        self.assertEqual([d["text"] for d in result["drafts"]], ["Built an LLM-based assistant used by 200 analysts."])
        self.assertIn("900", result["rejected"][0]["reason"])
        self.assertEqual((turn["trigger"], turn["status"], turn["llm_calls"]), ("variants", "completed", 2))
        self.assertTrue(turn["title"].startswith("Variant: Copilot:"))

        registry.run("cv.drafts.feedback", {"run_id": r["run_id"], "rating": "down", "reasons": ["clumsy"],
                                            "comment": "awkward"})
        with self.db() as conn:
            flags = [dict(f) for f in conn.execute("SELECT * FROM flags WHERE turn_id = ?", (r["run_id"],))]
        self.assertEqual([(f["category"], f["source"], f["status"]) for f in flags], [("wrong_style", "user", "open")])
        self.assertIn("awkward", flags[0]["note"])

        registry.run("cv.drafts.feedback", {"run_id": r["run_id"], "rating": "up"})  # changed my mind
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM flags WHERE turn_id = ?", (r["run_id"],)).fetchone()[0], 0)

    def test_inside_a_chat_turn_the_calls_join_that_turn(self):
        from jobtracker import telemetry
        with telemetry.turn("chat-1", 0, "user_message"):
            r = registry.run("cv.variant.draft", {"bullet_id": self.b.id, "keywords": ["LLM"]})
        self.assertEqual(r["run_id"], "")
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM events WHERE turn_id = 'chat-1:0' "
                                          "AND type = 'llm_call.started'").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT count(*) FROM events WHERE conversation_id LIKE 'variants:%'")
                             .fetchone()[0], 0)

    def test_feedback_only_on_drafting_runs(self):
        with self.assertRaises(ValueError):
            registry.run("cv.drafts.feedback", {"run_id": "some-chat:3", "rating": "down"})

    def test_feedback_is_not_a_tool_for_the_assistant_or_mcp(self):
        from jobtracker import mcp_server
        from jobtracker.services import assistant
        self.assertNotIn("cv-drafts-feedback", {t["name"] for t in assistant.tools()})
        self.assertNotIn("cv_drafts_feedback", mcp_server._visible())
