"""Profile (greeting name, LinkedIn) and referral tracking on "To apply"."""
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from jobtracker import registry
from jobtracker.models import Chat, UserProfile
from jobtracker.services import assistant, companies, master_cv, prep, profile, rules
from tests.test_core import reset  # sets the temp data/output env vars first


class ProfileTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_profile_uses_the_cv_and_a_preferred_first_name(self):
        registry.run("profile.update", {"name": "Samuel Cohen", "linkedin": "linkedin.com/in/samuel"})
        p = registry.run("profile.get", {})
        self.assertEqual((p["first_name"], p["last_name"], p["greeting"], p["linkedin"]),
                         ("Samuel", "Cohen", "Samuel", "https://linkedin.com/in/samuel"))
        self.assertEqual(master_cv.get_master().profile.name, "Samuel Cohen")  # one place: the CV header
        registry.run("profile.update", {"last_name": "Benguerchon"})
        self.assertEqual(master_cv.get_master().profile.name, "Samuel Benguerchon")
        registry.run("profile.update", {"preferred_name": "Sam"})
        p = registry.run("profile.get", {})
        self.assertEqual((p["first_name"], p["greeting"]), ("Samuel", "Sam"))
        me = registry.run("today.get", {})["me"]
        self.assertEqual(me, {"greeting": "Sam", "linkedin": "https://linkedin.com/in/samuel"})

    def test_github_and_website_go_on_the_cv_after_linkedin(self):
        from docx import Document

        from jobtracker.services import cv_builder
        from tests.test_core import TMP
        registry.run("profile.update", {"linkedin": "linkedin.com/in/ada", "github": "github.com/ada",
                                        "website": "ada.dev"})
        p = registry.run("profile.get", {})
        self.assertEqual((p["github"], p["website"]), ("https://github.com/ada", "https://ada.dev"))
        cv = master_cv.get_master().profile
        self.assertEqual((cv.github, cv.website), ("https://github.com/ada", "https://ada.dev"))
        r = cv_builder.generate_cv(["SQL"], company_name="Links", export_pdf=False)
        doc = Document(str(TMP / "out" / r["docx"]))
        contact = next(par for par in doc.paragraphs if "LinkedIn" in par.text)
        self.assertIn("LinkedIn • GitHub • Website", contact.text)
        targets = [rel.target_ref for rel in doc.part.rels.values() if "hyperlink" in rel.reltype]
        self.assertIn("https://github.com/ada", targets)
        registry.run("profile.update", {"email": "ada@example.com", "phone": "+44 1", "location": "London"})
        cv = master_cv.get_master().profile   # the Profile page fills the CV header
        self.assertEqual((cv.email, cv.phone, cv.location), ("ada@example.com", "+44 1", "London"))
        p = registry.run("profile.get", {})
        self.assertEqual((p["phone"], p["location"]), ("+44 1", "London"))
        registry.run("profile.update", {"github": ""})  # "" removes it
        self.assertEqual(master_cv.get_master().profile.github, "")

    def test_referral_status_on_to_apply(self):
        for c in companies.list_companies():
            companies.delete_company(c.id)
        companies.create_company(name="NoRef")
        c = companies.create_company(name="Orbitex", referee="Dana")
        status = lambda: {a["company"]: (a["referral"], a["asked_hours"]) for a in rules.to_apply(companies.list_companies())}  # noqa: E731
        self.assertEqual(status(), {"NoRef": ("none", None), "Orbitex": ("to_ask", None)})
        with self.assertRaises(ValueError):
            registry.run("company.referral", {"company": "NoRef"})  # asked whom?
        registry.run("company.referral", {"company": "Orbitex"})
        self.assertEqual(status()["Orbitex"], ("asked", 0))
        self.assertIn("Asked Dana for a referral", companies.get_company(c.id).notes)
        ago = lambda hours: (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")  # noqa: E731
        companies.update_company(c.id, referral_asked_at=ago(23))
        self.assertEqual(status()["Orbitex"], ("asked", 23))
        companies.update_company(c.id, referral_asked_at=ago(25))
        self.assertEqual(status()["Orbitex"], ("no_answer", 25))
        self.assertEqual([x.name for x in rules.referral_silent(companies.list_companies())], ["Orbitex"])
        companies.update_company(c.id, referral_asked_at=(date.today() - timedelta(days=3)).isoformat())  # older data
        self.assertEqual(status()["Orbitex"][0], "no_answer")
        registry.run("company.referral", {"company": "NoRef", "referee": "Avi", "asked": False})
        self.assertEqual(status()["NoRef"], ("to_ask", None))

    def test_referee_without_answer_then_a_new_one_then_referred(self):
        for c in companies.list_companies():
            companies.delete_company(c.id)
        c = companies.create_company(name="Orbitex", referee="Dana")
        companies.create_company(name="NoRef")
        with self.assertRaises(ValueError):
            registry.run("company.referral", {"company": "NoRef", "outcome": "no_answer"})  # no referee
        registry.run("company.referral", {"company": "Orbitex"})
        registry.run("company.referral", {"company": "Orbitex", "outcome": "no_answer"})
        c = companies.get_company(c.id)
        self.assertEqual((c.referee, c.referral_asked_at, c.referees_tried, c.status), ("", None, ["Dana"], "Not applied"))
        row = rules.to_apply([c])[0]
        self.assertEqual((row["referral"], row["referees_tried"]), ("none", ["Dana"]))
        registry.run("company.referral", {"company": "Orbitex", "referee": "Avi"})
        registry.run("company.referral", {"company": "Orbitex", "outcome": "referred"})
        c = companies.get_company(c.id)
        self.assertEqual((c.status, c.source_type, c.source_detail, c.referees_tried), ("Applied", "Referral / network", "Avi", ["Dana"]))
        self.assertIn("Referred by Avi", c.notes)
        self.assertEqual(rules.referral_silent([c]), [])  # applied: nothing to ask anymore

    def test_what_you_look_for_flags_jobs_that_dont_fit(self):
        registry.run("profile.update", {"target_roles": ["Data Scientist", "AI Engineer", "data scientist"],
                                        "locations": ["Tel Aviv"], "work_models": ["Hybrid", "Remote"]})
        self.assertEqual(profile.settings().target_roles, ["Data Scientist", "AI Engineer"])  # duplicates dropped
        fits = lambda **f: profile.fit(companies.create_company(name="X", **f))  # noqa: E731
        self.assertEqual(fits(position="Staff Data Scientist", location="Tel Aviv-Yafo", work_model="Hybrid"), [])
        self.assertEqual(fits(position="Senior AI Engineer"), [])
        warnings = fits(position="Product Manager", location="Haifa", work_model="On-site")
        self.assertEqual(len(warnings), 3)
        self.assertIn("not one of your target roles", warnings[0])
        self.assertEqual(fits(position="Data Scientist", location="Berlin", work_model="Remote"), [])  # remote: anywhere
        self.assertIn("fit", rules.to_apply(companies.list_companies())[0])

    def test_salary_goals_language_and_assistant_context(self):
        registry.run("profile.update", {"salary_expectation": "38k ILS/month", "interview_language": "Hebrew",
                                        "goals": {"applications": 5}, "notice_period": "1 month"})
        self.assertEqual(companies.create_company(name="New").salary_expectation, "38k ILS/month")
        self.assertEqual(companies.create_company(name="Own", salary_expectation="40k").salary_expectation, "40k")
        registry.run("profile.update", {"goals": {"practice_answers": 10}})  # merged with the applications goal
        goals = registry.run("today.get", {})["goals"]
        self.assertEqual((goals["applications"], goals["practice_answers"]), ({"done": 0, "goal": 5}, {"done": 0, "goal": 10}))
        self.assertIn("Write all the text in Hebrew", prep.brief("New")["instructions"])
        self.assertIn("Write all the text in English", prep.brief("New", language="English")["instructions"])
        text = assistant._instructions(Chat())
        self.assertIn("salary expectation: 38k ILS/month", text)
        self.assertIn("notice period: 1 month", text)
        registry.run("process.set_state", {"company": "New", "step": "Applied", "state": "done"})  # no date: today
        self.assertEqual(registry.run("today.get", {})["goals"]["applications"]["done"], 1)
        registry.run("profile.update", {"goals": {"applications": 0, "practice_answers": 0}})
        self.assertIsNone(registry.run("today.get", {})["goals"])

    def test_the_ai_writes_in_the_profile_language(self):
        self.assertEqual((profile.language(), profile.prep_language()), ("English", "English"))
        registry.run("profile.update", {"language": "French"})
        self.assertEqual((profile.language(), profile.prep_language()), ("French", "French"))
        companies.create_company(name="New")
        self.assertIn("Write all the text in French", prep.brief("New")["instructions"])
        self.assertIn(" in French (profile.update language)", assistant._instructions(Chat()))
        registry.run("profile.update", {"interview_language": "Hebrew"})  # preps can differ, and go back
        self.assertEqual((profile.language(), profile.prep_language()), ("French", "Hebrew"))
        registry.run("profile.update", {"interview_language": ""})
        self.assertEqual(profile.prep_language(), "French")

    def test_every_prompt_that_writes_to_the_user_names_the_language(self):
        from types import SimpleNamespace

        from jobtracker.services import browser, flashcards, interviews, llm, mail, summary
        registry.run("profile.update", {"language": "French"})
        c = companies.create_company(name="New", position="Analyst", job_description="SQL")
        sent = []

        class Stop(Exception):
            pass

        def structured(instructions, *a, **k):
            sent.append(instructions)
            raise Stop
        card = SimpleNamespace(question="Q", answer="A", key_points=[])
        node = SimpleNamespace(id="s", name="Call")
        note = {"interviewers": "", "notes": "It went well", "checks": [{"claim": "x", "verdict": "unchecked", "suggested": False}]}
        email = {"sender": "a", "subject": "b", "received_at": "", "text": "c"}
        with mock.patch.object(llm, "structured", structured), mock.patch.object(flashcards, "_cards", lambda *a: []), \
                mock.patch.object(flashcards, "_card", lambda *a: card), mock.patch.object(interviews, "step_node", lambda *a: node), \
                mock.patch.object(interviews, "get", lambda *a: note):
            for call in (lambda: flashcards.check("New", "s", 1, "answer"), lambda: interviews.suggest("New", "s"),
                         lambda: mail.classify(email, [c]), lambda: browser.company_facts("text", "https://x.example", "New"),
                         lambda: browser.answers("New", ["Why us?"]), lambda: summary.review_summary("New")):
                with self.assertRaises(Stop):
                    call()
        self.assertEqual(len(sent), 6)
        for instructions in sent:
            self.assertIn("in French", instructions)

    def test_a_profile_from_before_the_language_setting(self):
        old = UserProfile.model_validate({"interview_language": "English"})  # it was only the default
        self.assertEqual((old.language, old.interview_language), ("English", ""))
        self.assertEqual(UserProfile.model_validate({"interview_language": "Hebrew"}).interview_language, "Hebrew")
        chosen = UserProfile.model_validate({"language": "French", "interview_language": "English"})
        self.assertEqual(chosen.interview_language, "English")


if __name__ == "__main__":
    unittest.main()
