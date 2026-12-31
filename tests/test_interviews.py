"""Per-interview preps, rehearsal prompts, interview notes and assumption checks."""
import unittest

from jobtracker import registry
from jobtracker.services import companies, interviews, llm, prep
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_prep import RESULT

SHARED = dict(RESULT, assumptions=[{"claim": "The process has three stages", "basis": "Glassdoor"},
                                   {"claim": "The technical round is live SQL", "basis": "guess"}])
QUESTION = {"question": "Why are you leaving?", "why": "Motivation", "how_to_answer": "Toward, not away"}
STEP = {"stage_goal": "30 min with a recruiter", "thread": "Payroll at scale", "pitch": "I run payroll… [ask: team size]",
        "why_us": "Expansion to new countries", "likely_questions": [QUESTION], "sensitive_points": [QUESTION],
        "to_find_out": ["What are the next stages?"],
        "assumptions": [{"claim": "The call lasts 30 minutes", "basis": "guess"}], "sources": []}


class InterviewTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.c = companies.create_company(name="Nimbus", position="Payroll Specialist", salary_expectation="20k",
                                          job_description="Run payroll for 4 countries.")
        for name in ("Phone screen", "Manager interview"):
            registry.run("process.add_step", {"company": "Nimbus", "name": name, "state": "planned"})
        self.c = companies.find_by_name("Nimbus")
        self.screen = self.c.process.node("Phone screen")
        self.manager = self.c.process.node("Manager interview")
        prep.save(self.c.id, SHARED, "test")

    def test_phone_screen_is_an_hr_interview(self):
        self.assertEqual(self.screen.type(), "hr")
        names = [s["name"] for s in registry.run("interview.list", {"company": "Nimbus"})]
        self.assertIn("Phone screen", names)
        self.assertIn("Manager interview", names)
        self.assertNotIn("Applied", names)

    def test_step_prep_is_separate_from_the_shared_one(self):
        prep.save_step("Nimbus", "Phone screen", STEP, "test")
        self.assertEqual(prep.get("Nimbus").result.company_summary, "Nimbus builds analytics.")  # shared untouched
        got = registry.run("prep.get", {"company": "Nimbus", "step": "Phone screen"})
        self.assertEqual(got["step_result"]["thread"], "Payroll at scale")
        self.assertIsNone(registry.run("prep.get", {"company": "Nimbus", "step": "Manager interview"}))
        # the user's own pitch survives a new version of the prep
        registry.run("prep.set_pitch", {"company": "Nimbus", "step": "Phone screen", "pitch": "My own pitch"})
        prep.save_step("Nimbus", "Phone screen", dict(STEP, thread="New thread"), "again")
        again = prep.get("Nimbus", step=self.screen.id)
        self.assertEqual((again.my_pitch, again.step_result.thread), ("My own pitch", "New thread"))
        self.assertEqual(len(prep.versions("Nimbus")), 1)

    def test_step_brief_builds_on_the_shared_prep(self):
        b = registry.run("prep.brief", {"company": "Nimbus", "step": "Phone screen"})
        self.assertEqual(b["kind"], "step")
        self.assertIn("Nimbus builds analytics.", b["context"])
        self.assertIn("The interview to prepare: Phone screen (Recruiter / HR screen)", b["context"])
        self.assertIn("candidate's expectation: 20k", b["context"])
        self.assertIn("Tell me about yourself", b["instructions"])  # the pitch guide is appended
        self.assertIn("pitch", b["output_schema"]["required"])

    def test_every_brief_weighs_weak_spots_by_risk(self):
        for step in ("", "Phone screen", "Manager interview"):  # "": the shared prep
            told = registry.run("prep.brief", {"company": "Nimbus", "step": step})["instructions"]
            self.assertIn("Weigh the candidate's weak spots by risk", told)
            self.assertIn("Medium (unlikely but harmful, or likely but minor)", told)

    def test_what_the_company_said_to_prepare_reaches_both_preps(self):
        registry.run("process.add_step", {"company": "Nimbus", "name": "Technical interview", "state": "planned",
                                          "notes": "Recruiter: revise multi-country payroll rules and Excel lookups."})
        registry.run("process.update_step", {"company": "Nimbus", "step": "Phone screen",
                                             "fields": {"state": "done", "notes": "Met Dana."}})
        shared = registry.run("prep.brief", {"company": "Nimbus"})
        self.assertIn("revise multi-country payroll rules", shared["context"])
        self.assertIn("Technical interview (to come", shared["context"])
        self.assertLess(shared["context"].index("Technical interview (to come"),
                        shared["context"].index("Phone screen (done"))  # the interviews to come first
        self.assertIn("comes first", shared["instructions"])
        step = registry.run("prep.brief", {"company": "Nimbus", "step": "Technical interview"})
        self.assertIn("What the candidate noted about this interview", step["context"])
        self.assertIn("revise multi-country payroll rules", step["context"])

    def test_notes_check_assumptions_and_corrections_feed_later_preps(self):
        prep.save_step("Nimbus", "Phone screen", STEP, "test")
        n = registry.run("interview.notes.get", {"company": "Nimbus", "step": "Phone screen"})
        claims = [c["claim"] for c in n["checks"]]
        self.assertEqual(claims, ["The call lasts 30 minutes", "The process has three stages",
                                  "The technical round is live SQL"])
        with self.assertRaises(ValueError):  # a wrong assumption needs its correction
            interviews.save("Nimbus", "Phone screen", checks=[{"claim": "The call lasts 30 minutes", "verdict": "wrong"}])
        registry.run("interview.notes.save", {
            "company": "Nimbus", "step": "Phone screen", "interviewers": "Dana, recruiter", "notes": "Asked about notice.",
            "checks": [{"claim": "The call lasts 30 minutes", "verdict": "right"},
                       {"claim": "The process has three stages", "verdict": "wrong",
                        "correction": "Four stages, with a home assignment"}]})
        context = prep.brief("Nimbus")["context"]
        self.assertIn("WRONG: The process has three stages → actually: Four stages, with a home assignment", context)
        self.assertIn("Confirmed: The call lasts 30 minutes", context)
        # a shared assumption settled after the phone screen isn't asked again for the next interview
        later = [c["claim"] for c in interviews.get("Nimbus", "Manager interview")["checks"]]
        self.assertEqual(later, ["The technical round is live SQL"])
        self.assertIn("Four stages", registry.run("rehearsal.prompt", {"company": "Nimbus", "step": "Manager interview"})["prompt"])
        listed = {s["name"]: s for s in registry.run("interview.list", {"company": "Nimbus"})}
        self.assertEqual((listed["Phone screen"]["wrong"], listed["Phone screen"]["has_notes"]), (1, True))

    def test_ai_suggestions_never_override_the_user(self):
        interviews.save("Nimbus", "Phone screen", notes="Three stages confirmed; SQL round is a take-home.",
                        checks=[{"claim": "The process has three stages", "verdict": "unclear", "correction": "maybe"}])
        out = interviews._Verdicts(checks=[
            interviews._Verdict(claim="The process has three stages", verdict="right", correction=""),
            interviews._Verdict(claim="The technical round is live SQL", verdict="wrong", correction="A take-home")])
        saved = llm.available, llm.structured
        llm.available, llm.structured = (lambda: True), (lambda instructions, text, schema: out)
        try:
            n = registry.run("interview.notes.suggest", {"company": "Nimbus", "step": "Phone screen"})
        finally:
            llm.available, llm.structured = saved
        by = {c["claim"]: c for c in n["checks"]}
        self.assertEqual(by["The process has three stages"]["verdict"], "unclear")  # the user's verdict is kept
        self.assertEqual((by["The technical round is live SQL"]["verdict"], by["The technical round is live SQL"]["suggested"]),
                         ("wrong", True))

    def test_rehearsal_prompt_plays_a_recruiter_and_coaches(self):
        prep.save_step("Nimbus", "Phone screen", STEP, "test")
        registry.run("prep.set_pitch", {"company": "Nimbus", "step": "Phone screen", "pitch": "My own pitch"})
        r = registry.run("rehearsal.prompt", {"company": "Nimbus", "step": "Phone screen", "channel": "voice"})
        text = r["prompt"]
        self.assertIn("recruiter / HR interviewer", text)
        self.assertIn("Drafted pitch: My own pitch", text)
        self.assertIn("Run payroll for 4 countries.", text)
        self.assertIn("redo", text)
        self.assertIn("invent a fact", text)
        self.assertNotIn("{", text.split("# The job")[0].replace("{{", ""))  # every slot filled


if __name__ == "__main__":
    unittest.main()
