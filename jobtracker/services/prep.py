"""Interview prep: a strong model researches the company and writes the prep pack; the app stores and shows it.

The app itself never does the heavy thinking. It builds a *brief* (fixed coaching instructions, the application,
the user's CV, and the exact JSON format to return), hands it to a strong model, then validates and saves the
answer. Two ways to get a model to do it:

- the "Prepare interview" button (prep.start): runs Codex on the server, signed in with the owner's ChatGPT
  plan (no API billing), with JOBTRACKER_PREP_MODEL at JOBTRACKER_PREP_EFFORT and web search. Premium users only
  (users.is_premium), one prep at a time, in the background: it takes minutes.
- any MCP client the user runs (Codex or Claude on their computer): prep.brief, then prep.save.

Two kinds of prep, versioned separately:
- the application's shared prep (step ""): company research, the likely process, technical exercises and story
  questions. Written once per application (again when the user asks).
- one prep per interview (a process step: phone screen, HR, hiring manager…): what this interview checks, the
  candidate's thread and pitch for this company, likely questions, sensitive points, and a flashcard deck to check
  themselves (services/flashcards.py: the readiness score). It builds on the shared prep
  (no new company research) and on what earlier interviews showed (interview notes: corrected assumptions are
  facts).

The cheap in-app assistant then uses the saved exercises and rubrics to quiz the user and grade the answers.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .. import config, guides, telemetry, users
from ..logs import log
from ..models import InterviewPrep, PrepBook, PrepResult, StepPrepResult
from ..process import FORMATS
from ..storage import UserDocument
from . import background, companies, files, interviews, master_cv, push, stories, usage

store = UserDocument("preps.json", PrepBook)
PREP_FILENAME = "Interview_Prep.md"

INSTRUCTIONS = """You are an expert interview coach and a senior engineer/hiring manager in this field.
Prepare the candidate below for their next interviews at {company}, as the best coach would.

1. Research the company with web search: its website ({website}), products, customers, business model, tech
   stack, engineering blog, recent news, and what candidates report about its interview process for this kind
   of role. Prefer primary sources. List the URLs you used in `sources`. Never invent facts: if something is
   unknown, say it is unknown or a guess. Then write what the candidate reads first: `one_liner`, what the
   company does in one plain sentence (no marketing words), and `glance`, 5 to 8 key facts as short `label` /
   `value` pairs (e.g. founded, headquarters, size, funding, product, customers, key numbers, tech stack; a value
   under 12 words, only facts the research supports). `company_summary` then gives the details.
2. Work out the likely interview process for this role (stages, format, what each stage tests) and the topics
   to revise, most likely first.
3. `domains`: before any exercise, map what the job needs. Break the job description, its requirements, what the
   company told the candidate and the research down into 3 to 7 fields of knowledge, most important first (e.g.
   for a payroll specialist: payroll legislation, then payroll software, then spreadsheets). Each: `name`,
   `priority` (must: the job can't be done without it; important; nice), `why` (the line of the job
   description, the notes or the research it comes from), and `syllabus`: the 8 to 15 concepts someone
   qualified in this field is expected to know, whatever the company (the field's own syllabus, not this
   company's needs). One concept per item, named in 1 to 4 words, never several joined with "and" or commas:
   for payroll legislation e.g. "gross to net", "employer contributions", "employee contributions", "overtime
   rules", "leave accrual", "year-end reporting", not "contributions, overtime and leave". Think about the whole
   field first: the candidate must be qualified for the role before fitting this company.
4. Map the candidate's real experience (their CV below) to the role: strengths to push, gaps to prepare.
   Never invent experience for the candidate.
5. Write {count} technical exercises (`category` "technical") the candidate is likely to face in the technical
   interviews, from easy to hard, matching the job's actual requirements (e.g. coding, SQL, system design, case
   study, depending on the role). Cover the must-have domains first (at least one exercise each, the first domain
   most), and mix the field's fundamentals with this company's specific challenges. A technical exercise has a
   correct answer. For each: why this company would ask it, the prompt as an interviewer would say it, a complete
   reference solution, a grading rubric whose points add up to 10, what a strong answer looks like, common
   mistakes, and `estimated_min`: the minutes a focused study session needs to learn the notion from this
   candidate's level and do the exercise (15 to 90; the app schedules the session in their free time).
   `competency` "" and `stories` [] for technical exercises. The rubric must let another, simpler model grade the
   candidate's answer fairly and consistently. If a practice history is given below: never repeat an exercise
   already practised, and match the difficulty to their scores (harder where they score well).
   Weigh the candidate's weak spots by risk (low scores, missed points, what to improve or revise; below, when
   there are any): the likelihood that this job's interviews need it (from what the company said, the job
   description and the domain priorities) and the impact a poor answer would have on the result. High (likely and
   harmful): new exercises on it first. Medium (unlikely but harmful, or likely but minor): at most one exercise, or
   a part of one. Low (unlikely and minor): add nothing for it. A low score or a gap to a target alone is never a
   reason to include a subject, whatever the lists below say to focus on. Weak spots never change the number of
   exercises, and never push out a must-have domain.
   Give each exercise a `capability`: the broad skill it trains, reusing exactly one of these names when one
   fits: {capabilities}. Only if none fits, use a short new name (1 to 3 words).
