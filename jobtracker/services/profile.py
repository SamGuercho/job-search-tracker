"""The person using the app: who they are (name, contacts, links), how to greet them, and what they're looking for.

Name, email, phone, location, LinkedIn, GitHub and website are edited here (the Profile page) and printed in every
CV's header: they are stored on the master CV profile, so the CV reads them from one place. Everything else lives in
profile.json: the greeting name, target roles, places and work models (jobs outside them get a warning, see
fit()), salary expectation (the default for new applications), notice period and start date, the language the AI
writes in (language()) and, when it differs, the one of interview preps, weekly goals (shown on
Today), and the free hours of each day of the week (study sessions are planned in them, services/learning.py). The
assistant gets a short summary (context()).
"""
from __future__ import annotations

from ..models import StudyHours, UserProfile, WeeklyGoals
from ..storage import UserDocument
from . import master_cv

store = UserDocument("profile.json", UserProfile)
LIST_FIELDS = ("target_roles", "locations", "work_models")
CONTACT_FIELDS = ("email", "phone", "location", "linkedin", "github", "website")  # the CV header's
LINK_FIELDS = ("linkedin", "github", "website")


def settings() -> UserProfile:
    return store.load()


def language() -> str:
    """The language everything the AI writes for the user comes back in, whatever language its material is in (a
    transcript, an email, a web page). Not for text meant for someone else: a CV, a thank-you email, a message."""
    return store.load().language.strip() or "English"


def prep_language() -> str:
    """The default language of preps and rehearsals: their own setting, else language()."""
    return store.load().interview_language.strip() or language()


def get() -> dict:
    cv = master_cv.get_master().profile
    mine = store.load()
    greeting = mine.preferred_name.strip() or cv.first_name
    return {**mine.model_dump(), "name": cv.name, "first_name": cv.first_name, "last_name": cv.last_name,
            "greeting": greeting, **{k: getattr(cv, k) for k in CONTACT_FIELDS}}


def _clean(value):
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, list):
        out = []
        for v in (" ".join(str(x).split()) for x in value):
            if v and v.lower() not in {o.lower() for o in out}:
                out.append(v)
        return out
    return value


def update(name: str | None = None, linkedin: str | None = None, first_name: str | None = None,
           last_name: str | None = None, github: str | None = None, website: str | None = None,
           email: str | None = None, phone: str | None = None, location: str | None = None, **fields) -> dict:
    """Change any of: first and last name (or a full name, split at the first space), email, phone, location,
    linkedin, github and website (the CV header), and the UserProfile fields (None = unchanged)."""
    given = {"name": name, "first_name": first_name, "last_name": last_name, "linkedin": linkedin,
             "github": github, "website": website, "email": email, "phone": phone, "location": location}
    cv_changes = {k: _clean(v) for k, v in given.items() if v is not None}
    for k in LINK_FIELDS:
        if cv_changes.get(k) and not cv_changes[k].startswith(("http://", "https://")):
            cv_changes[k] = "https://" + cv_changes[k].lstrip("/")
    if cv_changes:
        master_cv.update_profile(**cv_changes)
    changes = {k: v for k, v in fields.items() if v is not None and k in UserProfile.model_fields}
    if changes:
        with store.transaction() as p:
            data = p.model_dump()
            for k, v in changes.items():
                if k == "goals":
                    given = v.model_dump(exclude_unset=True) if hasattr(v, "model_dump") else v  # only the goals sent
                    v = WeeklyGoals.model_validate({**data["goals"], **given})
                    v = v.model_copy(update={g: max(0, min(getattr(v, g), 100))
                                             for g in ("applications", "practice_answers")})
                elif k == "study":
                    v = v if isinstance(v, StudyHours) else StudyHours.model_validate(v)
                    given = v.model_dump(exclude_unset=True)
                    if "free" in given:   # only the days sent change (an empty list clears a day)
                        given["free"] = {**data["study"]["free"], **given["free"]}
                    v = StudyHours.model_validate({**data["study"], **given})
                    v = v.model_copy(update={"max_per_day_min": max(15, min(v.max_per_day_min, 600))})
                elif k == "max_commute_min":
                    v = max(0, int(v)) or None
                data[k] = v if k in ("goals", "study") else _clean(v)
            updated = UserProfile.model_validate(data)
            for k in UserProfile.model_fields:
                setattr(p, k, getattr(updated, k))
    return get()


# --------------------------------------------------------------------- job fit

def _words(text: str) -> set[str]:
    from .headlines import _words as words  # same word rules as title variants (seniority words ignored)
    return words(text)


def role_matches(position: str, roles: list[str]) -> bool:
    """The job title has most of the words of one target role ("Staff Data Scientist" ~ "Data Scientist")."""
    job = _words(position)
    for role in roles:
        r = _words(role)
        if r and len(r & job) / len(r) >= 0.6:
            return True
    return False


def fit(company, p: UserProfile | None = None) -> list[str]:
    """Why this job may not be what you're looking for (empty: fits, or nothing to compare)."""
    p = p or store.load()
    out = []
    if p.target_roles and company.position and not role_matches(company.position, p.target_roles):
        out.append(f"not one of your target roles ({', '.join(p.target_roles)})")
    if p.work_models and company.work_model and company.work_model not in p.work_models:
        out.append(f"{company.work_model}: you want {' or '.join(p.work_models)}")
    if p.locations and company.location and company.work_model != "Remote" and not any(
            loc.lower() in company.location.lower() or company.location.lower() in loc.lower() for loc in p.locations):
        out.append(f"{company.location}: outside your areas ({', '.join(p.locations)})")
    return out


SENIOR_WORDS = ("Chief", "VP", "Vice President", "Director", "Head", "Principal", "Staff", "Lead")


def seniority_above(position: str) -> str:
    """The seniority word of a job title that nothing in the user's experience shows ("Director" in "Director
    FP&A" when no role was a director, and the profile's seniority doesn't say it). "" when none."""
    import re
    roles = " ".join([e.role for e in master_cv.get_master().experiences] + [store.load().seniority]).lower()
    for word in SENIOR_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", position or "", re.IGNORECASE) and \
                not re.search(rf"\b{re.escape(word.lower())}\b", roles):
            return word
    return ""


def context() -> str:
    """A few lines about what the user is looking for, for the assistant ("" when nothing is set)."""
    p = store.load()
    parts = [
        p.target_roles and f"target roles: {', '.join(p.target_roles)}",
        p.seniority and f"seniority: {p.seniority}",
        p.locations and f"areas: {', '.join(p.locations)}",
        p.work_models and f"work models: {', '.join(p.work_models)}",
        p.max_commute_min and f"max commute: {p.max_commute_min} min",
        p.salary_expectation and f"salary expectation: {p.salary_expectation}",
        p.notice_period and f"notice period: {p.notice_period}",
        p.available_from and f"available from: {p.available_from}",
        p.interview_language and f"interview prep language: {p.interview_language}",
        (p.goals.applications or p.goals.practice_answers)
        and f"weekly goals: {p.goals.applications} applications, {p.goals.practice_answers} practice answers",
    ]
    return "; ".join(x for x in parts if x)
