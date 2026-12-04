"""Phase 3, step 0: real job postings from public job boards, the ground the synthetic data stands on.

Greenhouse, Lever and Ashby publish each company's whole board as JSON, with descriptions: one request per company
(the endpoints the app already reads single jobs from, jobtracker/services/jobs.py). Boards are cached on disk
(distill/data/boards, git-ignored) and fetched politely (one request per second at most).

  probe     which candidate slugs are live boards (distill/seeds/companies.json keeps the ones that answer)
  collect   fetch the boards, keep at most N postings per company and role family, tag each with a role family
  lines     the requirement lines of a posting (the bullets under "Requirements", "What you'll bring", …)

Keywords are extracted from the postings by a model (extract.py), not here: this module costs nothing.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path

from .. import config

PLATFORMS = ("greenhouse", "lever", "ashby")

# Role families: (family, title pattern). First match wins, so specific ones come before broad ones.
FAMILIES: list[tuple[str, str]] = [
    ("security-engineering", r"secur|cyber|soc analyst|penetration|pentest|threat|vulnerab|appsec|\biam\b|\bgrc\b|"
                             r"incident respon|red team|blue team|malware|forensic"),
    ("ml-engineering", r"machine learning|\bml\b|\bmle\b|deep learning|computer vision|\bnlp\b|\bllm|ai engineer|"
                       r"applied scien|research scien|\bai\b.*engineer|perception"),
    ("data-science", r"data scien|decision scien|quantitative|statistic|econometric"),
    ("data-engineering", r"data engineer|analytics engineer|data platform|etl|data infra|big data"),
    ("data-analytics", r"data analyst|business intelligence|\bbi\b|analytics|insights analyst|reporting analyst"),
    ("sre-devops", r"\bsre\b|site reliab|devops|platform engineer|infrastructure engineer|cloud engineer|"
                   r"production engineer|devsecops|kubernetes|release engineer|build engineer"),
    ("embedded-hardware", r"embedded|firmware|hardware|fpga|\basic\b|electrical|rf engineer|pcb|silicon|\bchip|"
                          r"verification engineer|mechanical|robotics|controls engineer|avionics|optical"),
    ("mobile", r"\bios\b|android|mobile|react native|flutter"),
    ("frontend", r"front.?end|\bui engineer|web developer|javascript|\breact\b|angular|\bvue\b"),
    ("qa-test", r"\bqa\b|quality assurance|test engineer|\bsdet\b|automation engineer|test automation|validation"),
    ("backend", r"back.?end|server|\bapi\b|distributed systems|java\b|golang|\bgo\b engineer|python engineer|"
                r"\.net|c\+\+|rust"),
    ("fullstack", r"full.?stack"),
    ("software-engineering", r"software|developer|engineer(ing)? (i|ii|iii|iv)\b|swe\b|programmer|"
                             r"member of technical|"
                             r"(principal|staff|senior|lead) engineer"),
    ("engineering-management", r"engineering (manager|director)|head of engineering|vp.*engineering|"
                               r"director.*engineering|\bcto\b|tech lead|team lead"),
    ("sales", r"sales|account executive|business development|\bbdr\b|\bsdr\b|partnerships|channel"),
    ("marketing", r"marketing|growth|seo|content|brand|communications|demand gen|product marketing|social media"),
    ("finance", r"financ|account(ant|ing)|controller|fp&a|tax|treasury|payroll|audit|billing"),
    ("it-support", r"\bit\b|helpdesk|help desk|desktop support|system administrator|sysadmin|it support|"
                   r"endpoint|network engineer|network administrator"),
    ("technical-support", r"technical support|support engineer|customer support|support specialist|"
                          r"technical account manag|escalation"),
    ("customer-success", r"customer success|account manager|implementation|onboarding|customer experience|"
                         r"client services"),
    ("solutions-engineering", r"solutions? (engineer|architect|consultant)|sales engineer|pre.?sales|"
                              r"field engineer|forward deployed"),
    ("product-management", r"product manager|product owner|product lead|head of product|group product"),
    ("product-design", r"design|ux|ui/ux|user research|researcher"),
    ("technical-writing", r"technical writer|documentation|content developer|developer advocate|devrel|"
                          r"developer relations"),
    ("program-management", r"program manager|project manager|tpm\b|delivery manager|scrum|agile coach"),
    ("health-clinical", r"clinical|nurse|physician|medical|pharmac|patient|care coordinator|therap|phlebotom|"
                        r"biostatist|epidemiolog|healthcare (analyst|specialist|data)|health informatic"),
    ("regulatory-quality", r"regulatory|quality (engineer|manager|specialist)|compliance|qms|validation specialist"),
    ("life-sciences", r"biolog|chemist|\blab\b|laborator|assay|genomic|bioinformat|protein|research associate"),
    ("people-ops", r"recruit|talent|people|hr\b|human resources|hrbp|learning and development|total rewards"),
    ("operations", r"operations|ops\b|supply chain|logistics|procurement|facilities|workplace|office manager"),
    ("legal", r"legal|counsel|paralegal|privacy|attorney|contracts"),
]
_FAMILY_RE = [(f, re.compile(p, re.I)) for f, p in FAMILIES]

_REQ_HEAD = re.compile(r"(requirement|qualification|what you('|’)?ll (bring|need)|what we('|’)?re looking for|"
                       r"you have|you bring|you might|about you|skills|experience|must have|nice to have|"
                       r"bonus|preferred|who you are|what you('|’)?ll do|responsibilit|in this role)", re.I)


def data_dir() -> Path:
    return config.DISTILL_DIR / "data"


def role_family(title: str) -> str:
    for family, pattern in _FAMILY_RE:
        if pattern.search(title or ""):
            return family
    return "other"


def lines(text: str, limit: int = 40) -> list[str]:
    """Requirement and responsibility bullets of a posting: lines in a section whose heading matches _REQ_HEAD,
    plus any bullet-looking line, 25–300 characters."""
    out, in_section = [], False
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("•·-*–▪◦ ").strip()
        if not line:
            continue
        if len(line) < 80 and _REQ_HEAD.search(line) and not line.endswith("."):
            in_section = True
            continue
        bullet = raw.strip()[:1] in "•·-*–▪◦"
        if (in_section or bullet) and 25 <= len(line) <= 300:
            out.append(line)
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------- fetching

def _get(url: str, max_bytes: int = 40_000_000):
    from jobtracker.services import jobs
    return jobs._json(url, max_bytes)


def board(platform: str, account: str) -> list[dict]:
    """A company's whole board: [{title, text, location, department, url}]."""
    from jobtracker.services.jobs import _text
    if platform == "greenhouse":
        d = _get(f"https://boards-api.greenhouse.io/v1/boards/{account}/jobs?content=true")
        return [{"title": j.get("title", ""), "text": _text(j.get("content", "")),
                 "location": (j.get("location") or {}).get("name", ""),
                 "department": ", ".join(x.get("name", "") for x in j.get("departments") or []),
                 "url": j.get("absolute_url", "")} for j in d.get("jobs", [])]
    if platform == "lever":
        d = _get(f"https://api.lever.co/v0/postings/{account}?mode=json")
        out = []
        for j in d if isinstance(d, list) else []:
            parts = [j.get("descriptionPlain", "")]
            for section in j.get("lists", []):
                parts += [section.get("text", ""), _text(section.get("content", ""))]
            parts.append(j.get("additionalPlain", ""))
            cats = j.get("categories") or {}
            out.append({"title": j.get("text", ""), "text": "\n".join(p for p in parts if p),
                        "location": cats.get("location", ""), "department": cats.get("team", ""),
                        "url": j.get("hostedUrl", "")})
        return out
    if platform == "ashby":
        d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{account}")
        return [{"title": (j.get("title") or "").strip(),
                 "text": j.get("descriptionPlain") or _text(j.get("descriptionHtml", "")),
                 "location": j.get("location", ""), "department": j.get("department", ""),
                 "url": j.get("jobUrl", "")} for j in d.get("jobs", [])]
    raise ValueError(f"Unknown platform {platform}")