6. Write {stories} story questions (`category` "story", `kind` "behavioral"): the "tell me about a time…"
   questions this company's interviewers are most likely to ask for this role and seniority (from their
   values or leadership principles, what candidates report, and the job). There is no correct answer: the
   answer is a true story from the candidate's past, so NEVER write a story or a model answer for them.
   For each: `competency` (what it tests, reusing one of these names when one fits: {competencies}),
   `why`, `prompt` (the question as the interviewer would ask it), `stories`: the exact titles of the
   candidate's stories below that answer it best (best first; [] if none fits: they must write one),
   `solution`: how to answer it, not the answer: which of their experiences (stories, or CV achievements when
   no story fits) to use and why, and the beats this interviewer wants to hear, `rubric` (10 points: what this
   interviewer listens for, e.g. a clear situation, their own actions, a measurable result, the lesson, fit with
   the company's values, under two minutes), `strong_answer`: the shape of a strong answer (structure and
   signals, not a story), `common_mistakes`, `topic` (the theme, e.g. "Disagreeing with a manager"),
   `capability` "Behavioral", `difficulty`, and `estimated_min` 0 (story questions are never scheduled).
7. Suggest smart questions the candidate can ask the interviewers.
8. List in `assumptions` what this prep assumes about the interviews and that the candidate can check in them
   (the stages and their order, who runs each one, the format and length, the topics, the language, the
   tools allowed…): one short, checkable statement each, with its `basis` (a source, what candidates report, or
   "guess"). 4 to 8 of them, the ones the prep depends on most.

Facts from the candidate's real interviews (below, when there are any) override the research: never repeat an
assumption they proved wrong. What the company told the candidate about an interview to come (below, when there
is any) comes first: the exercises cover those topics first, and the process and assumptions follow it, not the
research. For `candidate_angle`, apply the guide at the end.
Write all the text in {language}, concise and concrete (keep the JSON field names and the `category`,
`difficulty`, `capability` and `competency` values in English, and story titles exactly as written). Use
Markdown inside text fields. Do not run shell commands or edit files: research and answer only. Your final
message must be the JSON object matching the given schema.
"""

STEP_INSTRUCTIONS = """You are an expert interview coach. Prepare the candidate below for ONE interview at
{company}: "{step}", a {format_label} interview. The company research and the technical exercises are already
done (the shared prep, below): don't research the company again; use web search only for what this interview
needs (who usually runs this stage at {company} or companies like it, its format, the salary range for this role
and city).

This interview's format: {guide}

1. `glance`: this interview at a glance, 3 to 5 short `label` / `value` pairs (who runs it, format, length,
   language, what they decide; a value under 12 words). Then `stage_goal`: who most likely runs this interview,
   its format and length, and what they decide at the end (what makes them pass the candidate to the next stage,
   and what makes them stop).
2. `thread`: the one-sentence through-line that connects the candidate's real past to this job (see the guide).
3. `pitch`: the candidate's answer to "Tell me about yourself" for THIS company and THIS interviewer, {pitch},
   in the first person. Only facts from the CV, the stories and the notes below; where a strong pitch needs a fact
   the candidate hasn't given (a number, a reason for a move), write [ask: …] in its place instead of inventing it.
4. `why_us`: how to answer why this company, why this role, why now: {why_us}
5. `likely_questions`: {likely}, most likely first, each with what they check and how to answer it with the
   candidate's real experience (name the CV achievement or story). Story questions already in the shared prep:
   don't repeat them.
6. `sensitive_points`: what in this candidate's profile this interviewer may see as a risk for this role (gaps,
   short stints, a career change, a missing requirement, seniority, salary expectations, notice period, location
   or work permit, the language) and how to answer each, briefly and calmly. Only real points from the CV and
   the job; {sensitive}
7. `to_find_out`: what the candidate should learn in this interview (the next stages, the team, what success
   looks like…), written as the questions to ask.
8. `assumptions`: what this prep assumes about this interview and the candidate can check in it (who runs it,
   length, format, the topics, the language…): 3 to 6 short checkable statements, each with its `basis`.
9. `domains`: the map of what the job needs, written before the exercises and flashcards. If the shared prep
   below has one, copy it (same names) and adjust the priorities to what this interview checks; otherwise build
   it: 3 to 7 fields of knowledge from the job description, its requirements, what the company told the
   candidate and the notes, most important first, each with `priority` (must, important, nice), `why` (the line
   it comes from) and `syllabus`: the 8 to 15 concepts someone qualified in the field knows, whatever the
   company, ONE concept per item in 1 to 4 words (split any item that joins several with "and" or commas: e.g.
   "contributions, overtime and leave" becomes "employer contributions", "overtime rules", "leave accrual").
10. `approach`: {approach}
11. `exercises`: {exercises} Each exercise: `category` "technical", `kind`, `difficulty`, `capability` (the
   broad skill), `topic`, `why` (why this company would give it, from the research), `prompt` (as the interviewer
   would give it), `solution` (complete and correct), `rubric` (points adding up to 10, precise enough for a
   simpler model to grade fairly), `strong_answer`, `common_mistakes`, `estimated_min` (15 to 90), `competency`
   "" and `stories` []. Never repeat the shared prep's exercises (listed below).
