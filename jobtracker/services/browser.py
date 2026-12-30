"""What the browser extension needs from the page you are on (see extension/).

- lookup: is this page a job or a company you already track? (the icon's badge and the panel's header)
- match: how much of the job your master CV covers, before any CV is made
- facts: company, position and details of a job page, for creating the application
- company_facts: what a company's own page says about it (product, size, funding, values…), for its application
- answers: drafts for an application form's own questions ("Why do you want to work here?"), from your CV

Pages are read in the user's own browser (their logins, LinkedIn included); only the text comes here.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field

from ..models import WORK_MODELS, Company, CompanyInfo
from . import companies, cv_score, jd_match, jobs, llm, profile

_JOB_IDS = (  # (host, where the job id is): the same job under different links
    ("linkedin.com", re.compile(r"/jobs/view/(?:[^/]*?-)?(\d+)"), "currentJobId"),
    ("greenhouse.io", re.compile(r"/jobs/(\d+)"), "gh_jid"),
)
_BOARDS = {"linkedin.com": "LinkedIn", "indeed.com": "Indeed", "glassdoor.com": "Glassdoor",
           "welcometothejungle.com": "Welcome to the Jungle", "greenhouse.io": "Greenhouse", "lever.co": "Lever",
           "ashbyhq.com": "Ashby", "wellfound.com": "Wellfound", "workable.com": "Workable",
           "smartrecruiters.com": "SmartRecruiters", "myworkdayjobs.com": "Workday"}


def host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _site(h: str) -> str:
    """The registrable part of a host: careers.nimbus.ai -> nimbus.ai (good enough for company sites)."""
    parts = h.split(".")
    return ".".join(parts[-3:] if len(parts) > 2 and len(parts[-2]) <= 3 else parts[-2:]) if h else ""


# The application form and its "thank you" page live under the job's own link: /jobs/123/apply, …/thanks
_FORM_PAGES = re.compile(r"(/(apply\w*|application|applications|thanks|thank-you|confirmation|submitted|success))+/?$",
                         re.IGNORECASE)


def job_key(url: str) -> str:
    """One key per job posting, whatever the link's tracking parameters (and its apply / thank-you pages): a job
    board's id, else host + path."""
    h = host(url)
    if not h:
        return ""
    parts = urlsplit(url)
    parts = parts._replace(path=_FORM_PAGES.sub("", parts.path))
    for board, pattern, param in _JOB_IDS:
        if h == board or h.endswith("." + board):
            found = pattern.search(parts.path) or None
            job_id = found.group(1) if found else (parse_qs(parts.query).get(param) or [""])[0]
            if job_id:
                return f"{board}:{job_id}"
    query = parse_qs(parts.query)
    job_id = (query.get("gh_jid") or [""])[0]  # a company's own page embedding Greenhouse
    if job_id:
        return f"greenhouse.io:{job_id}"
    return f"{h}{parts.path.rstrip('/')}"


def board_name(url: str) -> str:
    h = host(url)
    return next((name for board, name in _BOARDS.items() if h == board or h.endswith("." + board)), "")


def _next_step(c: Company) -> dict | None:
    planned = [n for n in c.process.order() if n.state == "planned"]
    return {"name": planned[0].name, "date": planned[0].date, "time": planned[0].time} if planned else None


def _summary(c: Company, how: str) -> dict:
    cv = next((d for d in c.documents if d.kind == "cv" and d.pdf), None)
    return {"id": c.id, "name": c.name, "position": c.position, "status": c.status, "stage": c.process.stage(),
            "days_since_update": c.days_since_update(), "next": _next_step(c), "cv_pdf": cv.pdf if cv else None,
            "match": cv.match.score if cv and cv.match else None, "how": how}


def lookup(url: str) -> dict:
    """The applications this page belongs to: the same job posting, else the company's own website."""
    key, page_site = job_key(url), _site(host(url))
    if not key:
        return {"job": [], "company": []}
    every = companies.list_companies()
    job = [c for c in every if c.job_url and job_key(c.job_url) == key]
    company = [c for c in every if c not in job and page_site and not board_name(url)
               and page_site in {_site(host(c.website)), *(_site(d) for d in c.email_domains)}]
    return {"job": [_summary(c, "job") for c in job], "company": [_summary(c, "company") for c in company]}


