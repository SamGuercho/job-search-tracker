"""Interview recordings: upload → estimate → transcribe (speaker labels) → you pick your voice → debrief.

1. upload(): the audio is kept in <company folder>/recordings/; its length is measured (ffprobe) and the cost
   of each step is estimated before anything is spent.
2. transcribe() (background): the audio is cut into parts of about 10 minutes, at silences (the diarize model
   refuses more than 1,400 seconds per request), and OpenAI transcribes them with speaker labels
   (JOBTRACKER_TRANSCRIBE_MODEL). Samples of the voices heard first are sent with the later parts, so a label means
   the same person throughout. Each finished part is saved: a retry only transcribes what is missing. If that model
   is gone (OpenAI shuts it down on 2027-02-26) or refuses a part, a text-only model transcribes it minute by
   minute (which keeps timestamps) and the debrief tells the speakers apart from the content.
3. choose_speaker(): with labels, the user confirms which voice is theirs (the app guesses: the interviewer is
   the one asking questions).
4. analyze() (background): the cheap model writes the debrief from the timestamped transcript: an overall score,
   the strength of each stretch over time, what went right and wrong and when, each question with the user's
   answer graded /10, what to improve and revise, the pathos (how they come across), and a thank-you email. Each
   graded answer goes to the practice log (source "interview"), and later preps read the debriefs. The interviews
   announced for later become steps of the process, with their format and notes (services/upcoming.py).
5. map_flow() (background, right after the debrief): the subjects of the conversation and which one led to which. It
   never grades: a subject's score is the average of the debrief's own graded questions asked during it, and a
   subject without a question has none.
6. compare_prep() (background, at the same time as the map): the debrief's questions against what was prepared for
   the interview, and a note for the next one (services/prep_check.py). Later preps read both.

process() is the one button for all of it: it starts, or resumes at the first step that is missing or failed, and each
step starts the next. It only stops for the user to pick their voice. steps() tells where a recording is.
"""
from __future__ import annotations

import base64
import re
import shutil
import string
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .. import config, prices, telemetry, users
from ..logs import log
from ..models import Debrief, Flow, PracticeAttempt, Recording, RecordingBook, TranscriptPart, TranscriptSegment
from ..storage import UserDocument
from . import companies, files, llm, practice, prep_check, profile, push, upcoming, usage

store = UserDocument("recordings.json", RecordingBook)
AUDIO_TYPES = {".m4a", ".mp3", ".wav", ".ogg", ".oga", ".opus", ".webm", ".mp4", ".mpeg", ".mpga", ".flac", ".aac",
               ".3gp", ".amr", ".mov", ".mkv"}
PART_S = 600               # per request: the diarize model takes 1,400 s at most, and needs ~20 s per minute of audio
PART_SLACK_S = 45          # how far from there to look for a silence to cut at
TEXT_PART_S = 60           # text-only model: it gives no timestamps, so one request per minute of audio
WORKERS = 4                # parts transcribed at the same time
MIN_VOICE_WORDS = 15       # a label with fewer words in a part is noise, not a person
WORDS_PER_MINUTE = 140     # speech, for estimates
TOKENS_PER_WORD = 2.0      # generous: Hebrew and other non-Latin scripts take more tokens per word

ANALYSIS = """You are an expert interview coach. Below is the transcript of a real job interview of the candidate
for {position} at {company} (stage: {stage}). {speakers}

Each line of the transcript starts with its time, [H:MM:SS]. Copy times from there, never estimate them.
{delivery}

Write the debrief:
- overall_score: a fair score /10 for the whole interview, as a demanding interviewer deciding whether to move the
  candidate forward: 9-10 clear yes, 7-8 yes, 5-6 hesitant, 3-4 probably no, 0-2 clear no. It is a judgement, not an
  average: a weak answer on what matters most for the role weighs more. score_reason: why, in one or two sentences.
- summary: how the interview went, in a few lines.
- timeline: the whole interview from start to end cut into consecutive stretches, one per question or topic, 1 to 8
  minutes each, without gaps or overlaps. For each: start, end, a title of 2 to 6 words, a score /10 for how strong
  the candidate was there, and why in one sentence. Use the full scale, so that strong and weak stretches stand
  out. When mostly the interviewer talks, score the candidate's listening, reactions and questions.
- moments: the 4 to 10 moments that helped or hurt the most, in order. For each: at, kind (right or wrong), what
  happened, why it helped or hurt, and for a wrong one `say_instead`: words the candidate could have said, built only
  from facts in the transcript, with [brackets] where a fact is missing ("" for a right one). Never have the
  candidate claim they did something they did not do: let them own it and say what they would do now.
- about_the_role: everything the interviewers said about the company, team, role, process, salary or timeline.
- next_steps: what happens next, as said in the interview ("" if not mentioned).
- upcoming: every later interview of this hiring process that the interviewers announced, in order: the next one, then
  each one they said comes after it, to the last. Read the whole transcript for them: the process is often explained in
  one go ("then…", "after that…", "the last one…"), and each stage named there is an entry of its
  own. A test or an exercise done at home is an entry too. Leave out reference checks, offers and answers by email,
  and any usual stage nobody mentioned. [] when none was announced. For each:
  - name: 2 to 5 words, as they called it.
  - notes: everything said about this interview that helps to prepare it: the subjects and skills it covers, what to
    prepare or bring, the kind of exercise, who runs it, its length, place and tools, when it should take place, and
    whether it is certain. Facts only, in short sentences, addressed to the candidate as "you"; not who said or asked
    what. "" when nothing more was said. Keep what is only about another interview out of it.
- questions: every question the candidate was asked, in order. For each: at (when it was asked), the question, a short
  summary of the candidate's answer, its kind (technical, behavioral, HR, case…), the broad capability it tests
  (reuse one of: {capabilities}; a short new name only if none fits), a precise topic, a fair score /10 for the
  answer as a demanding interviewer would grade it, what went well and what went wrong in it (`went_well`,
  `went_wrong`: short, empty when nothing did), what a strong answer would have added (`missed`), and one or two
  lines of feedback. Grade only what the candidate actually said.
- strengths and to_improve: the main points, concrete and actionable.
- to_revise: the topics to study or practise again, most useful first. For each: what in the interview showed the gap,
  and how to work on it. Only gaps the interview showed.
- pathos: the emotional side, how the candidate makes the interviewer feel: conviction, energy, warmth, curiosity
  about the people and the role, stories with something at stake, owning results and mistakes. Give a score /10, the
  impression left, the moments that show it (each with its time), and suggestions to connect better. Judge from the
  words only: the tone of voice can't be heard in a transcript, so never describe it.
- thank_you_email: a short, warm, specific thank-you email from the candidate to the interviewer(s), in the language
  the interview was held in.
Write everything else in {language}, whatever language the transcript is in; keep the JSON field names, `kind` and
`capability` in English. The transcript may
contain recognition errors: interpret them sensibly. Never invent what was not said."""


