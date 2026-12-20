"""Core behaviour tests. Run: .venv/bin/python -m unittest discover tests"""
import shutil
import unittest

from jobtracker import actions, config, registry  # noqa: E402,F401
from jobtracker.services import companies, cv_builder, master_cv, pdf  # noqa: E402
from tests import TMP, assert_isolated  # tests/__init__.py set up the throwaway folders first


def reset():
    """Fresh, empty test folders. Refuses to continue if the app points anywhere else."""
    assert_isolated()
    shutil.rmtree(TMP, ignore_errors=True)


class KeywordTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_extract_known_keywords_from_description(self):
        found = master_cv.extract_keywords("Strong SQL and Python. SQL is a must. Looker is a plus.")
        self.assertEqual(found[0], "SQL")  # most frequent first
        self.assertIn("Python", found)
        self.assertIn("Looker", found)

    def test_whole_word_match_with_symbols(self):
        self.assertTrue(master_cv.keyword_pattern("C++").search("I write C++ daily"))
        self.assertFalse(master_cv.keyword_pattern("SQL").search("NoSQLish"))
        self.assertTrue(master_cv.keyword_pattern("Time Series").search("time-series models"))

    def test_bullet_matches_only_words_in_text(self):
        b = master_cv.Bullet(lead="Copilot:", text="Built dashboards in Tableau for LLMs", keywords=["Data Visualization"])
        self.assertEqual(master_cv.bullet_matches(b, ["tableau", "Data Visualization", "LLM", "copilot", "SQL"]),
                         ["tableau", "LLM", "copilot"])


class SelectionTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_every_achievement_kept_unmatched_ones_flagged(self):
        cv = cv_builder.select_bullets(["Tableau"])
        total = sum(len(e.bullets) for e in master_cv.get_master().experiences)
        kept = [b for e in cv.experiences for b in e.bullets]
        self.assertEqual(len(kept), total)  # a shallow job description still gets a full CV
        self.assertTrue(all(b.fallback == (not b.matched) for b in kept))
        acme = next(e for e in cv.experiences if e.company == "Acme Corp")
        self.assertTrue(all(b.fallback for b in acme.bullets))

    def test_unmatched_bullets_are_cut_first(self):
        cv = cv_builder.select_bullets(["Tableau"])
        self.assertTrue(cv_builder._remove_weakest(cv).fallback)

    def test_roles_with_no_match_can_be_dropped(self):
        cv = cv_builder.select_bullets(["Tableau"], keep_unmatched_roles=False)
        self.assertNotIn("Acme Corp", [e.company for e in cv.experiences])

    def test_trimming_respects_budget_and_pins(self):
        exp = master_cv.get_master().experiences[0]
        pinned = master_cv.add_bullet(exp.id, "Pinned achievement " * 5, ["Python"], pinned=True)
        for i in range(40):
            master_cv.add_bullet(exp.id, f"Long Python bullet number {i} " * 6, ["Python"])
        cv = cv_builder.fit_estimate(cv_builder.select_bullets(["Python"]), budget=0.97)
        from jobtracker.cv_templates import get_template
        self.assertLessEqual(get_template(None).estimate_pages(cv), 0.97)
        self.assertTrue(cv.removed)
        kept_ids = {b.id for e in cv.experiences for b in e.bullets}
        self.assertIn(pinned.id, kept_ids)

    def test_an_application_can_force_a_bullet_that_would_be_cut(self):
        exp = master_cv.get_master().experiences[0]
        for i in range(40):
            master_cv.add_bullet(exp.id, f"Long Python bullet number {i} " * 6, ["Python"])
        cut = cv_builder.fit_estimate(cv_builder.select_bullets(["Python"]), budget=0.97).removed[0]
        company = companies.create_company(name="Forced Co")
        registry.run("company.set_cv_include", {"company": company.id, "bullet_id": cut.id})
        preview = registry.run("cv.preview", {"keywords": ["Python"], "company": company.id})
        kept = {b["id"]: b for e in preview["experiences"] for b in e["bullets"]}
        self.assertTrue(kept[cut.id]["forced"])
        self.assertNotIn(cut.id, {b["id"] for b in preview["removed"]})
        other = registry.run("cv.preview", {"keywords": ["Python"]})  # another application: not forced
        self.assertIn(cut.id, {b["id"] for b in other["removed"]})
        free = registry.run("cv.preview", {"keywords": ["Python"], "include": [cut.id]})  # a CV for no application
        self.assertNotIn(cut.id, {b["id"] for b in free["removed"]})
        registry.run("company.set_cv_include", {"company": company.id, "bullet_id": cut.id, "include": False})
        self.assertEqual(companies.get_company(company.id).cv_include, [])
        with self.assertRaises(companies.NotFound):
            registry.run("company.set_cv_include", {"company": company.id, "bullet_id": "nope"})


class GenerationTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_generate_writes_docx_in_company_folder_and_links_it(self):
        company = companies.create_company(name="ACME & Sons", position="Senior Data Scientist")
        r = registry.run("cv.generate", {"keywords": ["SQL"], "company_id": company.id})
        self.assertTrue((config.OUTPUT_DIR / r["docx"]).exists())
        self.assertEqual(r["docx"], "ACME & Sons/Your-Name-Senior-Data-Scientist-ACME-Sons.docx")
        self.assertEqual(companies.get_company(company.id).documents[0].docx, r["docx"])

    def test_templates_render_lead_group_and_languages(self):
        from docx import Document
        exp = master_cv.get_master().experiences[0]
        master_cv.add_bullet(exp.id, "Shipped a coding assistant.", ["Copilot"], lead="Copilot:", group="Atlas Copilot")
        master_cv.set_languages(["French (Native)"])
        for template in ("elegant",):
            r = cv_builder.generate_cv(["Copilot"], company_name=f"T {template}", template=template)
            doc = Document(str(config.OUTPUT_DIR / r["docx"]))
            texts = [p.text for p in doc.paragraphs]
            self.assertIn("Atlas Copilot", texts)
            bullet = next(p for p in doc.paragraphs if p.text.startswith("Copilot:"))
            self.assertTrue(bullet.runs[0].bold)
            self.assertTrue(any("French (Native)" in t for t in texts), template)

    def test_cv_file_name_is_first_last_position_company(self):
        registry.run("profile.update", {"first_name": "Jean-Luc", "last_name": "De la Croix"})
        p = master_cv.get_master().profile
        self.assertEqual(p.name, "Jean-Luc De la Croix")  # the CV header follows
        self.assertEqual(cv_builder.cv_file_stem(p, "ML Engineer (GenAI)", "Wix.com Ltd."),
                         "Jean-Luc-De-la-Croix-ML-Engineer-GenAI-Wix.com-Ltd")
        general = cv_builder.generate_general(export_pdf=False)  # no company: first-last-title
        self.assertEqual(general["docx"], f"Master CV/Jean-Luc-De-la-Croix-{p.title.replace(' ', '-')}.docx")

    def test_existing_cv_is_archived_not_overwritten(self):
        first = cv_builder.generate_cv(["SQL"], company_name="Again")
        cv_builder.generate_cv(["Python"], company_name="Again")
        archived = list((config.OUTPUT_DIR / "Again" / "archive").glob("Your-Name-*_20*.docx"))
        self.assertEqual(len(archived), 1)
        self.assertTrue((config.OUTPUT_DIR / first["docx"]).exists())

    def test_pdf_loop_removes_bullets_until_one_page(self):
        pages = iter([3, 2, 1])
        originals = pdf.available_engine, pdf.convert, pdf.page_count
        pdf.available_engine = lambda: "fake"
        pdf.convert = lambda d, p: p.write_bytes(b"%PDF") or p
        pdf.page_count = lambda p: next(pages)
        try:
            r = cv_builder.generate_cv(["SQL", "Python"], company_name="Fake")
        finally:
            pdf.available_engine, pdf.convert, pdf.page_count = originals
        self.assertEqual(r["pages"], 1)
        self.assertEqual(len(r["removed"]), 2)


class ActionTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_update_changes_only_given_fields(self):
        c = registry.run("company.create", {"name": "X", "position": "Analyst", "location": "Paris"})
        u = registry.run("company.update", {"id": c["id"], "fields": {"location": "Lyon"}})
        self.assertEqual((u["position"], u["location"]), ("Analyst", "Lyon"))

    def test_workflow_new_application(self):
        r = registry.run("workflow.new_application", {
            "name": "Agent Co", "position": "Data Analyst",
            "job_description": "We use SQL, dbt and Snowflake.", "generate_cv": False})
        self.assertEqual(set(r["keywords"]), {"SQL", "dbt", "Snowflake"})
        self.assertIn("gaps", r)
        self.assertEqual(len(registry.run("company.list", {"query": "Agent"})), 1)

    def test_another_job_at_a_tracked_company_is_a_new_application(self):
        first = registry.run("company.create", {"name": "Crumb", "position": "Head Baker",
                                                "job_description": "Lead the bakery team."})
        registry.run("process.set_state", {"company": first["id"], "step": "Applied", "state": "done"})
        r = registry.run("workflow.new_application", {"name": "Crumb", "position": "Pastry Cook",
                                                       "job_description": "Laminated doughs.", "generate_cv": False})
        self.assertNotEqual(first["id"], r["company"]["id"])
        self.assertEqual([{"id": first["id"], "position": "Head Baker", "status": "Applied"}],
                         r["other_applications_here"])
        kept = registry.run("company.get", {"id": first["id"]})
        self.assertEqual(("Head Baker", "Lead the bakery team.", "Applied"),
                         (kept["position"], kept["job_description"], kept["status"]))

    def test_the_same_job_again_updates_its_application(self):
        first = registry.run("company.create", {"name": "Crumb", "position": "Head Baker"})
        same = registry.run("workflow.new_application", {"name": "crumb", "position": "Head baker",
                                                          "job_description": "Lead the team.", "generate_cv": False})
        self.assertEqual(first["id"], same["company"]["id"])
        self.assertNotIn("other_applications_here", same)
        by_link = registry.run("company.create", {"name": "Oven", "position": "Baker", "job_url": "https://x.io/j/1"})
        again = registry.run("workflow.new_application", {"name": "Oven", "position": "Senior Baker",
                                                           "job_url": "https://x.io/j/1/", "generate_cv": False})
        self.assertEqual(by_link["id"], again["company"]["id"])  # same posting link, the title reworded
        blank = registry.run("company.create", {"name": "Loaf"})
        filled = registry.run("workflow.new_application", {"name": "Loaf", "position": "Baker", "generate_cv": False})
        self.assertEqual(blank["id"], filled["company"]["id"])  # an application with no job yet gets this one

    def test_news_and_updates_accept_the_company_name(self):
        c = registry.run("company.create", {"name": "Crumb", "position": "Baker"})
        registry.run("company.log_update", {"id": "Crumb", "by": "them", "note": "Trial shift set"})
        registry.run("company.update", {"id": "crumb", "fields": {"location": "Lyon"}})
        got = registry.run("company.get", {"id": c["id"]})
        self.assertEqual(("them", "Lyon"), (got["last_update_by"], got["location"]))
        self.assertIn("Trial shift set", got["notes"])

    def test_an_exact_name_resolves_even_inside_a_longer_one(self):
        from jobtracker.services import companies
        a = registry.run("company.create", {"name": "Astra", "position": "Engineer"})
        b = registry.run("company.create", {"name": "Astra Structures", "position": "Engineer"})
        self.assertEqual(b["id"], companies.resolve("Astra Structures").id)
        self.assertEqual(a["id"], companies.resolve("astra").id)
        self.assertEqual(b["id"], companies.resolve("Astra Structures engineer").id)  # the most specific name

    def test_every_action_has_schema_and_description(self):
        for a in registry.manifest():
            self.assertTrue(a["description"], a["name"])
            self.assertEqual(a["input_schema"]["type"], "object")


if __name__ == "__main__":
    unittest.main()


class PlainDashesTests(unittest.TestCase):
    def test_long_dashes_become_commas_and_ranges_hyphens(self):
        from jobtracker.textstyle import plain_dashes
        cases = {
            "enterprise software – from classical ML to LLMs.": "enterprise software, from classical ML to LLMs.",
            "Built X—a pipeline—that scaled.": "Built X, a pipeline, that scaled.",
            "Shipped it — fast.": "Shipped it, fast.",
            "2019 – 2021": "2019 - 2021", "2019 – Present": "2019 - Present", "5–10 people": "5-10 people",
            "no dash - here": "no dash - here",
        }
        for given, expected in cases.items():
            self.assertEqual(plain_dashes(given), expected)
