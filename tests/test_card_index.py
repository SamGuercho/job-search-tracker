"""Card index: cards and likely questions of every application, searched by keyword and picked for the next prep."""
import unittest
from unittest import mock

import numpy as np

from jobtracker import registry
from jobtracker.services import card_index, card_vectors, companies, flashcards, prep, usage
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
        picked = {c.lead.question for c, _ in card_index.pick(companies.resolve("Nimbus"))}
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
        self.assertFalse(found["by_meaning"])                        # no OpenAI key in tests: keyword only


SENSES = ["hazard", "psi", "stationar", "leakage", "warehouse", "sell"]   # one direction of meaning each


def fake_embed(texts):
    """A card's meaning: the senses it names, plus a small part of its own (so no two texts are identical)."""
    out = []
    for t in texts:
        low = t.lower().replace("population stability", "psi")
        v = np.zeros(64)
        for i, sense in enumerate(SENSES):
            v[i] = sense in low
        v[10 + hash(t) % 50] += 0.3
        out.append(v / np.linalg.norm(v))
    return np.array(out, dtype=np.float32)


class ConceptTests(unittest.TestCase):
    """With embeddings: cards worded differently are one concept, and syllabus concepts match by meaning."""

    def setUp(self):
        CardIndexTests.setUp(self)
        patch = mock.patch.object(card_vectors, "embed", fake_embed)
        patch.start()
        self.addCleanup(patch.stop)
        extra = [card("Define the hazard function.", topic="Survival analysis", layer="foundation"),
                 card("What does the population stability index measure?", topic="Monitoring", layer="foundation"),
                 card("What is PSI?", topic="Monitoring", layer="foundation")]
        registry.run("process.add_step", {"company": "Acme", "name": "Onsite", "state": "planned"})
        prep.save_step("Acme", "Onsite", dict(STEP, flashcards=extra), "test")
        mark("Acme", 4, "missed")                                    # "What is a hazard rate?": weak…
        mark("Acme", 1, "knew", step="Onsite")                       # …then the same concept, known: learnt
        mark("Acme", 2, "partly", step="Onsite")                     # PSI, worded without the keyword: weak
        with flashcards.store.transaction() as book:                 # the answers' order (same second in tests)
            for n, r in enumerate(book.reviews):
                r.at = f"2026-12-{n + 1:02d}T10:00:00"
        prep.save("Nimbus", dict(SHARED, domains=[
            {"name": "Forecasting", "priority": "must", "why": "JD", "syllabus": ["stationarity", "target leakage"]},
            {"name": "Monitoring", "priority": "must", "why": "JD",
             "syllabus": ["hazard rate", "population stability index"]}]), "test")

    def brief(self):
        context = registry.run("prep.brief", {"company": "Nimbus", "step": "Technical interview"})["context"]
        return context[context.index("The candidate's flashcards"):]

    def test_one_line_per_concept_with_the_latest_answer(self):
        context = self.brief()
        self.assertEqual(len([x for x in context.splitlines() if "hazard" in x]), 1)   # one line, both wordings
        self.assertIn("[learnt] Survival analysis: Define the hazard function. (from Acme; matches: hazard rate; "
                      "also seen as: What is a hazard rate?)", context)

    def test_syllabus_concepts_match_by_meaning(self):
        self.assertIn("[weak] Monitoring: What does the population stability index measure? (from Acme; matches: "
                      "Monitoring, population stability index", self.brief())
        self.assertIn("also seen as: What is PSI?", self.brief())    # never answered, but the same concept

    def test_search_fuses_keywords_and_meaning(self):
        found = registry.run("cards.search", {"query": "hazard function"})
        self.assertTrue(found["by_meaning"])
        top = found["results"][0]
        self.assertEqual(top["question"], "Define the hazard function.")
        self.assertEqual((top["concept_state"], top["other_wordings"]), ("learnt", ["What is a hazard rate?"]))
        psi = registry.run("cards.search", {"query": "PSI"})["results"]
        self.assertEqual({r["question"] for r in psi[:2]},
                         {"What is PSI?", "What does the population stability index measure?"})


class VectorCacheTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.calls = []

        def fetch(texts):
            self.calls.append(list(texts))
            return [[float(len(t)), 1.0, 0.0] for t in texts]

        for name, value in (("_fetch", fetch), ("available", lambda: True)):
            patch = mock.patch.object(card_vectors, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_each_text_is_embedded_once_and_cached(self):
        first = card_vectors.embed(["a", "bb", "a"])
        self.assertEqual(self.calls, [["a", "bb"]])
        np.testing.assert_allclose(np.linalg.norm(first, axis=1), 1, rtol=1e-3)
        np.testing.assert_allclose(first[0], first[2])
        card_vectors.embed(["bb", "ccc"])
        self.assertEqual(self.calls, [["a", "bb"], ["ccc"]])          # read back from card_vectors.npz

    def test_a_failure_means_keyword_only(self):
        with mock.patch.object(card_vectors, "_fetch", side_effect=RuntimeError("down")):
            self.assertIsNone(card_vectors.embed(["a"]))

    def test_embedding_costs_are_recorded(self):
        response = mock.Mock(usage=mock.Mock(prompt_tokens=1_000_000))
        usage.record_embedding(response, "text-embedding-3-large")
        entry = usage.store.load().entries[-1]
        self.assertEqual((entry.feature, entry.input_tokens, entry.cost_usd), ("", 1_000_000, 0.13))


if __name__ == "__main__":
    unittest.main()
