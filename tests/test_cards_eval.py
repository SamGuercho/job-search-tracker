"""The card eval's scoring (no model calls), on a tiny index with hand-made vectors; and its cases, when present
(they are local only: evals/local is git-ignored)."""
import json
import unittest
from unittest import mock

import numpy as np

from jobtracker.evals import cards as card_eval
from jobtracker.services import card_index, card_vectors, concept_judge
from tests.test_core import reset  # sets the temp data/output env vars first

DATA = {"fields": {"payroll": {
    "cards": [
        {"concept": "overtime", "layer": "foundation", "company": "A", "topic": "Pay", "question": "How is overtime paid?",
         "answer": "At a premium rate."},
        {"concept": "overtime", "layer": "foundation", "company": "B", "topic": "Pay",
         "question": "How do you pay hours beyond the contract?", "answer": "As overtime, at a premium."},
        {"concept": "leave", "layer": "foundation", "company": "A", "topic": "Pay", "question": "How does leave accrue?",
         "answer": "Per month worked."},
        {"concept": "a-night", "layer": "applied", "company": "C", "topic": "C's staff",
         "question": "How should C pay night overtime?", "answer": "Night premium on top of overtime."}],
    "syllabus": [{"name": "overtime rules", "relevant": ["overtime"]}, {"name": "holiday entitlement", "relevant": ["leave"]},
                 {"name": "wage garnishment", "relevant": []}],
    "queries": [{"text": "extra hours", "relevant": ["overtime"]}, {"text": "holiday", "relevant": ["leave"]}]}}}

# meaning: overtime cards close (0.95), leave apart, the applied night card close to overtime (0.9) but another family
VECS = {"How is overtime paid?": [1, 0, 0], "How do you pay hours beyond the contract?": [0.95, 0.312, 0],
        "How does leave accrue?": [0, 0, 1], "How should C pay night overtime?": [0.9, 0, 0.436],
        "overtime rules": [1, 0, 0], "holiday entitlement": [0, 0, 1], "wage garnishment": [0, 1, 0],
        "extra hours": [0.95, 0.31, 0], "holiday": [0, 0, 1]}


def fake_embed(texts):
    return np.array([VECS[t.split("\n")[0].split(": ", 1)[-1]] for t in texts], dtype=np.float32)


class CardEvalScoringTests(unittest.TestCase):
    def setUp(self):
        reset()
        patch = mock.patch.object(card_vectors, "embed", fake_embed)
        patch.start()
        self.addCleanup(patch.stop)

    def index(self):
        return card_index.Index(card_eval.rows(DATA))

    def test_grouping_is_scored_pairwise(self):
        with self.index() as index:
            g = card_eval.score_grouping(index)
            self.assertEqual((g["merge_precision"], g["merge_recall"], g["wrong_merges"]), (1.0, 1.0, 0))
            self.assertEqual((g["concepts"], g["true_concepts"]), (3, 3))   # the applied card stays apart
            index.concept_of[2] = index.concept_of[0]                       # a wrong merge: leave into overtime
            index.concept_of[0].rows.append(index.rows[2])
            g = card_eval.score_grouping(index)
            self.assertEqual((g["merge_precision"], g["wrong_merges"]), (0.333, 2))
            self.assertEqual(g["_wrong"][0]["b_concept"], "payroll/leave")

    def test_bands_and_judge(self):
        with self.index() as index:
            pairs = card_eval.family_pairs(index)
            self.assertEqual(len(pairs), 3)                                 # the applied card has no family pair
            bands = card_eval.score_bands(index, pairs)
            self.assertEqual(bands["by_band"]["auto"], {"same": 1})
            self.assertEqual(bands["by_band"]["apart"], {"different": 2})
            a, b = index.rows[0].text(), index.rows[2].text()
            pairs = [(0, 2, 0.55)]                                          # pretend it was in the band
            judged = card_eval.score_judge(index, pairs, {concept_judge.key(a, b): True})
            self.assertEqual((judged["accuracy"], judged["false_same"]), (0.0, 1))
            self.assertEqual(card_eval.score_judge(index, pairs, {})["judged"], 0)

    def test_syllabus_recall_precision_and_distractors(self):
        with self.index() as index:
            s = card_eval.score_syllabus(index, DATA)
        self.assertEqual((s["recall"], s["distractor_hits"]), (1.0, 0))
        self.assertEqual(s["precision"], 1.0)

    def test_search_modes(self):
        with self.index() as index:
            s = card_eval.score_search(index, DATA)
        self.assertEqual(set(s), {"keyword", "meaning", "fused"})
        self.assertEqual(s["meaning"]["mrr"], 1.0)
        self.assertEqual(s["keyword"]["mrr"], 0.5)                          # "holiday": no word of "leave accrue"
        self.assertEqual(s["keyword"]["_misses"][0]["query"], "holiday")

    def test_summaries_average_numbers_and_drop_details(self):
        runs = [{"a": {"x": 1.0, "_list": [1]}, "n": 2}, {"a": {"x": 0.5, "_list": []}, "n": 4}]
        self.assertEqual(card_eval._mean([card_eval._public(r) for r in runs]), {"a": {"x": 0.75}, "n": 3})


@unittest.skipUnless(card_eval.CASES.exists(), "the card eval's decks are local only (evals/local)")
class CardEvalCasesTests(unittest.TestCase):
    def test_the_answer_key_is_well_formed(self):
        data = json.loads(card_eval.CASES.read_text(encoding="utf-8"))
        for name, f in data["fields"].items():
            concepts = {c["concept"] for c in f["cards"]}
            for c in f["cards"]:
                self.assertIn(c["layer"], ("foundation", "applied"), c["question"])
            for c in {c["concept"] for c in f["cards"] if c["layer"] == "applied"}:
                companies = {x["company"] for x in f["cards"] if x["concept"] == c}
                self.assertEqual(len(companies), 1, (name, c))              # applied concepts: one company
            for item in f["syllabus"] + f["queries"]:
                self.assertTrue(set(item["relevant"]) <= concepts, (name, item))
            self.assertTrue(all(q["relevant"] for q in f["queries"]), name)


if __name__ == "__main__":
    unittest.main()
