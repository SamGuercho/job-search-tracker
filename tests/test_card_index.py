"""Card index: cards and likely questions of every application, searched by keyword and picked for the next prep."""
import unittest

from jobtracker import registry
from jobtracker.services import card_index, companies, flashcards, prep
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_flashcards import card
from tests.test_interviews import SHARED, STEP

OLD = [card("What is stationarity in a time series?", topic="Forecasting", layer="foundation"),
       card("What is target leakage?", topic="Forecasting", layer="foundation"),
       card("How does Acme forecast warehouse demand?", topic="Forecasting"),
       card("What is a hazard rate?", topic="Survival analysis", layer="foundation"),
       card("What does Acme sell?", "company", "Company"),
       card("What is a stationary distribution?", topic="Markov chains", layer="foundation")]


def mark(company, n, verdict, step="Technical interview"):
    registry.run("flashcards.mark", {"company": company, "step": step, "card": str(n), "verdict": verdict})


class CardIndexTests(unittest.TestCase):
    def setUp(self):
        reset()
        emit = flashcards.telemetry.emit
        flashcards.telemetry.emit = lambda *a, **kw: None
        self.addCleanup(setattr, flashcards.telemetry, "emit", emit)
        for name in ("Acme", "Nimbus"):
            companies.create_company(name=name, position="Data Scientist")
            registry.run("process.add_step", {"company": name, "name": "Technical interview", "state": "planned"})
        prep.save("Acme", SHARED, "test")
        prep.save_step("Acme", "Technical interview", dict(STEP, flashcards=OLD), "test")
        mark("Acme", 1, "missed"); mark("Acme", 1, "partly")         # saved, weak  # noqa: E702
        mark("Acme", 2, "knew")                                      # answered once: learnt, not saved
        mark("Acme", 3, "missed")                                    # applied to Acme, answered
        mark("Acme", 5, "knew")                                      # company card, other job
        mark("Acme", 6, "missed")                                    # answered, then flagged 👎
        registry.run("flashcards.rate", {"company": "Acme", "step": "Technical interview", "card": "6",
                                         "rating": "down"})
        prep.save("Nimbus", dict(SHARED, domains=[{"name": "Forecasting", "priority": "must", "why": "JD",
                                                   "syllabus": ["stationarity", "target leakage", "backtesting"]}]),
                  "test")

    def test_the_next_prep_gets_the_cards_matching_its_domains(self):
        context = registry.run("prep.brief", {"company": "Nimbus", "step": "Technical interview"})["context"]
        self.assertIn("[weak] Forecasting: What is stationarity in a time series? (from Acme; matches: Forecasting, "
                      "stationarity)", context)
        self.assertIn("[learnt] Forecasting: What is target leakage?", context)
        self.assertIn("never its facts", context)
        lines = context[context.index("[weak]"):]
        self.assertLess(lines.index("stationarity in a time"), lines.index("target leakage?"))  # weak before learnt
        self.assertNotIn("What does Acme sell?", context)            # another job, not on this map
        self.assertNotIn("hazard rate", context)                     # never answered, not saved
        self.assertNotIn("stationary distribution", context)         # flagged 👎

    def test_without_a_domain_map_every_known_card_counts(self):
        prep.save("Nimbus", SHARED, "test")
        picked = {r.question for r, _ in card_index.pick(companies.resolve("Nimbus"))}
        self.assertEqual(picked, {OLD[0]["question"], OLD[1]["question"], OLD[2]["question"], OLD[4]["question"]})

    def test_search_finds_cards_and_questions_across_applications(self):
        found = registry.run("cards.search", {"query": "stationarity"})
        self.assertEqual(found["results"][0]["question"], OLD[0]["question"])
        self.assertEqual(found["results"][0]["company"], "Acme")
        self.assertEqual(found["results"][0]["state"], "weak")
        self.assertTrue(found["results"][0]["saved_id"])
        self.assertNotIn(OLD[5]["question"], [r["question"] for r in found["results"]])   # 👎 stays out
        stemmed = registry.run("cards.search", {"query": "forecasting warehouses"})["results"]
        self.assertEqual(stemmed[0]["question"], OLD[2]["question"])
        questions = registry.run("cards.search", {"query": "leaving", "kind": "question"})["results"]
        self.assertEqual([q["question"] for q in questions], ["Why are you leaving?"])
        self.assertEqual(registry.run("cards.search", {"query": "stationarity", "company": "Nimbus"})["results"], [])
        self.assertEqual(registry.run("cards.search", {"query": "the of what"})["results"], [])


if __name__ == "__main__":
    unittest.main()