def match(text: str, url: str = "", use_ai: bool = True) -> dict:
    """How the master CV covers this job, before any CV: `best` = % of the requirements your CV says
    (required ones weigh double), with what is covered, what needs rewording, and the gaps."""
    text = jobs.clean_posting(text, url)
    result = jd_match.match_job_description(text, use_ai)
    job = cv_score.from_match(text, result)
    weight = lambda rs: sum(cv_score.REQUIRED_WEIGHT if r.required else 1 for r in rs)
    total = weight(job.requirements)
    covered = [r for r in job.requirements if r.keywords]
    return {
        "best": round(100 * weight(covered) / total) if total else None,
        "covered": [{"requirement": m.jd_term, "cv_terms": m.keywords, "required": m.must_have}
                    for m in result["matches"] if not m.reword],
        "reword": [{"requirement": m.jd_term, "cv_terms": m.keywords, "required": m.must_have,
                    "bullets": m.reword_bullets} for m in result["reword"]],
        "gaps": [{"requirement": g.jd_term, "required": g.must_have} for g in result["gaps"]],
        "keywords": result["keywords"], "ai_used": result["ai_used"],
    }


# ----------------------------------------------------------------- job facts

class JobFacts(BaseModel):
    company: str = Field("", description="The hiring company's name (not the job board's, not a recruiting agency's"
                                         " unless it is the employer)")
    position: str = Field("", description="The job title, as written")
    location: str = Field("", description="City, country (or 'Remote'); empty if not given")
    work_model: str = Field("", description=f"One of {', '.join(WORK_MODELS)}, or empty if not said")
    seniority: str = Field("", description="Junior, Mid, Senior, Lead, Principal…; empty if not said")
    salary_posted: str = Field("", description="The salary range in the ad, as written; empty if none")
    website: str = Field("", description="The company's own website (https://…) if the page gives it; never the job"
                                         " board's")
    qualities: list[str] = Field(default_factory=list, description="Up to 6 main qualities the job asks for, short")


FACTS = """You read a job posting copied from a web page. Return the facts it states, exactly as written.
Never guess: leave a field empty when the page doesn't say it."""


def _from_title(title: str) -> tuple[str, str]:
    """LinkedIn's tab title: "(3) Data Scientist | Nimbus | LinkedIn" -> ("Nimbus", "Data Scientist")."""
    parts = [p.strip() for p in re.sub(r"^\(\d+\)\s*", "", title).split("|")]
    if len(parts) >= 3 and parts[-1].lower() == "linkedin":
        return parts[-2], parts[0]
    return "", ""


def facts(text: str, url: str = "", title: str = "", company: str = "", position: str = "") -> dict:
    """Company, position and details of a job page: what the page's own data says (given), else AI, else the
    tab title. Fields the user typed (company, position) always win."""
    found = JobFacts(company=company.strip(), position=position.strip())
    if llm.available():
        try:
            ai = llm.structured(FACTS, f"PAGE TITLE: {title}\nLINK: {url}\n\n{text[:12000]}", JobFacts)
            found = JobFacts(**{**ai.model_dump(), **{k: v for k, v in found.model_dump().items() if v}})
        except llm.LLMUnavailable:
            pass
    if not (found.company and found.position):
        t_company, t_position = _from_title(title)
        found.company, found.position = found.company or t_company, found.position or t_position
    if found.work_model not in WORK_MODELS:
        found.work_model = ""
    if found.website and board_name(found.website):
        found.website = ""
    return found.model_dump()


# ------------------------------------------------------------- company facts

ABOUT = """You read a page of a company's own website (home, about, product, blog, careers…). Return what it says about
the company, briefly and faithfully: what they do, products, customers, size, funding, founding year, headquarters,
values, technologies they use, and dated recent news. Never guess: leave a field empty when the page doesn't say it.
Short items (a few words each), at most 6 per list. Write in {language}, whatever language the page is in; keep names
(products, customers, technologies) as written."""


class _About(BaseModel):
    summary: str = Field("", description="What the company does, one or two sentences")
    products: list[str] = Field(default_factory=list)
    customers: str = Field("", description="Who they sell to")
    size: str = Field("", description="Number of employees, as written")
    funding: str = Field("", description="Funding stage / last round, as written")
    founded: str = ""
    headquarters: str = ""
    values: list[str] = Field(default_factory=list)
    tech: list[str] = Field(default_factory=list, description="Technologies they say they use")
    news: list[str] = Field(default_factory=list, description="Recent news or milestones, with their date if given")


