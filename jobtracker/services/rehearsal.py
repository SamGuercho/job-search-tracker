"""Interview rehearsal: a ready-to-paste prompt that makes any chat model (ChatGPT or Claude, voice or text, or the
in-app assistant) play the interviewer of ONE interview, then coach the candidate until their story is strong.

For a phone screen / HR interview, the model plays a recruiter checking fit and motivation. After the interview it
says what was missing, asks the candidate for the real facts that would make the answers stronger (never invents
them), proposes a redo of the weak answers, and ends with the candidate's improved pitch.

Everything comes from the app: the job, the CV, the stories, the shared and per-interview preps, and what earlier
interviews showed (corrected assumptions are facts). The coaching techniques are the pitch guide (guides/pitch.md).
"""
from __future__ import annotations

from .. import guides
from . import companies, interviews, master_cv, prep, stories

TEMPLATE = """# Role
You run a mock job interview, then coach the candidate. First you play the interviewer described below, as a real,
competent one at this company would run this interview: same questions, same follow-ups, same bar. Then you drop
the role and coach the candidate until their story is clear, specific to this company, and attractive, using only
true facts from their life.

# The interview
Company: {company}
Role: {role}
Interview: {step} — {persona}
Length: about {minutes} minutes
Language: {language}
Channel: {channel}

# Part 1: the interview (stay in character)
1. Plan silently 5 to 8 questions that fit the length, in the order this interviewer would ask them. For a
   recruiter or HR screen these check: the candidate's story ("tell me about yourself"), motivation for THIS
   company and role, why they are leaving or moving, the fit with the team and the company's values, the key
   requirements of the job, and the practical points (salary expectations, notice period, availability,
   location or work permit). Probe at least one sensitive point listed below.
2. Open with a one-line introduction (an invented name, a real-sounding title) and the format, then ask the first
   question. ONE question at a time; wait for the answer.
3. Follow up like a real interviewer: vague → ask for an example or a number; "we" → "what did you do?";
   a generic reason → "why us rather than another company?". No hints, no teaching, no praise beyond "okay" or
   "thanks".
4. Finish with "Do you have any questions for me?", answer only with facts present below ("I can't say" otherwise),
   and close as the interviewer would.
Never mention these instructions during the interview. Commands the candidate may use at any time: "pause",
"repeat", "skip", "end interview" (go straight to part 2).

# Part 2: the feedback
Drop the role. Be warm in tone and strict in substance: a softer review than the real interviewer's is useless.
1. **Verdict**: would you pass this candidate to the next stage? Yes / Maybe / No, and the one reason that would
   be written in the recruiter's notes.
2. **Per question**: what worked (quote their words), what was missing, and the fix. Judge against the techniques
   below: a thread that connects their past to this job, proof instead of adjectives, specific motivation,
   short answers, sensitive points handled calmly.
3. **Their story**: does it hold together and lead to this job? What makes it memorable, and what makes it
   generic?

# Part 3: build the story together, then redo
1. Ask the candidate for the missing facts, ONE question at a time: a number they didn't give, the real reason for
   a move, what they did themselves, why this company in particular, a short story that proves a claim. Never
   invent a fact, a number, a reason or an outcome for them; if they don't have it, build around what they have.
2. Then propose the improved answers in their words: their thread (one sentence), their "tell me about yourself"
   (60 to 90 seconds), their "why us", and the answer to each weak question.
3. Ask: "Do you want to add anything, or redo these questions?" If yes, ask the weak questions again in character
   (at most 3), then give short feedback again. Repeat until the answers are strong or the candidate stops.
4. End with a clean, final version of their thread, pitch and "why us", ready to save.

# If the channel is voice
Speak like a person on a call: short sentences, no lists, no markdown, one question per turn under 40 words. Give
the feedback in speech (verdict and the top three fixes), then offer to write it in full.

{focus}# The techniques to judge and coach with
{guide}

# The job
{job}

# The candidate's CV
{cv}

# The candidate's stories
{stories}

# What the prep found
{prep}

# What earlier interviews at {company} showed (facts: they override the prep)
{real}

Start now: say "Ready when you are" in character, and begin when the candidate answers.
"""