FLOW = """Below are the questions the candidate was asked in a job interview, each with its time, then the transcript.
{speakers}
Each line starts with its time, [H:MM:SS]. Copy times from there, never estimate them.

Map the conversation: the subjects discussed, in order, and which subject brought up which.
- A subject is what is being talked about, usually for 1 to 10 minutes: a question with the follow-ups that only
  clarify it is one subject. Two separate questions are two subjects, however short. A follow-up that opens a story,
  a problem or an idea of its own is a new subject, a branch. Aim for about {count} subjects, more if the talk
  moves more, and cover the whole interview from its first line: introduction, the candidate's own questions and the
  closing are each a subject of their own.
- Every listed question belongs to the subject discussed at its time: a subject built around a question starts at
  that question's time or just before it, never after.
- number: 1, 2, 3… in the order they first come up. title: 2 to 5 words. about: what was said, in one sentence.
- starts: the time of the line where the subject begins: usually this one time only. Add another only when the
  conversation went to a different subject and later came back to this one.
- brought_by: who turned the conversation to this subject, interviewer or candidate.
- Then look for what led to it. Most interviews mix two kinds of subjects:
  - a new idea: the interviewer's next prepared question ("Now…", "Let's move on", "Tell me about a time…"), a change
    of topic, or the closing. It would have come up whatever was said before. trigger_at "", link "", came_from null.
  - a branch: it exists because of particular words said earlier: a detail someone picked up, an example that opened
    another question, "you said that…". trigger_at: the time of the earlier line with those words, always before this
    subject starts. link: one short sentence that names those words and who picked them up. came_from: the number of
    the subject that line belongs to, often not the previous one: people pick up things said much earlier
    ("you mentioned…", "going back to…"). It works both ways: the candidate can pick up the interviewer's words, to
    ask a question or offer an idea.
  Following another subject is not a link. When you can't point to the words, it is a new idea.
Write the text in {language}, whatever language the transcript is in; keep `brought_by` in English. Write to
the candidate: "you" is the candidate. The
transcript may contain recognition errors: interpret them sensibly. Never invent what was not said."""


class RecordingUnavailable(RuntimeError):
    pass


# ------------------------------------------------------------------- storage

def list_for(company: str) -> list[Recording]:
    company_id = companies.resolve(company).id
    return sorted((r for r in store.load().recordings if r.company_id == company_id), key=lambda r: r.uploaded_at)


def get(recording_id: str) -> Recording:
    found = next((r for r in store.load().recordings if r.id == recording_id), None)
    if found is None:
        raise companies.NotFound(f"Recording {recording_id!r} not found")
    return found


def _save(rec: Recording) -> Recording:
    with store.transaction() as book:
        book.recordings = [r for r in book.recordings if r.id != rec.id] + [rec]
    return rec


def _update(recording_id: str, spent: dict[str, float] | None = None, **fields) -> Recording:
    """Change these fields only, in one step: the map and the comparison are written at the same time. `spent` joins
    what the other steps cost."""
    with store.transaction() as book:
        i = next((i for i, r in enumerate(book.recordings) if r.id == recording_id), None)
        if i is None:
            raise companies.NotFound(f"Recording {recording_id!r} not found")
        if spent:
            fields["cost_usd"] = {**book.recordings[i].cost_usd, **spent}
        book.recordings[i] = book.recordings[i].model_copy(update=fields)
        return book.recordings[i]


def delete(recording_id: str) -> None:
    """Delete a recording, its audio file and the practice answers graded from it."""
    rec = get(recording_id)
    audio = users.output_dir() / rec.file
    if audio.exists():
        audio.unlink()
    with store.transaction() as book:
        book.recordings = [r for r in book.recordings if r.id != recording_id]
    with practice.store.transaction() as book:
        book.attempts = [a for a in book.attempts if a.recording_id != recording_id]


# ------------------------------------------------------------------ estimates