12. `flashcards`: {cards} flashcards the candidate uses to check themselves before this interview, built as a
   funnel: first "am I qualified for the role?", then "do I fit this company?". {mix}
   - For each domain, most important first: `layer` "foundation" cards on the field's general knowledge,
     whatever the company. One card checks ONE concept of the syllabus. Every concept of a must-have domain gets
     a card that checks the notion itself, asked plainly: "What is …?", "… vs …: what is the difference?" (when
     two concepts are often confused, contrast them in one card), "Why does … matter?". Then, for the key
     concepts, a card on how it is done or detected ("How do you detect …?", "Which metric for …?"). Most
     foundation cards are these plain notion cards, not scenarios. Then `layer` "applied" cards on the same
     domain in this company's situation (its data, scale, product and likely challenges, from the research; say
     when it is a guess): these can be short scenarios.
     Share the cards out by priority: must-have domains get most of them, nice-to-have ones only a few.
     `area` "technical" and `topic` the domain's exact name for these cards.
   - Then `layer` "applied" cards on the company (area "company": what it does, its product, customers,
     numbers, business model and vocabulary), the role (area "role": the team, what the job really is) and
     behavioral ones (area "behavioral": which of the candidate's real experiences to use, never an invented
     story), each with a short `topic` (e.g. "Company & product"), in the share given above.
   Vary the questions: not all "How do you…" or "What do you check…". Each card: `question` (short, as asked,
   about one thing), `answer` (the expected answer in 1 to 3 plain sentences, precise and correct, a definition
   before any list; spell out jargon), `key_points` (2 to 4 points a good answer must contain, so a simpler
   model can check a typed answer), `basis` (where the answer comes from: a source URL, "job description", "interview notes",
   "shared prep", "general knowledge", or "guess" for what you infer).

Facts from the candidate's real interviews (below, when there are any) override everything else: never repeat
an assumption they proved wrong. What the company told the candidate about this interview (its notes, below)
comes first: the format, likely questions, assumptions and what to find out follow it.

Weigh the candidate's weak spots by risk (low scores, missed points, what to improve or revise, weak flashcards;
below, when there are any). For each one, judge two things for THIS interview:
- likelihood: how probable it is that this interview needs it, from its format, what the company said, the job
  description and the domain priorities. Having been asked in an earlier interview here raises it only if this
  interviewer may come back to it;
- impact: how much a poor answer on it would hurt the candidate's result in this interview.
Risk combines the two. High (likely and harmful): cover it first, in the likely questions, the flashcards and the
exercises, wherever this format has them. Medium (unlikely but harmful, or likely but minor): one or two flashcards,
or one likely question. Low (unlikely and minor): add nothing for it. A low score alone is never a reason to include a
subject, whatever the lists below say to focus on or bring back. Weak spots change what fills the counts and shares
above, never the counts themselves, and never push out what this interview is most likely to check.

Apply the guide at the end. Write all the text in {language}, concise and
concrete, Markdown inside text fields (keep the JSON field names in English). Never invent experience, numbers
or reasons for the candidate. Do not run shell commands or edit files. Your final message must be the JSON
object matching the given schema.
"""


class PrepUnavailable(RuntimeError):
    pass


# -------------------------------------------------------------------- brief

def strict_schema(model=None) -> dict:
    """A model's JSON schema (default PrepResult) in the strict form structured output needs (every field
    required, no extras)."""
    def fix(node):
        if isinstance(node, dict):
            if isinstance(node.get("title"), str):  # the schema's label, not a property named "title"
                node.pop("title")
            node.pop("default", None)
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            for value in node.values():
                fix(value)
        elif isinstance(node, list):
            for value in node:
                fix(value)
        return node
    return fix((model or PrepResult).model_json_schema())


def _context(company) -> str:
    c = company
    lines = [f"Company: {c.name}", f"Position: {c.position or 'unknown'}", f"Website: {c.website or 'unknown'}",
             f"Job posting: {c.job_url or 'unknown'}", f"Location: {c.location or 'unknown'}",
             f"Seniority: {c.seniority or 'unknown'}", f"Stage reached: {c.process.stage()}"]
    if c.salary_posted or c.salary_expectation:
        lines.append(f"Salary posted: {c.salary_posted or 'unknown'}; candidate's expectation: "
                     f"{c.salary_expectation or 'not set'}")
    if not c.info.is_empty():
        lines.append(f"\nWhat the candidate learned about {c.name} (from its website):\n{c.info.as_text()}")
    if c.notes.strip():
        lines.append(f"\nCandidate's notes on this application (interviews so far, people met…):\n{c.notes.strip()}")
    steps = _interview_notes(c)
    if steps:
        lines.append(f"\nWhat the candidate noted about each interview (for the interviews to come: what {c.name} told "
                     f"them to prepare; it comes first):\n{steps}")
    if c.job_description.strip():
        lines.append(f"\nJob description:\n{c.job_description.strip()[:15_000]}")
    cv = master_cv.get_master().model_dump(mode="json", exclude_none=True)
    lines.append(f"\nCandidate's CV (JSON):\n{json.dumps(cv, ensure_ascii=False)[:20_000]}")
    from . import practice, recordings  # (they import prep)
    recorded = recordings.summary_for_prep(c.id)
    if recorded:
        lines.append(f"\nWhat happened in the candidate's interviews at {c.name} so far (from recordings; prepare the "
                     f"NEXT stage, build on what was asked and on what to improve):\n{recorded}")
    real = interviews.summary_for_prep(c.id)
    if real:
        lines.append(f"\nWhat the candidate's real interviews at {c.name} showed (facts; they override the "
                     f"research):\n{real}")
    history = practice.summary_for_prep()
    if history:
        lines.append(f"\nCandidate's practice history (all applications):\n{history}")
    bank = stories.summary_for_prep()
    lines.append("\nCandidate's stories (their story bank, for the story questions; titles are exact):\n"
                 + (bank or "- none written yet: every story question gets `stories` [] and points to CV achievements"))
    return "\n".join(lines)


def _interview_notes(company) -> str:
    """The notes written on each interview step, interviews to come first."""
    steps = [n for n in interviews.interview_steps(company) if n.notes.strip()]
    steps.sort(key=lambda n: n.state == "done")
    return "\n".join(f"- {n.name} ({'done' if n.state == 'done' else 'to come'}"
                     f"{', ' + n.date[:10] if n.date else ''}): {n.notes.strip()[:3_000]}" for n in steps)


STORY_QUESTIONS = 4  # story questions per prep, on top of the technical exercises


def brief(ref: str, exercises: int = 5, language: str = "", story_questions: int = STORY_QUESTIONS) -> dict:
    """Everything a model needs to write the prep: instructions, context and the JSON schema to return."""
    company = companies.resolve(ref)
    from . import practice  # (imports prep)
    instructions = INSTRUCTIONS.format(company=company.name, website=company.website or "find it", count=exercises,
                                       stories=story_questions,
                                       competencies=", ".join(c for c, _ in stories.COMPETENCIES),
                                       capabilities=", ".join(practice.known_capabilities()),
                                       language=language.strip() or _default_language())
    return {"company_id": company.id, "company": company.name, "step": "", "kind": "company",
            "instructions": instructions + "\n\n---\n\n" + guides.read("pitch"),
            "context": _context(company), "output_schema": strict_schema()}


def domains_text(domains) -> str:
    return "\n".join(f"- {d.name} ({d.priority}): {d.why}\n  Syllabus: {'; '.join(d.syllabus)}" for d in domains)


def _step_context(company, node) -> str:
    lines = [_context(company), "", f"The interview to prepare: {node.name} ({FORMATS[node.format()]})",
             f"Date: {node.date or 'not set'}{(' ' + node.time) if node.time else ''}, planned length "
             f"{node.duration_min} min" + (f", at {node.location}" if node.location else "")]
    if node.notes.strip():
        lines.append(f"What the candidate noted about this interview (what {company.name} told them to prepare comes "
                     f"first): {node.notes.strip()}")
    shared = get(company.id)
    if shared and shared.result:
        r = shared.result
        lines += ["", "The shared prep (already written):", f"Company: {r.company_summary}",
                  f"Likely process: {r.interview_process}", f"Candidate's angle: {r.candidate_angle}",
                  "What the job needs (the domain map):\n" + (domains_text(r.domains + _added(company.id))
                                                                or "none yet: build it"),
                  "Exercises already prepared: " + "; ".join(e.title for e in r.exercises if e.category != "story"),
                  "Story questions already prepared: " + "; ".join(e.prompt for e in r.exercises if e.category == "story")]
    else:
        lines.append("\nNo shared prep yet: research the company briefly yourself (website, products, recent news).")
    from . import card_index  # it reads the preps
    kept = card_index.for_brief(company)
    if kept:
        lines += ["", "The candidate's flashcards from earlier interview preps that match this job's domain map (or come "
                  "from this application), with what they know (learnt: they answered it right; weak: not yet; asked "
                  "in a real interview: an interviewer asked it; matches: the domains and concepts it is about). "
                  "Don't ask a learnt card again as it is (a harder or applied card on the same concept is fine). "
                  "Bring back the weak ones and those asked in a real interview, reworded to this company when it "
                  "helps. A card from another company states that company's facts: reuse its concept, never its "
                  "facts:", kept]
    return "\n".join(lines)


def _added(company_id: str) -> list:
    """Domains the user added by research (research.py), not in the shared prep's map yet."""
    from . import research  # (it imports this module)
    return research.added_domains(company_id)