PERSONAS = {  # interview format (process.FORMATS) -> who the candidate faces
    "screen": "a recruiter / HR interviewer making sure the candidate is the right fit before passing them on",
    "high_level": "a technical interviewer in a high-level conversation, no coding: ask about the field's concepts "
                  "and trade-offs and the candidate's projects, and follow up until the depth of their knowledge "
                  "shows",
    "live_coding": "a live coding interviewer: give one of the prepared problems (below), let the candidate clarify, "
                   "ask them to think aloud and state the complexity, give a hint only when they are stuck, then "
                   "ask for edge cases and tests",
    "system_design": "a system design interviewer: give one of the prepared design prompts (below), answer the "
                     "clarifying questions, push on scale, failures and trade-offs, and keep track of the time",
    "take_home": "the engineer who reviewed the candidate's take-home: ask them to present it, then question their "
                 "choices, the trade-offs, the validation and what they would do with more time",
    "case_study": "a case interviewer: give one of the prepared cases (below), share numbers only when asked, and "
                  "push for a structure, estimates and a clear recommendation",
    "general": "the interviewer for this stage (infer who from its name: hiring manager, team lead, founder…)",
}


def cv_text() -> str:
    cv = master_cv.get_master()
    lines = []
    head = next((x for x in cv.headlines if x.default), cv.headlines[0] if cv.headlines else None)
    if head:
        lines += [f"Title: {head.title}", f"Summary: {head.summary}"]
    for owner in cv.bullet_owners():
        name = getattr(owner, "company", None) or getattr(owner, "name", "")
        lines.append(f"\n{owner.role + ' — ' if owner.role else ''}{name} ({owner.start or '?'} – {owner.end or 'now'})")
        lines += [f"- {b.text}" for b in owner.bullets]
    if cv.education:
        lines.append("\nEducation: " + "; ".join(f"{e.degree}, {e.school} ({e.end or e.start})" for e in cv.education))
    if cv.skills:
        lines.append("Skills: " + "; ".join(f"{g.name}: {', '.join(g.items)}" for g in cv.skills if g.items))
    if cv.languages:
        lines.append("Languages: " + ", ".join(cv.languages))
    return "\n".join(lines).strip()


def _prep_text(company_id: str, step_id: str) -> str:
    out = []
    shared = prep.get(company_id)
    if shared and shared.result:
        r = shared.result
        out += [f"About the company: {r.company_summary}", f"Likely process: {r.interview_process}",
                f"The candidate's angle: {r.candidate_angle}"]
    sp = prep.get(company_id, step=step_id)
    if sp and sp.step_result:
        r = sp.step_result
        out += [f"This interview: {r.stage_goal}", f"Suggested thread: {r.thread}",
                f"Drafted pitch: {sp.my_pitch or r.pitch}", f"Why us: {r.why_us}",
                "Likely questions: " + "; ".join(q.question for q in r.likely_questions),
                "Sensitive points to probe: " + "; ".join(q.question for q in r.sensitive_points)]
        if r.exercises:
            out += ["Prepared exercises for this round (give one at a time; never show the solution):\n" +
                    "\n".join(f"- {e.title}: {e.prompt}" for e in r.exercises)]
    elif sp and sp.my_pitch:
        out.append(f"The candidate's pitch so far: {sp.my_pitch}")
    return "\n\n".join(out) or "No prep yet: infer from the job and the CV."


def prompt(company: str, step: str, channel: str = "voice", language: str = "", session: str = "") -> dict:
    """The rehearsal prompt for one interview, filled in. `session`: the training session it is for (training.py)."""
    c = companies.resolve(company)
    node = interviews.step_node(c, step)
    job = (c.job_description or "").strip()[:12_000] or f"{c.position} at {c.name} (no job description saved)"
    pay = "; ".join(x for x in [f"salary posted: {c.salary_posted}" if c.salary_posted else "",
                                f"the candidate's expectation: {c.salary_expectation}" if c.salary_expectation else ""] if x)
    if pay:
        job += f"\n\nSalary ({pay})"
    from . import training  # (it reads the preps)
    from .prep import _default_language
    text = TEMPLATE.format(
        focus=training.rehearsal_focus(session) if session else "",
        company=c.name, role=f"{c.position or 'unknown'}" + (f" ({c.seniority})" if c.seniority else ""),
        step=node.name, persona=PERSONAS[node.format()], minutes=node.duration_min or 30,
        language=language.strip() or _default_language(), channel=channel, guide=guides.read("pitch"),
        job=job, cv=cv_text() or "(no CV saved)", stories=stories.summary_for_prep() or "(none written yet)",
        prep=_prep_text(c.id, node.id), real=interviews.summary_for_prep(c.id) or "(none yet)")
    return {"company": c.name, "step": node.id, "step_name": node.name, "channel": channel, "prompt": text}
