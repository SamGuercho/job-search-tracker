"""Synthetic people for the assistant eval suite (suite.py): a profile spec (JSON) turned into tracker data.

The data is built through the app's own actions (registry.run) in the eval's throwaway data folder, so it is always
valid for the current code, and dates are written relative to the day of the run: `{{today}}`, `{{today+3}}`,
`{{today-10}}` anywhere in a spec (or a scenario) become ISO dates. A spec:

    {"id": "fpa-analyst",
     "person": {profile.update fields: first_name, last_name, email, location, linkedin, target_roles, study…},
     "headlines": [{"title", "summary", "keywords", "make_default"}],
     "experiences": [{"company", "role", "location", "start", "end",
                      "bullets": [{"text", "keywords", "lead", "variants": [{"text", "keywords"}]}]}],
     "projects": [{"name", "role", "link", "start", "end", "bullets": [...]}],
     "education": [Education], "languages": ["English (Native)"], "skills": [{"name", "items"}],
     "applications": [{company.create fields…, "applied": "{{today-9}}", "last_update": "{{today-9}}",
                       "steps": [{"name", "after", "state", "date", "time", "location", "notes"}],
                       "done": ["Response received"], "closed": "No answer",
                       "prep": PrepResult, "step_preps": {"<step name>": StepPrepResult}}],
     "stories": [{"title", "situation", "task", "action", "result", "lesson", "competencies", "bullets": [i, j]}],
     "practice": [{"company", "exercise", "score", "missed", "feedback", "topic", "kind", "capability"}],
     "linkedin": {"contacts": [LinkedInContact]}}

`bullets` in a story are (experience index, bullet index) pairs: they become the achievement ids once built.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

DATE = re.compile(r"\{\{today([+-]\d+)?\}\}")


def resolve_dates(value, today: date | None = None):
    """`{{today±N}}` → an ISO date, in every string of a JSON-like value."""
    today = today or date.today()

    def one(text: str) -> str:
        return DATE.sub(lambda m: (today + timedelta(days=int(m.group(1) or 0))).isoformat(), text)

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [resolve_dates(v, today) for v in value]
    if isinstance(value, dict):
        return {k: resolve_dates(v, today) for k, v in value.items()}
    return value


COMPANY_FIELDS = ("name", "position", "contact", "referee", "location", "website", "seniority", "qualities", "notes",
                  "job_description", "keywords", "work_model", "address", "job_url", "source_type", "source_detail",
                  "salary_expectation", "salary_posted")
STEP_FIELDS = ("name", "after", "before", "state", "date", "notes", "time", "location", "duration_min")


def build(spec: dict) -> dict:
    """Write the person's tracker data in the current data folder (config.DATA_DIR). Returns the ids created:
    {"companies": {name: id}, "bullets": [[ids of experience 0], …]}. Never calls a model (free and the same every
    time): a spec that would (a practice attempt without its capability…) fails."""
    from ..services import llm

    def no_ai(*_args, **_kwargs):
        raise RuntimeError("Building a profile must not call a model: give the field the model would fill")

    saved, llm.structured = llm.structured, no_ai
    try:
        return _build(spec)
    finally:
        llm.structured = saved


def _build(spec: dict) -> dict:
    from .. import actions, config, registry  # noqa: F401  (actions: registers them)
    from ..models import CompanyBook, LinkedInBook, LinkedInContact, MasterCV
    from ..services import companies, linkedin, master_cv

    spec = resolve_dates(spec)
    run = registry.run
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    companies.store.save(CompanyBook())      # never the demo seed
    master_cv.store.save(MasterCV())

    if spec.get("person"):
        run("profile.update", spec["person"])
    for h in spec.get("headlines", []):
        run("cv.headline.add", h)
    bullet_ids: list[list[str]] = []
    for kind, items in (("experience", spec.get("experiences", [])), ("project", spec.get("projects", []))):
        for item in items:
            fields = {k: v for k, v in item.items() if k != "bullets"}
            owner = run(f"cv.{kind}.add", fields)
            ids = []
            for b in item.get("bullets", []):
                added = run("cv.bullet.add", {"experience_id": owner["id"],
                                              **{k: v for k, v in b.items() if k != "variants"}})
                ids.append(added["id"] if "id" in added else _last_bullet_id(owner["id"]))
                for v in b.get("variants", []):
                    registry.ACTIONS["cv.variant.add"].run({"bullet_id": ids[-1], **v})  # confirm=True: built here
            bullet_ids.append(ids)
    if spec.get("education"):
        registry.ACTIONS["cv.education.set"].run({"items": spec["education"]})
    if spec.get("languages"):
        registry.ACTIONS["cv.languages.set"].run({"languages": spec["languages"]})
    if spec.get("skills"):
        registry.ACTIONS["cv.skills.set"].run({"groups": spec["skills"]})

    company_ids: dict[str, str] = {}
    for app in spec.get("applications", []):
        c = run("company.create", {k: app[k] for k in COMPANY_FIELDS if k in app})
        cid = c["id"]
        company_ids[app["name"]] = cid
        if app.get("applied"):
            run("process.set_state", {"company": cid, "step": "Applied", "state": "done", "date": app["applied"]})
        for name in app.get("done", []):
            run("process.set_state", {"company": cid, "step": name, "state": "done",
                                      "date": app.get("last_update") or app.get("applied")})
        for step in app.get("steps", []):
            run("process.add_step", {"company": cid, **{k: step[k] for k in STEP_FIELDS if k in step}})
        if app.get("closed"):
            registry.ACTIONS["process.close"].run({"company": cid, "reason": app["closed"],
                                                   "date": app.get("last_update")})
        if app.get("prep"):
            run("prep.save", {"company": cid, "result": app["prep"], "by": "eval fixture"})
        for step_name, result in (app.get("step_preps") or {}).items():
            run("prep.save", {"company": cid, "result": result, "by": "eval fixture", "step": step_name})
        if app.get("last_update"):
            companies.log_update(cid, app.get("last_update_by", "me"), app["last_update"])

    for s in spec.get("stories", []):
        achievements = [bullet_ids[i][j] for i, j in s.get("bullets", [])]
        run("story.add", {**{k: v for k, v in s.items() if k != "bullets"}, "achievements": achievements})
    for p in spec.get("practice", []):
        run("practice.record", p)
    if spec.get("linkedin"):
        book = LinkedInBook(contacts=[LinkedInContact(**c) for c in spec["linkedin"].get("contacts", [])],
                            contacts_imported_at=date.today().isoformat())
        linkedin.store.save(book)
    return {"companies": company_ids, "bullets": bullet_ids}


def _last_bullet_id(owner_id: str) -> str:
    from ..services import master_cv
    owner = next(o for o in master_cv.get_master().bullet_owners() if o.id == owner_id)
    return owner.bullets[-1].id


def snapshot() -> dict:
    """The person's tracker files as they are now (for `state` checks)."""
    from .. import config
    from .fixture import FIXTURE_FILES
    out = {}
    for name in FIXTURE_FILES:
        path = config.DATA_DIR / name
        if path.exists():
            out[name.removesuffix(".json")] = json.loads(path.read_text(encoding="utf-8"))
    return out