def step_brief(ref: str, step: str, language: str = "") -> dict:
    """Everything a model needs to write one interview's prep."""
    company = companies.resolve(ref)
    node = interviews.step_node(company, step)
    fmt = node.format()
    instructions = STEP_INSTRUCTIONS.format(company=company.name, step=node.name, format_label=FORMATS[fmt].lower(),
                                            language=language.strip() or _default_language(), **FORMAT_PLANS[fmt])
    return {"company_id": company.id, "company": company.name, "step": node.id, "step_name": node.name,
            "kind": "step", "instructions": instructions + "\n\n---\n\n" + guides.read("pitch"),
            "context": _step_context(company, node), "output_schema": strict_schema(StepPrepResult)}


_CONVERSATION = {  # the interviews that are a conversation: the pitch and why us matter most
    "pitch": "60 to 90 seconds spoken, present-past-future, ending on why this role is the next step",
    "why_us": "the specific things to name (from the research) and the candidate's experiences or values they "
              "connect to.",
    "likely": "the 6 to 10 questions this interviewer is most likely to ask",
    "sensitive": "include salary expectations with a range to research or the range you found (with its source).",
}
_DEEP = {  # the rounds that test the work itself: a short opening, then the exercises
    "pitch": "a short 30-second version (these interviewers still open with it, briefly: what you do now and the "
             "one experience closest to this round)",
    "why_us": "2 or 3 lines only (this round tests the work, not the motivation).",
    "likely": "the 3 to 6 questions this interviewer may ask around the exercise (about the candidate's own "
              "projects, decisions and trade-offs)",
    "sensitive": "only the points this interviewer may probe (a missing skill, the level), not salary or notice.",
}
FORMAT_PLANS = {  # interview format (process.FORMATS) -> what its prep is made of
    "screen": dict(_CONVERSATION,
        guide="a recruiter or HR screen: the fit, the motivation, the logistics and the pitch, not the details "
              "of the work.",
        approach="how to run this screen in a few short points: what the recruiter checks, the order it usually "
                 "goes in, how to handle the salary question, and what to send after it.",
        exercises="none: write `[]`.",
        cards="15 to 25", mix="About half on the company and the role (what it does, for whom, its numbers, why "
              "this role exists, the pitch, why us, the sensitive points as questions), half on the domains at a "
              "high level, the questions a recruiter may check; 1 or 2 behavioral."),
    "high_level": dict(_CONVERSATION,
        guide="a high-level technical interview: a conversation that checks the candidate knows the field (the "
              "concepts, the trade-offs, their past projects), no live coding.",
        approach="how to run this conversation in a few short points: how to explain a concept (definition, why "
                 "it matters, an example from the candidate's past, the trade-off), how to talk about a past "
                 "project in depth, and what to do on a question they can't answer.",
        exercises="none: write `[]` (the flashcards are the practice here).",
        cards="50 to 70", mix="About three quarters on the domains (more foundation than applied cards: this "
              "interview checks that the candidate knows the field), the rest on the company, the role and 2 or "
              "3 behavioral."),
    "live_coding": dict(_DEEP,
        guide="a live coding round: the candidate solves problems in front of the interviewer, in a shared "
              "editor or on a platform, in the job's main language.",
        approach="how to run a live coding session, with a time plan for its length: clarify the problem and the "
                 "inputs, work an example, say a simple solution first, then improve it, think aloud, write clean "
                 "code, test with edge cases, state the time and space complexity. What interviewers grade.",
        exercises="4 to 6 problems like the ones this round gives, in the job's main language, from easy to hard, "
                  "on the job's domains (data processing, the algorithms and data structures the role needs) "
                  "rather than puzzles. `kind` \"coding\"; the `solution` is complete runnable code, with its "
                  "complexity and test cases.",
        cards="15 to 25", mix="Mostly on what this round needs: the patterns and data structures for these "
              "problems, complexity, the language's features and pitfalls, testing; a few on the domains and the "
              "company; no behavioral."),
    "system_design": dict(_DEEP,
        guide="a system design or whiteboard round: the candidate designs a system out loud, on a board, with "
              "the interviewer.",
        approach="how to run a design round, with a time plan for its length: requirements and scope, "
                 "estimates, the API and the data model, a high-level design, a deep dive on the hardest part, "
                 "the trade-offs, failures and monitoring. What interviewers grade.",
        exercises="2 or 3 design prompts built on this company's real product and scale (from the research), "
                  "each harder than the last. `kind` \"system design\"; the `solution` is a reference design, "
                  "step by step, with its trade-offs.",
        cards="20 to 30", mix="Mostly the building blocks these designs need (storage, queues, caching, "
              "consistency, scaling, serving and monitoring, and the field's own systems), as foundation then "
              "applied to the company; a few on the company's product and scale; no behavioral."),
    "take_home": dict(_DEEP,
        guide="a take-home assignment: the candidate does a task at home, then usually presents it and answers "
              "questions on it.",
        approach="how to handle the take-home: what reviewers grade, a time plan (don't overspend), the scope "
                 "to agree on, the README (assumptions, how to run, what you'd do next), tests, and how to "
                 "present it and defend the choices afterwards.",
        exercises="1 or 2 assignments like the one this company would send (from the job and the research), "
                  "each sized for a few hours. `kind` \"take-home\"; the `solution` is the plan and what a strong "
                  "submission contains, not the full code.",
        cards="10 to 15", mix="On the choices a reviewer will ask about (the methods, their trade-offs, the "
              "validation) and the company's data and product; no behavioral."),
    "case_study": dict(_DEEP,
        guide="a case study: the candidate works through a business or product problem out loud, with numbers.",
        approach="how to run a case, with a time plan for its length: restate the goal, ask the clarifying "
                 "questions, structure the problem, estimate with numbers, choose and say a recommendation with "
                 "its risks.",
        exercises="2 or 3 cases built on this company's business (from the research). `kind` \"case study\"; the "
                  "`solution` is a worked answer with the structure, the numbers and the recommendation.",
        cards="15 to 25", mix="On the frameworks and metrics these cases use and the company's business (its "
              "customers, revenue, numbers, market); a few on the domains; no behavioral."),
    "general": dict(_CONVERSATION,
        guide="a conversation with the hiring manager, the team or a founder: the work, how the candidate "
              "works, and the fit.",
        approach="how to run this conversation in a few short points: what this interviewer cares about, the "
                 "stories to have ready, and the questions that show the candidate thinks like the team.",
        exercises="none: write `[]`.",
        cards="25 to 40", mix="About two thirds on the domains, weighted by what this stage most likely checks, "
              "the rest on the company, the role and 2 or 3 behavioral."),
}


