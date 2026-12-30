"""Recordings (upload, estimate, transcription with fallback, speaker choice, debrief) and usage/costs."""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import httpx2
import openai
from fastapi.testclient import TestClient

from jobtracker import config, prices, registry, users
from jobtracker.api import app
from jobtracker.models import (
    Debrief,
    DebriefQuestion,
    Flow,
    FlowTopic,
    InterviewMoment,
    InterviewStretch,
    Pathos,
    Recording,
    TopicToRevise,
    TranscriptSegment,
    UsageEntry,
)
from jobtracker.services import companies, flashcards, llm, practice, prep, prep_check, recordings, usage
from tests.test_assistant import FakeOpenAI
from tests.test_core import reset  # sets the temp data/output env vars first
from tests.test_users import FRIEND, OWNER, set_cv_email

FAKE_TOOL = """#!{python}
import sys, pathlib
args = sys.argv[1:]
if "ffprobe" in sys.argv[0]:
    print("{duration}")
else:
    pathlib.Path(args[-1]).write_bytes(b"mp3")
    if "silencedetect" in " ".join(args):  # a pause of 1 s every 50 s
        for t in range(50, int({duration}), 50):
            print(f"silence_start: {{t}}\\nsilence_end: {{t + 1}} | silence_duration: 1", file=sys.stderr)
"""

DEBRIEF = Debrief(
    summary="Went well overall.", about_the_role="Team of 6, Snowflake.", next_steps="Onsite next week.",
    questions=[DebriefQuestion(question="How would you rank customers by revenue per month?", answer_summary="Used RANK",
                               kind="technical", capability="sql", topic="window functions", score=6,
                               missed=["Ties"], feedback="Mention DENSE_RANK."),
               DebriefQuestion(question="Tell me about a conflict", answer_summary="Story about a deadline",
                               kind="behavioral", capability="Behavioral", topic="conflict", score=8, missed=[],
                               feedback="Good STAR structure.")],
    strengths=["Clear SQL"], to_improve=["Ties in rankings"], thank_you_email="Thank you for today!")


FLOW = Flow(topics=[FlowTopic(number=1, title="Ranking customers", starts=["0:00:00"], about="", brought_by="interviewer",
                              trigger_at="", link="", came_from=None)])


def answer(instructions, text, schema, effort=""):
    """llm.structured() replacement: the debrief, then the map and the comparison with the prep."""
    if schema is prep_check._Comparison:
        return schema(matches=[], next_note="Prepare the case.")
    return FLOW if schema is Flow else DEBRIEF.model_copy(deep=True)


def tools(tmp: Path, duration=2700.0):
    for name in ("ffprobe", "ffmpeg"):
        path = tmp / name
        path.write_text(FAKE_TOOL.format(python=sys.executable, duration=duration))
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    config.FFPROBE_BIN, config.FFMPEG_BIN = str(tmp / "ffprobe"), str(tmp / "ffmpeg")


class FakeAudio:
    """llm.client() replacement: audio.transcriptions.create, diarized or not."""
    calls = []

    def __init__(self, diarize_fails=False, broken=()):
        self.diarize_fails = diarize_fails
        self.broken = broken  # starts of the parts that fail with a server error
        self.audio = NS(transcriptions=self)

    def with_options(self, **kw):
        return self

    def create(self, model, file, **kw):
        FakeAudio.calls.append((model, kw))
        if kw.get("response_format") == "diarized_json":
            if self.diarize_fails:
                raise openai.NotFoundError("model gone", response=httpx2.Response(
                    404, request=httpx2.Request("POST", "https://api.openai.com/v1/audio/transcriptions")), body=None)
            if any(Path(file.name).name.startswith(f"{b:.2f}-") for b in self.broken):
                raise openai.InternalServerError("overloaded", response=httpx2.Response(
                    500, request=httpx2.Request("POST", "https://api.openai.com/v1/audio/transcriptions")), body=None)
            # later parts get the known voices, and name them; without them the labels would be swapped here
            asks, answers = ("voice_A", "voice_B") if kw.get("known_speaker_names") else ("A", "B")
            return NS(segments=[NS(speaker=asks, start=0, end=3, text="How would you rank customers by revenue per month?"),
                                NS(speaker=answers, start=3, end=20, text="I would use a window function with RANK over months."),
                                NS(speaker="@", start=20, end=20.1, text="Mm"),  # noise
                                NS(speaker=asks, start=20.1, end=24, text="Tell me about a conflict that you had with another team at work?"),
                                NS(speaker=answers, start=24, end=60, text="Once we had a tight deadline and two teams disagreed.")])
        return NS(text="Interviewer asks about SQL. Candidate answers with a window function.")