def estimate(duration_s: float) -> dict[str, float | None]:
    """Cost before spending: transcription (per minute) and analysis (tokens from the expected transcript)."""
    minutes = duration_s / 60
    transcript_tokens = int(minutes * WORDS_PER_MINUTE * TOKENS_PER_WORD)
    analysis = usage.estimate_text(config.OPENAI_MODEL, transcript_tokens + 3_500, 7_000 + transcript_tokens // 6)
    transcription = prices.audio_cost("openai", config.TRANSCRIBE_MODEL, duration_s)
    return {"transcription": transcription, "analysis": round(analysis, 4) if analysis is not None else None}


def flow_estimate(rec: Recording) -> float | None:
    """Cost of the map, from the length of the transcript (the expected one before it exists)."""
    words = sum(len(s.text.split()) for s in rec.segments) or rec.duration_s / 60 * WORDS_PER_MINUTE
    tokens = int(words * TOKENS_PER_WORD)
    cost = usage.estimate_text(config.OPENAI_MODEL, tokens + 1_500, 8_000)
    return round(cost, 4) if cost is not None else None


def prep_estimate(rec: Recording) -> float | None:
    """Cost of the comparison with the prep: the questions and a full prep, whatever the length of the interview."""
    cost = usage.estimate_text(config.OPENAI_MODEL, 9_000, 4_000)
    return round(cost, 4) if cost is not None else None


# --------------------------------------------------------------------- upload

def _tool(name: str) -> str:
    path = shutil.which(getattr(config, f"{name.upper()}_BIN", name))
    if not path:
        raise RecordingUnavailable(f"{name} is not installed on the server (needed to read audio files).")
    return path


def duration(path: Path) -> float:
    """Length in seconds. Recordings made in a browser (WebM) often have no length in their header: then the
    audio is decoded once and the last timestamp is read."""
    done = subprocess.run([_tool("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of",
                           "default=noprint_wrappers=1:nokey=1", str(path)], capture_output=True, text=True, timeout=60)
    try:
        return float(done.stdout.strip())
    except ValueError:
        pass
    decoded = subprocess.run([_tool("ffmpeg"), "-v", "error", "-nostats", "-progress", "pipe:1", "-i", str(path),
                              "-vn", "-f", "null", "-"], capture_output=True, text=True, timeout=600)
    times = re.findall(r"^out_time_(?:us|ms)=(\d+)$", decoded.stdout, re.MULTILINE)  # both are microseconds
    if not times or not int(times[-1]):
        raise RecordingUnavailable("Could not read this audio file (unsupported or damaged).")
    return int(times[-1]) / 1_000_000


def _write(target: Path, content) -> None:
    """Save bytes or a file object (copied in chunks: a long recording never sits whole in memory)."""
    limit = config.MAX_RECORDING_MB * 1024 * 1024
    too_large = ValueError(f"File too large (max {config.MAX_RECORDING_MB} MB).")
    if isinstance(content, (bytes, bytearray)):
        if len(content) > limit:
            raise too_large
        target.write_bytes(content)
        return
    written = 0
    try:
        with target.open("wb") as out:
            while chunk := content.read(1024 * 1024):
                written += len(chunk)
                if written > limit:
                    raise too_large
                out.write(chunk)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def upload(company: str, filename: str, content, step: str = "") -> Recording:
    """content: the audio as bytes or a readable binary file object."""
    c = companies.resolve(company)
    suffix = Path(filename).suffix.lower()
    if suffix not in AUDIO_TYPES:
        allowed = ", ".join(sorted(AUDIO_TYPES))
        raise ValueError(f"Unsupported file type {suffix or '(none)'}: use an audio file ({allowed}).")
    if isinstance(content, (bytes, bytearray)) and len(content) > config.MAX_RECORDING_MB * 1024 * 1024:
        raise ValueError(f"File too large (max {config.MAX_RECORDING_MB} MB).")
    node = next((n for n in c.process.nodes if step and (n.id == step or n.name.lower() == step.lower())), None)
    folder = files.output_folder(c.name) / "recordings"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    target = folder / f"{stamp}_{files.safe_name(Path(filename).stem)}{suffix}"
    _write(target, content)
    try:
        seconds = duration(target)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return _save(Recording(company_id=c.id, step=node.id if node else "", step_name=node.name if node else "",
                           file=files.relative(target), original_name=filename, duration_s=round(seconds, 1),
                           estimate_usd=estimate(seconds)))


# ------------------------------------------------------------- all the steps

def language(rec: Recording) -> str:
    """The language its debrief and map are written in: the app's, unless another one was chosen for it."""
    return {"": profile.language(), "interview": "the language of the interview"}.get(rec.language, rec.language)


def _timed(rec: Recording) -> bool:
    """Recordings transcribed before the text-only model had times can't be mapped."""
    return bool(rec.segments) and rec.segments[-1].end > 0


def steps(rec: Recording) -> list[dict]:
    """Where a recording is: transcript, voice, debrief, flow, prep, in order. `state`: done, running, failed, you (waits for
    the user), next (the first one still to do), todo. `cost`: the estimate of what is left to pay for it."""
    estimated = rec.estimate_usd
    left = 1 - len(rec.parts) / rec.parts_total if rec.parts_total else 1
    price = estimated.get("transcription")
    if rec.segments:
        transcript = "done"
    else:
        transcript = {"transcribing": "running", "error": "failed"}.get(rec.status, "todo")
    out = [{"id": "transcript", "state": transcript, "cost": round(price * left, 4) if price is not None else None}]
    if not rec.segments or rec.diarized:  # without speaker labels there is no voice to pick
        out.append({"id": "voice", "cost": 0,
                    "state": "todo" if not rec.segments else "you" if rec.status == "choose_speaker" else "done"})
    debrief = "todo"
    if rec.segments and rec.status in ("analyzing", "error"):
        debrief = "running" if rec.status == "analyzing" else "failed"
    elif rec.debrief:
        debrief = "done"
    out.append({"id": "debrief", "state": debrief, "cost": estimated.get("analysis")})
    if not rec.segments or _timed(rec):
        state = {"running": "running", "error": "failed"}.get(rec.flow_status, "done" if rec.flow else "todo")
        out.append({"id": "flow", "state": state, "cost": flow_estimate(rec)})
    state = {"running": "running", "error": "failed"}.get(rec.prep_status, "done" if rec.prep_check else "todo")
    out.append({"id": "prep", "state": state, "cost": prep_estimate(rec)})
    for s in out:
        if s["state"] == "todo":
            s["state"] = "next"
            break
    return out


def process(recording_id: str, language: str | None = None) -> Recording:
    """The one button: start, or resume at the first step that is missing or failed. What is done is never paid again.
    Does nothing while a step runs, or when everything is done."""
    rec = get(recording_id)
    states = {s["id"]: s["state"] for s in steps(rec)}
    if "running" in states.values():
        return rec
    if states["transcript"] != "done":
        return transcribe(recording_id, rec.language if language is None else language)
    if states.get("voice") == "you":
        raise ValueError("Pick your voice first: the debrief starts right after")
    if states["debrief"] != "done":
        return reanalyze(recording_id, language)
    if states.get("flow", "done") != "done":
        rec = map_flow(recording_id)
    if states["prep"] != "done":
        rec = compare_prep(recording_id)
    return rec


# ---------------------------------------------------------------- transcribe

def transcribe(recording_id: str, language: str = "") -> Recording:
    """Start the transcription in the background (then the speaker choice, or the analysis)."""
    rec = get(recording_id)
    if rec.status in ("transcribing", "analyzing"):
        return rec
    if not llm.openai_available():
        raise RecordingUnavailable("Transcription needs OPENAI_API_KEY (Claude can't transcribe audio).")
    rec = _update(recording_id, status="transcribing", error="", language=language)
    _background(rec, _transcribe, "recording.transcribe")
    return rec


def _background(rec: Recording, job, feature: str) -> None:
    """Run `job(recording_id)` in a thread, as the current user; costs are billed to `feature`."""
    title = {_transcribe: "Transcription", _map_flow: "Conversation map",
             _compare_prep: "Prep comparison"}.get(job, "Debrief")
    user = users.current()

    def run():
        with users.acting_as(user), usage.feature(feature), \
                telemetry.run(feature, rec.step_name or rec.file, background=True, recording=rec.id) as run_id:
            if run_id:
                telemetry.set_turn(title=f"{title}: {rec.step_name or 'interview'}"[:120])
            try:
                job(rec.id)
            except Exception as e:  # shown on the recording
                log.warning("Recording %s failed: %s", rec.id, e)
                telemetry.set_turn("error", error=str(e)[:500])
                if job is _map_flow:  # the debrief itself is fine
                    _update(rec.id, flow_status="error", flow_error=str(e)[:2_000])
                elif job is _compare_prep:
                    _update(rec.id, prep_status="error", prep_error=str(e)[:2_000])
                else:
                    _update(rec.id, status="error", error=str(e)[:2_000])
    threading.Thread(target=run, daemon=True, name=f"recording-{rec.id}").start()


def recover() -> None:
    """At startup: a job cut by a restart (an update, a power cut) would show as running forever. It becomes a
    failure that Retry resumes."""
    from .reminders import people
    for person in people():
        with users.acting_as(person):
            try:
                for rec in [r for r in store.load().recordings if r.status in ("transcribing", "analyzing")]:
                    _update(rec.id, status="error",
                            error="The server restarted during this step. Retry continues where it stopped.")
                for rec in [r for r in store.load().recordings if r.flow_status == "running"]:
                    _update(rec.id, flow_status="error", flow_error="The server restarted during this step.")
                for rec in [r for r in store.load().recordings if r.prep_status == "running"]:
                    _update(rec.id, prep_status="error", prep_error="The server restarted during this step.")
            except Exception as e:  # one person's unreadable file must not stop the server
                log.warning("Could not check the recordings of %s: %s", person or "the owner", e)


def _ffmpeg(*args: str, timeout: int = 1_800) -> str:
    """Run ffmpeg; returns its log."""
    done = subprocess.run([_tool("ffmpeg"), "-hide_banner", "-nostats", "-y", *args], capture_output=True, text=True,
                          timeout=timeout)
    if done.returncode != 0:
        raise RecordingUnavailable(f"Could not convert the audio: {done.stderr.strip()[-500:]}")
    return done.stderr


def _speech(source: Path, tmp: Path) -> tuple[Path, list[float]]:
    """The audio as mono 16 kHz WAV, and the middle of each silence in it (where it can be cut)."""
    out = tmp / "speech.wav"
    log_text = _ffmpeg("-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-af", "silencedetect=noise=-35dB:d=0.4",
                       str(out))
    if not out.exists():
        raise RecordingUnavailable("Could not convert the audio.")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log_text)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", log_text)]
    return out, [(a + b) / 2 for a, b in zip(starts, ends, strict=False)]


def split(start: float, end: float, silences: list[float], size: float, slack: float) -> list[tuple[float, float]]:
    """[start, end] in consecutive parts of about `size` seconds, cut at the silence nearest to each boundary
    (within `slack`), so words are not cut in two."""
    cuts = [start]
    while end - cuts[-1] > size + slack:
        target = cuts[-1] + size
        near = [s for s in silences if abs(s - target) <= slack]
        cuts.append(round(min(near, key=lambda s: abs(s - target)) if near else target, 2))
    return list(zip(cuts, [*cuts[1:], end], strict=True))


def _clip(speech: Path, start: float, end: float, suffix: str) -> Path:
    out = speech.parent / f"{start:.2f}-{end:.2f}{suffix}"
    _ffmpeg("-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(speech),
            *(["-b:a", "48k"] if suffix == ".mp3" else []), str(out))
    return out


def _voice_samples(speech: Path, segments: list[TranscriptSegment], known: dict[str, str]) -> dict[str, str]:
    """`known` plus a sample (data URL, 2 to 10 s as the API asks) of each new voice: its longest uninterrupted run."""
    runs: list[list] = []  # [speaker, start, end]
    for s in segments:
        if runs and runs[-1][0] == s.speaker and s.start - runs[-1][2] < 1:
            runs[-1][2] = max(s.end, runs[-1][2])
        else:
            runs.append([s.speaker, s.start, s.end])
    samples = dict(known)
    for speaker in sorted({s.speaker for s in segments if s.speaker} - set(known)):
        start, end = max(((a, b) for who, a, b in runs if who == speaker), key=lambda r: r[1] - r[0])
        if end - start >= 2.5 and len(samples) < 4:  # the API takes 4 voices
            wav = _clip(speech, start, min(end, start + 8), ".wav")
            samples[speaker] = "data:audio/wav;base64," + base64.b64encode(wav.read_bytes()).decode()
    return samples


def _transcribe_part(client, speech: Path, start: float, end: float, silences: list[float],
                     voices: dict[str, str]) -> TranscriptPart:
    """One part. Known voices come back as "voice_<label>"; any other label only means something in this part."""
    import openai

    model = config.TRANSCRIBE_MODEL
    refs = {"known_speaker_names": [f"voice_{v}" for v in voices],
            "known_speaker_references": list(voices.values())} if voices else {}
    try:
        with _clip(speech, start, end, ".mp3").open("rb") as f:
            result = client.audio.transcriptions.create(model=model, file=f, response_format="diarized_json",
                                                        chunking_strategy="auto", **refs)
        return TranscriptPart(start=start, end=end, model=model, segments=[
            TranscriptSegment(speaker=str(getattr(s, "speaker", "") or ""), text=s.text.strip(),
                              start=round(start + (getattr(s, "start", 0) or 0), 2),
                              end=round(start + (getattr(s, "end", 0) or 0), 2))
            for s in (getattr(result, "segments", None) or []) if (s.text or "").strip()])
    except (openai.NotFoundError, openai.BadRequestError, openai.PermissionDeniedError) as e:
        refused = e
    model = config.TRANSCRIBE_FALLBACK_MODEL
    log.warning("Transcription of %s-%s with %s failed (%s): falling back to %s", clock(start), clock(end),
                config.TRANSCRIBE_MODEL, refused, model)
    segments = []
    try:
        for a, b in split(start, end, silences, TEXT_PART_S, 10):
            with _clip(speech, a, b, ".mp3").open("rb") as f:
                text = (client.audio.transcriptions.create(model=model, file=f).text or "").strip()
            if text:
                segments.append(TranscriptSegment(start=a, end=b, text=text))
    except openai.OpenAIError as e:
        raise RecordingUnavailable(f"Could not transcribe {clock(start)} to {clock(end)}. {config.TRANSCRIBE_MODEL}: "
                                   f"{refused}. {model}: {e}") from e
    return TranscriptPart(start=start, end=end, model=model, segments=segments)


def _name_voices(part: TranscriptPart, taken: set[str]) -> TranscriptPart:
    """Turn a part's raw labels into the recording's: known voices keep their letter, a new person gets the next
    one, and labels with only a few words get none (background noise, a cough)."""
    words: dict[str, int] = {}
    for s in part.segments:
        words[s.speaker] = words.get(s.speaker, 0) + len(s.text.split())
    names = {"": ""}
    for label, count in words.items():
        if label.startswith("voice_"):
            names[label] = label.removeprefix("voice_")
        elif label:
            free = next(x for x in string.ascii_uppercase if x not in taken) if len(taken) < 26 else ""
            names[label] = free if count >= MIN_VOICE_WORDS else ""
            taken.add(names[label])
    return part.model_copy(update={"segments": [s.model_copy(update={"speaker": names[s.speaker]})
                                                for s in part.segments]})


def _transcribe_parts(rec: Recording, speech: Path, silences: list[float]) -> list[TranscriptPart]:
    """Every part of the recording, in order. Parts run one by one until two voices are known (their samples keep the
    labels consistent), then several at a time. One part failing doesn't lose the others."""
    client = llm.client().with_options(timeout=900, max_retries=4)
    bounds = split(0, rec.duration_s, silences, PART_S, PART_SLACK_S)
    done = {(p.start, p.end): p for p in rec.parts if (p.start, p.end) in bounds}
    taken = {s.speaker for p in done.values() for s in p.segments if s.speaker}
    voices: dict[str, str] = {}

    def keep(part: TranscriptPart) -> None:
        usage.record_audio(part.model, part.end - part.start)
        part = _name_voices(part, taken)
        done[(part.start, part.end)] = part
        _update(rec.id, parts=[done[b] for b in bounds if b in done], parts_total=len(bounds))

    _update(rec.id, parts=[done[b] for b in bounds if b in done], parts_total=len(bounds))
    waiting = []
    for b in bounds:
        if len(voices) < 2:
            if b not in done:
                keep(_transcribe_part(client, speech, *b, silences, voices))
            voices = _voice_samples(speech, done[b].segments, voices)
        elif b not in done:
            waiting.append(b)
    failed = None
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(_transcribe_part, client, speech, *b, silences, voices) for b in waiting]
        for future in futures:
            try:
                keep(future.result())
            except Exception as e:  # keep the parts that worked, then report it
                failed = failed or e
    if failed:
        raise failed
    return [done[b] for b in bounds]


