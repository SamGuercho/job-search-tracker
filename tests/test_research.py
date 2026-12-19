"""Domain research: a background Codex job (queued one at a time, with progress), its proposal reviewed card by card,
and the note it posts in the conversation that started it."""
import threading
import time
import unittest
from unittest import mock

from jobtracker import registry
from jobtracker.models import Chat, ChatMessage
from jobtracker.services import assistant, background, companies, flashcards, interviews, prep, research
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_flashcards import CARDS
from tests.test_interviews import SHARED, STEP

STEP_NAME = "Technical interview"


def card(n, layer="foundation"):
    return {"area": "company", "layer": layer, "topic": "whatever", "question": f"What is concept {n}?",
            "answer": f"Concept {n} is a thing.", "key_points": [f"point {n}"], "basis": "general knowledge"}


RESULT = {"field_summary": "A field about decisions over time.", "fit": "Likely in the pricing engine (guess).",
          "domain": {"name": "Sequential decisions", "priority": "important", "why": "the talk",
                     "syllabus": ["state", "action", "reward", "policy"]},
          "assumptions": [{"claim": "They plan with a model of the market", "basis": "guess"}],
          "flashcards": [card(1), card(2), card(3, "applied")], "sources": ["https://example.com"]}


class QueueTests(unittest.TestCase):
    def test_one_run_at_a_time_in_order(self):
        q = background.CodexQueue()
        order, gate = [], threading.Event()

        def job(name, wait=False):
            with q.turn(name, f"run {name}"):
                order.append(name)
                if wait:
                    gate.wait(2)

        first = threading.Thread(target=job, args=("a", True))
        first.start()
        time.sleep(0.05)
        second = threading.Thread(target=job, args=("b",))
        second.start()
        time.sleep(0.05)
        self.assertEqual(q.behind("b"), ["run a"])
        self.assertEqual(q.snapshot()["running"]["id"], "a")
        gate.set()
        first.join(2)
        second.join(2)
        self.assertEqual(order, ["a", "b"])
        self.assertEqual(q.snapshot(), {"running": None, "waiting": []})

    def test_progress_reads_codex_events(self):
        p = background.Progress()
        p.on_event({"type": "turn.started"})
        p.on_event({"type": "item.completed", "item": {"type": "web_search", "query": "policy evaluation",
                                                         "action": {"type": "search"}}})
        p.on_event({"type": "item.completed", "item": {"type": "web_search", "action": {"type": "open_page",
                                                                                         "url": "https://a.io"}}})
        p.on_event({"type": "item.completed", "item": {"type": "agent_message", "text": "Writing the syllabus."}})
        self.assertEqual(p.searches, 2)
        self.assertEqual(p.stage, "Writing the syllabus.")
        self.assertIn("searching the web for policy evaluation", p.steps)
        self.assertIn("reading https://a.io", p.steps)
        p.on_event({"type": "item.completed", "item": {"type": "agent_message", "text": '{"field_summary": "x"}'}})
        self.assertEqual(p.stage, "writing the result")