# ------------------------------------------------------------------ storage

MAX_VERSIONS = 10  # finished preps kept per application (older ones remain as archived .md files)


def versions(ref: str, step: str = "") -> list[InterviewPrep]:
    """Every version of an application's shared prep (or of one interview's prep, `step` = its step id), oldest
    first (including a running or failed latest run)."""
    company = companies.resolve(ref)
    step = _step_id(company, step)
    out = []
    for p in (p for p in store.load().preps if p.company_id == company.id and p.step == step):
        if p.status == "running" and _stale(p):
            p = _store(p.model_copy(update={"status": "error", "error": "Interrupted (the server restarted?). Try again."}))
        out.append(p)
    return sorted(out, key=lambda p: p.requested_at)


def _step_id(company, step: str) -> str:
    if not step:
        return ""
    try:
        return company.process.node(step).id
    except ValueError:
        return step  # a deleted step: its preps stay findable by id


def get(ref: str, version: str | None = None, step: str = "") -> InterviewPrep | None:
    """The latest finished prep (or the given version id); if none finished yet, the latest run."""
    all_ = versions(ref, step)
    if version:
        return next((p for p in all_ if p.id == version), None)
    done = [p for p in all_ if p.status == "done"]
    return done[-1] if done else (all_[-1] if all_ else None)


def latest_run(ref: str, step: str = "") -> InterviewPrep | None:
    """The newest run if it is newer than the shown prep and not finished (running, or failed)."""
    all_ = versions(ref, step)
    return all_[-1] if all_ and all_[-1].status != "done" else None