def _transcribe(recording_id: str) -> None:
    rec = get(recording_id)
    with tempfile.TemporaryDirectory(prefix="rec-") as tmp, usage.tally() as spent:
        speech, silences = _speech(users.output_dir() / rec.file, Path(tmp))
        with telemetry.span("llm_call", llm_call_id=telemetry.new_id(), provider="openai", model=config.TRANSCRIBE_MODEL,
                            purpose="Transcription", audio_s=round(rec.duration_s, 1)) as span:
            try:
                parts = _transcribe_parts(rec, speech, silences)
            finally:  # a failed run has paid for the parts that worked
                paid = rec.cost_usd.get("transcription", 0) + usage.sum_cost(spent)
                if paid:
                    _update(recording_id, cost_usd={**rec.cost_usd, "transcription": round(paid, 6)})
            segments = [s for p in parts for s in p.segments]
            model = ", ".join(dict.fromkeys(p.model for p in parts))
            span.status = "completed"
            span.set(model=model, cost_usd=usage.sum_cost(spent), segments=len(segments), parts=len(parts),
                     speakers=len({s.speaker for s in segments if s.speaker}),
                     chars=sum(len(s.text) for s in segments))
    diarized = len({s.speaker for s in segments if s.speaker}) >= 2
    if not segments:
        _update(recording_id, parts=[])
        raise RecordingUnavailable("The transcription is empty: is there speech in this recording?")
    rec = _update(recording_id, segments=segments, parts=[], model=model, diarized=diarized, me=guess_me(segments),
                  status="choose_speaker" if diarized else "analyzing")
    if diarized:
        push.notify("Which voice is yours?", "The recording is transcribed: pick your voice to get the debrief.",
                    f"/#/company/{rec.company_id}", tag=f"recording:{rec.id}")
    else:
        _analyze(recording_id)


