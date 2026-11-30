"""Browser extension actions: which application a page belongs to, match before any CV, adding a job from a page."""
import unittest

from jobtracker import registry
from jobtracker.services import browser, companies
from tests.test_core import reset  # sets the temp data/output env vars first

JOB = """Senior Data Analyst at Nimbus

About the job
We are looking for a Senior Data Analyst. Requirements: strong SQL, dbt and Snowflake. Python is a plus.
"""


class JobKeyTests(unittest.TestCase):
    def test_same_posting_whatever_the_link(self):
        keys = {browser.job_key(u) for u in (
            "https://www.linkedin.com/jobs/view/4012345678/?refId=abc&trk=x",
            "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4012345678",
            "https://linkedin.com/jobs/view/senior-data-analyst-at-nimbus-4012345678")}
        self.assertEqual(keys, {"linkedin.com:4012345678"})
        self.assertEqual(browser.job_key("https://boards.greenhouse.io/nimbus/jobs/123?gh_src=a"),
                         browser.job_key("https://nimbus.ai/careers/?gh_jid=123"))
        self.assertEqual(browser.job_key("https://careers.nimbus.ai/jobs/42/?utm_source=x"), "careers.nimbus.ai/jobs/42")
        self.assertEqual(browser.job_key("not a link"), "")

    def test_board_names_and_linkedin_title(self):
        self.assertEqual(browser.board_name("https://uk.linkedin.com/jobs/view/1"), "LinkedIn")
        self.assertEqual(browser.board_name("https://nimbus.ai/careers"), "")
        self.assertEqual(browser._from_title("(3) Senior Data Analyst | Nimbus | LinkedIn"), ("Nimbus", "Senior Data Analyst"))
        self.assertEqual(browser._from_title("Careers at Nimbus"), ("", ""))


class LookupTests(unittest.TestCase):
    def setUp(self):
        reset()
        companies.create_company(name="Nimbus", position="Data Analyst", website="https://www.nimbus.ai",
                                 job_url="https://www.linkedin.com/jobs/view/4012345678/")
        companies.create_company(name="Globex", position="AI Engineer")

    def test_job_page_and_company_site(self):
        r = registry.run("browser.lookup", {"url": "https://www.linkedin.com/jobs/collections/x/?currentJobId=4012345678"})
        self.assertEqual([a["name"] for a in r["job"]], ["Nimbus"])
        self.assertEqual(r["job"][0]["status"], "Not applied")
        r = registry.run("browser.lookup", {"url": "https://blog.nimbus.ai/2026/our-series-b"})
        self.assertEqual(([a["name"] for a in r["company"]], r["job"]), (["Nimbus"], []))
        r = registry.run("browser.lookup", {"url": "https://www.linkedin.com/jobs/view/999/"})
        self.assertEqual(r, {"job": [], "company": []})  # another job on a board is not Nimbus

    def test_not_assistant_or_mcp_tools(self):
        from jobtracker import mcp_server
        from jobtracker.services import assistant
        self.assertFalse(any(t["name"].startswith("browser") for t in assistant.tools() if "name" in t))
        self.assertFalse(any(name.startswith("browser") for name in mcp_server._visible()))


class MatchAndAddTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_match_before_any_cv(self):
        before = len(companies.list_companies())  # the example applications of a new install
        r = registry.run("browser.match", {"text": JOB, "use_ai": False})
        self.assertIn("SQL", r["keywords"])
        self.assertIsInstance(r["best"], int)
        self.assertEqual(len(companies.list_companies()), before)  # nothing created

    def test_add_job_from_page(self):
        url = "https://www.linkedin.com/jobs/view/4012345678/?trk=x"
        r = registry.run("browser.add_job", {"text": JOB, "url": url, "title": "(2) Senior Data Analyst | Nimbus | LinkedIn",
                                            "generate_cv": False})
        self.assertEqual((r["company"]["name"], r["company"]["position"]), ("Nimbus", "Senior Data Analyst"))
        c = companies.find_by_name("Nimbus")
        self.assertEqual((c.job_url, c.source_type, c.source_detail), (url, "Job board", "LinkedIn"))
        self.assertIn("Snowflake", c.job_description)
        self.assertEqual(registry.run("browser.lookup", {"url": url})["job"][0]["id"], c.id)

    def test_typed_company_wins_and_is_needed(self):
        r = registry.run("browser.add_job", {"text": JOB, "url": "https://nimbus.ai/careers/42", "company": "Nimbus AI",
                                            "position": "Analyst", "generate_cv": False})
        self.assertEqual((r["company"]["name"], r["company"]["source_type"]), ("Nimbus AI", "Company website"))
        with self.assertRaises(ValueError):
            registry.run("browser.add_job", {"text": JOB, "url": "https://example.org/jobs/1", "generate_cv": False})



class CompanyInfoTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.c = companies.create_company(name="Nimbus", position="Data Analyst", website="https://nimbus.example")

    def test_facts_from_a_page_then_saved_and_merged(self):
        found = browser._About(summary="Forecasting for retailers", products=["Nimbus Plan"], size="~200 people",
                               values=["Ownership"], news=["2026-10: Series B"])
        original, available = browser.llm.structured, browser.llm.available
        browser.llm.structured = lambda *a, **k: found
        try:
            r = registry.run("browser.company_facts", {"text": "About Nimbus…", "url": "https://nimbus.example/about",
                                                       "company": self.c.id})
        finally:
            browser.llm.structured, browser.llm.available = original, available
        self.assertEqual((r["company"]["name"], r["found"]["size"], r["current"]["size"]), ("Nimbus", "~200 people", ""))
        self.assertEqual(companies.get_company(self.c.id).info.summary, "")  # nothing saved yet
        registry.run("company.set_info", {"company": self.c.id, "info": {"summary": r["found"]["summary"],
                     "products": r["found"]["products"]}, "source": r["source"]})
        registry.run("company.set_info", {"company": "Nimbus", "info": {"products": ["Nimbus Sense", "Nimbus Plan"],
                     "size": "~250 people"}, "source": "https://nimbus.example/"})
        info = companies.get_company(self.c.id).info
        self.assertEqual(info.products, ["Nimbus Sense", "Nimbus Plan"])  # added, newest first, no duplicate
        self.assertEqual((info.summary, info.size), ("Forecasting for retailers", "~250 people"))
        self.assertEqual(info.sources, ["https://nimbus.example/", "https://nimbus.example/about"])
        self.assertIsNotNone(info.updated_at)

    def test_prep_reads_it_and_update_cannot_overwrite_it(self):
        from pydantic import ValidationError

        from jobtracker.services import prep
        registry.run("company.set_info", {"company": self.c.id, "info": {"summary": "Forecasting for retailers",
                                                                            "values": ["Ownership"]}})
        context = prep._context(companies.get_company(self.c.id))
        self.assertIn("What they do: Forecasting for retailers", context)
        self.assertIn("Values: Ownership", context)
        with self.assertRaises(ValidationError):  # only company.set_info changes it (merge, sources)
            registry.run("company.update", {"id": self.c.id, "fields": {"info": {"summary": "x"}}})


class ApplicationFormTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.c = companies.create_company(name="Nimbus", position="Data Analyst",
                                          job_url="https://jobs.lever.co/nimbus/1f2e3d", job_description=JOB)

    def test_apply_and_thank_you_pages_are_the_job(self):
        for url in ("https://jobs.lever.co/nimbus/1f2e3d/apply", "https://jobs.lever.co/nimbus/1f2e3d/thanks/"):
            self.assertEqual(registry.run("browser.lookup", {"url": url})["job"][0]["id"], self.c.id)
        self.assertEqual(browser.job_key("https://x.example/jobs/42/application/confirmation"), "x.example/jobs/42")

    def test_thank_you_page_marks_applied_once(self):
        r = registry.run("browser.applied", {"url": "https://jobs.lever.co/nimbus/1f2e3d/thanks"})
        self.assertEqual((r["changed"], r["previous"], r["application"]["status"]), (True, "Not applied", "Applied"))
        r = registry.run("browser.applied", {"url": "https://jobs.lever.co/nimbus/1f2e3d/thanks"})
        self.assertEqual((r["changed"], r["previous"]), (False, "Applied"))  # already applied: nothing changes
        registry.run("process.move", {"company": self.c.id, "status": "Not applied"})  # the panel's Undo
        self.assertEqual(companies.get_company(self.c.id).status, "Not applied")

    def test_thank_you_page_elsewhere_uses_the_tab_s_job(self):
        r = registry.run("browser.applied", {"url": "https://careers.example/thank-you", "company": self.c.id})
        self.assertEqual(r["application"]["name"], "Nimbus")
        self.assertIsNone(registry.run("browser.applied", {"url": "https://careers.example/thank-you"})["application"])

    def test_answers_to_the_form_s_questions(self):
        seen = {}

        def fake(instructions, text, schema):
            seen["text"] = text
            return schema(answers=[
                {"question": "Why do you want to work at Nimbus?", "answer": "Your forecasting product…"},
                {"question": "Do you need a visa?", "answer": "", "needs_you": "Your visa status"}])
        original = browser.llm.structured
        browser.llm.structured = fake
        try:
            r = registry.run("browser.answers", {"company": self.c.id, "questions": [
                "Why do you want to work at Nimbus?", "Do you need a visa?", " "]})
        finally:
            browser.llm.structured = original
        self.assertEqual([a["answer"] != "" for a in r], [True, False])
        self.assertEqual(r[1]["needs_you"], "Your visa status")
        self.assertIn("Snowflake", seen["text"])  # the job description is in the context
        self.assertIn("CANDIDATE CV", seen["text"])

if __name__ == "__main__":
    unittest.main()