def wait(recording_id, statuses=("transcribing", "analyzing"), timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        r = recordings.get(recording_id)
        if r.status not in statuses and "running" not in (r.flow_status, r.prep_status):
            return r
        time.sleep(0.05)
    raise AssertionError("still running")


class RecordingTests(unittest.TestCase):
    def setUp(self):
        reset()
        os.environ["OPENAI_API_KEY"] = "test"
        self.tmp = Path(tempfile.mkdtemp())
        tools(self.tmp)
        self._client, self._structured = llm.client, llm.structured
        llm.structured = answer
        FakeAudio.calls = []
        self.company = companies.create_company(name="Nimbus", position="Data Analyst")
        self.client = TestClient(app)

    def tearDown(self):
        llm.client, llm.structured = self._client, self._structured
        config.FFPROBE_BIN, config.FFMPEG_BIN = "ffprobe", "ffmpeg"
        os.environ["OPENAI_API_KEY"] = ""

    def upload(self, name="interview.m4a"):
        response = self.client.post("/api/recordings/upload", params={"company": "Nimbus", "step": "Applied"},
                                    files={"file": (name, b"audio-bytes", "audio/mp4")})
        return response

    def test_upload_measures_and_estimates_before_spending(self):
        r = self.upload().json()["result"]
        self.assertEqual((r["status"], r["duration_s"], r["step_name"]), ("uploaded", 2700.0, "Applied"))
        self.assertAlmostEqual(r["estimate_usd"]["transcription"], 45 * 0.006)
        self.assertGreater(r["estimate_usd"]["analysis"], 0)
        self.assertTrue((users.output_dir() / r["file"]).exists())
        self.assertEqual(self.upload("notes.txt").status_code, 400)
        self.assertEqual(FakeAudio.calls, [])  # nothing spent yet

    def test_diarized_flow_with_speaker_choice_and_debrief(self):
        llm.client = lambda: FakeAudio()
        rec_id = self.upload().json()["result"]["id"]
        registry.run("recording.transcribe", {"id": rec_id})
        r = wait(rec_id)
        self.assertEqual((r.status, r.diarized, r.me), ("choose_speaker", True, "B"))  # B answers, A asks
        self.assertAlmostEqual(r.cost_usd["transcription"], 0.27)
        view = registry.run("recording.get", {"id": rec_id})
        self.assertEqual([s["speaker"] for s in view["speakers"]], ["A", "B"])
        registry.run("recording.choose_speaker", {"id": rec_id, "me": "B"})
        r = wait(rec_id)
        self.assertEqual(r.status, "done", r.error)
        self.assertIn("[CANDIDATE] I would use a window function", recordings.transcript_text(r))
        self.assertTrue((users.output_dir() / r.debrief_file).read_text(encoding="utf-8").startswith("# Debrief – Nimbus"))
        interview = [a for a in practice.store.load().attempts if a.source == "interview"]
        self.assertEqual([(a.capability, a.score) for a in interview], [("SQL", 6), ("Behavioral", 8)])
        self.assertIn("Onsite next week", prep.brief("Nimbus")["context"])  # the next prep builds on it
        registry.run("recording.delete", {"id": rec_id})
        self.assertEqual([a for a in practice.store.load().attempts if a.source == "interview"], [])

    def states(self, rec_id):
        return {s["id"]: s["state"] for s in registry.run("recording.get", {"id": rec_id})["steps"]}

    def test_one_button_does_every_step(self):
        llm.client = lambda: FakeAudio()
        view = self.upload().json()["result"]
        rec_id = view["id"]
        self.assertEqual(self.states(rec_id), {"transcript": "next", "voice": "todo", "debrief": "todo", "flow": "todo", "prep": "todo"})
        self.assertTrue(all(s["cost"] > 0 for s in view["steps"] if s["id"] != "voice"))
        registry.run("recording.process", {"id": rec_id, "language": "French"})
        wait(rec_id)
        self.assertEqual(self.states(rec_id), {"transcript": "done", "voice": "you", "debrief": "next", "flow": "todo", "prep": "todo"})
        with self.assertRaises(ValueError):  # grading the wrong voice would be paid for nothing
            registry.run("recording.process", {"id": rec_id})
        registry.run("recording.choose_speaker", {"id": rec_id, "me": "B"})
        r = wait(rec_id)
        self.assertEqual(set(self.states(rec_id).values()), {"done"}, r.flow_error)
        self.assertEqual((r.language, r.flow_language, set(r.cost_usd)), ("French", "French", {"transcription", "analysis", "flow", "prep"}))
        llm.structured = None  # everything is done: nothing runs, nothing is paid
        registry.run("recording.process", {"id": rec_id})
        self.assertEqual(wait(rec_id).status, "done")

    def test_the_button_resumes_at_the_failed_step(self):
        llm.client = lambda: FakeAudio()
        rec_id = self.upload().json()["result"]["id"]
        registry.run("recording.process", {"id": rec_id})
        wait(rec_id)
        asked = []
        compared = prep_check._Comparison

        def fails_on(broken):
            def structured(instructions, text, schema, effort=""):
                asked.append(schema)
                if schema is broken:
                    raise RuntimeError("overloaded")
                return answer(instructions, text, schema)
            return structured
        llm.structured = fails_on(Debrief)
        registry.run("recording.choose_speaker", {"id": rec_id, "me": "B"})
        wait(rec_id)
        self.assertEqual(self.states(rec_id), {"transcript": "done", "voice": "done", "debrief": "failed", "flow": "next", "prep": "todo"})
        llm.structured = fails_on(Flow)
        registry.run("recording.process", {"id": rec_id})
        r = wait(rec_id)
        self.assertEqual((r.status, r.flow_error), ("done", "overloaded"))  # the review can be read
        self.assertEqual(self.states(rec_id), {"transcript": "done", "voice": "done", "debrief": "done", "flow": "failed", "prep": "done"})
        asked.clear()
        llm.structured, FakeAudio.calls = fails_on(None), []
        registry.run("recording.process", {"id": rec_id})
        wait(rec_id)
        self.assertEqual((set(self.states(rec_id).values()), asked, FakeAudio.calls), ({"done"}, [Flow], []))
        # writing the debrief again compares it again, and keeps the map unless its language changed
        for language, schemas in (("", {Debrief, compared}), ("French", {Debrief, Flow, compared})):
            asked.clear()
            registry.run("recording.reanalyze", {"id": rec_id, "language": language})
            wait(rec_id)
            self.assertEqual((set(asked), len(asked)), (schemas, len(schemas)))

    def test_the_debrief_is_in_the_users_language_whatever_the_interviews(self):
        rec = Recording(company_id="x", file="a.m4a")
        self.assertEqual(recordings.language(rec), "English")
        registry.run("profile.update", {"language": "French"})
        self.assertEqual(recordings.language(rec), "French")
        self.assertEqual(recordings.language(rec.model_copy(update={"language": "Hebrew"})), "Hebrew")  # chosen for this one
        self.assertEqual(recordings.language(rec.model_copy(update={"language": "interview"})), "the language of the interview")
        rec_id = self.upload().json()["result"]["id"]
        recordings._update(rec_id, status="choose_speaker", diarized=True, segments=[
            TranscriptSegment(speaker="A", start=0, end=4, text="Pourquoi ?"), TranscriptSegment(speaker="B", start=4, end=9, text="Parce que.")])
        sent = []
        llm.structured = lambda instructions, text, schema, effort="": sent.append(instructions) or answer(instructions, text, schema)
        registry.run("recording.choose_speaker", {"id": rec_id, "me": "B"})
        self.assertEqual(wait(rec_id).flow_language, "French")
        self.assertIn("Write everything else in French", sent[0])
        self.assertTrue(any("Write the text in French" in x for x in sent))
        self.assertTrue(any("next interview at this company, in French" in x for x in sent))

    def compared(self, **fields):
        """A finished debrief on an interview that was prepared, followed by another interview."""
        os.environ["OPENAI_API_KEY"] = ""  # no card embeddings over the network
        for name in ("HR interview", "Technical interview"):
            registry.run("process.add_step", {"company": "Nimbus", "name": name})
        c = companies.find_by_name("Nimbus")
        hr, tech = [n.id for n in c.process.order() if n.name in ("HR interview", "Technical interview")]
        card = {"area": "technical", "topic": "SQL", "question": "How do you rank rows in SQL?", "answer": "RANK",
                "key_points": [], "basis": "guess"}
        domain = {"name": "SQL", "priority": "must", "why": "", "syllabus": ["Window functions", "Joins"]}
        result = {"stage_goal": "", "thread": "", "pitch": "Hello.", "why_us": "", "to_find_out": [], "assumptions": [], "sources": [],
                  "likely_questions": [{"question": "Why us?", "why": "", "how_to_answer": ""}], "sensitive_points": [],
                  "domains": [domain], "flashcards": [card]}
        prep.save_step("Nimbus", hr, result, by="test")
        rec = recordings._save(Recording(company_id=c.id, step=hr, step_name="HR interview", file="a.m4a", status="done",
                                         uploaded_at="2099-01-02T10:00:00", debrief=DEBRIEF, duration_s=60, **fields))
        return c, hr, tech, rec, result

    def test_the_questions_are_compared_with_the_prep(self):
        c, hr, tech, rec, result = self.compared()
        sent = []

        def structured(instructions, text, schema, effort=""):
            sent.append(text)
            return schema(next_note=" **Next:** a case. ", matches=[
                {"question": 1, "items": ["p1", "P1", "P99"], "subject": "S1", "concept": "window  functions"},
                {"question": 2, "items": [], "subject": "S7", "concept": "Made up"},
                {"question": 2, "items": ["P1"], "subject": "S1", "concept": ""},
                {"question": 9, "items": ["P1"], "subject": "", "concept": ""}])
        llm.structured = structured
        registry.run("recording.compare", {"id": rec.id})
        wait(rec.id)
        view = registry.run("recording.get", {"id": rec.id})
        self.assertIn("P1. (flashcard) How do you rank rows in SQL?", sent[0])
        check = view["prep_check"]
        # only what exists counts: an unknown item or subject is no proof of preparation
        self.assertEqual([(q["coverage"], q["domain"], q["concept"], [i["text"] for i in q["items"]]) for q in check["questions"]],
                         [("prepared", "SQL", "Window functions", ["How do you rank rows in SQL?"]), ("new", "", "", [])])
        self.assertEqual(([i["text"] for i in check["not_asked"]], check["domains"][0]["questions"]), (["Why us?"], [0]))
        self.assertEqual((view["next_step"]["id"], view["next_note"]), (tech, "**Next:** a case."))
        self.assertEqual(flashcards.deck(c.id, hr)["cards"][0]["asked"], False)  # suggested on the page, never ticked alone
        # the next interview shows the note, and its prep reads it with what was missing
        self.assertEqual(registry.run("interview.notes.get", {"company": c.id, "step": tech})["previous"]["text"], "**Next:** a case.")
        self.assertIsNone(registry.run("interview.notes.get", {"company": c.id, "step": hr})["previous"])
        context = prep.step_brief(c.id, tech)["context"]
        self.assertIn("Note for the next interview: **Next:** a case.", context)
        self.assertIn("not in the candidate's prep: Tell me about a conflict", context)
        # the user's own note survives another comparison; a new prep doesn't change what was compared
        registry.run("recording.save_note", {"id": rec.id, "text": "My note"})
        prep.save_step("Nimbus", hr, {**result, "flashcards": []}, by="test")
        registry.run("recording.compare", {"id": rec.id})
        self.assertEqual(wait(rec.id).next_note, "My note")

    def test_a_prep_written_after_the_interview_does_not_count(self):
        c, hr, tech, rec, result = self.compared()
        recordings._update(rec.id, uploaded_at="2020-01-02T10:00:00")
        sent = []
        llm.structured = lambda instructions, text, schema, effort="": sent.append(text) or answer(instructions, text, schema)
        registry.run("recording.compare", {"id": rec.id})
        wait(rec.id)
        check = registry.run("recording.get", {"id": rec.id})["prep_check"]
        self.assertEqual((check["has_prep"], [q["coverage"] for q in check["questions"]]), (False, ["", ""]))
        self.assertIn("PREPARED ITEMS\n- none", sent[0])
        self.assertNotIn("not in the candidate's prep", recordings.summary_for_prep(c.id))

    def test_a_failed_comparison_leaves_the_debrief_and_can_be_retried(self):
        rec = self.compared(segments=[TranscriptSegment(text="Hello")])[3]

        def broken(*a, **k):
            raise RuntimeError("overloaded")
        llm.structured = broken
        registry.run("recording.compare", {"id": rec.id})
        r = wait(rec.id)
        self.assertEqual((r.status, r.prep_status, r.prep_error), ("done", "error", "overloaded"))
        recordings._update(rec.id, prep_status="running")
        recordings.recover()
        self.assertEqual(recordings.get(rec.id).prep_status, "error")
        llm.structured = answer
        registry.run("recording.process", {"id": rec.id})
        self.assertEqual(wait(rec.id).next_note, "Prepare the case.")

    def test_steps_without_voices_or_times(self):
        rec_id = self.upload().json()["result"]["id"]
        recordings._update(rec_id, status="done", debrief=DEBRIEF, segments=[TranscriptSegment(text="Hello")])
        self.assertEqual(self.states(rec_id), {"transcript": "done", "debrief": "done", "prep": "next"})
        recordings._update(rec_id, segments=[TranscriptSegment(text="Hello", start=0, end=4)])
        self.assertEqual(self.states(rec_id), {"transcript": "done", "debrief": "done", "flow": "next", "prep": "todo"})

    def test_the_score_is_the_average_answer_with_one_decimal(self):
        scored = lambda *scores, overall=6: DEBRIEF.model_copy(update={"overall_score": overall, "questions": [
            DEBRIEF.questions[0].model_copy(update={"score": s}) for s in scores]})
        self.assertEqual(recordings.score(scored(*[7] * 9, 6)), 6.9)  # not the verdict, not cut to 6
        self.assertEqual(recordings.score(scored(6, 6, 6, 7)), 6.3)   # 6.25: rounded like the page's toFixed(1)
        self.assertEqual(recordings.score(scored(12, 8)), 9.0)
        self.assertEqual((recordings.score(scored(overall=6)), recordings.score(scored(overall=None))), (6.0, None))
        rec_id = self.upload().json()["result"]["id"]
        r = recordings._update(rec_id, status="done", debrief=scored(*[7] * 9, 6))
        self.assertEqual(registry.run("recording.get", {"id": rec_id})["score"], 6.9)
        self.assertIn("6.9/10", registry.run("today.get", {})["recent"][0]["detail"])
        md = recordings.markdown("Nimbus", r, r.debrief)
        self.assertIn("## Score: 6.9/10", md)
        self.assertIn("**Overall verdict: 6/10.**", md)

    def test_text_only_fallback_when_the_diarize_model_is_gone(self):
        llm.client = lambda: FakeAudio(diarize_fails=True)
        rec_id = self.upload().json()["result"]["id"]
        registry.run("recording.transcribe", {"id": rec_id})
        r = wait(rec_id)
        self.assertEqual((r.status, r.diarized, r.model), ("done", False, config.TRANSCRIBE_FALLBACK_MODEL), r.error)
        self.assertAlmostEqual(r.cost_usd["transcription"], 45 * 0.0045, places=5)
        self.assertEqual(self.states(rec_id), {"transcript": "done", "debrief": "done", "flow": "done",
                                               "prep": "done"})  # no voice to pick
        # one request per minute of audio, cut at the silences: the times are kept without the diarize model
        self.assertEqual((r.segments[0].start, r.segments[0].end, r.segments[1].start), (0, 50.5, 50.5))
        self.assertEqual(r.segments[-1].end, 2700)
        self.assertTrue(recordings.transcript_text(r).splitlines()[1].startswith("[0:00:50] Interviewer asks"))

    def test_long_recording_is_transcribed_in_parts(self):
        tools(self.tmp, duration=5100.0)
        llm.client = lambda: FakeAudio()
        rec_id = self.upload().json()["result"]["id"]
        registry.run("recording.transcribe", {"id": rec_id})
        r = wait(rec_id)
        self.assertEqual((r.status, r.diarized, r.me, r.parts), ("choose_speaker", True, "B", []), r.error)
        self.assertEqual(len(FakeAudio.calls), 9)
        self.assertNotIn("known_speaker_names", FakeAudio.calls[0][1])
        self.assertEqual(FakeAudio.calls[-1][1]["known_speaker_names"], ["voice_A", "voice_B"])
        self.assertEqual({s.speaker for s in r.segments}, {"A", "B", ""})  # same voices throughout; noise has none
        starts = [s.start for s in r.segments]
        self.assertEqual(starts, sorted(starts))
        self.assertGreater(starts[-1], 4500)
        self.assertAlmostEqual(r.cost_usd["transcription"], 85 * 0.006)
        text = recordings.transcript_text(r)
        self.assertIn("[0:00:03] [CANDIDATE] I would use", text)
        self.assertIn("[UNCLEAR] Mm", text)

    def test_retry_only_transcribes_the_missing_parts(self):
        tools(self.tmp, duration=5100.0)
        llm.client = lambda: FakeAudio(broken=(1200.5,))
        rec_id = self.upload().json()["result"]["id"]
        registry.run("recording.transcribe", {"id": rec_id})
        r = wait(rec_id)
        self.assertEqual((r.status, len(r.parts), r.parts_total), ("error", 8, 9), r.error)
        self.assertEqual(registry.run("recording.get", {"id": rec_id})["parts_done"], 8)
        llm.client, FakeAudio.calls = lambda: FakeAudio(), []
        registry.run("recording.transcribe", {"id": rec_id})
        r = wait(rec_id)
        self.assertEqual((r.status, len(FakeAudio.calls), len(r.segments)), ("choose_speaker", 1, 45), r.error)
        self.assertAlmostEqual(r.cost_usd["transcription"], 85 * 0.006)  # nothing paid twice

    def test_a_restart_leaves_a_retry_not_an_endless_wait(self):
        rec_id = self.upload().json()["result"]["id"]
        recordings._update(rec_id, status="transcribing")
        recordings.recover()
        self.assertEqual(recordings.get(rec_id).status, "error")

    def test_split_cuts_at_silences(self):
        self.assertEqual(recordings.split(0, 640, [], 600, 45), [(0, 640)])
        self.assertEqual(recordings.split(0, 1500, [590.0, 630.0], 600, 45), [(0, 590.0), (590.0, 1190.0), (1190.0, 1500)])

    def test_scores_over_time(self):
        rec = self.upload().json()["result"]["id"]
        stretch = lambda a, b, score: InterviewStretch(start=a, end=b, title="SQL | joins", score=score, why="Clear.")
        d = DEBRIEF.model_copy(update={
            "overall_score": 7, "timeline": [stretch("0:05:00", "0:12:00", 12), stretch("0:00:00", "6:00", 4),
                                             stretch("0:12:00", "9:00:00", 8), stretch("later", "?", 1)],
            "moments": [InterviewMoment(at="0:05:10", kind="wrong", what="Vague result.", why="No number.", say_instead="We cut it by [x]%.")],
            "to_revise": [TopicToRevise(topic="Joins", why="Mixed up.", how="Practise.")],
            "pathos": Pathos(score=6, impression="Calm.", moments=[], suggestions=["Tell a story."])})
        r = recordings._update(rec, debrief=d)
        # ordered, no overlap, inside the recording, scores within 0-10, unreadable times left out
        self.assertEqual([(t["start"], t["end"], t["score"]) for t in recordings.timeline(r)], [(0, 360, 4), (360, 720, 10), (720, 2700.0, 8)])
        md = recordings.markdown("Nimbus", r, d)
        for part in ("## Score: 7.0/10", "**Overall verdict: 7/10.**", "| 0:06:00 - 0:12:00 | SQL / joins | 10/10 |", "*Say instead:* We cut it", "## To revise", "## Pathos: 6/10"):
            self.assertIn(part, md)
        self.assertIn("Tell a story.", recordings.summary_for_prep(r.company_id))

    def test_every_interview_is_listed_with_its_application_and_day(self):
        other = companies.create_company(name="Initech", position="Analyst")
        first = self.upload().json()["result"]["id"]
        recordings._update(first, uploaded_at="2026-03-10T09:00:00", debrief=DEBRIEF, status="done")
        step = next(n for n in companies.get_company(self.company.id).process.nodes if n.name == "Applied")
        held = {"2026-03-08": "2026-03-08", "2026-03-20": "2026-03-10", "": "2026-03-10"}  # a later date isn't this interview's
        with companies.store.transaction() as book:
            next(n for c in book.companies if c.id == self.company.id for n in c.process.nodes if n.id == step.id).date = "2026-03-08"
        recordings._save(Recording(company_id=other.id, file="b.m4a", uploaded_at="2026-03-09T09:00:00"))
        recordings._save(Recording(company_id="gone", file="c.m4a"))  # its application was deleted
        listed = registry.run("recording.list", {})
        self.assertEqual([(r["company"], r["position"], r["date"]) for r in listed],
                         [("Initech", "Analyst", "2026-03-09"), ("Nimbus", "Data Analyst", "2026-03-08")])
        self.assertEqual(listed[1]["debrief"]["questions"][0]["score"], 6)
        for date, day in held.items():
            with companies.store.transaction() as book:
                next(n for c in book.companies if c.id == self.company.id for n in c.process.nodes if n.id == step.id).date = date
            self.assertEqual(next(r for r in registry.run("recording.list", {}) if r["id"] == first)["date"], day)
        self.assertEqual(len(registry.run("recording.list", {"company": "Nimbus"})), 1)

    def test_map_of_the_conversation(self):
        topic = lambda n, starts, parent=None, at="": FlowTopic(
            number=n, title=f"T{n}", starts=starts, about="", came_from=parent, brought_by="interviewer", trigger_at=at, link="picked up")
        mapped = Flow(topics=[topic(1, ["0:00:00", "0:20:00"]), topic(3, ["0:10:00"], 1, "0:04:00"), topic(2, ["0:05:00"], 3, "0:11:00"),
                              topic(4, ["0:30:00"], 1, "0:06:00"), topic(5, ["later"]), topic(6, ["9:00:00"])])
        rec = self.upload().json()["result"]["id"]
        with self.assertRaises(ValueError):
            recordings.map_flow(rec)  # nothing to map yet
        ask = lambda at, score: DEBRIEF.questions[0].model_copy(update={"at": at, "score": score})
        d = DEBRIEF.model_copy(update={
            "overall_score": 6, "questions": [ask("0:00:30", 8), ask("0:09:58", 2), ask("0:21:00", 5), ask("?", 1)],
            "timeline": [InterviewStretch(start="0:30:00", end="0:40:00", title="Close", score=9, why="")]})
        recordings._update(rec, debrief=d, status="done", segments=[TranscriptSegment(speaker="A", start=0, end=9, text="Hello there")])
        sent = []
        llm.structured = lambda instructions, text, schema, effort: sent.append(text) or mapped
        registry.run("recording.flow", {"id": rec})
        end = time.time() + 5
        while recordings.get(rec).flow_status == "running" and time.time() < end:
            time.sleep(0.02)
        v = registry.run("recording.get", {"id": rec})
        self.assertEqual((v["status"], v["flow_status"], v["debrief"]["overall_score"]), ("done", "", 6))
        self.assertIn(f"- [0:09:58] {d.questions[1].question}\n", sent[0])  # built on the debrief's questions…
        self.assertNotIn("/10", sent[0])  # …and never asked to grade
        # scores: only the average of the questions asked in the subject; none without a question, even when the
        # timeline has one for those minutes. A question without a readable time stays with the one before it.
        # in time order; a link needs words said earlier, in the subject it names; unreadable times are left out
        self.assertEqual([(t["number"], t["came_from"], t["questions"], t["score"], t["seconds"]) for t in v["flow"]],
                         [(1, None, [0, 2, 3], 4.7, 900), (2, None, [], None, 300), (3, 1, [1], 2, 600), (4, None, [], None, 900)])
        self.assertEqual((v["flow"][2]["trigger"], v["flow"][1]["link"]), (240, ""))
        # a failure keeps the debrief and the previous map
        def fail(*a, **k):
            raise RuntimeError("overloaded")
        llm.structured = fail
        recordings.map_flow(rec)
        while recordings.get(rec).flow_status == "running" and time.time() < end:
            time.sleep(0.02)
        r = recordings.get(rec)
        self.assertEqual((r.status, r.flow_status, r.flow_error, len(r.flow.topics)), ("done", "error", "overloaded", 6))
        recordings._update(rec, flow_status="running")
        recordings.recover()
        self.assertEqual((recordings.get(rec).flow_status, recordings.get(rec).status), ("error", "done"))

    def test_older_debriefs_still_load_and_the_schema_has_no_defaults(self):
        old = DEBRIEF.model_dump(exclude={"overall_score", "score_reason", "timeline", "moments", "to_revise", "pathos"})
        for q in old["questions"]:
            for k in ("at", "went_well", "went_wrong"):
                del q[k]
        self.assertIsNone(Debrief.model_validate(old).overall_score)
        from openai.lib._pydantic import to_strict_json_schema
        self.assertNotIn('"default"', json.dumps(to_strict_json_schema(Debrief)))
        self.assertNotIn('"default"', json.dumps(to_strict_json_schema(Flow)))

    def test_guess_me(self):
        segs = [TranscriptSegment(speaker="X", text="Why? And how?"), TranscriptSegment(speaker="Y", text="Because " * 30)]
        self.assertEqual(recordings.guess_me(segs), "Y")


class UsageTests(unittest.TestCase):
    def setUp(self):
        reset()

    def openai_response(self, input_tokens=1000, cached=200, output=500, model="gpt-5.4-mini-2026-03-17"):
        return NS(model=model, usage=NS(input_tokens=input_tokens, output_tokens=output,
                                        input_tokens_details=NS(cached_tokens=cached)))

    def test_costs_from_reported_usage(self):
        with usage.feature("cv.import.parse"):
            usage.record_openai(self.openai_response(), "gpt-5.4-mini")
            usage.record_anthropic(NS(model="claude-sonnet-5-5", usage=NS(
                input_tokens=1000, output_tokens=100, cache_read_input_tokens=500, cache_creation_input_tokens=0)))
            usage.record_audio("gpt-4o-transcribe-diarize", 600)
            usage.record_plan("gpt-6.2-astra", 300)
        e = usage.store.load().entries
        self.assertAlmostEqual(e[0].cost_usd, (800 * 0.75 + 200 * 0.075 + 500 * 4.5) / 1e6)  # dated model -> base price
        self.assertAlmostEqual(e[1].cost_usd, (1000 * 2 + 500 * 0.1 + 100 * 10) / 1e6)
        self.assertAlmostEqual(e[2].cost_usd, 0.06)
        self.assertTrue(e[3].covered_by_plan and e[3].cost_usd == 0)
        report = registry.run("usage.report", {})
        self.assertAlmostEqual(report["this_month_usd"], round(sum(x.cost_usd for x in e), 4))
        self.assertEqual(report["by_feature"][0]["name"], "cv.import.parse")
        self.assertEqual(report["plan_runs_this_month"], 1)
        self.assertIsNone(prices.token_cost("openai", "unknown-model", 10, 10))

    def distill_ledger(self):
        """A distill.db of its own for the test: one DeepSeek call and some GPU time, both today."""
        from jobtracker.distill import store as dstore
        self._db = config.DISTILL_DB
        config.DISTILL_DB = Path(tempfile.mkdtemp()) / "distill.db"
        self.addCleanup(setattr, config, "DISTILL_DB", self._db)
        conn = dstore.connect()
        run = dstore.start_run(conn, "gen", "t", {})
        dstore.log_cost(conn, run, "gen", "api", 0.5, "deepseek/deepseek-flash", 1000, 100)
        dstore.log_cost(conn, run, "gen", "gpu", 0.25, "L4", gpu_seconds=600)
        conn.close()

    def test_distill_spend_is_kept_apart_from_app_usage(self):
        self.distill_ledger()
        with usage.feature("chat.send"):
            usage.record_openai(self.openai_response(), "gpt-5.4-mini")
        with usage.source("distill"):  # what the distill CLI wraps every command in
            usage.record_deepseek(NS(usage=NS(prompt_tokens=1000, prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=1000,
                                              completion_tokens=100)), "deepseek-flash")
            usage.record_plan("gpt-6.2-astra", 30)
        entries = usage.store.load().entries
        self.assertEqual([e.source for e in entries], ["app", "distill", "distill"])
        report = registry.run("usage.report", {})
        self.assertAlmostEqual(report["this_month_usd"], round(entries[0].cost_usd, 4))  # the app's call only
        self.assertEqual([g["name"] for g in report["by_model"]], ["openai/gpt-5.4-mini-2026-03-17"])
        self.assertEqual(report["plan_runs_this_month"], 0)
        self.assertEqual(len(report["recent"]), 1)
        d = report["distill"]  # from the experiment's ledger: API and GPU
        self.assertEqual((d["this_month_usd"], d["total_usd"]), (0.75, 0.75))
        self.assertEqual({g["name"] for g in d["by_model"]}, {"deepseek/deepseek-flash", "gpu/L4"})
        self.assertEqual(d["by_phase"], [{"name": "gen", "cost_usd": 0.75, "calls": 2}])
        self.assertAlmostEqual(sum(x["cost_usd"] for x in d["per_day"]), 0.75)

    def test_distill_cli_marks_its_calls(self):
        from jobtracker.distill import cli
        orig, cli._main = cli._main, lambda argv: usage.record_plan("gpt-6.2-astra", 1) or 0
        try:
            cli.main(["grade"])
        finally:
            cli._main = orig
        usage.record_plan("gpt-6.2-astra", 1)  # back in the app
        self.assertEqual([e.source for e in usage.store.load().entries], ["distill", "app"])

    def test_entries_from_before_the_source_are_matched_to_the_ledger(self):
        self.distill_ledger()
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with usage.store.transaction() as book:  # as logged before the source field: no feature, no source
            book.entries += [UsageEntry(at=now, provider="deepseek", model="deepseek-flash", cost_usd=0.5),
                             UsageEntry(at=now, provider="openai", model="gpt-5.4-mini", cost_usd=0.1),
                             UsageEntry(at=now, provider="openai", model="gpt-5.4-mini", feature="chat.send", cost_usd=0.2)]
        app_entries, distill_entries = usage.split(usage.store.load().entries)
        self.assertEqual([e.model for e in distill_entries], ["deepseek-flash"])
        self.assertEqual(registry.run("usage.report", {})["this_month_usd"], 0.3)

    def test_no_distill_section_without_a_ledger(self):
        self._db, config.DISTILL_DB = config.DISTILL_DB, Path(tempfile.mkdtemp()) / "none.db"
        self.addCleanup(setattr, config, "DISTILL_DB", self._db)
        self.assertIsNone(registry.run("usage.report", {})["distill"])

    def test_actions_are_billed_to_the_outermost_feature(self):
        with usage.feature("chat.send"), usage.feature("cv.summary.review"):
            usage.record_openai(self.openai_response(), "gpt-5.4-mini")
        self.assertEqual(usage.store.load().entries[0].feature, "chat.send")

    def test_assistant_reply_shows_its_cost(self):
        os.environ["OPENAI_API_KEY"] = "test"
        orig, openai.OpenAI = openai.OpenAI, FakeOpenAI
        FakeOpenAI.sent = []
        FakeOpenAI.extra = {"model": "gpt-5.4-mini",
                            "usage": NS(input_tokens=2000, output_tokens=100, input_tokens_details=NS(cached_tokens=0))}
        try:
            FakeOpenAI.script = [([], "Hello.")]
            chat = registry.run("chat.send", {"message": "Hi"})
        finally:
            openai.OpenAI, FakeOpenAI.extra = orig, {}
            os.environ["OPENAI_API_KEY"] = ""
        self.assertAlmostEqual(chat["messages"][-1]["cost_usd"], (2000 * 0.75 + 100 * 4.5) / 1e6)
        self.assertEqual(usage.average_cost("chat.send")["uses"], 1)

    def test_owner_sees_everyone(self):
        set_cv_email(OWNER)
        config.TAILSCALE_USERS = True
        try:
            client = TestClient(app)
            with users.acting_as(FRIEND):
                usage.record_audio("gpt-transcribe", 60)
            owner = client.post("/api/actions/usage.report", json={}, headers={"Tailscale-User-Login": OWNER}).json()["result"]
            friend = client.post("/api/actions/usage.report", json={}, headers={"Tailscale-User-Login": FRIEND}).json()["result"]
        finally:
            config.TAILSCALE_USERS, config.OWNER = False, ""
        self.assertIn(0.0045, [p["this_month_usd"] for p in owner["people"]])
        self.assertIsNone(friend["people"])
        self.assertEqual(friend["this_month_usd"], 0.0045)


if __name__ == "__main__":
    unittest.main()