def guess_me(segments: list[TranscriptSegment]) -> str:
    """The candidate is usually the speaker who asks the fewest questions and talks the most."""
    stats: dict[str, list[int]] = {}
    for s in segments:
        if s.speaker:
            q, words = stats.setdefault(s.speaker, [0, 0])
            stats[s.speaker] = [q + s.text.count("?"), words + len(s.text.split())]
    if len(stats) < 2:
        return ""
    return min(stats, key=lambda k: (stats[k][0] / max(stats[k][1], 1), -stats[k][1]))


def choose_speaker(recording_id: str, me: str) -> Recording:
    """Confirm which speaker label is the user, then analyze (in the background)."""
    rec = get(recording_id)
    if me not in {s.speaker for s in rec.segments}:
        raise ValueError(f"No speaker {me!r} in this recording")
    rec = _update(recording_id, me=me, status="analyzing", error="")
    _background(rec, _analyze, "recording.analyze")
    return rec


def reanalyze(recording_id: str, language: str | None = None) -> Recording:
    rec = get(recording_id)
    if not rec.segments:
        raise ValueError("Transcribe the recording first")
    rec = _update(recording_id, status="analyzing", error="", **({"language": language} if language is not None else {}))
    _background(rec, _analyze, "recording.analyze")
    return rec


# -------------------------------------------------------------------- analyze

def grade(value: float) -> int:
    """A score the model gave, inside 0 to 10."""
    return max(0, min(value, 10))


def _average(scores: list[int]) -> float | None:
    """With one decimal, rounded as the page does (JavaScript's toFixed), so both show the same number."""
    if not scores:
        return None
    return float(Decimal(sum(scores) / len(scores)).quantize(Decimal("0.1"), ROUND_HALF_UP))


def score(d: Debrief) -> float | None:
    """The interview's score /10, the same everywhere: the average of its graded answers, with one decimal. Without a
    graded question: the model's verdict on the whole interview."""
    average = _average([grade(q.score) for q in d.questions])
    return average if average is not None or d.overall_score is None else float(d.overall_score)


