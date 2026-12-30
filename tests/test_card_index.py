"""Card index: cards and likely questions of every application, searched by keyword and picked for the next prep."""
import unittest
from unittest import mock

import numpy as np

from jobtracker import registry
from jobtracker.services import card_index, card_vectors, companies, concept_judge, flashcards, prep, usage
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
        self.assertEqual(picked, {OLD[0]["question"], OLD[1]["question"]})   # not Acme's applied or company cards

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
OWN: dict[str, int] = {}   # each text's own direction, never shared (hash(t) % n made two texts collide in some runs)


def fake_embed(texts):
    """A card's meaning: the senses it names, plus a small part of its own (so no two texts are identical)."""
    out = []
    for t in texts:
        low = t.lower().replace("population stability", "psi")
        v = np.zeros(256)
        for i, sense in enumerate(SENSES):
            v[i] = sense in low
        v[len(SENSES) + OWN.setdefault(t, len(OWN))] = 0.3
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

    def test_equal_scores_keep_the_row_order(self):
        items = [card_index.Row("card", "What is PSI?", topic="Monitoring", company_id=str(n)) for n in range(40)]
        with card_index.Index(items) as index:
            self.assertEqual(index.keyword("PSI", limit=40), list(range(40)))
            self.assertEqual(index.meaning(["PSI"], limit=40), [list(range(40))])
            self.assertEqual([r.company_id for r in index.query("PSI", limit=40)], [str(n) for n in range(40)])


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


