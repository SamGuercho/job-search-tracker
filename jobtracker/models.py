"""Data models shared by storage, services, API and CLI."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator

from .models_base import new_id, today  # noqa: E402  (re-exported)
from .process import STATUSES, Process, default_process, from_legacy  # noqa: E402, F401  (STATUSES re-exported)

# ---------------------------------------------------------------- companies

UpdateSide = Literal["me", "them"]
WorkModel = Literal["", "On-site", "Hybrid", "Remote"]
SourceType = Literal["", "Job board", "Company website", "Headhunter", "Referral / network", "Other"]
WORK_MODELS = ["On-site", "Hybrid", "Remote"]
SOURCE_TYPES = ["Job board", "Company website", "Headhunter", "Referral / network", "Other"]


class Contact(BaseModel):
    name: str = ""
    role: str = ""
    email: str = ""
    phone: str = ""
    linkedin: str = ""


class Requirement(BaseModel):
    """One requirement of a job description and the terms written in your CV that cover it."""
    term: str
    keywords: list[str] = []   # empty = nothing in your master CV covers it
    required: bool = False


class JobMatch(BaseModel):
    """The job description's requirements, kept so scoring a CV again costs nothing."""
    text_hash: str              # of the job description they were read from
    ai_used: bool = False
    version: int = 0            # how they were matched (cv_score.MATCH_VERSION): older ones are read again
    requirements: list[Requirement] = []


class MatchScore(BaseModel):
    """How well a generated CV covers the job's requirements (required ones weigh double)."""
    score: int                  # % covered by this CV
    best: int                   # % your master CV could cover (the most a tailored CV can reach)
    covered: list[Requirement] = []   # written in this CV with the job's word (or a form of it)
    reword: list[Requirement] = []    # in this CV with other words only: an ATS looking for the job's word misses it
    cut: list[Requirement] = []       # in your master CV, not in this CV (left out to fit one page)
    missing: list[Requirement] = []   # nothing in your master CV covers it
    ai_used: bool = False
    checked_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class GeneratedDocument(BaseModel):
    kind: str = "cv"
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    keywords: list[str] = []
    docx: str | None = None
    pdf: str | None = None
    match: MatchScore | None = None


NewsChannel = Literal["email", "call", "in_person", "linkedin", "other"]


class NewsReport(BaseModel):
    """How the user heard of news they entered themselves (asked after a step change)."""
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    step: str = ""               # the step they changed
    step_type: str = ""
    channel: NewsChannel
    mail: str = ""               # for "email": found (Ezri had it), missed, or "" (no mailbox connected)


class CompanyInfo(BaseModel):
    """What the user learned about the company (from its website, read with the browser extension): for interview
    prep ("why us?", questions to ask) and the application page."""
    summary: str = ""            # what they do, one or two sentences
    products: list[str] = []
    customers: str = ""          # who they sell to
    size: str = ""               # employees ("~200 people")
    funding: str = ""            # stage / last round ("Series B, $40M, 2025")
    founded: str = ""
    headquarters: str = ""
    values: list[str] = []
    tech: list[str] = []         # technologies they say they use
    news: list[str] = []         # recent news, dated when the page dates it
    sources: list[str] = []      # pages these come from
    updated_at: str | None = None

    def is_empty(self) -> bool:
        return not any(v for k, v in self.model_dump().items() if k not in ("sources", "updated_at"))

    def as_text(self) -> str:
        labels = {"summary": "What they do", "products": "Products", "customers": "Customers", "size": "Size",
                  "funding": "Funding", "founded": "Founded", "headquarters": "Headquarters", "values": "Values",
                  "tech": "Tech", "news": "Recent news"}
        lines = []
        for key, label in labels.items():
            value = getattr(self, key)
            if value:
                lines.append(f"{label}: {'; '.join(value) if isinstance(value, list) else value}")
        return "\n".join(lines)