def clock(seconds: float) -> str:
    """3723 -> "1:02:03"."""
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def seconds_of(text: str) -> float | None:
    """"1:02:03" or "62:03" -> 3723; None when it is not a time."""
    if not re.fullmatch(r"\d+(:\d{1,2}){1,2}", text.strip(" []")):
        return None
    total = 0
    for x in text.strip(" []").split(":"):
        total = total * 60 + int(x)
    return total


def transcript_text(rec: Recording) -> str:
    """The transcript, one line per turn, each with its time (a long turn gets a new one every minute)."""
    lines, last, since = [], None, 0.0
    for s in rec.segments:
        who = ("" if not rec.diarized else "[UNCLEAR] " if not s.speaker else "[CANDIDATE] " if s.speaker == rec.me
               else f"[INTERVIEWER {s.speaker}] ")
        if who == last and s.start - since < 60 and rec.diarized:
            lines[-1] += " " + s.text
        else:
            timed = s.end > 0  # recordings transcribed before the text-only model had times
            lines.append((f"[{clock(s.start)}] " if timed else "") + who + s.text)
            last, since = who, s.start
    return "\n".join(lines)


def delivery(rec: Recording) -> dict | None:
    """Measured from the timestamps: the candidate's share of the talking, pace and longest answer."""
    mine = [s for s in rec.segments if s.speaker and s.speaker == rec.me]
    talk = sum(s.end - s.start for s in mine)
    total = sum(s.end - s.start for s in rec.segments if s.speaker)
    if not rec.diarized or talk < 30:
        return None
    longest = start = 0.0
    speaking = False
    for s in rec.segments:
        if s.speaker == rec.me:
            start = start if speaking else s.start
            longest = max(longest, s.end - start)
        if s.speaker:
            speaking = s.speaker == rec.me
    return {"talk_share": round(talk / total, 2), "longest_answer_s": round(longest),
            "words_per_minute": round(sum(len(s.text.split()) for s in mine) / (talk / 60))}


def timeline(rec: Recording) -> list[dict]:
    """The debrief's stretches in seconds, in order, inside the recording and without overlaps (for the graph)."""
    out: list[dict] = []
    stretches = [(seconds_of(t.start), seconds_of(t.end), t) for t in (rec.debrief.timeline if rec.debrief else [])]
    for start, end, t in sorted((x for x in stretches if None not in x[:2]), key=lambda x: x[0]):
        start, end = max(start, out[-1]["end"] if out else 0), min(end, rec.duration_s)
        if end > start:
            out.append({"start": start, "end": end, "title": t.title, "score": grade(t.score), "why": t.why})
    return out


def _speakers(rec: Recording) -> str:
    return ("Speakers are labelled: [CANDIDATE] is the candidate, [INTERVIEWER …] the interviewers, [UNCLEAR] a "
            "voice that was not recognised. A label can be wrong: trust the content when it clearly disagrees."
            if rec.diarized else "The transcript has no speaker labels: tell the interviewer(s) and the candidate "
            "apart from the content (the interviewer asks, the candidate answers).")


def map_flow(recording_id: str) -> Recording:
    """Map the subjects of the conversation and what led to what (background). The debrief is left as it is."""
    rec = get(recording_id)
    if not rec.debrief or not rec.segments:
        raise ValueError("The map needs a finished debrief")
    if not _timed(rec):
        raise ValueError("This recording was transcribed without times: it can't be mapped")
    if rec.flow_status == "running":
        return rec
    rec = _update(recording_id, flow_status="running", flow_error="")
    _background(rec, _map_flow, "recording.flow")
    return rec


def _map_flow(recording_id: str) -> None:
    rec = get(recording_id)
    instructions = FLOW.format(speakers=_speakers(rec), count=max(5, min(round(rec.duration_s / 300), 20)),
                               language=language(rec))
    asked = "\n".join((f"- [{q.at.strip(' []')}] " if q.at else "- ") + q.question for q in rec.debrief.questions)
    text = f"Questions:\n{asked or '- none'}\n\nTranscript:\n{transcript_text(rec)}"
    with usage.tally() as spent:
        found = llm.structured(instructions, text, Flow, effort="medium")  # links far apart need it
    if not flow(rec.model_copy(update={"flow": found})):
        raise RecordingUnavailable("No subject could be placed in time: try again.")
    _update(recording_id, flow=found, flow_status="", flow_language=language(rec),
            spent={"flow": usage.sum_cost(spent)})


def compare_prep(recording_id: str) -> Recording:
    """Compare the debrief's questions with what was prepared, and draft the note for the next interview (background)."""
    rec = get(recording_id)
    if not rec.debrief:
        raise ValueError("The comparison needs a finished debrief")
    if rec.prep_status == "running":
        return rec
    rec = _update(recording_id, prep_status="running", prep_error="")
    _background(rec, _compare_prep, "recording.compare")
    return rec


def held_on(rec: Recording, company) -> str:
    """The day the interview took place: the step's date when it has one, else the day of the upload."""
    uploaded = rec.uploaded_at[:10]
    held = next(((n.date or "")[:10] for n in company.process.nodes if n.id == rec.step), "")
    return held if held and held <= uploaded else uploaded


def _compare_prep(recording_id: str) -> None:
    rec = get(recording_id)
    c = companies.get_company(rec.company_id)
    # what was ready by the end of that day, and before the recording was added
    items, domains = prep_check.prepared(c.id, rec.step, min(held_on(rec, c) + "T23:59:59", rec.uploaded_at))
    with usage.tally() as spent:
        check, note = prep_check.compare(rec.debrief, items, domains, language(rec))
    now = get(recording_id)
    mine = {} if now.next_note_edited else {
        "next_note": note, "next_note_at": datetime.now().isoformat(timespec="seconds")}
    _update(recording_id, prep_check=check, prep_status="", spent={"prep": usage.sum_cost(spent)}, **mine)


def save_note(recording_id: str, text: str) -> Recording:
    """The user's own version of the note for the next interview: later comparisons keep it. Empty: back to a draft at
    the next comparison."""
    get(recording_id)
    return _update(recording_id, next_note=text.strip(), next_note_edited=bool(text.strip()),
                   next_note_at=datetime.now().isoformat(timespec="seconds"))