def _cache(platform: str, account: str) -> Path:
    return data_dir() / "boards" / f"{platform}-{re.sub(r'[^A-Za-z0-9_.-]', '_', account)}.json"


def fetch(platform: str, account: str, max_age_days: float = 14, pause: float = 1.0) -> list[dict]:
    path = _cache(platform, account)
    if path.exists() and time.time() - path.stat().st_mtime < max_age_days * 86400:
        return json.loads(path.read_text(encoding="utf-8"))
    time.sleep(pause)
    jobs = board(platform, account)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    return jobs


def probe(candidates: dict[str, list[str]], progress=print) -> list[dict]:
    """Which slugs are live boards with jobs. Returns [{platform, account, jobs}]."""
    live = []
    for platform, slugs in candidates.items():
        for slug in slugs:
            try:
                n = len(fetch(platform, slug))
            except Exception as e:
                progress(f"  {platform}/{slug}: no ({type(e).__name__})")
                continue
            if n:
                live.append({"platform": platform, "account": slug, "jobs": n})
                progress(f"  {platform}/{slug}: {n} jobs")
    return live


def collect(companies: list[dict], per_company_family: int = 6, progress=print) -> list[dict]:
    """Postings from every company, at most `per_company_family` per (company, role family) so that big employers
    and engineering-heavy boards don't drown the rest. Deduplicated by title + first 400 characters of text."""
    postings, seen = [], set()
    for c in companies:
        try:
            jobs = fetch(c["platform"], c["account"])
        except Exception as e:
            progress(f"  {c['platform']}/{c['account']}: {type(e).__name__}")
            continue
        taken: Counter = Counter()
        for j in jobs:
            if len(j.get("text") or "") < 400:
                continue
            fam = role_family(j["title"])
            key = hashlib.sha1((j["title"].lower() + j["text"][:400]).encode()).hexdigest()
            if key in seen or taken[fam] >= per_company_family:
                continue
            seen.add(key)
            taken[fam] += 1
            postings.append({"id": key[:12], "company": c["account"], "platform": c["platform"],
                             "sector": c.get("sector", ""), "family": fam, "title": j["title"],
                             "location": j.get("location", ""), "lines": lines(j["text"]),
                             "text": j["text"][:6000]})
    return postings


def stats(postings: list[dict]) -> dict:
    fam = Counter(p["family"] for p in postings)
    return {"postings": len(postings), "companies": len({p["company"] for p in postings}),
            "families": dict(fam.most_common()),
            "with_lines": sum(1 for p in postings if len(p["lines"]) >= 5)}
