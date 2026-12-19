"""Flashcard decks written with an interview's prep: self-marking, AI checks and the readiness score."""
import unittest

from jobtracker import registry
from jobtracker.services import companies, flashcards, llm, prep
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_interviews import SHARED, STEP


def card(q, area="technical", topic="Drift", layer="applied"):
    return {"area": area, "layer": layer, "topic": topic, "question": q, "answer": f"Answer to {q}",
            "key_points": ["P(X) changes", "P(Y|X) changes"], "basis": "general knowledge"}


CARDS = [card("Data vs concept drift?", layer="foundation"), card("What is PSI?"), card("What does the company sell?", "company", "Company"),
         card("Who are its customers?", "company", "Company")]


class FlashcardTests(unittest.TestCase):
    def setUp(self):
        reset()
        companies.create_company(name="Nimbus", position="ML Engineer")
        registry.run("process.add_step", {"company": "Nimbus", "name": "Technical interview", "state": "planned"})
        prep.save("Nimbus", dict(SHARED, domains=[{"name": "Forecasting", "priority": "must", "why": "JD",
                                                   "syllabus": ["stationarity", "leakage"]}]), "test")
        prep.save_step("Nimbus", "Technical interview", dict(STEP, flashcards=CARDS), "test")

    def listed(self):
        return next(s for s in registry.run("interview.list", {"company": "Nimbus"}) if s["name"] == "Technical interview")

    def test_brief_asks_for_a_technical_deck(self):
        b = registry.run("prep.brief", {"company": "Nimbus", "step": "Technical interview"})
        self.assertIn("50 to 70", b["instructions"])
        self.assertIn("more foundation than applied", b["instructions"])
        self.assertIn("flashcards", b["output_schema"]["required"])
        self.assertIn("am I qualified for the role?", b["instructions"])
        props = list(b["output_schema"]["properties"])
        self.assertLess(props.index("domains"), props.index("flashcards"))  # the map is written first
        self.assertIn("Syllabus: stationarity; leakage", b["context"])  # the shared prep's map reaches it
        shared = registry.run("prep.brief", {"company": "Nimbus"})
        props = list(shared["output_schema"]["properties"])
        self.assertLess(props.index("domains"), props.index("exercises"))

    def test_readiness_counts_the_whole_deck(self):
        d = registry.run("flashcards.get", {"company": "Nimbus", "step": "Technical interview"})
        self.assertEqual((d["readiness"]["score"], d["readiness"]["level"], len(d["cards"])), (0, "not_yet", 4))
        registry.run("flashcards.mark", {"company": "Nimbus", "step": "Technical interview", "card": "1", "verdict": "knew"})
        d = registry.run("flashcards.mark", {"company": "Nimbus", "step": "Technical interview",
                                             "card": "What is PSI?", "verdict": "partly"})
        r = d["readiness"]
        self.assertEqual((r["score"], r["reviewed"], r["by_area"]["technical"]["score"]), (38, 2, 75))
        self.assertEqual(r["review_first"], ["Company"])
        self.assertEqual((r["qualified"]["score"], r["fit"]["score"]), (100, 17))  # the funnel: field, then company
        for n in (3, 4):
            flashcards.mark("Nimbus", "Technical interview", n, "knew")
        flashcards.mark("Nimbus", "Technical interview", 2, "knew")  # the latest answer counts
        listed = self.listed()["readiness"]
        self.assertEqual((listed["score"], listed["level"]), (100, "ready"))
        self.assertEqual(flashcards.reset("Nimbus", "Technical interview")["readiness"]["score"], 0)

    def test_ai_check_is_saved_and_keeps_only_real_key_points(self):
        out = flashcards._Check(verdict="partly", feedback="Add the conditional.", missed=["P(Y|X) changes", "invented"])
        saved = llm.available, llm.structured
        llm.available, llm.structured = (lambda: True), (lambda instructions, text, schema: out)
        try:
            r = registry.run("flashcards.check", {"company": "Nimbus", "step": "Technical interview", "card": "1",
                                                  "answer": "The inputs change"})
        finally:
            llm.available, llm.structured = saved
        self.assertEqual((r["review"]["by"], r["review"]["missed"]), ("ai", ["P(Y|X) changes"]))
        self.assertEqual(r["deck"]["cards"][0]["review"]["verdict"], "partly")
        with self.assertRaises(ValueError):
            flashcards.check("Nimbus", "Technical interview", 1, "  ")

    def test_older_preps_have_no_deck(self):
        prep.save_step("Nimbus", "Technical interview", STEP, "again")
        self.assertIsNone(self.listed()["readiness"])
        self.assertEqual(flashcards.deck("Nimbus", "Technical interview")["readiness"]["level"], "none")


if __name__ == "__main__":
    unittest.main()


class CardRatingTests(unittest.TestCase):
    def setUp(self):
        reset()
        companies.create_company(name="Nimbus", position="ML Engineer")
        registry.run("process.add_step", {"company": "Nimbus", "name": "Technical interview", "state": "planned"})
        prep.save("Nimbus", SHARED, "test")
        prep.save_step("Nimbus", "Technical interview", dict(STEP, flashcards=CARDS), "test")
        self.sent = []
        self._emit = flashcards.telemetry.emit
        flashcards.telemetry.emit = lambda t, **kw: self.sent.append((t, kw))

    def tearDown(self):
        flashcards.telemetry.emit = self._emit

    def rate(self, card, rating, **kw):
        return registry.run("flashcards.rate", {"company": "Nimbus", "step": "Technical interview", "card": card,
                                                "rating": rating, **kw})

    def test_a_thumbs_down_leaves_the_score_and_reaches_the_queue(self):
        for n in (1, 2, 3):
            registry.run("flashcards.mark", {"company": "Nimbus", "step": "Technical interview", "card": str(n),
                                             "verdict": "knew"})
        self.assertEqual(registry.run("flashcards.get", {"company": "Nimbus", "step": "Technical interview"})
                         ["readiness"]["score"], 75)
        d = self.rate("4", "down", reasons=["card_wrong_answer", "not_a_reason"], comment="It's B2B")
        self.assertEqual(d["readiness"]["score"], 100)          # 3 of the 3 cards that count
        self.assertEqual(d["readiness"]["total"], 3)
        self.assertEqual(d["cards"][3]["rating"], {"rating": "down", "reasons": ["card_wrong_answer"],
                                                   "comment": "It's B2B"})
        given = [kw for t, kw in self.sent if t == "feedback.given"]
        self.assertEqual(given[-1]["rating"], "down")
        self.assertEqual(given[-1]["reasons"], ["card_wrong_answer"])
        turn = given[-1]["turn_id"]
        # changing it keeps the same recorded card; removing it brings the card back
        self.rate("4", None)
        self.assertEqual([kw for t, kw in self.sent if t == "feedback.given"][-1]["turn_id"], turn)
        self.assertEqual(registry.run("flashcards.get", {"company": "Nimbus", "step": "Technical interview"})
                         ["readiness"]["total"], 4)

    def test_a_thumbs_up_keeps_the_card(self):
        d = self.rate("1", "up", reasons=["card_irrelevant"])
        self.assertEqual(d["cards"][0]["rating"]["reasons"], [])
        self.assertEqual(d["readiness"]["total"], 4)