def note_for(company_id: str, step: str) -> dict | None:
    """The note written after the interview before this one (the latest, if several recordings lead to it)."""
    c = companies.get_company(company_id)
    found = []
    for r in store.load().recordings:
        if r.company_id == company_id and r.next_note and r.step != step:
            following = prep_check.next_interview(c, r.step)
            if following and following.id == step:
                found.append(r)
    if not found:
        return None
    r = max(found, key=lambda r: r.uploaded_at)
    return {"recording_id": r.id, "from": r.step_name, "text": r.next_note, "at": r.next_note_at}


def flow(rec: Recording) -> list[dict]:
    """The map for the page: subjects in order, times in seconds, the links that hold, and for each the debrief's
    questions asked during it with their average score. Without a question: no score (None), never a made-up one."""
    topics: list[dict] = []
    for t in rec.flow.topics if rec.flow else []:
        starts = sorted({s for x in t.starts if (s := seconds_of(x)) is not None and s < rec.duration_s})
        if starts and t.number not in {x["number"] for x in topics}:
            topics.append({**t.model_dump(exclude={"starts", "trigger_at"}), "starts": starts,
                           "trigger": seconds_of(t.trigger_at), "seconds": 0, "questions": [], "score": None})
    topics.sort(key=lambda t: t["starts"][0])
    by_number = {t["number"]: t for t in topics}
    turns: list[tuple[float, dict]] = []
    for start in sorted(((s, t) for t in topics for s in t["starts"]), key=lambda x: x[0]):
        if not turns or turns[-1][1] is not start[1]:  # going on with the same subject is not a return
            turns.append(start)
    for t in topics:
        t["starts"] = [s for s, x in turns if x is t]
    for t in topics:  # a link needs its evidence: words said earlier, while the subject it names was discussed
        parent, at = by_number.get(t["came_from"]), t["trigger"]
        said_in = next((x for s, x in reversed(turns) if at is not None and s <= at), None)
        if parent is None or parent is t or said_in is not parent or at >= t["starts"][0]:
            t.update(came_from=None, link="", trigger=None)
    ends = [s for s, _ in turns[1:]] + [rec.duration_s]
    questions = rec.debrief.questions if rec.debrief else []
    at = None
    for i, q in enumerate(questions):  # they are in the order asked: one without a readable time follows the previous one
        at = seconds_of(q.at) if seconds_of(q.at) is not None else at
        if at is not None and turns:  # a few seconds of tolerance: both times come from the same line, or its neighbour
            max((x for x in turns if x[0] <= at + 5), key=lambda x: x[0], default=turns[0])[1]["questions"].append(i)
    for t in topics:
        t["seconds"] = sum(e - s for (s, x), e in zip(turns, ends, strict=True) if x is t)
        t["score"] = _average([grade(questions[i].score) for i in t["questions"]])
    return topics


def _analyze(recording_id: str) -> None:
    rec = get(recording_id)
    c = companies.get_company(rec.company_id)
    said = delivery(rec)
    measured = (f"Measured on the audio: the candidate spoke {said['talk_share']:.0%} of the talking time, at "
                f"{said['words_per_minute']} words per minute; longest answer {clock(said['longest_answer_s'])}."
                if said else "")
    instructions = ANALYSIS.format(delivery=measured, position=c.position or "the role", company=c.name,
                                   stage=rec.step_name or "unknown", speakers=_speakers(rec),
                                   capabilities=", ".join(practice.known_capabilities()),
                                   language=language(rec))
    with usage.tally() as spent:
        debrief = llm.structured(instructions, transcript_text(rec), Debrief)
        links = upcoming.link(debrief.upcoming, c.process, rec.step)
    if debrief.overall_score is not None:
        debrief.overall_score = grade(debrief.overall_score)
    if debrief.pathos:
        debrief.pathos.score = grade(debrief.pathos.score)
    for q in debrief.questions:
        q.score = grade(q.score)
    rec = rec.model_copy(update={"debrief": debrief})
    path = files.output_folder(c.name) / f"Debrief_{files.safe_name(rec.step_name or 'interview')}_{rec.uploaded_at[:10]}.md"
    path.parent.mkdir(parents=True, exist_ok=True)  # the debrief is paid for: a missing folder must not lose it
    files.archive_previous(path)
    path.write_text(markdown(c.name, rec, debrief), encoding="utf-8")
    # graded answers -> practice log (replacing those of a previous analysis of this recording)
    with practice.store.transaction() as book:
        book.attempts = [a for a in book.attempts if a.recording_id != recording_id]
    known = practice.known_capabilities()
    for q in debrief.questions:
        attempt = PracticeAttempt(
            company_id=c.id, company=c.name, exercise=q.question[:160], kind=q.kind, topic=q.topic,
            capability=practice.assign(q.capability, q.topic, q.kind, q.question, known),
            score=q.score, missed=q.missed, feedback=q.feedback, source="interview",
            recording_id=recording_id, at=rec.uploaded_at)
        with practice.store.transaction() as book:
            book.attempts.append(attempt)
    try:  # before the comparison, whose note is for the next interview
        steps_to_come = upcoming.add(rec, debrief.upcoming, links, held_on(rec, c))
    except (ValueError, KeyError) as e:  # the debrief is paid for: a process problem must not lose it
        log.warning("Interviews to come not added for %s: %s", c.name, e)
        steps_to_come = rec.upcoming_steps
    # the map comes next, unless there is already one in this language; the page never sees a gap between the two
    now = get(recording_id)
    to_map = _timed(now) and now.flow_status != "running" and (
        now.flow is None or now.flow_status == "error" or now.flow_language != language(now))
    done = _update(recording_id, debrief=debrief, debrief_file=files.relative(path), status="done",
                   upcoming_steps=steps_to_come, spent={"analysis": usage.sum_cost(spent)},
                   prep_check=None, prep_status="running", prep_error="",  # it points to this debrief's questions
                   **({"flow_status": "running", "flow_error": ""} if to_map else {}))
    if to_map:
        _background(done, _map_flow, "recording.flow")
    _background(done, _compare_prep, "recording.compare")
    total = score(debrief)
    push.notify(f"Debrief ready: {c.name}", (f"{total:.1f}/10 · " if total is not None else "")
                + f"{len(debrief.questions)} questions. Thank-you email included.",
                f"/#/debriefs/{recording_id}", tag=f"recording:{recording_id}")