def company_facts(text: str, url: str, company: str) -> dict:
    """What this page says about the application's company, next to what Ezri already knows. Nothing is saved."""
    c = companies.resolve(company)
    instructions = ABOUT.format(language=profile.language())
    found = llm.structured(instructions, f"COMPANY: {c.name}\nPAGE: {url}\n\n{text[:15000]}", _About)
    return {"company": {"id": c.id, "name": c.name}, "current": c.info.model_dump(),
            "found": found.model_dump(), "source": url}


def merge_info(current: CompanyInfo, given: dict, source: str = "") -> CompanyInfo:
    """Text fields given replace the old ones; list items are added (newest first, no duplicates)."""
    data = current.model_dump()
    for key, value in given.items():
        if key in ("sources", "updated_at") or key not in data or value in ("", [], None):
            continue
        if isinstance(data[key], list):
            items = [v.strip() for v in value if isinstance(v, str) and v.strip()]
            data[key] = list(dict.fromkeys([*items, *data[key]]))[:12]
        else:
            data[key] = str(value).strip()
    if source:
        data["sources"] = list(dict.fromkeys([source, *data["sources"]]))[:10]
    data["updated_at"] = companies.today()
    return CompanyInfo(**data)


# ------------------------------------------------- application form questions

ANSWERS = """You fill in the open questions of a job application form for the candidate, in the first person, as
they would write them. Use only facts from their CV, profile, stories and what they saved about the company: never
invent experience, numbers, dates, visa status or salary. Answer in the question's language, plainly and briefly
(2 to 5 sentences unless the question asks for more; a single value for factual questions such as notice period).
Tie answers to the job and the company when it helps ("why us": their product or values, matched to the
candidate's experience). When the answer needs something only the candidate knows (visa, references, a
preference you can't find), leave `answer` empty and say what in `needs_you`,
in {language}."""


class _Answer(BaseModel):
    question: str
    answer: str = ""
    needs_you: str = Field("", description="What only the candidate can say, when `answer` is empty")


class _Answers(BaseModel):
    answers: list[_Answer]


def answers(company: str, questions: list[str]) -> list[dict]:
    """Draft answers to an application form's own questions, for the user to review in the form."""
    from . import master_cv, stories  # (heavier modules: only for this)
    questions = [q.strip() for q in questions if q.strip()][:15]
    if not questions:
        return []
    c = companies.resolve(company)
    me = profile.get()
    facts = {k: me.get(k) for k in ("name", "location", "linkedin", "github", "website", "salary_expectation",
                                    "notice_period", "available_from", "target_roles", "work_models") if me.get(k)}
    context = "\n\n".join(part for part in (
        f"JOB: {c.position} at {c.name}" + (f" ({c.location})" if c.location else ""),
        f"JOB DESCRIPTION:\n{c.job_description[:8000]}" if c.job_description else "",
        f"ABOUT THE COMPANY (saved by the candidate):\n{c.info.as_text()}" if not c.info.is_empty() else "",
        f"CANDIDATE PROFILE: {facts}",
        "CANDIDATE CV (JSON): " + master_cv.get_master().model_dump_json(exclude_none=True)[:15000],
        stories.summary_for_prep(),
        "QUESTIONS:\n" + "\n".join(f"- {q}" for q in questions),
    ) if part)
    out = llm.structured(ANSWERS.format(language=profile.language()), context, _Answers)
    by_question = {a.question.strip().lower(): a for a in out.answers}
    found = [by_question.get(q.lower()) or (out.answers[i] if i < len(out.answers) else _Answer(question=q))
             for i, q in enumerate(questions)]
    return [{"question": q, "answer": a.answer.strip(), "needs_you": a.needs_you.strip()}
            for q, a in zip(questions, found, strict=True)]


def applied(url: str, company: str = "") -> dict:
    """A "thank you for applying" page: the application (this job, else `company`, the job the tab showed before)
    is marked Applied if it wasn't yet. `previous` lets the user undo."""
    found = lookup(url)["job"]
    c = companies.resolve(found[0]["id"]) if found else (companies.resolve(company) if company else None)
    if c is None:
        return {"application": None, "changed": False}
    previous = c.status
    if previous == "Not applied":
        c, _ = companies.move_to(c.id, "Applied")
    return {"application": _summary(c, "job"), "changed": previous == "Not applied", "previous": previous}
