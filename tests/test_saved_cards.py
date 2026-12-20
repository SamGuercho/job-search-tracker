"""Saved flashcards: the good cards kept beyond their deck, reviewed over time, and given to the next preps."""
import unittest
from datetime import date, timedelta

from jobtracker import registry
from jobtracker.models import FlashcardReview
from jobtracker.services import companies, flashcards, prep
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_flashcards import CARDS
from tests.test_interviews import SHARED, STEP

STEP_NAME = "Technical interview"


def run(name, **args):
    return registry.run(name, {"company": "Nimbus", "step": STEP_NAME, **args} if name.startswith("flashcards")
                        else args)


class SavedCardTests(unittest.TestCase):
    def setUp(self):
        reset()
        companies.create_company(name="Nimbus", position="ML Engineer")
        registry.run("process.add_step", {"company": "Nimbus", "name": STEP_NAME, "state": "planned"})
        prep.save("Nimbus", SHARED, "test")
        prep.save_step("Nimbus", STEP_NAME, dict(STEP, flashcards=CARDS), "test")
        emit = flashcards.telemetry.emit
        flashcards.telemetry.emit = lambda *a, **kw: None
        self.addCleanup(setattr, flashcards.telemetry, "emit", emit)

    def questions(self):
        return {c["question"]: c for c in registry.run("cards.saved", {})["cards"]}

    def test_liked_retried_and_asked_cards_are_saved(self):
        run("flashcards.mark", card="1", verdict="missed")
        self.assertEqual(self.questions(), {})                       # one answer: not yet
        run("flashcards.mark", card="1", verdict="knew")             # retried, now known: learnt
        run("flashcards.mark", card="2", verdict="missed")
        run("flashcards.mark", card="2", verdict="partly")           # retried, still weak
        run("flashcards.rate", card="3", rating="up")                # liked, never answered
        run("flashcards.mark", card="4", verdict="missed")
        run("flashcards.mark", card="4", verdict="missed")
        run("flashcards.rate", card="4", rating="down")              # retried but flagged: out
        saved = self.questions()
        self.assertEqual(set(saved), {CARDS[0]["question"], CARDS[1]["question"], CARDS[2]["question"]})
        learnt, weak, liked = (saved[CARDS[i]["question"]] for i in range(3))
        self.assertEqual((learnt["state"], learnt["why"], learnt["is_due"]), ("learnt", "retried", False))
        self.assertEqual((weak["state"], weak["is_due"]), ("weak", True))
        self.assertEqual((liked["why"], liked["company"], liked["step_name"]), ("liked", "Nimbus", STEP_NAME))
        lib = registry.run("cards.saved", {})
        self.assertEqual(lib["counts"]["due"], 2)
        self.assertTrue(lib["cards"][0]["is_due"])                   # due ones first

    def test_saved_cards_survive_a_new_prep_and_older_answers_count(self):
        node = companies.find_by_name("Nimbus").process.node(STEP_NAME)
        with flashcards.store.transaction() as book:                 # answers given before saving existed
            book.reviews += [FlashcardReview(company_id=companies.find_by_name("Nimbus").id, step=node.id,
                                             question=CARDS[1]["question"], verdict=v) for v in ("missed", "knew")]
        prep.save_step("Nimbus", STEP_NAME, dict(STEP, flashcards=[]), "test")   # a new prep, a new deck
        self.assertIn(CARDS[1]["question"], self.questions())

    def test_review_schedule_and_removal(self):
        run("flashcards.mark", card="2", verdict="missed")
        run("flashcards.mark", card="2", verdict="missed")
        card = self.questions()[CARDS[1]["question"]]
        day = lambda n: (date.today() + timedelta(days=n)).isoformat()  # noqa: E731
        lib = registry.run("cards.saved.mark", {"id": card["id"], "verdict": "knew"})
        self.assertEqual(lib["cards"][0]["due"], day(7))
        lib = registry.run("cards.saved.mark", {"id": card["id"], "verdict": "knew"})
        self.assertEqual(lib["cards"][0]["due"], day(14))
        lib = registry.run("cards.saved.mark", {"id": card["id"], "verdict": "partly"})
        self.assertEqual((lib["cards"][0]["due"], lib["cards"][0]["state"]), (day(3), "weak"))
        registry.run("cards.saved.update", {"id": card["id"], "removed": True})
        run("flashcards.mark", card="2", verdict="missed")           # removed: never saved again on its own
        self.assertEqual(self.questions(), {})

    def test_asked_in_the_interview_and_the_next_prep(self):
        out = run("flashcards.asked", card="1")
        self.assertEqual(out, {"asked": [CARDS[0]["question"]], "deck": 4})
        saved = self.questions()[CARDS[0]["question"]]
        self.assertEqual((saved["why"], saved["asked"]), ("asked", True))
        run("flashcards.mark", card="2", verdict="missed")
        run("flashcards.mark", card="2", verdict="missed")
        registry.run("process.add_step", {"company": "Nimbus", "name": "Onsite", "state": "planned"})
        context = registry.run("prep.brief", {"company": "Nimbus", "step": "Onsite"})["context"]
        self.assertIn("flashcards from earlier interview preps", context)
        self.assertIn(f"[not answered yet, asked in a real interview] Drift: {CARDS[0]['question']}", context)
        self.assertIn(f"[weak] Drift: {CARDS[1]['question']}", context)
        self.assertEqual(run("flashcards.asked", card="1", asked=False)["asked"], [])


if __name__ == "__main__":
    unittest.main()
