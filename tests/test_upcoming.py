"""The interviews announced in a debrief become steps of the application's process (services/upcoming.py)."""
import unittest
from unittest import mock

from jobtracker import registry
from jobtracker.models import Recording, TranscriptSegment, UpcomingInterview
from jobtracker.services import companies, llm, prep, recordings, upcoming
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_recordings import DEBRIEF, answer, wait


def said(name, fmt="", notes="", step=""):
    """An announced interview, and what the matching call answers for it (`step`: the id of the step it is)."""
    return UpcomingInterview(name=name, notes=notes), fmt, step


class UpcomingTests(unittest.TestCase):
    def setUp(self):
        reset()
        c = companies.create_company(name="Nimbus", position="Payroll Specialist")
        self.id = c.id
        self.hr = c.process.node("First HR interview").id
        companies.update_step(c.id, self.hr, state="done", date="2026-12-01")
        self.rec = recordings._save(Recording(company_id=c.id, step=self.hr, step_name="First HR interview", file="a.m4a",
                                              uploaded_at="2026-12-01T18:00:00", duration_s=60,
                                              segments=[TranscriptSegment(text="Hello", start=0, end=4)]))

    def debrief(self, *found):
        """The whole analysis, with these interviews announced. Returns the prompt it was given."""
        prompts = []
        ids = [n.id for n in upcoming.later_steps(companies.get_company(self.id).process, self.hr)]

        def structured(instructions, text, schema, effort=""):
            if schema is upcoming._Links:
                prompts.append(text)
                label = lambda step: f"l{ids.index(step) + 1}" if step in ids else step  # noqa: E731
                return schema(steps=[{"step": label(step), "can_be": [99, i]} for i, (_, _, step) in enumerate(found, 1)],
                              formats=[{"number": i, "format": fmt} for i, (_, fmt, _) in enumerate(found, 1)])
            out = answer(instructions, text, schema, effort)
            if hasattr(out, "upcoming"):
                out = out.model_copy(update={"upcoming": [x for x, _, _ in found]})
            return out
        with mock.patch.object(llm, "structured", structured):
            recordings._analyze(self.rec.id)
            self.assertEqual(wait(self.rec.id).status, "done")
        return prompts[0] if prompts else None

    def steps(self):
        return [n.name for n in companies.get_company(self.id).process.order()]

    def node(self, name):
        return companies.get_company(self.id).process.node(name)

    def test_the_whole_process_is_added_in_order_without_dates(self):
        self.debrief(said("Payroll case", "case_study", "One hour on gross to net, with Dana, next week."),
                     said("Team meeting"), said("Final with the CFO", "general", "30 minutes."))
        self.assertEqual(self.steps(), ["Applied", "Response received", "First HR interview", "Payroll case", "Team meeting",
                                        "Final with the CFO", "Reference check"])
        case = self.node("Payroll case")
        self.assertEqual((case.state, case.date, case.type(), case.format()), ("todo", None, "technical", "case_study"))
        self.assertEqual(case.notes, "Said in First HR interview (2026-12-01): One hour on gross to net, with Dana, next week.")
        self.assertEqual((self.node("Team meeting").notes, self.node("Team meeting").type()), ("", "interview"))
        view = registry.run("recording.get", {"id": self.rec.id})
        self.assertEqual([(s["name"], s["created"]) for s in view["upcoming_steps"]],
                         [("Payroll case", True), ("Team meeting", True), ("Final with the CFO", True)])
        self.assertEqual(view["next_step"]["id"], case.id)  # the note for the next interview has somewhere to go
        self.assertIn("One hour on gross to net", prep.step_brief(self.id, case.id)["context"])

    def test_a_step_already_there_keeps_what_the_user_set(self):
        _, mine = companies.add_step(self.id, "Technical round", after=self.hr, state="planned", date="2026-12-20",
                                     notes="Bring a laptop.")
        prompt = self.debrief(said("Live exercise", "live_coding", "In SQL.", step=mine.id), said("Final"))
        self.assertTrue(prompt.endswith("LIST\nL1. Technical round"), prompt)
        node = self.node("Technical round")
        self.assertEqual((node.state, node.date, node.format()), ("planned", "2026-12-20", "live_coding"))
        self.assertEqual(node.notes, "Bring a laptop.\n\nSaid in First HR interview (2026-12-01): In SQL.")
        self.assertEqual(self.steps()[3:], ["Technical round", "Final", "Reference check"])
        # the format the user chose, and an interview that took place, are left alone
        companies.update_step(self.id, mine.id, interview_format="take_home", notes="Went well.", state="done")
        self.debrief(said("Live exercise", "live_coding", "In Python.", step=mine.id))
        node = self.node("Technical round")
        self.assertEqual((node.format(), node.notes), ("take_home", "Went well."))

    def test_writing_the_debrief_again_adds_nothing_twice(self):
        self.debrief(said("Payroll case", "case_study", "One hour."), said("Final", "general", "With the CFO."))
        case, final = self.node("Payroll case"), self.node("Final")
        companies.update_step(self.id, case.id, notes="Mine.\n\n" + case.notes)
        companies.update_step(self.id, final.id, notes="My own words.")
        self.debrief(said("The case", "case_study", "Two hours.", step=case.id), said("final", "general", "With the CEO."))
        self.assertEqual(self.steps()[3:], ["Payroll case", "Final", "Reference check"])
        self.assertEqual(self.node(case.id).notes, "Mine.\n\nSaid in First HR interview (2026-12-01): Two hours.")
        self.assertEqual(self.node(final.id).notes, "My own words.")
        companies.delete_step(self.id, final.id)
        for _ in range(2):  # a step the user deleted stays deleted
            self.debrief(said("Payroll case", step=case.id), said("Final", "general", "With the CEO."))
            self.assertEqual(self.steps()[3:], ["Payroll case", "Reference check"])

    def test_nothing_said_unknown_steps_and_a_closed_application(self):
        before = self.steps()
        self.debrief()
        self.assertEqual(self.steps(), before)
        self.debrief(said("Panel", step="made-up"), said("  "))
        self.assertEqual(self.steps()[3:], ["Panel", "Reference check"])
        companies.update_step(self.id, companies.get_company(self.id).process.closed.id, state="done")
        self.debrief(said("Another one"))
        self.assertNotIn("Another one", self.steps())

    def test_a_step_that_can_be_several_takes_the_first_one_free(self):
        _, one = companies.add_step(self.id, "Manager interview", after=self.hr)
        _, two = companies.add_step(self.id, "Final interview", after=one.id)
        found = [x for x, _, _ in (said("Payroll manager"), said("Exercise"), said("Finance director"))]
        reply = upcoming._Links(steps=[{"step": "L2", "can_be": [3, 1]}, {"step": "L1", "can_be": [3, 1]}], formats=[])
        with mock.patch.object(llm, "structured", return_value=reply):
            links = upcoming.link(found, companies.get_company(self.id).process, self.hr)
        self.assertEqual([links[i].step for i in range(3)], [one.id, "", two.id])

    def test_without_the_matching_call_the_names_decide(self):
        with mock.patch.object(llm, "structured", side_effect=RuntimeError("overloaded")):
            self.assertEqual(upcoming.link([said("Panel")[0]], companies.get_company(self.id).process, self.hr), {})
        with mock.patch.object(upcoming, "link", return_value={}):
            self.debrief(said("Panel"))
            self.debrief(said("the  PANEL"), said("panel ", notes="Two people."))
        self.assertEqual(self.steps()[3:], ["the PANEL", "Panel", "Reference check"])
        self.assertIn("Two people.", self.node("Panel").notes)

    def test_a_reference_check_is_never_an_interview(self):
        self.assertEqual(upcoming.later_steps(companies.get_company(self.id).process, self.hr), [])

    def test_a_problem_with_the_process_keeps_the_debrief(self):
        with mock.patch.object(companies, "edit_process", side_effect=ValueError("loop")):
            self.debrief(said("Panel"))
        self.assertEqual(recordings.get(self.rec.id).debrief.summary, DEBRIEF.summary)


if __name__ == "__main__":
    unittest.main()