class ResearchTests(unittest.TestCase):
    def setUp(self):
        reset()
        companies.create_company(name="Nimbus", position="ML Engineer")
        registry.run("process.add_step", {"company": "Nimbus", "name": STEP_NAME, "state": "planned"})
        prep.save("Nimbus", SHARED, "test")
        prep.save_step("Nimbus", STEP_NAME, dict(STEP, flashcards=CARDS), "test")
        for target, value in ((research.users, "is_premium"), (research.prep, "codex_status")):
            self.addCleanup(setattr, target, value, getattr(target, value))
        research.users.is_premium = lambda: True
        research.prep.codex_status = lambda: {"available": True, "reason": "ok"}
        self.emitted = []
        emit = research.telemetry.emit
        research.telemetry.emit = lambda *a, **kw: self.emitted.append((a, kw))
        self.addCleanup(setattr, research.telemetry, "emit", emit)
        self.notified = mock.patch.object(research.push, "notify").start()
        self.addCleanup(mock.patch.stopall)

    def run_job(self, chat_id="", **args):
        def fake(task, on_event=None):
            self.task = task
            on_event({"type": "item.completed", "item": {"type": "agent_message", "text": "Searching."}})
            return research.ResearchResult.model_validate(RESULT)
        with mock.patch.object(research.prep, "run_codex", side_effect=fake):
            token = background.current_chat.set(chat_id)
            try:
                job = registry.run("research.start", {"company": "Nimbus", "topic": "reinforcement learning",
                                                      "context": "a talk about policies", **args})
            finally:
                background.current_chat.reset(token)
            for t in threading.enumerate():
                if t.name == f"research-{job['id']}":
                    t.join(5)
        return registry.run("research.get", {"id": job["id"]})

    def deck(self):
        return registry.run("flashcards.get", {"company": "Nimbus", "step": STEP_NAME})

    def test_brief_targets_the_next_interview_and_lists_its_deck(self):
        job = self.run_job()
        self.assertEqual((job["status"], job["step_name"]), ("done", STEP_NAME))
        self.assertIn("reinforcement learning", self.task["instructions"])
        self.assertIn("a talk about policies", self.task["context"])
        self.assertIn(CARDS[0]["question"], self.task["context"])        # the existing deck: don't repeat
        self.assertEqual(job["counts"], {"pending": 3, "approved": 0, "rejected": 0})
        self.assertTrue(all(c["card"]["area"] == "technical" and c["card"]["topic"] == "Sequential decisions"
                            for c in job["cards"]))
        self.assertEqual(job["progress"]["stage"], "done")
        self.notified.assert_called_once()

    def test_approved_cards_join_the_deck_and_the_domain_the_map(self):
        job = self.run_job()
        before = len(self.deck()["cards"])
        self.assertNotIn("Sequential decisions", [d["name"] for d in self.deck()["domains"]])
        registry.run("research.decide", {"id": job["id"], "decision": "approved", "cards": [1, 3]})
        deck = self.deck()
        self.assertEqual(len(deck["cards"]), before + 2)
        self.assertEqual(deck["cards"][-1]["question"], "What is concept 3?")
        self.assertIn("Sequential decisions", [d["name"] for d in deck["domains"]])   # added with the first card
        self.assertEqual(deck["readiness"]["total"], before + 2)
        flashcards.mark("Nimbus", STEP_NAME, str(before + 1), "knew")             # answerable like any card
        self.assertEqual(registry.run("prep.get", {"company": "Nimbus"})["added_domains"][0]["name"],
                         "Sequential decisions")
        node = companies.find_by_name("Nimbus").process.node(STEP_NAME)
        brief = prep.step_brief("Nimbus", node.id)
        self.assertIn("Sequential decisions", brief["context"])                   # the next prep builds on it
        claims = [c for c, _ in interviews._prep_assumptions(companies.find_by_name("Nimbus").id, node.id)]
        self.assertIn("They plan with a model of the market", claims)

    def test_reject_flags_edit_changes_and_approve_rest(self):
        job = self.run_job()
        with mock.patch.object(research.telemetry, "run") as run:
            run.return_value.__enter__.return_value = "flashcard:abc:0"
            registry.run("research.decide", {"id": job["id"], "decision": "rejected", "cards": [2],
                                             "reasons": ["card_wrong_level"]})
        given = [kw for a, kw in self.emitted if a and a[0] == "feedback.given"]
        self.assertEqual((given[0]["rating"], given[0]["reasons"]), ("down", ["card_wrong_level"]))
        registry.run("research.edit_card", {"id": job["id"], "card": 1, "question": "What is a state?"})
        job = registry.run("research.decide", {"id": job["id"], "decision": "approved"})    # the rest
        self.assertEqual(job["counts"], {"pending": 0, "approved": 2, "rejected": 1})
        self.assertTrue(job["cards"][0]["edited"])
        self.assertIn("What is a state?", [c["question"] for c in self.deck()["cards"]])
        self.assertNotIn("What is concept 2?", [c["question"] for c in self.deck()["cards"]])

    def test_the_chat_that_started_it_gets_a_note(self):
        chat = assistant._save(Chat(title="Prep", messages=[ChatMessage(role="user", text="research RL")]))
        job = self.run_job(chat_id=chat.id)
        self.assertEqual(job["chat_id"], chat.id)
        notes = [m for m in assistant.get_chat(chat.id).messages if m.job]
        self.assertEqual(len(notes), 1)
        self.assertIn("3 flashcards", notes[0].text)
        self.assertIn(f"?job={job['id']}", notes[0].text)
        self.assertIn("[job note]", assistant._unread_notes(assistant.get_chat(chat.id)))
        stale = chat.model_copy(deep=True)               # a turn that started before the note…
        stale.messages.append(ChatMessage(role="assistant", text="ok"))
        saved = assistant._save(stale)                   # …keeps it when it saves
        self.assertEqual(sum(1 for m in saved.messages if m.job), 1)

    def test_a_failed_run_is_recorded_and_the_queue_is_listed(self):
        with mock.patch.object(research.prep, "run_codex", side_effect=RuntimeError("no network")):
            job = registry.run("research.start", {"company": "Nimbus", "topic": "queueing theory"})
            for t in threading.enumerate():
                if t.name == f"research-{job['id']}":
                    t.join(5)
        job = registry.run("research.get", {"id": job["id"]})
        self.assertEqual(job["status"], "error")
        self.assertIn("no network", job["error"])
        listed = registry.run("background.list", {})
        self.assertEqual((listed["running"], listed["queue"], listed["research"]), (None, [], []))

    def test_a_lost_run_is_marked_interrupted(self):
        with research.store.transaction() as book:
            book.jobs.append(research.DomainResearch(company_id=companies.find_by_name("Nimbus").id, topic="x",
                                                     status="running", requested_at="2026-01-01T10:00:00"))
        job = registry.run("research.list", {})[0]
        self.assertEqual(job["status"], "error")


if __name__ == "__main__":
    unittest.main()
