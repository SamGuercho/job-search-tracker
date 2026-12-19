"""Interview formats: guessed from the step, changeable, and each with its own kind of prep."""
import unittest

from jobtracker import registry
from jobtracker.process import Node
from jobtracker.services import companies, prep
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_interviews import SHARED, STEP

EXERCISE = {"title": "Rolling mean", "category": "technical", "kind": "coding", "difficulty": "easy",
            "capability": "Python", "topic": "windows", "why": "daily data", "prompt": "Write a rolling mean.",
            "solution": "def f(xs, k): ...", "rubric": [{"point": "correct", "points": 10}], "strong_answer": "O(n)",
            "common_mistakes": ["off by one"], "estimated_min": 20, "competency": "", "stories": []}


class FormatTests(unittest.TestCase):
    def setUp(self):
        reset()
        companies.create_company(name="Nimbus", position="Payroll Specialist")
        prep.save("Nimbus", SHARED, "test")

    def test_the_format_is_guessed_from_the_step(self):
        guess = {"Phone screen": "screen", "Recruiter call": "screen", "Technical interview": "high_level",
                 "Live coding": "live_coding", "Coding round": "live_coding", "System design": "system_design",
                 "Home assignment": "take_home", "Case study": "case_study", "Meet the team": "general",
                 "Hiring manager interview": "general"}
        for name, fmt in guess.items():
            self.assertEqual(Node(name=name).format(), fmt, name)
        # a technical step whose notes say how it runs
        self.assertEqual(Node(name="Technical interview", notes="45 min on HackerRank").format(), "live_coding")
        self.assertEqual(Node(name="Live coding", interview_format="system_design").format(), "system_design")

    def test_each_format_gets_its_own_prep(self):
        registry.run("process.add_step", {"company": "Nimbus", "name": "Technical interview", "state": "planned"})
        listed = next(s for s in registry.run("interview.list", {"company": "Nimbus"}) if s["name"] == "Technical interview")
        self.assertEqual(listed["format"], "high_level")
        high = registry.run("prep.brief", {"company": "Nimbus", "step": "Technical interview"})["instructions"]
        self.assertIn("35 to 50", high)
        self.assertIn("60 to 90 seconds", high)

        registry.run("process.update_step", {"company": "Nimbus", "step": "Technical interview",
                                             "fields": {"interview_format": "live_coding"}})
        b = registry.run("prep.brief", {"company": "Nimbus", "step": "Technical interview"})
        self.assertIn("a live coding interview", b["instructions"])
        self.assertIn("4 to 6 problems", b["instructions"])
        self.assertIn("30-second", b["instructions"])
        self.assertNotIn("60 to 90 seconds", b["instructions"])
        self.assertIn("Live coding", b["context"])
        self.assertIn("Exercises already prepared:", b["context"])  # not repeated
        props = list(b["output_schema"]["properties"])
        self.assertLess(props.index("approach"), props.index("exercises"))
        self.assertLess(props.index("exercises"), props.index("flashcards"))

        prep.save_step("Nimbus", "Technical interview", dict(STEP, approach="Clarify first.", exercises=[EXERCISE]),
                       "test")
        r = prep.get("Nimbus", step=listed["step"])
        self.assertEqual(r.step_result.exercises[0].title, "Rolling mean")
        md = prep.step_markdown("Nimbus", "Technical interview", r.step_result)
        self.assertIn("## How to run this interview", md)
        self.assertIn("### 1. Rolling mean (coding, easy)", md)

    def test_formats_are_listed_for_the_ui(self):
        self.assertIn("live_coding", registry.run("app.info", {})["interview_formats"])


if __name__ == "__main__":
    unittest.main()