def _stale(prep: InterviewPrep) -> bool:
    started = datetime.fromisoformat(prep.requested_at)
    return datetime.now() - started > timedelta(minutes=config.PREP_TIMEOUT_MIN + 5)


def _store(prep: InterviewPrep) -> InterviewPrep:
    """Add a version, or replace the one with the same id (a run that finished). A finished run replaces the
    failed runs before it, and only the last MAX_VERSIONS finished preps are kept."""
    same = lambda p: p.company_id == prep.company_id and p.step == prep.step  # noqa: E731
    with store.transaction() as book:
        mine = [p for p in book.preps if same(p) and p.id != prep.id] + [prep]
        if prep.status == "done":
            mine = [p for p in mine if p.status != "error"]
        done = [p for p in mine if p.status == "done"]
        dropped = {p.id for p in done[:-MAX_VERSIONS]} if len(done) > MAX_VERSIONS else set()
        book.preps = [p for p in book.preps if not same(p)] + [p for p in mine if p.id not in dropped]
    return prep


def save(ref: str, result: dict | PrepResult, by: str, run_id: str | None = None) -> InterviewPrep:
    """Validate a prep pack against the schema and store it as the newest version. Interview_Prep.md always holds
    the newest one (the previous file goes to archive/); earlier versions stay readable in the app."""
    company = companies.resolve(ref)
    parsed = result if isinstance(result, PrepResult) else PrepResult.model_validate(result)
    if not parsed.exercises:
        raise ValueError("The prep has no exercises")
    path = files.output_folder(company.name) / PREP_FILENAME
    files.archive_previous(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown(company.name, company.position, parsed), encoding="utf-8")
    return _store(InterviewPrep(**({"id": run_id} if run_id else {}), company_id=company.id, status="done", by=by,
                                result=parsed,
                                finished_at=datetime.now().isoformat(timespec="seconds"), file=files.relative(path)))


def save_step(ref: str, step: str, result: dict | StepPrepResult, by: str, run_id: str | None = None) -> InterviewPrep:
    """Validate one interview's prep and store it as its newest version (Interview_Prep_<step>.md in the company
    folder). The user's own rehearsed pitch is kept."""
    company = companies.resolve(ref)
    node = interviews.step_node(company, step)
    parsed = result if isinstance(result, StepPrepResult) else StepPrepResult.model_validate(result)
    if not parsed.pitch.strip():
        raise ValueError("The interview prep has no pitch")
    path = files.output_folder(company.name) / f"Interview_Prep_{_slug(node.name)}.md"
    files.archive_previous(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(step_markdown(company.name, node.name, parsed), encoding="utf-8")
    before = get(company.id, step=node.id)
    saved = _store(InterviewPrep(**({"id": run_id} if run_id else {}), company_id=company.id, step=node.id,
                                 step_name=node.name, status="done", by=by, step_result=parsed,
                                 my_pitch=before.my_pitch if before else "",
                                 finished_at=datetime.now().isoformat(timespec="seconds"), file=files.relative(path)))
    from . import card_index  # it reads the preps
    card_index.warm()   # the new deck's cards embedded and grouped before it is opened
    return saved


def set_pitch(ref: str, step: str, pitch: str) -> InterviewPrep:
    """Save the user's own pitch for an interview (as rehearsed); "" goes back to the drafted one."""
    company = companies.resolve(ref)
    node = interviews.step_node(company, step)
    current = get(company.id, step=node.id)
    if current is None or current.status != "done":
        current = _store(InterviewPrep(company_id=company.id, step=node.id, step_name=node.name, status="done",
                                       by="you", finished_at=datetime.now().isoformat(timespec="seconds")))
    return _store(current.model_copy(update={"my_pitch": pitch.strip()}))


def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in name).strip("_")[:40] or "interview"


def step_markdown(company: str, step: str, r: StepPrepResult) -> str:
    def questions(items):
        out = []
        for q in items:
            out += ["", f"### {q.question}", f"*What they check:* {q.why}", "", q.how_to_answer]
        return out
    return "\n".join([f"# {step} – {company}", "", "## This interview",
                      *[f"- **{f.label}:** {f.value}" for f in r.glance], "", r.stage_goal, "", "## Your thread", r.thread,
                      "", "## Tell me about yourself", r.pitch, "", "## Why us, why this role, why now", r.why_us, "",
                      "## Likely questions", *questions(r.likely_questions), "", "## Sensitive points",
                      *questions(r.sensitive_points), "", "## To find out", *[f"- {q}" for q in r.to_find_out], "",
                      "## Assumptions to check after the interview",
                      *[f"- {a.claim} ({a.basis})" for a in r.assumptions], "",
                      *domains_md(r.domains),
                      *(["## How to run this interview", r.approach, ""] if r.approach else []),
                      *(["## Practice", *exercises_md(enumerate(r.exercises, 1)), ""] if r.exercises else []),
                      *flashcards_md(r.flashcards),
                      "## Sources", *[f"- {s}" for s in r.sources], ""])


def exercises_md(numbered) -> list[str]:
    out = []
    for i, e in numbered:
        out += ["", f"### {i}. {e.title} ({e.kind}, {e.difficulty})", f"*Why they'd ask it:* {e.why}", "",
                e.prompt, "", "<details><summary>Solution, rubric, strong answer</summary>", "", e.solution, "",
                "**Rubric (10 points)**", *[f"- {p.point} ({p.points})" for p in e.rubric], "",
                "**Strong answer:** " + e.strong_answer, "", "**Common mistakes**",
                *[f"- {m}" for m in e.common_mistakes], "", "</details>"]
    return out


