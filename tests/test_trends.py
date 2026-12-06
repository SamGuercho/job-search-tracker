"""Keyword trends: interests snapshot, whole-word market counts, one snapshot per date, history of a keyword."""
import unittest
from datetime import date
from unittest import mock

from jobtracker.services import companies, keyword_trends
from tests.test_core import reset  # sets the temp data/output env vars first

FILLER = " Details about the role and the team." * 15  # postings under 400 characters are skipped


def posting(title: str, text: str) -> dict:
    return {"title": title, "text": text + FILLER, "location": "", "department": "", "url": ""}


class TrendTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_whole_word_counts_per_family(self):
        postings = [
            {"board": "greenhouse/a", "family": "data-science", "text": "we use python and sql daily"},
            {"board": "greenhouse/a", "family": "software-engineering", "text": "react, node.js and c++"},
            {"board": "lever/b", "family": "data-science", "text": "r and python; pythonic code"},
        ]
        counts = keyword_trends.count(postings, ["Python", "R", "C++", "Node.js", "Kafka"])
        self.assertEqual(counts.postings, 3)
        self.assertEqual(counts.boards, 2)
        self.assertEqual(counts.keywords["Python"], {"postings": 2, "families": {"data-science": 2}})
        self.assertEqual(counts.keywords["R"]["postings"], 1)       # not inside "react"
        self.assertEqual(counts.keywords["C++"]["postings"], 1)
        self.assertEqual(counts.keywords["Node.js"]["postings"], 1)
        self.assertEqual(counts.keywords["Kafka"], {"postings": 0, "families": {}})  # searched, not found

    def test_collect_skips_stubs_duplicates_and_broken_boards(self):
        boards = {("greenhouse", "a"): [posting("Data Scientist", "Python"), posting("Data Scientist", "Python"),
                                        {"title": "Stub", "text": "short"}],
                  ("lever", "b"): [posting("Nurse", "Patient care")]}

        def fake(platform, account):
            if (platform, account) not in boards:
                raise OSError("down")
            return boards[(platform, account)]

        with mock.patch("jobtracker.distill.lexicon.board", side_effect=fake):
            found = keyword_trends.collect([("greenhouse", "a"), ("lever", "b"), ("ashby", "gone")], pause=0)
        self.assertEqual([p["board"] for p in found], ["greenhouse/a", "lever/b"])

    def test_snapshot_stores_interests_and_market_once_per_date(self):
        companies.create_company(name="Acme", position="Senior Data Scientist", keywords=["Python", "SQL"])
        companies.create_company(name="Globex", position="Data Scientist", keywords=["Python"])
        postings = [{"board": "greenhouse/a", "family": "data-science", "text": "python everywhere"}]
        keyword_trends.snapshot(postings, "2026-12-01")
        keyword_trends.snapshot(postings, "2026-12-01")  # same day: replaces
        keyword_trends.snapshot(None, "2026-12-08")       # boards down: interests only
        snaps = keyword_trends.store.load().snapshots
        self.assertEqual([s.date for s in snaps], ["2026-12-01", "2026-12-08"])
        first = snaps[0]
        apps = companies.list_companies()  # the two above plus the example data
        self.assertEqual(first.interests.applications, len(apps))
        self.assertEqual(sum(first.interests.families.values()), sum(1 for c in apps if c.position))
        python = next(r for r in first.interests.keywords if r["keyword"] == "Python")
        self.assertGreaterEqual(python["applications"], 2)
        self.assertEqual(first.market.keywords["Python"]["postings"], 1)
        self.assertIsNone(snaps[1].market)

        points = keyword_trends.history("python")["points"]
        self.assertEqual(points[0]["applications"], python["applications"])
        self.assertEqual((points[0]["market_postings"], points[0]["market_share"]), (1, 1.0))
        self.assertIsNone(points[1]["market_share"])

    def test_due_and_run_once(self):
        self.assertTrue(keyword_trends.due())
        with mock.patch("jobtracker.distill.lexicon.board", return_value=[posting("Data Scientist", "Python")]):
            result = keyword_trends.run_once([("greenhouse", "a")], pause=0)
        self.assertEqual(result["postings"], 1)
        self.assertFalse(keyword_trends.due())
        self.assertTrue(keyword_trends.due(date.fromordinal(date.today().toordinal() + 7)))
        self.assertEqual(keyword_trends._market().load().snapshots[0].per_board, {"greenhouse/a": 1})


if __name__ == "__main__":
    unittest.main()
