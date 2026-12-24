"""Interview training: the lengths of the sessions, the slots the user picks, and how the plan follows the results."""
import threading
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from jobtracker import registry
from jobtracker.api import app
from jobtracker.models import JobMatch, MockInterview, MockInterviewResult, Requirement
from jobtracker.services import calendar, companies, flashcards, learning, prep, profile, training
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_flashcards import card
from tests.test_interviews import SHARED, STEP
from tests.test_prep import EXERCISE

STEP_NAME = "Technical interview"
NOW = datetime.combine(date.today(), datetime.min.time()).replace(hour=7)
EVENINGS = {"work_start": "09:00", "work_end": "18:00", "study_start": "19:00", "study_end": "22:00",
            "weekend_days": [], "max_per_day_min": 90}
DOMAINS = [{"name": n, "priority": p, "why": "the job", "syllabus": s} for n, p, s in [
    ("Payroll law", "must", ["overtime rules", "leave accrual"]), ("Spreadsheets", "important", ["lookup formulas"]),
    ("Tax filing", "must", ["withholding"])]]
CARDS = ([card(f"Law {i}?", topic="Payroll law", layer="foundation") for i in range(12)]
         + [card(f"Sheet {i}?", topic="Spreadsheets") for i in range(5)]
         + [card(f"Tax {i}?", topic="Tax filing", layer="foundation") for i in range(3)])
WRITTEN = MockInterviewResult(title="Tax filing in practice", exercises=[dict(EXERCISE, title="Late filing", topic="tax")])


def at(s):
    return datetime.fromisoformat(s)


class Clock(datetime):
    """The app's clock in these tests: `Clock.at`, moved by hand."""
    at = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.at