def domains_md(domains) -> list[str]:
    if not domains:
        return []
    out = ["## What the job needs"]
    for d in domains:
        out += ["", f"### {d.name} ({d.priority})", d.why, "", *[f"- {x}" for x in d.syllabus]]
    return out + [""]


def flashcards_md(cards) -> list[str]:
    if not cards:
        return []
    out = ["## Flashcards"]
    for topic in dict.fromkeys(c.topic for c in cards):
        out += ["", f"### {topic}"]
        for c in (c for c in cards if c.topic == topic):
            mark = " *(foundation)*" if c.layer == "foundation" else ""
            out += ["", f"**{c.question}**{mark}", "", "<details><summary>Answer</summary>", "", c.answer, "",
                    *[f"- {k}" for k in c.key_points], "", f"*Basis: {c.basis}*", "", "</details>"]
    return out + [""]


def markdown(name: str, position: str, r: PrepResult) -> str:
    out = [f"# Interview prep – {name}" + (f" ({position})" if position else ""), "",
           *([f"*{r.one_liner}*", ""] if r.one_liner else []), *[f"- **{f.label}:** {f.value}" for f in r.glance],
           *([""] if r.glance else []), "## The company", r.company_summary, "",
           "## Likely interview process", r.interview_process, "",
           "## Focus topics", *[f"- {t}" for t in r.focus_topics], "", *domains_md(r.domains),
           "## Your angle", r.candidate_angle, "",
           "## Technical exercises"]
    numbered = list(enumerate(r.exercises, 1))
    out += exercises_md([(i, e) for i, e in numbered if e.category == "technical"])
    told = [(i, e) for i, e in numbered if e.category == "story"]
    if told:
        out += ["", "## Story questions", "", "*Answered with your own true stories (see Stories in the app).*"]
    for i, e in told:
        use = ", ".join(f"“{t}”" for t in e.stories) or "none yet: write one"
        out += ["", f"### {i}. {e.title}" + (f" ({e.competency})" if e.competency else ""),
                f"*Why they'd ask it:* {e.why}", "", e.prompt, "", f"**Your story:** {use}", "",
                "<details><summary>How to answer, what they listen for</summary>", "", e.solution, "",
                "**What they listen for (10 points)**", *[f"- {p.point} ({p.points})" for p in e.rubric], "",
                "**A strong answer:** " + e.strong_answer, "", "**Common mistakes**",
                *[f"- {m}" for m in e.common_mistakes], "", "</details>"]
    out += ["", "## Questions to ask them", *[f"- {q}" for q in r.questions_to_ask], ""]
    if r.assumptions:
        out += ["## Assumptions to check in the interviews", *[f"- {a.claim} ({a.basis})" for a in r.assumptions], ""]
    out += ["## Sources", *[f"- {s}" for s in r.sources], ""]
    return "\n".join(out)


# ------------------------------------------------------------- codex runner