class JudgeTests(unittest.TestCase):
    """Pairs too close to call by embeddings alone: the cheap model decides, once per pair."""

    def setUp(self):
        reset()
        self.a = card_index.Row("card", "What is a safety stock?", topic="Inventory", state="weak",
                                answered_at="2026-12-01T10:00:00")
        self.b = card_index.Row("card", "Why keep buffer inventory, and how do you size it?", topic="Inventory",
                                state="learnt", answered_at="2026-12-02T10:00:00")
        self.c = card_index.Row("card", "What is a reorder point?", topic="Inventory", state="new")
        vecs = {self.a.text(): [1, 0, 0], self.b.text(): [0.58, (1 - 0.58 ** 2) ** 0.5, 0],   # a·b 0.58, a·c 0.55
                self.c.text(): [0.55, 0, (1 - 0.55 ** 2) ** 0.5]}                             # (b·c 0.32: apart)
        embed = mock.patch.object(card_vectors, "embed", lambda texts: np.array([vecs[t] for t in texts], np.float32))
        embed.start()
        self.addCleanup(embed.stop)
        self.asked = []

        def ask(pairs):
            self.asked.append(len(pairs))
            return {n: ("buffer" in a + b) for n, (a, b) in enumerate(pairs, 1)}

        for name, value in (("_ask", ask),):
            patch = mock.patch.object(concept_judge, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        available = mock.patch.object(concept_judge.llm, "available", lambda: True)
        available.start()
        self.addCleanup(available.stop)

    def groups(self):
        with card_index.Index([self.a, self.b, self.c]) as index:
            return {frozenset(r.question for r in c.rows) for c in index.concepts()}, index

    def test_the_judge_merges_close_pairs_it_calls_the_same(self):
        groups, index = self.groups()
        self.assertEqual(groups, {frozenset({self.a.question, self.b.question}), frozenset({self.c.question})})
        self.assertEqual(index.concept_of[0].state, "learnt")         # the latest answer of the concept
        self.assertEqual(self.asked, [2])                             # a~b and a~c, in one call
        self.groups()
        self.assertEqual(self.asked, [2])                             # verdicts kept: not asked again

    def test_a_failed_judge_keeps_cards_apart(self):
        with mock.patch.object(concept_judge, "_ask", side_effect=RuntimeError("down")):
            groups, _ = self.groups()
        self.assertEqual(len(groups), 3)
        self.assertEqual(concept_judge.known(), {})                   # asked again next time

    def test_unknown_pairs_are_not_judged(self):
        self.a.state, self.a.answered_at, self.b.state, self.b.answered_at = "new", "", "new", ""
        groups, _ = self.groups()
        self.assertEqual((len(groups), self.asked), (3, []))          # nothing known: nothing worth a call

    def test_each_build_asks_a_bounded_number_of_pairs(self):
        pairs = [(f"card {i}", f"other {i}") for i in range(concept_judge.BATCH * concept_judge.MAX_CALLS + 5)]
        self.assertEqual(len(concept_judge.judge(pairs)), concept_judge.BATCH * concept_judge.MAX_CALLS)
        self.assertEqual(self.asked, [concept_judge.BATCH] * concept_judge.MAX_CALLS)
        self.assertEqual(len(concept_judge.judge(pairs)), 5)          # the rest, next time


class CarriedOverTests(unittest.TestCase):
    """A foundation card answered right in another deck recently counts as known in a new deck, until answered there."""

    def setUp(self):
        reset()
        emit = flashcards.telemetry.emit
        flashcards.telemetry.emit = lambda *a, **kw: None
        self.addCleanup(setattr, flashcards.telemetry, "emit", emit)
        self.deck = [card("What is stationarity in a time series?", topic="Forecasting", layer="foundation"),
                     card("What is target leakage?", topic="Forecasting", layer="foundation"),
                     card("What is backtesting?", topic="Forecasting", layer="foundation"),
                     card("How does the team forecast demand?", topic="Forecasting"),
                     card("What does the company sell?", "company", "Company")]
        for name in ("Acme", "Nimbus"):
            companies.create_company(name=name, position="Data Scientist")
            registry.run("process.add_step", {"company": name, "name": "Technical interview", "state": "planned"})
            prep.save(name, SHARED, "test")
            prep.save_step(name, "Technical interview", dict(STEP, flashcards=self.deck), "test")
        mark("Acme", 1, "knew")         # foundation, right: carried over
        mark("Acme", 2, "missed")       # foundation, wrong: shown, not carried
        mark("Acme", 4, "knew")         # applied, right: shown, never carried
        mark("Acme", 5, "knew")         # company card, right: never carried

    def nimbus(self):
        return registry.run("flashcards.get", {"company": "Nimbus", "step": "Technical interview"})

    def test_fresh_foundation_cards_count_until_answered_here(self):
        d = self.nimbus()
        cards = {c["question"]: c for c in d["cards"]}
        self.assertTrue(cards[self.deck[0]["question"]]["credited"])
        self.assertEqual(cards[self.deck[0]["question"]]["elsewhere"]["company"], "Acme")
        self.assertEqual(cards[self.deck[1]["question"]]["elsewhere"]["state"], "weak")
        self.assertFalse(cards[self.deck[1]["question"]]["credited"])
        self.assertIsNone(cards[self.deck[3]["question"]]["elsewhere"])         # applied: about the other company
        self.assertIsNone(cards[self.deck[4]["question"]]["elsewhere"])
        self.assertFalse(cards[self.deck[4]["question"]]["credited"])
        self.assertIsNone(cards[self.deck[2]["question"]]["elsewhere"])
        r = d["readiness"]
        self.assertEqual((r["carried"], r["reviewed"], r["score"]), (1, 0, 20))  # 1 of 5 cards, none answered here
        self.assertEqual((r["qualified"]["carried"], r["qualified"]["score"]), (1, 33))
        self.assertEqual(r["fit"]["carried"], 0)
        summary = flashcards.summary(companies.resolve("Nimbus").id, d["step"])
        self.assertEqual((summary["score"], summary["carried"]), (20, 1))
        d = registry.run("flashcards.mark", {"company": "Nimbus", "step": "Technical interview", "card": "1",
                                             "verdict": "missed"})
        self.assertEqual((d["readiness"]["carried"], d["readiness"]["score"]), (0, 0))   # this deck's answer wins

    def test_an_old_right_answer_needs_a_recheck(self):
        with flashcards.store.transaction() as book:
            for r in book.reviews:
                r.at = "2026-01-01T10:00:00"
        d = self.nimbus()
        first = d["cards"][0]
        self.assertEqual((first["elsewhere"]["state"], first["elsewhere"]["fresh"], first["credited"]),
                         ("learnt", False, False))
        self.assertEqual(d["readiness"]["carried"], 0)

    def test_a_saved_card_not_due_yet_stays_fresh(self):
        mark("Acme", 1, "knew")         # answered twice: saved, next review in 7 days
        with flashcards.store.transaction() as book:
            for r in book.reviews:
                r.at = "2026-01-01T10:00:00"
        self.assertTrue(self.nimbus()["cards"][0]["credited"])

    def test_another_interview_of_the_same_company_counts(self):
        registry.run("process.add_step", {"company": "Acme", "name": "Onsite", "state": "planned"})
        prep.save_step("Acme", "Onsite", dict(STEP, flashcards=self.deck[:1]), "test")
        onsite = registry.run("flashcards.get", {"company": "Acme", "step": "Onsite"})["cards"][0]
        self.assertTrue(onsite["credited"])
        self.assertTrue(onsite["elsewhere"]["same_company"])
        self.assertEqual(onsite["elsewhere"]["step_name"], "Technical interview")

    def test_the_map_is_cached_until_something_changes(self):
        with mock.patch.object(card_index, "_build", wraps=card_index._build) as build:
            self.nimbus()
            self.nimbus()
            self.assertEqual(build.call_count, 0)                    # built when setUp's last answer returned
            mark("Acme", 3, "knew")                                  # (its deck): rebuilt once for the new answer
            self.assertTrue(self.nimbus()["cards"][2]["credited"])
            self.assertEqual(build.call_count, 1)

    def test_the_deck_opens_if_the_index_fails(self):
        with mock.patch.object(card_index, "elsewhere", side_effect=RuntimeError("boom")):
            d = self.nimbus()
        self.assertEqual((d["readiness"]["carried"], d["cards"][0]["elsewhere"]), (0, None))