class TrainingTests(unittest.TestCase):
    def setUp(self):
        reset()
        Clock.at = NOW
        for module in (learning, training):
            p = mock.patch.object(module, "datetime", Clock)
            p.start()
            self.addCleanup(p.stop)
        profile.update(study=EVENINGS)
        companies.create_company(name="Nimbus", position="Payroll Specialist")
        prep.save("Nimbus", dict(SHARED, domains=DOMAINS), "test")   # first: scheduling an interview with no prep starts one
        self.day = (date.today() + timedelta(days=10)).isoformat()
        registry.run("process.add_step", {"company": "Nimbus", "name": STEP_NAME, "state": "planned", "date": self.day,
                                          "time": "10:00", "duration_min": 45})
        prep.save_step("Nimbus", STEP_NAME, dict(STEP, flashcards=CARDS, domains=DOMAINS), "test")

    def run_(self, name, **kw):
        return registry.run(f"training.{name}", {"company": "Nimbus", "step": STEP_NAME, **kw})

    def book(self):
        slots = self.run_("slots")["sessions"]
        return self.run_("schedule", starts={s["id"]: s["start"] for s in slots})

    def answer(self, session, verdicts):
        """Answer the deck in a session: `verdicts` in card order, the rest not answered."""
        registry.run("training.start", {"session": session["id"]})
        with flashcards.store.transaction() as book:
            for c, v in zip(CARDS, verdicts, strict=False):
                book.reviews.append(flashcards.FlashcardReview(
                    company_id=companies.find_by_name("Nimbus").id, question=c["question"], verdict=v,
                    step=companies.find_by_name("Nimbus").process.node(STEP_NAME).id,
                    at=Clock.at.isoformat(timespec="seconds")))
        return registry.run("training.complete", {"session": session["id"]})

    def rehearse(self, session, verdict, weak=()):
        Clock.at += timedelta(days=1)
        return registry.run("training.complete", {"session": session["id"], "verdict": verdict, "weak": list(weak)})

    def by_kind(self, plan, kind):
        return next(s for s in plan["sessions"] if s["kind"] == kind)

    # ------------------------------------------------------------ lengths

    def test_lengths_follow_the_deck_and_the_real_interview(self):
        plan = self.run_("get")
        # 15 foundation cards at 30 s + 5 applied at 60 s = 12.5 min, rounded up to 15
        self.assertEqual([(s["id"], s["duration_min"]) for s in plan["sessions"]],
                         [("shock", 15), ("rehearsal", 45 + 30), ("check", 15 + 30)])
        self.assertFalse(plan["saved"])

    def test_a_small_deck_has_a_floor_and_flagged_cards_dont_count(self):
        F = [flashcards.Flashcard(**c) for c in CARDS]
        self.assertEqual(training.cards_minutes(F[:1]), 10)
        self.assertEqual(training.cards_minutes(F[:12] * 4), 25)   # 48 × 30 s = 24 min
        flashcards.rate("Nimbus", STEP_NAME, 1, "down")
        self.assertEqual(self.run_("get")["deck"]["cards"], 19)

    def test_no_deck_no_sessions(self):
        registry.run("process.add_step", {"company": "Nimbus", "name": "Manager interview", "state": "planned"})
        self.assertEqual(registry.run("training.get", {"company": "Nimbus", "step": "Manager interview"})["sessions"], [])
        with self.assertRaisesRegex(ValueError, "prepare this interview first"):
            registry.run("training.slots", {"company": "Nimbus", "step": "Manager interview"})

    # -------------------------------------------------------------- slots

    def test_slots_come_one_after_the_other_before_the_interview(self):
        r = self.run_("slots")
        starts = [at(s["start"]) for s in r["sessions"]]
        self.assertEqual([(d.date() - date.today()).days for d in starts], [0, 1, 2])
        for s in r["sessions"]:
            self.assertGreater(len(s["options"]), 2)
            for o in s["options"]:
                end = at(o) + timedelta(minutes=s["duration_min"])
                self.assertTrue("19:00" <= o[11:] and end <= at(o).replace(hour=22, minute=0))
                self.assertLess(end, at(f"{self.day}T08:00"))
        self.assertIn("can't see your calendar", r["note"])
        self.assertFalse(self.run_("get")["saved"])  # nothing booked

    def test_later_sessions_follow_a_pick(self):
        day = date.today() + timedelta(days=4)
        r = self.run_("slots", picks={"shock": f"{day}T06:30"})   # outside the study hours: the user decides
        self.assertEqual(r["sessions"][0]["start"], f"{day}T06:30")
        self.assertEqual(at(r["sessions"][1]["start"]).date(), day + timedelta(days=1))
        # a rehearsal picked before the cards doesn't fit: it is proposed again, and says why
        r = self.run_("slots", picks={"shock": f"{day}T19:00", "rehearsal": f"{date.today()}T19:00"})
        self.assertIn("must come after", r["sessions"][1]["changed"])
        self.assertGreater(r["sessions"][1]["start"], r["sessions"][0]["start"])

    def test_schedule_refuses_what_cant_work(self):
        t = lambda days, hour="19:00": f"{date.today() + timedelta(days=days)}T{hour}"
        for starts, why in [({"shock": t(-1)}, "past"), ({"rehearsal": t(1)}, "scheduled first"),
                            ({"shock": t(2), "rehearsal": t(1)}, "must come after"),
                            ({"shock": t(1), "rehearsal": f"{self.day}T11:30"}, "after the interview"),
                            ({"shock": t(1), "rehearsal": f"{self.day}T09:00"}, "overlaps"),
                            ({"shock": "tomorrow"}, "YYYY-MM-DD"), ({"nope": t(1)}, "Not a session")]:
            with self.subTest(starts=starts), self.assertRaisesRegex(ValueError, why):
                self.run_("schedule", starts=starts)
        self.assertFalse(self.run_("get")["saved"])  # a refusal saves nothing

    def test_booked_sessions_reach_the_calendar_today_and_the_other_planner(self):
        plan = self.book()
        self.assertTrue(all(s["start"] for s in plan["sessions"]))
        self.assertIn("Flashcards check (Nimbus)", calendar.feed_ics().replace("\r\n ", ""))
        agenda = learning.agenda()["training"]
        self.assertEqual((len(agenda["today"]), len(agenda["upcoming"])), (1, 2))
        first = at(plan["sessions"][0]["start"])
        self.assertIn((first, first + timedelta(minutes=15)), learning.Planner(profile.settings().study).busy)
        listed = next(s for s in registry.run("interview.list", {"company": "Nimbus"}) if s["name"] == STEP_NAME)
        self.assertEqual(listed["training"]["next"]["label"], "Flashcards")

    def test_today_offers_to_schedule_then_reminds_of_the_sessions_without_a_slot(self):
        def offered():
            return [i["to_schedule"] for i in registry.run("today.get", {})["interviews"]]
        self.assertEqual((offered(), training.agenda()["unscheduled"]), ([True], []))
        first = self.run_("slots")["sessions"][0]
        plan = self.run_("schedule", starts={first["id"]: first["start"]})
        self.assertEqual(offered(), [False])
        waiting, = training.agenda()["unscheduled"]
        self.assertEqual(waiting["labels"], ["Rehearsal", "Flashcards check"])
        for s in plan["sessions"][1:]:
            registry.run("training.skip", {"session": s["id"]})
        self.assertEqual(training.agenda()["unscheduled"], [])

    def test_today_offers_nothing_without_flashcards_or_once_past(self):
        node = next(n for n in companies.find_by_name("Nimbus").process.nodes if n.name == STEP_NAME)
        with mock.patch.object(training, "_deck", return_value=[]):
            self.assertFalse(training.to_schedule(companies.find_by_name("Nimbus").id, node))
        Clock.at = NOW + timedelta(days=11)
        self.assertFalse(training.to_schedule(companies.find_by_name("Nimbus").id, node))

    def test_the_booked_sessions_go_to_the_calendar(self):
        client = TestClient(app)
        place = {"company": "Nimbus", "step": STEP_NAME}
        self.assertEqual(client.get("/api/calendar/training.ics", params=place).status_code, 400)   # nothing booked
        self.assertEqual(client.get("/api/calendar/training.ics", params={**place, "company": "Nobody"}).status_code, 404)
        plan = self.book()
        events = self.run_("calendar")
        self.assertEqual([e["start"] for e in events], [s["start"] for s in plan["sessions"]])
        r = client.get("/api/calendar/training.ics", params=place)
        self.assertEqual((r.status_code, r.text.count("BEGIN:VEVENT")), (200, 3))
        self.assertIn("?tab=plan", r.text.replace("\r\n ", ""))
        Clock.at = at(events[0]["end"]) + timedelta(minutes=1)
        self.assertEqual(len(self.run_("calendar")), 2)   # a session already over is left out

    def test_moving_a_booked_session_moves_the_next_ones(self):
        plan = self.book()
        shock, rehearsal, _ = plan["sessions"]
        day = date.today() + timedelta(days=3)
        r = self.run_("slots", picks={shock["id"]: f"{day}T19:00"})
        self.assertGreater(at(r["sessions"][1]["start"]).date(), day)
        plan = self.run_("schedule", starts={s["id"]: s["start"] for s in r["sessions"]})
        self.assertNotEqual(plan["sessions"][1]["start"], rehearsal["start"])

    def test_a_missed_session_waits_for_a_new_slot(self):
        plan = self.book()
        Clock.at = at(plan["sessions"][0]["start"]) + timedelta(hours=2)
        self.assertTrue(self.run_("get")["sessions"][0]["late"])
        self.assertEqual(len(training.agenda()["missed"]), 1)
        self.assertGreater(self.run_("slots")["sessions"][0]["start"], plan["sessions"][0]["start"])

    def test_a_session_longer_than_the_daily_maximum_gets_a_day_of_its_own(self):
        registry.run("process.update_step", {"company": "Nimbus", "step": STEP_NAME, "fields": {"duration_min": 90}})
        r = self.run_("slots")["sessions"][1]
        self.assertEqual(r["duration_min"], 120)
        self.assertIsNotNone(r["start"])

    def test_an_interview_tomorrow_puts_what_it_can_on_the_same_day(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        registry.run("process.update_step", {"company": "Nimbus", "step": STEP_NAME, "fields": {"date": tomorrow}})
        shock, rehearsal, check = self.run_("slots")["sessions"]
        self.assertEqual(at(rehearsal["start"]).date(), date.today())
        self.assertTrue(rehearsal["same_day"])
        self.assertTrue(check["after_interview"] or check["same_day"])

    def test_without_study_hours_the_user_types_the_times(self):
        reset_hours = dict(EVENINGS, study_start="", study_end="")
        profile.update(study=reset_hours)
        r = self.run_("slots")
        self.assertEqual((r["hours_set"], r["unplaced"]), (False, 3))
        plan = self.run_("schedule", starts={"shock": f"{date.today() + timedelta(days=1)}T12:00"})
        self.assertEqual([bool(s["start"]) for s in plan["sessions"]], [True, False, False])

    # ----------------------------------------------------------- the rules

    def test_almost_perfect_flashcards_propose_skipping_the_check(self):
        plan = self.book()
        plan = self.answer(plan["sessions"][0], ["knew"] * 18 + ["missed"] * 2)   # 90%
        shock = self.by_kind(plan, "shock")
        self.assertEqual((shock["score"], shock["answered"], shock["weak"]), (90, 20, ["Tax filing"]))
        p, = plan["proposals"]
        self.assertEqual((p["kind"], p["subject"]), ("skip_check", "Tax filing"))   # must-have first
        self.assertEqual(training.agenda()["proposals"][0]["kind"], "skip_check")
        kept = self.run_("dismiss", proposal=p["key"])
        self.assertEqual(kept["proposals"], [])
        skipped = registry.run("training.skip", {"session": p["session"]})
        self.assertEqual(self.by_kind(skipped, "check")["state"], "skipped")

    def test_below_the_threshold_the_check_stays(self):
        plan = self.answer(self.book()["sessions"][0], ["knew"] * 17 + ["partly"])   # 87.5%, two not answered
        self.assertEqual((self.by_kind(plan, "shock")["score"], plan["proposals"]), (88, []))

    def test_only_the_answers_of_the_session_count(self):
        plan = self.book()
        self.answer(plan["sessions"][0], ["knew"] * 20)
        plan = self.rehearse(self.by_kind(plan, "rehearsal"), "yes")
        Clock.at += timedelta(days=1)
        check = self.by_kind(plan, "check")
        started = registry.run("training.start", {"session": check["id"]})
        self.assertEqual((len(started["todo"]), started["total"]), (20, 20))
        with self.assertRaisesRegex(ValueError, "No card answered"):
            registry.run("training.complete", {"session": check["id"]})
        plan = self.answer(check, ["knew"] * 10)
        self.assertEqual(self.by_kind(plan, "check")["score"], 50)
        self.assertEqual(self.by_kind(plan, "shock")["score"], 100)

    def test_a_rehearsal_not_passed_proposes_another_on_the_weak_subject(self):
        plan = self.answer(self.book()["sessions"][0], ["knew"] * 20)
        rehearsal = self.by_kind(plan, "rehearsal")
        with self.assertRaises(ValueError):
            registry.run("training.complete", {"session": rehearsal["id"]})   # needs a verdict
        plan = self.rehearse(rehearsal, "maybe", ["Spreadsheets"])
        p, = plan["proposals"]   # and skipping the check is no longer proposed
        self.assertEqual((p["kind"], p["subject"], p["existing"]), ("another_interview", "Spreadsheets", ""))
        self.assertEqual(self.rehearse(rehearsal, "yes")["proposals"][0]["kind"], "skip_check")

    def test_without_a_weak_subject_it_is_the_jobs_first_domain(self):
        plan = self.rehearse(self.by_kind(self.book(), "rehearsal"), "no")
        self.assertEqual(plan["proposals"][0]["subject"], "Payroll law")

    def test_an_interview_not_used_yet_comes_before_writing_one(self):
        plan = self.rehearse(self.by_kind(self.book(), "rehearsal"), "no", ["Spreadsheets"])
        sheets = [dict(EXERCISE, title=f"Lookup formulas {i}", topic="lookup formulas", difficulty=d)
                  for i, d in ((1, "hard"), (2, "easy"))]
        companies.create_company(name="Skyline")
        prep.save("Skyline", dict(SHARED, exercises=[EXERCISE, *sheets]), "test")
        p = self.run_("get")["proposals"][0]
        self.assertIn("Skyline", p["existing"])
        with mock.patch.object(training, "_write") as write:
            plan = self.run_("add_interview", subject=p["subject"], because=p["session"])
        write.assert_not_called()
        extra = plan["sessions"][-1]
        self.assertEqual((extra["subject"], extra["duration_min"], extra["mock"]["questions"]), ("Spreadsheets", 75, 2))
        self.assertEqual(plan["proposals"], [])
        prompt = registry.run("rehearsal.prompt", {"company": "Nimbus", "step": STEP_NAME, "session": extra["id"]})["prompt"]
        self.assertIn("The whole interview is on Spreadsheets", prompt)
        self.assertIn("weakest subjects among: Payroll law; Spreadsheets; Tax filing", prompt)
        self.assertEqual([e.title for e in training.store.load().mocks[0].exercises], ["Lookup formulas 2", "Lookup formulas 1"])
        # not passed either: one more, and those exercises aren't offered twice
        self.assertEqual(self.rehearse(extra, "no")["proposals"][0]["existing"], "")

    def test_practised_exercises_are_not_a_new_interview(self):
        prep.save("Nimbus", dict(SHARED, domains=DOMAINS, exercises=[
            dict(EXERCISE, title=f"Withholding {i}", topic="withholding") for i in (1, 2)]), "test")
        c = companies.find_by_name("Nimbus")
        node = c.process.node(STEP_NAME)
        find = lambda: training._available(c, node, "Tax filing", training._domains(c.id, node.id))
        self.assertEqual(find().source, "prep")
        registry.run("practice.record", {"company": "Nimbus", "exercise": "Withholding 1", "score": 8})
        self.assertIsNone(find())
        with training.store.transaction() as book:   # one already written is used first
            book.mocks.append(MockInterview(company_id=c.id, subject="tax filing", title="Ready one"))
        self.assertEqual(find().title, "Ready one")

    # -------------------------------------------------------------- codex

    def written(self, **kw):
        """Run an action that has Codex write an interview, and wait for it. `kw`: how the fake Codex behaves."""
        with mock.patch.object(prep, "codex_status", return_value={"available": True, "reason": ""}), \
                mock.patch.object(prep, "run_codex", **kw) as codex, mock.patch.object(training.push, "notify"):
            plan = self.action()
            for t in threading.enumerate():
                if t.name.startswith("mock-"):
                    t.join(5)
        self.task = codex.call_args.args[0]
        return plan

    def test_codex_writes_the_missing_interview(self):
        plan = self.rehearse(self.by_kind(self.book(), "rehearsal"), "no", ["Tax filing"])
        p = plan["proposals"][0]
        self.action = lambda: self.run_("add_interview", subject="tax filing", because=p["session"])
        self.written(return_value=WRITTEN)
        extra = self.run_("get")["sessions"][-1]
        self.assertEqual((extra["subject"], extra["mock"]["status"], extra["mock"]["title"]),
                         ("Tax filing", "done", "Tax filing in practice"))
        self.assertIn("Tax filing", self.task["instructions"])
        self.assertIn("45 minutes", self.task["instructions"])
        self.assertIn("withholding", self.task["context"])
        self.assertIn("Weak points", self.task["context"])
        self.assertIn("exercises", self.task["output_schema"]["required"])
        slots = self.run_("slots")["sessions"]
        self.assertGreater(slots[-1]["start"], slots[0]["start"])
        self.assertIsNotNone(self.run_("schedule", starts={s["id"]: s["start"] for s in slots})["sessions"][-1]["start"])

    def test_a_failed_run_can_be_tried_again(self):
        self.action = lambda: self.run_("add_interview", subject="Pensions")   # a keyword of the user's own
        self.written(side_effect=RuntimeError("no network"))
        extra = self.run_("get")["sessions"][-1]
        self.assertEqual((extra["mock"]["status"], extra["mock"]["error"]), ("error", "no network"))
        with self.assertRaisesRegex(ValueError, "try again"):
            registry.run("training.start", {"session": extra["id"]})
        self.action = lambda: registry.run("training.rewrite", {"session": extra["id"]})
        self.written(return_value=WRITTEN)
        self.assertEqual(self.run_("get")["sessions"][-1]["mock"]["status"], "done")
        self.assertEqual(len(training.store.load().mocks), 1)

    def test_a_lost_run_is_interrupted_but_a_finished_one_is_not(self):
        with training.store.transaction() as book:
            book.mocks = [MockInterview(company_id="x", subject="a", status="running", requested_at="2026-01-01T10:00:00"),
                          MockInterview(company_id="x", subject="b", requested_at="2026-01-01T10:00:00")]
        lost, finished = training.store.load().mocks
        self.assertEqual(training._mock_view(lost)["status"], "error")
        stale = finished.model_copy(update={"status": "running"})   # read just before it ended
        self.assertEqual(training._mock_view(stale)["status"], "done")

    def test_codex_not_available_adds_nothing(self):
        with mock.patch.object(prep, "codex_status", return_value={"available": False, "reason": "not signed in"}), \
                self.assertRaises(prep.PrepUnavailable):
            self.run_("add_interview", subject="Pensions")
        self.assertFalse(self.run_("get")["saved"])

    # ----------------------------------------------------------- subjects

    def test_other_subjects_of_the_job(self):
        with companies.store.transaction() as book:
            c = next(c for c in book.companies if c.name == "Nimbus")
            c.job_match = JobMatch(text_hash="x", requirements=[
                Requirement(term="Tax filing", required=True), Requirement(term="SAP", required=True),
                Requirement(term="Lookup formulas", required=True), Requirement(term="Jira")])
        plan = self.answer(self.book()["sessions"][0], ["knew"] * 17)
        self.assertEqual([(s["subject"], s["priority"], s["score"]) for s in plan["subjects"]],
                         [("Tax filing", "must", None), ("Spreadsheets", "important", 100), ("SAP", "keyword", None)])

    def test_another_subject_can_replace_the_check(self):
        plan = self.answer(self.book()["sessions"][0], ["knew"] * 20)
        with training.store.transaction() as book:
            book.mocks.append(MockInterview(company_id="other", subject="Tax filing", title="Ready one"))
        p = self.run_("get")["proposals"][0]
        self.assertEqual((p["subject"], p["existing"]), ("Tax filing", "Ready one"))
        plan = self.run_("add_interview", subject=p["subject"], instead_of=p["session"])
        self.assertEqual([(s["kind"], s["state"]) for s in plan["sessions"]],
                         [("shock", "done"), ("rehearsal", "planned"), ("check", "skipped"), ("rehearsal", "planned")])
        self.assertNotIn("Tax filing", [s["subject"] for s in plan["subjects"]])
        self.assertEqual(len(self.run_("slots")["sessions"]), 2)

    def test_cancel_and_a_deleted_application(self):
        self.book()
        self.assertFalse(self.run_("cancel")["saved"])
        self.book()
        companies.delete_company(companies.find_by_name("Nimbus").id)
        self.assertEqual(training.agenda()["today"], [])
        self.assertEqual(training.events(), [])


if __name__ == "__main__":
    unittest.main()