def codex_status() -> dict:
    """Whether the button can work here: Codex installed and signed in."""
    try:
        done = subprocess.run([config.CODEX_BIN, "login", "status"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"available": False, "reason": f"Codex is not installed on the server ({e.__class__.__name__})."}
    text = (done.stdout + done.stderr).strip()
    if done.returncode != 0 or "not logged in" in text.lower():
        return {"available": False, "reason": "Codex is not signed in on the server: see the home-server guide."}
    return {"available": True, "reason": text.splitlines()[0] if text else "signed in"}


def auto_start(company) -> bool:
    """A technical interview was just scheduled and this application has no prep yet: start one in the background
    (premium accounts; JOBTRACKER_AUTO_PREP=0 turns it off). Never raises: the step change must not fail."""
    today = datetime.now().date().isoformat()
    scheduled = any(n.state == "planned" and n.type() == "technical" and (n.date or "")[:10] >= today
                    for n in company.process.steps)
    try:
        if not (config.AUTO_PREP and scheduled and users.is_premium()) or versions(company.id):
            return False
    except Exception:  # noqa: BLE001
        return False
    user = users.current()

    def run() -> None:
        with users.acting_as(user):
            try:
                if codex_status()["available"] and not versions(company.id):
                    start(company.id)
                    log.info("Interview prep started by itself for %s (technical interview scheduled)", company.name)
            except Exception as e:  # noqa: BLE001  (best effort: the user can still press Prepare)
                log.warning("Automatic prep for %s not started: %s", company.name, e)
    threading.Thread(target=run, daemon=True, name=f"auto-prep-{company.id}").start()
    return True


def _default_language() -> str:
    from . import profile
    return profile.prep_language()


def start(ref: str, exercises: int = 5, language: str = "", story_questions: int = STORY_QUESTIONS,
          step: str = "") -> InterviewPrep:
    """Start a prep in the background (premium users only): the shared one, or one interview's (`step`). Poll get()
    for the result."""
    if not users.is_premium():
        raise PermissionError("Interview prep is for premium accounts (JOBTRACKER_PREMIUM).")
    status = codex_status()
    if not status["available"]:
        raise PrepUnavailable(status["reason"])
    company = companies.resolve(ref)
    task = step_brief(company.id, step, language) if step else brief(company.id, exercises, language, story_questions)
    current = latest_run(company.id, task["step"])
    if current and current.status == "running":
        return current
    by = f"codex {config.PREP_MODEL} ({config.PREP_EFFORT})"
    prep = _store(InterviewPrep(company_id=company.id, status="running", by=by, step=task["step"],
                                step_name=task.get("step_name", "")))
    user = users.current()
    threading.Thread(target=_run, args=(user, company.id, prep.id, task, by), daemon=True,
                     name=f"prep-{company.id}").start()
    return prep


def _run(user: str, company_id: str, run_id: str, task: dict, by: str) -> None:
    label = f"the {task['company']} prep" + (f" ({task['step_name']})" if task.get("step_name") else "")
    with users.acting_as(user), usage.feature("prep.start"), background.codex.turn(run_id, label, user), \
            telemetry.run("prep", label, background=True, company=task["company"], step=task.get("step_name", "")):
        telemetry.set_turn(title=f"Prep: {task['company']}" + (f" · {task['step_name']}" if task.get("step_name") else ""))
        try:
            started = time.monotonic()
            result = run_codex(task)
            usage.record_plan(config.PREP_MODEL, time.monotonic() - started)
            if task["step"]:
                save_step(company_id, task["step"], result, by, run_id)
                push.notify("Interview prep ready", f"{task['company']}: {task['step_name']}: your pitch, likely "
                            f"questions and sensitive points.", f"/#/company/{company_id}/prep/{task['step']}",
                            tag=f"prep:{company_id}")
            else:
                save(company_id, result, by, run_id)
                told = sum(1 for e in result.exercises if e.category == "story")
                push.notify("Interview prep ready", f"{task['company']}: research, {len(result.exercises) - told} "
                            f"exercises and {told} story questions.", f"/#/company/{company_id}/prep",
                            tag=f"prep:{company_id}")
            log.info("Interview prep done for %s", task["company"])
            telemetry.set_turn("completed")
        except Exception as e:  # recorded on the prep, shown in the app
            log.warning("Interview prep failed for %s: %s", task["company"], e)
            telemetry.set_turn("error", error=str(e)[:500])
            push.notify("Interview prep failed", f"{task['company']}: open the application to see why and retry.",
                        f"/#/company/{company_id}/prep", tag=f"prep:{company_id}")
            _store(InterviewPrep(id=run_id, company_id=company_id, status="error", by=by, error=str(e)[:2_000],
                                 step=task["step"], step_name=task.get("step_name", ""),
                                 finished_at=datetime.now().isoformat(timespec="seconds")))


def run_codex(task: dict, on_event=None):
    """One non-interactive Codex run with web search, forced to answer in the task's schema (`task["model"]`, else
    the prep's). `on_event` gets each of Codex's JSON events as they come (its progress).

    Recorded as an `llm_call` span (provider "codex") of the current telemetry turn: its prompt, the web searches it
    made, its answer or why it failed."""
    model = task.get("model") or (StepPrepResult if task.get("kind") == "step" else PrepResult)
    seen = {"events": 0, "searches": 0}

    def count(event: dict) -> None:
        seen["events"] += 1
        item = event.get("item") or {}
        if event.get("type") == "item.completed" and item.get("type") == "web_search":
            seen["searches"] += 1
        if on_event:
            on_event(event)

    with telemetry.span("llm_call", llm_call_id=telemetry.new_id(), provider="codex", model=config.PREP_MODEL,
                        effort=config.PREP_EFFORT, purpose=model.__name__.strip("_")) as span:
        telemetry.emit("llm.input", instructions=task["instructions"], text=task["context"])
        try:
            out = _codex(task, model, count)
        finally:
            span.set(cost_usd=0.0, covered_by_plan=True, **seen)
        telemetry.emit("llm.output", output=out.model_dump(mode="json"))
        span.status = "completed"
    return out


def _codex(task: dict, model, on_event):
    with tempfile.TemporaryDirectory(prefix="prep-") as tmp:
        schema, answer, errors = Path(tmp) / "schema.json", Path(tmp) / "answer.json", Path(tmp) / "stderr.txt"
        schema.write_text(json.dumps(task["output_schema"]), encoding="utf-8")
        cmd = [config.CODEX_BIN, "--search", "exec", "--model", config.PREP_MODEL,
               "-c", f'model_reasoning_effort="{config.PREP_EFFORT}"',
               "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--color", "never", "--json",
               "--output-schema", str(schema), "--output-last-message", str(answer), "-"]
        prompt = f"{task['instructions']}\n\n---\n\n{task['context']}"
        with errors.open("w", encoding="utf-8") as err:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True,
                                    cwd=tmp, encoding="utf-8")
            failed = []
            reader = threading.Thread(target=_read_events, args=(proc, on_event, failed), daemon=True)
            reader.start()
            proc.stdin.write(prompt)
            proc.stdin.close()
            try:
                proc.wait(timeout=config.PREP_TIMEOUT_MIN * 60)
            except subprocess.TimeoutExpired as e:
                proc.kill()
                raise PrepUnavailable(f"Codex took more than {config.PREP_TIMEOUT_MIN} minutes") from e
            reader.join(timeout=10)
        if proc.returncode != 0 or not answer.exists():
            detail = (" ".join(failed) or errors.read_text(encoding="utf-8")).strip()[-1_500:]
            raise PrepUnavailable(f"Codex failed (exit {proc.returncode}): {detail}")
        text = answer.read_text(encoding="utf-8").strip()
    start_, end = text.find("{"), text.rfind("}")  # tolerate a stray code fence around the JSON
    return model.model_validate_json(text[start_:end + 1] if start_ >= 0 else text)


def _read_events(proc, on_event, failed: list) -> None:
    """Codex's JSON events, one per line: errors are kept (for the failure message), the rest go to on_event."""
    for line in proc.stdout:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") in ("error", "turn.failed"):
            failed.append(event.get("message") or (event.get("error") or {}).get("message", ""))
        if on_event:
            try:
                on_event(event)
            except Exception as e:  # noqa: BLE001  (progress is best effort: never stop the run)
                log.debug("Codex progress: %s", e)