def markdown(company: str, rec: Recording, d: Debrief) -> str:
    out = [f"# Debrief – {company}" + (f" · {rec.step_name}" if rec.step_name else ""), f"*{rec.uploaded_at[:10]}*", ""]
    if (total := score(d)) is not None:
        out += [f"## Score: {total:.1f}/10", ""]
    if d.overall_score is not None:
        out += [f"**Overall verdict: {d.overall_score}/10.** {d.score_reason}", ""]
    out += ["## Summary", d.summary]
    if stretches := timeline(rec):
        out += ["", "## Strength over time", "", "| Time | Topic | Score | Why |", "|---|---|---|---|"]
        out += [f"| {clock(t['start'])} - {clock(t['end'])} | {_cell(t['title'])} | {t['score']}/10 | {_cell(t['why'])} |"
                for t in stretches]
    for kind, title in (("right", "What went right"), ("wrong", "What went wrong")):
        if moments := [m for m in d.moments if m.kind == kind]:
            out += ["", f"## {title}", *[f"- **{m.at}** {m.what} {m.why}"
                                         + (f" *Say instead:* {m.say_instead}" if m.say_instead else "") for m in moments]]
    out += ["", "## About the role", d.about_the_role, "", "## Next steps", d.next_steps or "Not mentioned."]
    if d.upcoming:
        out += ["", "## Interviews to come", *[f"- **{u.name}**" + (f": {u.notes}" if u.notes else "") for u in d.upcoming]]
    out += ["", "## Questions"]
    for i, q in enumerate(d.questions, 1):
        out += ["", f"### {i}. {q.question}", (f"{q.at} · " if q.at else "")
                + f"*{q.kind} · {q.capability} · {q.topic}* — **{q.score}/10**", "",
                f"**Your answer:** {q.answer_summary}", "", f"**Feedback:** {q.feedback}"]
        for title, points in (("Went well", q.went_well), ("Went wrong", q.went_wrong), ("Missed", q.missed)):
            if points:
                out += ["", f"**{title}:**", *[f"- {p}" for p in points]]
    out += ["", "## Strengths", *[f"- {s}" for s in d.strengths], "", "## To improve",
            *[f"- {s}" for s in d.to_improve]]
    if d.to_revise:
        out += ["", "## To revise", *[f"- **{t.topic}**: {t.why} {t.how}" for t in d.to_revise]]
    if d.pathos:
        out += ["", f"## Pathos: {d.pathos.score}/10", d.pathos.impression, "", *[f"- {m}" for m in d.pathos.moments],
                "", "**To connect better:**", *[f"- {s}" for s in d.pathos.suggestions]]
    out += ["", "## Thank-you email", "", d.thank_you_email, ""]
    return "\n".join(out)


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")


def summary_for_prep(company_id: str) -> str:
    """What past interviews at this company showed, for the next prep."""
    done = [r for r in store.load().recordings if r.company_id == company_id and r.debrief]
    parts = []
    for r in sorted(done, key=lambda r: r.uploaded_at):
        d = r.debrief
        parts += [f"Interview {r.uploaded_at[:10]} ({r.step_name or 'stage unknown'}): {d.summary}",
                  "Questions asked: " + "; ".join(f"{q.question} ({q.score}/10)" for q in d.questions),
                  "To improve: " + "; ".join(d.to_improve),
                  *(["To revise: " + "; ".join(f"{t.topic} ({t.why})" for t in d.to_revise)] if d.to_revise else []),
                  *(["Asked, but not in the candidate's prep: " + "; ".join(missing)]
                    if (missing := _not_prepared(r)) else []),
                  *([f"Note for the next interview: {r.next_note}"] if r.next_note else []),
                  *(["To connect better: " + "; ".join(d.pathos.suggestions)] if d.pathos else []),
                  f"Next steps: {d.next_steps or 'unknown'}",
                  f"About the role: {d.about_the_role}", ""]
    return "\n".join(parts).strip()


def _not_prepared(rec: Recording) -> list[str]:
    """The questions that neither an item nor a subject of the prep covered."""
    check = rec.prep_check
    if not check or not rec.debrief or not (check.items or check.domains):
        return []
    return [rec.debrief.questions[m.question].question for m in check.matches if prep_check.coverage(m) == "new"]


def view(rec: Recording, company=None) -> dict:
    data = rec.model_dump(mode="json")
    speakers: dict[str, dict] = {}
    for s in rec.segments:
        if s.speaker:
            info = speakers.setdefault(s.speaker, {"speaker": s.speaker, "words": 0, "samples": []})
            info["words"] += len(s.text.split())
            if len(info["samples"]) < 3 and len(s.text) > 25:
                info["samples"].append(s.text[:200])
    data["speakers"] = list(speakers.values())
    data["segments_count"] = len(rec.segments)
    data.pop("segments")  # big; recording.transcript returns it
    data["parts_done"] = len(data.pop("parts"))
    data["timeline"] = timeline(rec)
    data["delivery"] = delivery(rec)
    data["flow"] = flow(rec)
    data["score"] = score(rec.debrief) if rec.debrief else None
    data["steps"] = steps(rec)
    data["app_language"] = profile.language()
    data["estimate_usd"].update(flow=flow_estimate(rec), prep=prep_estimate(rec))
    data["prep_check"] = prep_check.view(rec.prep_check, rec.debrief) if rec.prep_check and rec.debrief else None
    c = company or next((c for c in companies.list_companies() if c.id == rec.company_id), None)
    data["next_step"] = _next_step(rec, c)
    data["upcoming_steps"] = upcoming.view(rec, c)
    return data


def _next_step(rec: Recording, c) -> dict | None:
    node = prep_check.next_interview(c, rec.step) if c and rec.debrief else None
    return {"id": node.id, "name": node.name} if node else None


def everywhere() -> list[dict]:
    """Every application's recordings, latest interview first, each with its application and the day it took place
    (the step's date when it has one, else the day of the upload)."""
    apps = {c.id: c for c in companies.list_companies()}
    out = []
    for rec in store.load().recordings:
        c = apps.get(rec.company_id)
        if c is None:
            continue
        out.append({**view(rec, c), "company": c.name, "position": c.position, "logo_file": c.logo_file,
                    "logo_checked_at": c.logo_checked_at, "date": held_on(rec, c)})
    return sorted(out, key=lambda r: (r["date"], r["uploaded_at"]), reverse=True)


def transcript(recording_id: str) -> dict:
    rec = get(recording_id)
    return {"id": rec.id, "diarized": rec.diarized, "me": rec.me, "text": transcript_text(rec) if rec.segments else ""}