class Company(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    position: str = ""
    status: str = "Not applied"   # derived from `process`, never set by hand
    contact: Contact = Field(default_factory=Contact)
    referee: str = ""
    location: str = ""
    address: str = ""             # optional exact address, for the map
    work_model: WorkModel = ""
    website: str = ""
    other_names: list[str] = []   # how emails may name the company too ("Zafran Security", its name in Hebrew)
    email_domains: list[str] = [] # domains its emails come from, besides its website's ("zafran-sec.com")
    news_log: list[NewsReport] = []  # how the user heard of the news they entered (email, call…)
    logo_file: str | None = None  # the company's logo in its folder (relative to the output folder), see services/logos.py
    logo_source: str = ""         # where it came from: the image URL, or "uploaded" (then never replaced automatically)
    logo_checked_at: str | None = None
    job_url: str = ""             # link to the job posting
    source_type: SourceType = ""  # where the application comes from
    source_detail: str = ""       # e.g. "LinkedIn", "Dana from TalentCo", "John (ex-colleague)"
    salary_expectation: str = ""  # what you ask for, free text ("38k ILS/month")
    salary_posted: str = ""       # range published by the company, if any
    seniority: str = ""
    qualities: list[str] = []
    notes: str = ""
    job_description: str = ""
    job_description_file: str | None = None   # saved copy in the company folder (relative to the output folder)
    job_description_saved_at: str | None = None
    keywords: list[str] = []
    job_match: JobMatch | None = None   # requirements read from job_description (see services/cv_score.py)
    cv_summary: str = ""          # tailored CV summary for this application ("" = master CV summary)
    cv_title: str = ""            # the title under your name on this application's CV ("" = its title variant's)
    cv_headline: str = ""         # the title variant pinned for this application ("" = the closest, automatically)
    cv_include: list[str] = []    # achievement ids always in this application's CVs (like pinned, for it only)
    last_update: str = Field(default_factory=today)
    last_update_by: UpdateSide = "me"
    referral_asked_at: str | None = None   # when you asked the referee ("2026-11-30T14:05:00", local time): after
                                           # REFERRAL_WAIT_H hours without applying, a push asks if they answered
    referees_tried: list[str] = []         # earlier referees who didn't answer (Today counts them)
    snooze_until: str | None = None   # Today's nudges (follow-up, no answer, still interested?) hidden until this date
    process: Process = Field(default_factory=default_process)
    documents: list[GeneratedDocument] = []
    info: CompanyInfo = Field(default_factory=CompanyInfo)  # about the company (see CompanyInfo)
    created_at: str = Field(default_factory=today)

    @model_validator(mode="before")
    @classmethod
    def _migrate_steps(cls, data):
        """Saved data from before the process graph had a flat `steps` list."""
        if isinstance(data, dict) and "process" not in data and "steps" in data:
            data = dict(data)
            data["process"] = from_legacy(data.pop("steps") or [], data.get("status", ""))
        return data

    @model_validator(mode="after")
    def _sync_status(self):
        self.status = self.process.status()
        return self

    def days_since_update(self) -> int | None:
        try:
            return (date.today() - date.fromisoformat(self.last_update)).days
        except ValueError:
            return None

    def view(self) -> dict:
        """Serialised form returned to clients, with computed fields."""
        data = self.model_dump(mode="json")
        data["days_since_update"] = self.days_since_update()
        data["stage"] = self.process.stage()
        return data


class CompanyBook(BaseModel):
    companies: list[Company] = []


# ---------------------------------------------------------------- master CV

class Variant(BaseModel):
    """Another wording of the same achievement (same facts, different keywords)."""
    id: str = Field(default_factory=new_id)
    text: str
    lead: str = ""
    keywords: list[str] = []


class BulletParts(BaseModel):
    """The facts an achievement is built from (the What / How / Result method): kept so the user can reopen
    them, change one and rewrite the bullet; drafts treat them as true facts."""
    what: str = ""     # what was done: action verb + the thing ("Redesigned the mobile checkout flow")
    how: str = ""      # how: methods, tools, scale ("interviewing 12 customers, A/B testing 4 layouts")
    result: str = ""   # measurable result or the goal it served ("cut cart abandonment by 18%")

    def filled(self) -> bool:
        return bool(self.what.strip() or self.how.strip() or self.result.strip())

    def as_text(self) -> str:
        return "; ".join(f"{k}: {v.strip()}" for k, v in (("what", self.what), ("how", self.how),
                                                          ("result", self.result)) if v.strip())


class Bullet(BaseModel):
    """One achievement. `text`/`lead`/`keywords` are its main wording; `variants`
    are alternative wordings. A CV uses at most one wording per achievement."""
    id: str = Field(default_factory=new_id)
    text: str
    lead: str = ""         # optional bold label before the text, e.g. "Copilot:"
    group: str = ""        # optional project/sub-heading inside the experience
    keywords: list[str] = []
    pinned: bool = False   # always included, never removed to fit the page
    priority: int = 0      # higher = kept longer when trimming to one page
    variants: list[Variant] = []
    parts: BulletParts | None = None  # What / How / Result facts, when the user built it that way

    def wordings(self) -> list[Bullet | Variant]:
        return [self, *self.variants]


class Experience(BaseModel):
    id: str = Field(default_factory=new_id)
    company: str
    role: str = ""
    location: str = ""
    start: str = ""
    end: str = ""
    bullets: list[Bullet] = []


class Project(BaseModel):
    """Important work done outside a company (personal, academic, freelance, open source): an experience
    without an employer. Its bullets are achievements like an experience's (keywords, wordings, pinned)."""
    id: str = Field(default_factory=new_id)
    name: str
    role: str = ""         # optional role or context, e.g. "Master's thesis", "Open-source maintainer"
    link: str = ""         # optional URL (repository, demo, paper)
    start: str = ""
    end: str = ""
    bullets: list[Bullet] = []


class Education(BaseModel):
    id: str = Field(default_factory=new_id)
    school: str
    degree: str = ""
    location: str = ""
    start: str = ""
    end: str = ""
    details: str = ""            # one item per line (thesis, GPA, honours…): each printed on its own line
    details_inline: bool = False  # True: printed on the header line instead, "Degree, School • details   dates"

    def detail_lines(self) -> list[str]:
        return [line.strip() for line in self.details.splitlines() if line.strip()]


class SkillGroup(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    items: list[str] = []


class WeeklyGoals(BaseModel):
    applications: int = 0        # applications sent per week (0 = no goal)
    practice_answers: int = 0    # practice answers per week


WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")   # in the order of Python's weekday()


def _minutes(hhmm: str) -> int:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", hhmm.strip())
    minutes = int(m[1]) * 60 + int(m[2]) if m and int(m[2]) < 60 else -1
    if not 0 <= minutes <= 24 * 60:
        raise ValueError(f"{hhmm!r} is not a time: use HH:MM, up to 24:00.")
    return minutes


def _free_ranges(ranges: list[str]) -> list[str]:
    """Ranges sorted and merged, kept to quarter hours ("19:10-22:00" -> "19:15-22:00")."""
    spans = []
    for r in ranges:
        start, dash, end = r.partition("-")
        if not dash:
            raise ValueError(f"{r!r} is not a range: use HH:MM-HH:MM.")
        a, b = -(-_minutes(start) // 15) * 15, _minutes(end) // 15 * 15
        if _minutes(end) <= _minutes(start):
            raise ValueError(f"{r!r} ends before it starts: split a range that passes midnight between two days.")
        if b > a:
            spans.append((a, b))
    out: list[list[int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [f"{a // 60:02d}:{a % 60:02d}-{b // 60:02d}:{b % 60:02d}" for a, b in out]


class StudyHours(BaseModel):
    """When study sessions can be planned (services/learning.py): the free hours of each day of the week, local time.
    Any other hour is never proposed."""
    free: dict[str, list[str]] = {}   # "mon".."sun" -> ["07:00-08:30", "19:00-22:00"] (a day left out: not free)
    max_per_day_min: int = 90         # at most this much study a day

    @model_validator(mode="before")
    @classmethod
    def _from_work_and_weekend_hours(cls, data):
        """Before the hours were per day: working hours, one range on work days and one on weekend days."""
        if not isinstance(data, dict) or "free" in data or not ({"study_start", "weekend_free"} & data.keys()):
            return data
        def span(start, end):
            return [f"{start}-{end}"] if start and end and end > start else []
        week = {}
        for n, day in enumerate(WEEK):
            if n in data.get("weekend_days", [4, 5]):
                week[day] = (span(data.get("weekend_start", "10:00"), data.get("weekend_end", "14:00"))
                             if data.get("weekend_free") else [])
                continue
            start, end = data.get("study_start", ""), data.get("study_end", "")
            work = data.get("work_start", ""), data.get("work_end", "")
            if start and work[0] and work[1] > work[0] and start < work[1] and end > work[0]:   # work is cut out
                week[day] = span(start, work[0]) + span(work[1], end)
            else:
                week[day] = span(start, end)
        return {**data, "free": week}

    @field_validator("free")
    @classmethod
    def _tidy(cls, free):
        unknown = free.keys() - set(WEEK)
        if unknown:
            raise ValueError(f"Unknown day {sorted(unknown)[0]!r}: use {', '.join(WEEK)}.")
        return {day: _free_ranges(free[day]) for day in WEEK if day in free}


class UserProfile(BaseModel):
    """Settings about the person (services/profile.py); name and LinkedIn stay on the master CV profile."""
    preferred_name: str = ""     # how Today greets you ("" = the first word of your name)
    # What you're looking for: jobs outside it get a warning (rules.fit)
    target_roles: list[str] = []     # "Data Scientist", "AI Engineer"
    seniority: str = ""              # "Senior", "Staff"… (for the assistant: not a filter)
    locations: list[str] = []        # cities / areas you'd work in ("Tel Aviv", "Herzliya")
    work_models: list[WorkModel] = []  # On-site / Hybrid / Remote you accept ([] = any)
    max_commute_min: int | None = None
    # Practical
    salary_expectation: str = ""     # default for new applications ("38k ILS/month")
    notice_period: str = ""          # "1 month", "immediately"
    available_from: str = ""         # earliest start date (YYYY-MM-DD)
    language: str = "English"        # what the AI writes to the user in, whatever language its material is in
    interview_language: str = ""     # default language of interview preps and rehearsals ("" = `language`)
    goals: WeeklyGoals = Field(default_factory=WeeklyGoals)
    study: StudyHours = Field(default_factory=StudyHours)

    @model_validator(mode="before")
    @classmethod
    def _before_language(cls, data):
        """Saved before `language` existed: "English" was only the preps' default, so they now follow `language`."""
        if isinstance(data, dict) and "language" not in data and data.get("interview_language") == "English":
            data = {**data, "interview_language": ""}
        return data


# ----------------------------------------------------------------- LinkedIn
# From LinkedIn's own data export (services/linkedin.py): your 1st-degree connections and your profile.

class LinkedInContact(BaseModel):
    first_name: str = ""
    last_name: str = ""
    url: str = ""
    email: str = ""           # usually empty: people choose whether to share it
    company: str = ""         # where they worked when you downloaded the export
    position: str = ""
    connected_on: str = ""    # YYYY-MM-DD

    @property
    def name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class LinkedInPosition(BaseModel):
    company: str
    title: str = ""
    description: str = ""
    location: str = ""
    start: str = ""           # YYYY-MM or YYYY
    end: str = ""             # "" = current


class LinkedInEducation(BaseModel):
    school: str
    degree: str = ""
    start: str = ""
    end: str = ""


class LinkedInProfile(BaseModel):
    headline: str = ""
    summary: str = ""
    positions: list[LinkedInPosition] = []
    education: list[LinkedInEducation] = []
    skills: list[str] = []


class LinkedInBook(BaseModel):
    contacts: list[LinkedInContact] = []
    contacts_imported_at: str | None = None
    profile: LinkedInProfile | None = None
    profile_imported_at: str | None = None


class Profile(BaseModel):
    name: str = ""          # the CV header: always "first_name last_name" once either is set
    first_name: str = ""
    last_name: str = ""     # first and last name name the CV files (services/cv_builder.cv_file_stem)
    title: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""        # printed after LinkedIn on the CV
    website: str = ""       # personal website
    summary: str = ""

    @model_validator(mode="after")
    def _split_name(self):
        """A header from before first/last name: its first word is the first name, the rest the last name."""
        if not (self.first_name or self.last_name) and self.name.split():
            first, *rest = self.name.split()
            self.first_name, self.last_name = first, " ".join(rest)
        if self.first_name or self.last_name:
            self.name = " ".join(f"{self.first_name} {self.last_name}".split())
        return self


# Terms that mean the same thing. A job description saying any of them selects
# bullets that contain any other. Editable per user (Master CV page).
DEFAULT_SYNONYMS = [
    ["LLM", "Large Language Model", "GenAI", "Generative AI"],
    ["RAG", "Retrieval-Augmented Generation", "Retrieval Augmented Generation"],
    ["NLP", "Natural Language Processing"],
    ["Machine Learning", "ML"],
    ["Deep Learning", "DL", "Neural Network"],
    ["Agents", "AI Agents", "Agentic", "Agentic Workflows", "Multi-Agent"],
    ["LLM Evaluation", "LLM-as-a-Judge", "Evals"],
    ["CI/CD", "Continuous Integration", "GitLab CI", "GitHub Actions"],
    ["Vector Stores", "Vector Database", "Vector DB", "Pinecone", "Azure AI Search"],
    ["Prompt Engineering", "Prompting"],
    ["Fine-Tuning", "LLM Fine-Tuning", "Finetuning"],
    ["NER", "Named Entity Recognition", "Entity Extraction"],
    ["Time Series", "Forecasting"],
    ["Observability", "Monitoring", "OpenTelemetry"],
    ["Cybersecurity", "Cyber Security", "Information Security", "InfoSec", "Security"],
    ["PAM", "Privileged Access Management"],
    ["Leadership", "Led", "Managed teams", "Team Lead"],
    ["Production", "Productionized", "Shipped to production", "Deployed"],
    ["Python", "Python3"],
    ["Kubernetes", "K8s"],
]


class Headline(BaseModel):
    """A title variant: the title under your name and its summary (see services/headlines.py)."""
    id: str = Field(default_factory=new_id)
    title: str
    summary: str = ""
    keywords: list[str] = []   # optional hint words: a job mentioning them points to this variant
    default: bool = False      # used when no variant fits a job better


# The CV's sections below the header (name, title, contacts), in their default order. Templates render them in
# the master CV's `sections` order; a section with nothing in it is skipped.
CV_SECTIONS = {"summary": "Summary", "skills": "Skills", "experience": "Professional Experience",
               "projects": "Projects", "education": "Education", "languages": "Languages"}
DEFAULT_SECTIONS = list(CV_SECTIONS)


def normalize_sections(sections: list[str]) -> list[str]:
    """Known sections once each, in the given order; a missing one goes back right after the section that
    precedes it by default (so a section added later, like projects, lands under experience)."""
    out = list(dict.fromkeys(s for s in sections if s in CV_SECTIONS))
    for i, s in enumerate(DEFAULT_SECTIONS):
        if s not in out:
            before = next((b for b in reversed(DEFAULT_SECTIONS[:i]) if b in out), None)
            out.insert(out.index(before) + 1 if before else 0, s)
    return out


class MasterCV(BaseModel):
    profile: Profile = Field(default_factory=Profile)
    headlines: list[Headline] = []   # title variants; profile.title/summary mirror the default one
    experiences: list[Experience] = []
    projects: list[Project] = []     # work outside a company: personal, academic, freelance, open source
    sections: list[str] = Field(default_factory=lambda: list(DEFAULT_SECTIONS))  # order on the CV page
    font: str = "STIX Two Text"      # the CVs' font (cv_templates/fonts.py: only installed ones can be chosen)
    education: list[Education] = []
    skills: list[SkillGroup] = []
    languages: list[str] = []   # e.g. "French (Native)"
    synonyms: list[list[str]] = Field(default_factory=lambda: [list(g) for g in DEFAULT_SYNONYMS])
    extra_keywords: list[str] = []  # keywords you track that no bullet uses yet

    @model_validator(mode="after")
    def _first_headline(self):
        """CVs from before title variants: their title and summary become the first (default) variant."""
        if not self.headlines and (self.profile.title or self.profile.summary):
            # a fixed id: the same variant on every read, even before anything saves it
            self.headlines = [Headline(id="main", title=self.profile.title or "Title", summary=self.profile.summary,
                                       default=True)]
        return self

    @field_validator("sections")
    @classmethod
    def _known_sections(cls, v: list[str]) -> list[str]:
        return normalize_sections(v)

    def bullet_owners(self) -> list[Experience | Project]:
        """Everything that holds achievements: experiences, then projects."""
        return [*self.experiences, *self.projects]


# --------------------------------------------------------------------- chats

ToolStatus = Literal["done", "error", "pending", "approved", "rejected"]


class ToolEvent(BaseModel):
    id: str = Field(default_factory=new_id)
    action: str
    args: dict = {}
    status: ToolStatus = "done"
    result: object = None   # kept only when small (for links in the UI)
    error: str = ""
    turn_id: str = ""       # telemetry: the turn that requested it (links an approval to its request)


class Feedback(BaseModel):
    """The user's 👍/👎 on a reply; reasons are ids of telemetry.flags.USER_REASONS."""
    rating: Literal["up", "down"]
    reasons: list[str] = []
    comment: str = ""
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "tool", "notice"]   # notice: shown to the user, never sent to a model
    text: str = ""
    tool: ToolEvent | None = None
    cost_usd: float | None = None   # assistant replies: what the AI calls behind it cost
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    turn_id: str = ""               # the last reply of a turn: its telemetry turn (what 👍/👎 points at)
    feedback: Feedback | None = None
    job: str = ""                   # notice: the background job (research.py) that posted it (the model reads it too)


COMPACT_AT_TOKENS = 60_000    # what one AI call reads: tools and instructions (~20k) + the conversation
COMPACT_AT_MESSAGES = 120     # messages and tool events since the last compaction (when no token count is known)


class Chat(BaseModel):
    id: str = Field(default_factory=new_id)
    title: str = "New chat"
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    previous_response_id: str | None = None   # OpenAI keeps the conversation state server-side
    provider: Literal["openai", "claude"] = "openai"   # "claude" once OpenAI failed (quota, billing…): stays on Claude
    title_locked: bool = False                 # renamed by the user: no automatic titles
    archived: bool = False                     # hidden from the main list (still searchable, can be reopened)
    messages: list[ChatMessage] = []
    # Compacting (services/assistant.py): the model continues from `summary` and the messages from `history_from`
    # on; the older messages stay here for the user to read. context_tokens: the last AI call's input size.
    summary: str = ""
    history_from: int = 0
    context_tokens: int = 0
    turn_count: int = 0   # telemetry: turns so far (a user message or an approval each); the next turn's index
    flows: list[str] = []  # the activities under way (services/playbooks.py): their playbooks go with each message

    @computed_field
    @property
    def compact_suggested(self) -> bool:
        """Long enough that each message re-sends a lot: the chat suggests compacting it."""
        return self.context_tokens >= COMPACT_AT_TOKENS or len(self.messages) - self.history_from >= COMPACT_AT_MESSAGES


class ChatBook(BaseModel):
    chats: list[Chat] = []


# ------------------------------------------------------------ interview prep
# Written by a strong model (Codex on the server, or any MCP client via prep.save), stored per user in
# preps.json, one per application. The PrepResult part is exactly what the model must return (strict schema:
# no defaults, every field required), so it can be validated before it is saved.

class RubricPoint(BaseModel):
    point: str           # what a good answer must contain
    points: int          # weight; an exercise's points add up to 10


class Exercise(BaseModel):
    title: str
    # technical: has a correct answer (reference solution, learn/check sessions). story: a "tell me about a time…"
    # question answered with one of the user's true stories (stories.json): no model answer, never scheduled.
    category: Literal["technical", "story"] = "technical"
    kind: str            # coding, SQL, system design, case study, behavioral…
    difficulty: Literal["easy", "medium", "hard"]
    capability: str = ""  # the broad skill it trains ("SQL", "Statistics"…), for progress over time ("" = older preps)
    topic: str           # the precise subject ("window functions")
    why: str             # why this company would ask it (from the research)
    prompt: str          # the exercise as the interviewer would give it
    solution: str        # reference solution
    rubric: list[RubricPoint]
    strong_answer: str   # what a strong answer looks like, in a few lines
    common_mistakes: list[str]
    estimated_min: int = 0  # minutes a focused session needs to learn the notion and do the exercise (0 = older preps)
    competency: str = ""    # story questions: what it tests ("Conflict", "Failure"…)
    stories: list[str] = []  # story questions: titles of the user's stories that answer it ([] = none fits yet)

    @model_validator(mode="before")
    @classmethod
    def _older_behavioral_is_story(cls, data):
        """Preps written before the split: a behavioral exercise is a story question."""
        if isinstance(data, dict) and "category" not in data and \
                str(data.get("kind", "")).lower().startswith(("behav", "story")):
            data = {**data, "category": "story"}
        return data


class Assumption(BaseModel):
    claim: str           # one checkable statement about the interviews ("The first call is 30 min with a recruiter")
    basis: str           # where it comes from: a source, what candidates report, or "guess"


class Fact(BaseModel):
    """A key fact shown at a glance: a short label and a short value ("Customers" → "Airlines: Delta, Azul…")."""
    label: str
    value: str


class Domain(BaseModel):
    """A field of knowledge the job needs ("Time series forecasting", "SQL"), with the syllabus someone qualified in
    it knows whatever the company: the map the exercises and flashcards are written from, most important first."""
    name: str
    priority: Literal["must", "important", "nice"]
    why: str                    # the line of the job description, the notes or the research it comes from
    syllabus: list[str]         # the field's own subtopics (stationarity, walk-forward validation…), not the company's


class PrepResult(BaseModel):
    one_liner: str = ""         # what the company does, in one sentence ("" = older preps)
    glance: list[Fact] = []     # the key facts about the company, read first ([] = older preps)
    company_summary: str        # what the company does, products, customers, tech, recent news (markdown)
    interview_process: str      # likely stages and format, and what each one tests (markdown)
    focus_topics: list[str]     # what to revise, most likely first
    candidate_angle: str        # how the user's experience maps to the role: strengths to push, gaps to prepare
    domains: list[Domain] = []  # what the job needs, before the exercises ([] = older preps)
    exercises: list[Exercise]
    questions_to_ask: list[str]
    sources: list[str]          # URLs the research used
    assumptions: list[Assumption] = []  # what the prep assumes about the process, checked after each interview


class LikelyQuestion(BaseModel):
    question: str        # as this interviewer would ask it
    why: str             # what they check with it
    how_to_answer: str   # the beats, and which of the candidate's real experiences to use (never invented)


FlashcardArea = Literal["company", "role", "technical", "behavioral"]


class Flashcard(BaseModel):
    """A question the candidate should be able to answer before the interview, with the expected answer. A deck
    checks what they know about the company and its product, the role and team, the notions the job needs, and
    their own stories: the readiness score of a high-level (non live-coding) interview."""
    area: FlashcardArea         # company (product, customers, numbers), role (team, scope), technical, behavioral
    # foundation: the field's general knowledge, whatever the company ("am I qualified?"); applied: the field in this
    # company's situation, and the company, role and behavioral cards ("do I fit?")
    layer: Literal["foundation", "applied"] = "applied"
    topic: str                  # deck tab: the domain's name for technical cards, else a short theme
    question: str
    answer: str                 # the expected answer, 2 to 4 sentences (markdown)
    key_points: list[str]       # what a good answer must contain (to check a typed answer against)
    basis: str                  # where the answer comes from: a source, the job description, interview notes, "guess"


class StepPrepResult(BaseModel):
    """The prep of ONE interview (a process step): a phone screen, an HR interview, a manager interview… The company
    research and the technical exercises stay in the application's shared prep."""
    glance: list[Fact] = []     # this interview at a glance: who, format, length, language, what they decide
    stage_goal: str             # who runs it, the format, what they decide at the end (markdown)
    thread: str                 # the one-sentence through-line of the candidate's story for this company
    pitch: str                  # "Tell me about yourself", 60-90 s, present-past-future, CV facts only (markdown)
    why_us: str                 # how to answer why this company / role / now, from the research and the CV (markdown)
    likely_questions: list[LikelyQuestion]
    sensitive_points: list[LikelyQuestion]  # gaps, short stints, career change, salary, notice, visa… and how to answer
    to_find_out: list[str]      # what the candidate should learn in this interview (and questions to ask)
    assumptions: list[Assumption]  # what this prep assumes about this interview, to check after it
    sources: list[str]
    domains: list[Domain] = []        # what the job needs (from the shared prep's map), written before the deck
    approach: str = ""                # how to run this format (method, time plan, what they grade) (markdown)
    exercises: list[Exercise] = []    # practice for this format: coding problems, design prompts, cases… ([] = none)
    flashcards: list[Flashcard] = []  # self-check deck for this interview ([] = older preps)


PrepStatus = Literal["running", "done", "error"]


class InterviewPrep(BaseModel):
    id: str = Field(default_factory=new_id)
    company_id: str
    status: PrepStatus = "running"
    requested_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str | None = None
    by: str = ""                # who wrote it: "codex gpt-6.2-astra (high)", or the MCP client
    error: str = ""
    result: PrepResult | None = None
    file: str | None = None     # Interview_Prep.md in the company folder (relative to the output folder)
    step: str = ""              # "" = the application's shared prep; else the process step (interview) it prepares
    step_name: str = ""
    step_result: StepPrepResult | None = None
    my_pitch: str = ""          # the user's own pitch for this interview, as rehearsed (overrides the drafted one)


class PrepBook(BaseModel):
    preps: list[InterviewPrep] = []   # every version, oldest first; the latest done one is shown


class ResearchResult(BaseModel):
    """A field of knowledge the user found they need for one company (a concept that came up in a rehearsal or a
    talk), researched by a strong model: what it is, where it fits in the company, the field as a new domain of the
    job's map, assumptions to check, and flashcards for the user to approve. Field order is the order of thought."""
    field_summary: str          # what the field is, in plain words (markdown)
    fit: str                    # where it likely fits in the company's product and work, and how sure (markdown)
    domain: Domain
    assumptions: list[Assumption]
    flashcards: list[Flashcard]
    sources: list[str]


CardDecision = Literal["pending", "approved", "rejected"]
ResearchStatus = Literal["queued", "running", "done", "error"]


class ResearchCard(BaseModel):
    card: Flashcard
    decision: CardDecision = "pending"
    edited: bool = False        # the user changed the question or the answer


class DomainResearch(BaseModel):
    """One research job (services/research.py): queued, running in the background, then its proposal to review.
    Approved cards join the interview's deck; the domain joins the application's domain map once added."""
    id: str = Field(default_factory=new_id)
    company_id: str
    step: str = ""              # the interview whose deck gets the approved cards ("" = none yet)
    step_name: str = ""
    topic: str                  # what to research, as the user put it ("reinforcement learning")
    context: str = ""           # what made them ask: an excerpt of a talk, a rehearsal, a chat
    chat_id: str = ""           # the conversation that started it: told when it ends
    status: ResearchStatus = "queued"
    progress: dict = {}         # stage, searches, recent steps (background.Progress)
    requested_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    started_at: str | None = None
    finished_at: str | None = None
    by: str = ""
    error: str = ""
    field_summary: str = ""
    fit: str = ""
    domain: Domain | None = None
    assumptions: list[Assumption] = []
    sources: list[str] = []
    cards: list[ResearchCard] = []
    domain_added: bool = False  # in the application's domain map (the next preps build on it)
    dismissed: bool = False     # the user set the whole proposal aside
    turn_id: str = ""           # its telemetry run (rejected cards are 👎 on it)


class ResearchBook(BaseModel):
    jobs: list[DomainResearch] = []


# What the user practised: one attempt = one answer to one exercise, graded with its rubric (by the assistant).
class PracticeAttempt(BaseModel):
    id: str = Field(default_factory=new_id)
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    company_id: str = ""
    company: str = ""
    exercise: str               # exercise title
    kind: str = ""
    capability: str = ""        # broad skill, see services/practice.py CAPABILITIES
    topic: str = ""
    difficulty: str = ""
    score: int                  # out of 10
    missed: list[str] = []      # rubric points the answer missed
    feedback: str = ""
    source: Literal["practice", "interview"] = "practice"  # interview: graded from a real interview's recording
    recording_id: str = ""
    story_id: str = ""          # the story the user told (story questions)


class PracticeBook(BaseModel):
    attempts: list[PracticeAttempt] = []
    targets: dict[str, int] = {}   # capability -> target score /10 the user aims for


# ------------------------------------------------------------------- stories
# The story bank: the user's true stories for "tell me about a time…" questions, written once in the STAR shape
# and reused in every prep, practice and mock interview (services/stories.py). Only the user's own facts.

class Story(BaseModel):
    id: str = Field(default_factory=new_id)
    title: str                   # short name the user recognises: "Elasticsearch migration at Cybersixgill"
    situation: str = ""          # the context, in one or two sentences
    task: str = ""               # what was at stake, the user's responsibility
    action: str = ""             # what the user did themselves ("I…")
    result: str = ""             # the outcome, with numbers when possible
    lesson: str = ""             # what they learned, or would do differently
    competencies: list[str] = []  # the questions it answers: "Conflict", "Failure", "Leadership"…
    achievements: list[str] = []  # master CV achievement (bullet) ids it is the story of
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class StoryBook(BaseModel):
    stories: list[Story] = []


# ---------------------------------------------------------------------- mail
# The user's mailbox, read (Gmail or Outlook, read-only) for news about their applications (services/mail.py): each email
# about a tracked application becomes a proposed update the user applies or dismisses.

MailKind = Literal["application_received", "referred", "rejection", "interview_invite", "next_step", "offer",
                   "recruiter_message", "other", "unrelated"]


class MailAccount(BaseModel):
    id: str = Field(default_factory=new_id)
    provider: Literal["gmail", "outlook"] = "gmail"   # which mailbox (Outlook: personal Microsoft accounts)
    email: str = ""
    refresh_token: str = ""      # the provider's long-lived token (read-only mail access); "" = not connected
    connected_at: str | None = None
    last_check: str | None = None
    last_error: str = ""
    checked_until: int = 0       # epoch seconds: mail received before this was already looked at


class MailEvent(BaseModel):
    id: str = Field(default_factory=new_id)
    message_id: str              # the mailbox's id (Gmail's, or Outlook's immutable id)
    received_at: str = ""        # "YYYY-MM-DDTHH:MM:SS" local time
    sender: str = ""
    subject: str = ""
    company_id: str = ""
    company: str = ""
    kind: MailKind = "other"
    summary: str = ""            # one line: what the email says
    step_name: str = ""          # interview invites: the step it is ("Technical interview")
    person: str = ""             # referrals: who referred the user
    date: str = ""               # "YYYY-MM-DD" of the interview, when the email gives it
    time: str = ""               # "HH:MM", the user's local time
    duration_min: int = 0
    location: str = ""           # address or video link
    found_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    status: Literal["proposed", "applied", "dismissed"] = "proposed"
    done_at: str | None = None
    result: str = ""             # what applying it changed


class MailBook(BaseModel):
    accounts: list[MailAccount] = []   # the connected mailboxes (a Gmail, an Outlook, or both)
    events: list[MailEvent] = []
    seen: list[str] = []         # email ids already looked at (the newest few thousand)
    # what each looked-at email became: skipped (names no application), unrelated / other (the model's answer),
    # proposed, or fixed (a miss the user repaired); to tell why an email was missed
    outcomes: dict[str, str] = {}

    @model_validator(mode="before")
    @classmethod
    def _one_mailbox_before(cls, data):
        """mail.json from when one mailbox was the most: {"account": {...}} becomes {"accounts": [...]}."""
        if isinstance(data, dict) and "account" in data:
            data = dict(data)
            old = data.pop("account") or {}
            if not data.get("accounts") and isinstance(old, dict) and old.get("refresh_token"):
                data["accounts"] = [old]
        return data

    def connected(self) -> list[MailAccount]:
        return [a for a in self.accounts if a.refresh_token]


# ------------------------------------------------------------------ learning
# Courses: a topic to learn for an application, as a teach session then spaced checks (services/learning.py).

class StudySession(BaseModel):
    id: str = Field(default_factory=new_id)
    kind: Literal["teach", "check"]
    number: int = 0              # check 1, 2 or 3 (0 for the teach)
    start: str | None = None     # "YYYY-MM-DDTHH:MM" local time (None = not placed: no free slot)
    duration_min: int = 15
    state: Literal["planned", "done", "skipped"] = "planned"
    score: int | None = None     # /10, from the graded answer
    missed: list[str] = []       # rubric points that got nothing: the next check must cover them
    done_at: str | None = None
    attempt_id: str = ""         # the practice attempt that completed it
    moved: int = 0               # times it was moved (missed, or by the user)


CourseState = Literal["proposed", "suggested", "scheduled", "done", "dropped"]


class Course(BaseModel):
    id: str = Field(default_factory=new_id)
    company_id: str = ""
    company: str = ""
    topic: str
    capability: str = ""
    exercise: str = ""           # prep exercise title the teach session uses ("" = none)
    estimated_min: int = 45      # the teach session
    due: str | None = None       # the interview it prepares for, "YYYY-MM-DDTHH:MM" (or a date)
    due_step: str = ""
    # proposed: slots offered, not accepted yet · suggested: a new notion seen in practice, checks offered ·
    # scheduled: accepted · done: cycle finished · dropped
    state: CourseState = "proposed"
    reason: str = ""             # "prep", "new notion", "first high score"
    outcome: Literal["", "learned", "needs_work"] = ""
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    sessions: list[StudySession] = []


class LearningBook(BaseModel):
    courses: list[Course] = []


# Interview training: the series of sessions that prepares one interview (services/training.py).

class MockInterviewResult(BaseModel):
    """A mock interview on one subject, as Codex writes it."""
    title: str
    exercises: list[Exercise]


class MockInterview(BaseModel):
    """The questions of one rehearsal on a given subject: exercises already written in a prep and never practised, or a
    new set written by Codex in the background."""
    id: str = Field(default_factory=new_id)
    company_id: str             # the application it was put together for
    subject: str                # the domain ("Time series forecasting") or keyword it covers
    title: str = ""
    source: Literal["prep", "codex"] = "codex"
    origin: str = ""            # source "prep": the company whose prep the exercises come from
    status: ResearchStatus = "done"
    progress: dict = {}         # background.Progress
    error: str = ""
    requested_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str | None = None
    exercises: list[Exercise] = []


class TrainingSession(BaseModel):
    id: str = Field(default_factory=new_id)
    kind: Literal["shock", "rehearsal", "check"]   # flashcards, mock interview, flashcards again
    subject: str = ""           # rehearsal: the domain it is on ("" = the whole interview)
    mock_id: str = ""           # rehearsal on another subject, or a second one: its questions ("" = the interview's prep)
    because: str = ""           # the rehearsal not passed that led to this one (its session id)
    start: str | None = None    # "YYYY-MM-DDTHH:MM" local time, chosen by the user (None = not scheduled)
    duration_min: int = 0       # fixed when scheduled (0 = computed)
    state: Literal["planned", "done", "skipped"] = "planned"
    started_at: str | None = None
    done_at: str | None = None
    score: int | None = None    # flashcards: % of the deck known in this session
    answered: int = 0
    total: int = 0
    verdict: Literal["", "yes", "maybe", "no"] = ""   # rehearsal: would this interviewer pass you?
    weak: list[str] = []        # the topics to work on: from the cards, or named after the rehearsal
    notes: str = ""


class TrainingPlan(BaseModel):
    company_id: str
    company: str = ""
    step: str
    step_name: str = ""
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    sessions: list[TrainingSession] = []
    dismissed: list[str] = []   # proposals the user turned down (their keys)


class TrainingBook(BaseModel):
    plans: list[TrainingPlan] = []
    mocks: list[MockInterview] = []


# ------------------------------------------------------------------- usage
# One AI call (or Codex run, or audio transcription) and what it cost, from the usage the provider reported.

class UsageEntry(BaseModel):
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    provider: str                # openai | anthropic | codex | deepseek
    model: str
    feature: str = ""            # the user-facing action (chat.send, recording.analyze, prep.start…)
    input_tokens: int = 0        # not counting cached / cache-write tokens
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0       # includes reasoning tokens
    seconds: float = 0           # audio length (transcription) or run time (Codex)
    cost_usd: float | None = None  # None: no price known for this model (see prices.py)
    covered_by_plan: bool = False  # Codex on the ChatGPT plan: no per-use cost
    source: str = ""             # app (your own work) | distill (the experiment's CLI); "" = logged before this


class UsageBook(BaseModel):
    entries: list[UsageEntry] = []


# ---------------------------------------------------------------- recordings
# A recorded interview: transcribed (with speaker labels when available), then a debrief graded by the cheap model.

class TranscriptSegment(BaseModel):
    speaker: str = ""        # "A", "B"… from the transcription; "" when it gives no speaker labels
    start: float = 0
    end: float = 0
    text: str


class TranscriptPart(BaseModel):
    """One transcribed stretch of a long recording, kept until the whole is done: a retry resumes from here."""
    start: float
    end: float
    model: str
    segments: list[TranscriptSegment]


# (the fields added later have a default_factory: older debriefs still load, and the schema sent to the model has no
# "default", which structured output refuses)
class DebriefQuestion(BaseModel):
    at: str = Field(default_factory=str)  # when it was asked, "H:MM:SS"
    question: str            # what the interviewer asked (rephrased if needed)
    answer_summary: str      # what the candidate answered, in short
    kind: str                # technical, behavioral, HR, case…
    capability: str          # broad skill (SQL, Behavioral…)
    topic: str
    score: int               # /10 for the candidate's answer
    went_well: list[str] = Field(default_factory=list)
    went_wrong: list[str] = Field(default_factory=list)
    missed: list[str]        # what a strong answer would have added
    feedback: str


class InterviewStretch(BaseModel):
    """One stretch of the interview (a question, a topic), scored: together they are the strength-over-time graph."""
    start: str               # "H:MM:SS"
    end: str
    title: str
    score: int               # /10
    why: str


class InterviewMoment(BaseModel):
    at: str                  # "H:MM:SS"
    kind: Literal["right", "wrong"]
    what: str                # what happened
    why: str                 # why it helped or hurt
    say_instead: str         # for "wrong": a better way to say it ("" for "right")


class Pathos(BaseModel):
    """The emotional side: how the candidate comes across, judged from the words (not the tone of voice)."""
    score: int               # /10
    impression: str
    moments: list[str]       # with their timestamps
    suggestions: list[str]


class TopicToRevise(BaseModel):
    topic: str
    why: str                 # what in the interview showed the gap
    how: str                 # what to study or practise


class UpcomingInterview(BaseModel):
    """A later interview of the process, as announced in this one."""
    name: str
    notes: str               # what was said about it: content, people, length, when, what to prepare


class UpcomingStep(BaseModel):
    """What a debrief put in the process (services/upcoming.py)."""
    step: str                # process step id
    name: str
    created: bool = False    # the step was added by the debrief (False: it was there, its notes were completed)
    notes: str = ""          # the text written in the step's notes


class Debrief(BaseModel):
    # the model's verdict /10 on the whole interview, a judgement (None: written before it existed). The score shown
    # everywhere is recordings.score(): the average of the graded answers
    overall_score: int | None = None
    score_reason: str = Field(default_factory=str)
    summary: str             # how the interview went (markdown)
    about_the_role: str      # what they said about the company, team, role, process (markdown)
    next_steps: str
    upcoming: list[UpcomingInterview] = Field(default_factory=list)  # the interviews to come, next one first
    questions: list[DebriefQuestion]
    strengths: list[str]
    to_improve: list[str]
    timeline: list[InterviewStretch] = Field(default_factory=list)
    moments: list[InterviewMoment] = Field(default_factory=list)
    to_revise: list[TopicToRevise] = Field(default_factory=list)
    pathos: Pathos | None = None
    thank_you_email: str     # a short thank-you email to send


class FlowTopic(BaseModel):
    """One subject of the interview, and the subject it grew from: together they are the map of the conversation."""
    number: int
    title: str
    starts: list[str]        # "H:MM:SS" each time the conversation turned to it: the first time, then each return
    about: str               # what was said, in short
    brought_by: Literal["interviewer", "candidate"]
    # the evidence first, then the conclusion
    trigger_at: str          # when the words that led to it were said ("" for a new idea)
    link: str                # how the one led to the other ("" for a new idea)
    came_from: int | None    # number of the subject that brought it up (None: a new idea)


class Flow(BaseModel):
    topics: list[FlowTopic]


class PreparedItem(BaseModel):
    """Something the user had prepared for an interview, as it was on that day (preps are written again later)."""
    kind: Literal["flashcard", "question", "exercise", "story"]
    text: str
    topic: str = ""


class PrepMatch(BaseModel):
    question: int            # index in the debrief's questions
    items: list[int] = []    # indexes in PrepCheck.items: the ones that asked the same thing
    domain: str = ""         # the prepared subject it belongs to ("" = none)
    concept: str = ""        # the concept of that subject


class PrepCheck(BaseModel):
    """The debrief's questions against the prep (services/prep_check.py)."""
    items: list[PreparedItem] = []
    domains: list[Domain] = []
    matches: list[PrepMatch] = []


RecordingStatus = Literal["uploaded", "transcribing", "choose_speaker", "analyzing", "done", "error"]


class Recording(BaseModel):
    id: str = Field(default_factory=new_id)
    company_id: str
    step: str = ""           # process step id it belongs to
    step_name: str = ""
    file: str                # the audio, relative to the output folder
    original_name: str = ""
    uploaded_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    duration_s: float = 0
    status: RecordingStatus = "uploaded"
    error: str = ""
    model: str = ""          # transcription model used
    diarized: bool = False   # segments carry speaker labels
    segments: list[TranscriptSegment] = []
    parts: list[TranscriptPart] = []  # transcribed so far (emptied once `segments` is complete)
    parts_total: int = 0
    me: str = ""             # which speaker label is the user
    language: str = ""       # language of the debrief: "" = the app's (Profile), "interview" = the interview's
    debrief: Debrief | None = None
    debrief_file: str | None = None
    flow: Flow | None = None  # the map of the subjects, made on request: it never changes the debrief
    flow_status: Literal["", "running", "error"] = ""
    flow_error: str = ""
    flow_language: str = ""   # the language the map was written in: a debrief rewritten in another one gets a new map
    prep_check: PrepCheck | None = None  # what came up against the prep: belongs to this debrief, redone with it
    prep_status: Literal["", "running", "error"] = ""
    prep_error: str = ""
    upcoming_steps: list[UpcomingStep] = []  # the process steps added or completed from debrief.upcoming
    next_note: str = ""       # for the next interview of the process: drafted with prep_check, then the user's to edit
    next_note_at: str = ""
    next_note_edited: bool = False  # the user's own words: never overwritten
    estimate_usd: dict[str, float | None] = {}  # before: {"transcription": …, "analysis": …}
    cost_usd: dict[str, float] = {}             # after, from the usage the providers reported


class RecordingBook(BaseModel):
    recordings: list[Recording] = []


# ------------------------------------------------------------ interview notes
# After each interview: what happened, and whether what the preps assumed was right. A wrong assumption gets a
# correction, which every later prep treats as a fact.

Verdict = Literal["unchecked", "right", "wrong", "unclear"]


class AssumptionCheck(BaseModel):
    claim: str
    origin: str = ""            # "company" (the shared prep) or the step id whose prep made it
    verdict: Verdict = "unchecked"
    correction: str = ""        # what was actually true (when wrong or only partly right)
    suggested: bool = False     # the verdict was proposed by the AI from the notes; the user has not confirmed it


class InterviewNote(BaseModel):
    id: str = Field(default_factory=new_id)
    company_id: str
    step: str                   # process step id
    step_name: str = ""
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    interviewers: str = ""      # who ran it (names, roles)
    notes: str = ""             # how it went, what was asked, what they said about the role and next steps
    checks: list[AssumptionCheck] = []


class InterviewNoteBook(BaseModel):
    notes: list[InterviewNote] = []


FlashcardVerdict = Literal["knew", "partly", "missed"]


class FlashcardReview(BaseModel):
    """One answer to a flashcard: marked by the user themself, or checked by the AI against the expected answer."""
    company_id: str
    step: str                   # process step id (the interview the deck prepares)
    question: str               # the card, by its question
    verdict: FlashcardVerdict
    by: Literal["self", "ai"] = "self"
    answer: str = ""            # what the user typed (AI checks)
    feedback: str = ""          # the AI's one or two lines
    missed: list[str] = []      # key points the answer missed (AI checks)
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class FlashcardRating(BaseModel):
    """The user's 👍/👎 on a card itself (not their answer to it). A 👎 takes the card out of the readiness score and
    becomes a flag in the review queue (the card is recorded as a run in telemetry: `turn_id`)."""
    company_id: str
    step: str
    question: str
    rating: Literal["up", "down"]
    reasons: list[str] = []     # telemetry.flags.USER_REASONS ids (card_irrelevant, card_wrong_answer…)
    comment: str = ""
    turn_id: str = ""
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class SavedCardReview(BaseModel):
    verdict: FlashcardVerdict
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class SavedCard(BaseModel):
    """A flashcard worth keeping beyond its deck (a new prep replaces the deck): a copy of the card, where it came from,
    why it was kept, and its own review schedule. Kept when the user gave it a 👍, answered it more than once (and
    never flagged it), or said it was asked in a real interview."""
    id: str = Field(default_factory=new_id)
    area: FlashcardArea = "technical"
    layer: Literal["foundation", "applied"] = "applied"
    topic: str = ""
    question: str
    answer: str
    key_points: list[str] = []
    basis: str = ""
    company_id: str = ""        # where it came from
    company: str = ""
    step: str = ""
    step_name: str = ""
    why: Literal["liked", "retried", "asked"] = "retried"
    asked: bool = False         # asked in a real interview
    removed: bool = False       # the user took it out: never saved again automatically
    verdict: FlashcardVerdict | None = None   # the latest answer (in the deck, then in the library)
    reviews: list[SavedCardReview] = []      # answers in the library, oldest first
    interval: int = 0           # days until the next review after a "knew" (doubles each time)
    due: str = ""               # next review (YYYY-MM-DD)
    saved_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class SavedCardBook(BaseModel):
    cards: list[SavedCard] = []


class ConceptVerdict(BaseModel):
    """The cheap model's answer on whether two flashcards test the same concept (services/concept_judge.py), kept
    so a pair is asked once. `pair`: a hash of the two cards' texts (either order)."""
    pair: str
    same: bool
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ConceptVerdictBook(BaseModel):
    verdicts: list[ConceptVerdict] = []


class FlashcardBook(BaseModel):
    reviews: list[FlashcardReview] = []   # every answer, oldest first; the latest per card counts
    ratings: list[FlashcardRating] = []   # one per card at most: the user's 👍/👎 on the card itself
