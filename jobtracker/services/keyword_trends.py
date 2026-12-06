"""Keyword trends, stored over time: what each user applies to, and how often the job market asks for it.

Stored only for now (no page yet): one snapshot a week, so that later features can read trends instead of a single
moment (what the user is interested in, which skills are rising in the roles they target, gaps worth learning).

- **Interests** (per user, `keyword_trends.json` in their data folder): their applications counted by role family
  (from the position's title) and the keywords their jobs asked for (keyword_stats), at that date.
- **Market** (per user, same file): how many postings on public job boards ask for each of *that user's* keywords
  (their application keywords, requirement terms and master CV vocabulary), overall and per role family. Counted per
  user so nobody's keywords end up in a file another person reads.
- **Market shape** (shared, `market_trends.json` in the owner's data folder): postings per role family and per
  board, nothing personal.

Where postings come from: big job sites (LinkedIn, Indeed) give no access to their postings and forbid scraping them,
and their published "skills on the rise" lists are yearly reports, not data. Greenhouse, Lever and Ashby publish each
company's whole board as public JSON (the endpoints the app already reads jobs from): the companies in
distill/seeds/companies.json plus the boards Ezri learned from the users' job links. Fetched politely, one request
per second, once a week. Counting is a whole-word search of known keywords: it costs nothing (no AI).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import Counter
from datetime import date

from pydantic import BaseModel

from .. import config, users
from ..storage import JsonDocument, UserDocument
from . import companies, keyword_stats, master_cv

log = logging.getLogger(__name__)

KEEP_INTEREST_KEYWORDS = 150   # the user's most asked keywords kept per snapshot
MIN_POSTING_CHARS = 400        # shorter "postings" are stubs (a title and a link), not job descriptions
MAX_POSTING_CHARS = 8000       # enough for the requirements; keeps tens of thousands of postings light in memory


class Interests(BaseModel):
    applications: int = 0
    families: dict[str, int] = {}     # role family -> applications
    keywords: list[dict] = []         # keyword_stats.stats() rows: {keyword, applications, required, in_cv}


class MarketCounts(BaseModel):
    postings: int = 0                 # postings searched
    boards: int = 0
    keywords: dict[str, dict] = {}    # keyword -> {"postings": n, "families": {family: n}}; 0 = searched, not found


class Snapshot(BaseModel):
    date: str
    interests: Interests = Interests()
    market: MarketCounts | None = None   # None when the boards couldn't be read that week


class TrendBook(BaseModel):
    snapshots: list[Snapshot] = []


class MarketShape(BaseModel):
    date: str
    postings: int = 0
    boards: int = 0
    families: dict[str, int] = {}
    per_board: dict[str, int] = {}    # "greenhouse/stripe" -> postings


class MarketBook(BaseModel):
    snapshots: list[MarketShape] = []


store = UserDocument("keyword_trends.json", TrendBook)
_market_docs: dict = {}


def _market() -> JsonDocument:
    path = config.DATA_DIR / "market_trends.json"
    if path not in _market_docs:
        _market_docs[path] = JsonDocument(path, MarketBook)
    return _market_docs[path]


# --------------------------------------------------------------------------- interests

def role_family(title: str) -> str:
    from ..distill.lexicon import role_family as family
    return family(title)


def interests() -> Interests:
    """The current user's applications by role family and the keywords their jobs asked for."""
    apps = companies.list_companies()
    families = Counter(role_family(c.position) for c in apps if c.position)
    rows = keyword_stats.stats()[:KEEP_INTEREST_KEYWORDS]
    return Interests(applications=len(apps), families=dict(families.most_common()), keywords=rows)


def vocabulary() -> list[str]:
    """The keywords worth counting in the market for the current user: what their jobs asked for and what their
    master CV says. Generic words (data, team…) are left out: every posting has them."""
    words = {r["keyword"].strip() for r in keyword_stats.stats()}
    words |= set(master_cv.keyword_vocabulary())
    generic = {g.lower() for g in master_cv.GENERIC_TERMS}
    return sorted({w for w in words if len(w) > 1 and w.lower() not in generic}, key=str.lower)


# --------------------------------------------------------------------------- market

def boards() -> list[tuple[str, str]]:
    """(platform, account) of every public board to read: the seed list and the boards learned from job links."""
    from ..distill.lexicon import PLATFORMS
    found: dict[tuple[str, str], None] = {}
    seeds = config.DISTILL_DIR / "seeds" / "companies.json"
    if seeds.exists():
        for c in json.loads(seeds.read_text(encoding="utf-8")):
            found[(c["platform"], c["account"])] = None
    try:
        from .jobs import _boards
        for b in _boards().load().sites.values():
            found[(b.platform, b.account)] = None
    except Exception as e:  # a damaged job_boards.json must not stop the trends
        log.warning("Known job boards unreadable: %s", e)
    return [b for b in found if b[0] in PLATFORMS]


def collect(board_list: list[tuple[str, str]] | None = None, pause: float = 1.0) -> list[dict]:
    """Every posting of every board, deduplicated: [{board, family, text}] (text = title + description, lower case).
    A board that fails is skipped."""
    from ..distill.lexicon import board
    postings, seen = [], set()
    for platform, account in board_list if board_list is not None else boards():
        try:
            jobs = board(platform, account)
        except Exception as e:
            log.info("Board %s/%s unreadable: %s", platform, account, type(e).__name__)
            jobs = []
        for j in jobs:
            text = j.get("text") or ""
            key = ((j.get("title") or "").lower(), text[:400])
            if len(text) < MIN_POSTING_CHARS or key in seen:
                continue
            seen.add(key)
            postings.append({"board": f"{platform}/{account}", "family": role_family(j.get("title", "")),
                             "text": f"{j.get('title', '')}\n{text[:MAX_POSTING_CHARS]}".lower()})
        time.sleep(pause)
    return postings


def shape(postings: list[dict], today: str | None = None) -> MarketShape:
    return MarketShape(date=today or date.today().isoformat(), postings=len(postings),
                       boards=len({p["board"] for p in postings}),
                       families=dict(Counter(p["family"] for p in postings).most_common()),
                       per_board=dict(Counter(p["board"] for p in postings).most_common()))


def _pattern(term: str) -> re.Pattern:
    """Whole-word, case-insensitive: "R" doesn't match "React", "C++" and "Node.js" match as written."""
    return re.compile(r"(?<![\w+#.])" + re.escape(term.lower()) + r"(?![\w+#])")


def count(postings: list[dict], terms: list[str]) -> MarketCounts:
    """How many postings mention each term, overall and per role family. Every term is listed, 0 included, so a
    later snapshot can tell "not asked" from "not searched"."""
    out: dict[str, dict] = {}
    for term in terms:
        rx = _pattern(term)
        families: Counter = Counter(p["family"] for p in postings if rx.search(p["text"]))
        out[term] = {"postings": sum(families.values()), "families": dict(families.most_common())}
    return MarketCounts(postings=len(postings), boards=len({p["board"] for p in postings}), keywords=out)


# --------------------------------------------------------------------------- snapshots

def _save(book_doc, snap) -> None:
    """Keep one snapshot per date (a second run the same day replaces the first)."""
    with book_doc.transaction() as book:
        book.snapshots = [s for s in book.snapshots if s.date != snap.date] + [snap]


def snapshot(postings: list[dict] | None, today: str | None = None) -> Snapshot:
    """Store the current user's snapshot. `postings` None = the boards couldn't be read (interests only)."""
    snap = Snapshot(date=today or date.today().isoformat(), interests=interests(),
                    market=count(postings, vocabulary()) if postings else None)
    _save(store, snap)
    return snap


def people() -> list[str]:
    """The owner ("") and every other user with a data folder."""
    out = [""]
    if users.enabled() and config.USERS_DIR.exists():
        out += [p.name for p in sorted(config.USERS_DIR.iterdir()) if (p / "data").is_dir()]
    return out


def run_once(board_list: list[tuple[str, str]] | None = None, pause: float = 1.0) -> dict:
    """Read the boards once, store the market shape, then each user's snapshot."""
    try:
        postings = collect(board_list, pause)
    except Exception as e:
        log.warning("Job boards unreadable: %s", e)
        postings = []
    today = date.today().isoformat()
    if postings:
        _save(_market(), shape(postings, today))
    done = 0
    for person in people():
        with users.acting_as(person):
            try:
                snapshot(postings or None, today)
                done += 1
            except Exception as e:  # one person's problem must not stop the others'
                log.warning("Keyword trends failed for %s: %s", person or "the owner", e)
    return {"date": today, "postings": len(postings), "people": done}


def due(today: date | None = None) -> bool:
    """True when the owner's last snapshot is TRENDS_EVERY_DAYS old or more (or there is none)."""
    try:
        with users.acting_as(""):
            snaps = store.load().snapshots
    except Exception:
        return True
    if not snaps:
        return True
    last = date.fromisoformat(max(s.date for s in snaps))
    return ((today or date.today()) - last).days >= config.TRENDS_EVERY_DAYS


def history(keyword: str | None = None, limit: int = 12) -> dict:
    """The current user's last snapshots. With `keyword`: that keyword over time (applications asking for it, and
    the share of market postings mentioning it)."""
    snaps = store.load().snapshots[-limit:]
    if not keyword:
        return {"snapshots": [s.model_dump(mode="json") for s in snaps]}
    k = keyword.strip().lower()
    points = []
    for s in snaps:
        row = next((r for r in s.interests.keywords if r["keyword"].lower() == k), None)
        m = next((v for t, v in (s.market.keywords.items() if s.market else []) if t.lower() == k), None)
        points.append({"date": s.date, "applications": row["applications"] if row else 0,
                       "market_postings": m["postings"] if m else None,
                       "market_share": round(m["postings"] / s.market.postings, 4) if m and s.market.postings else None})
    return {"keyword": keyword, "points": points}


_started = False


def start() -> None:
    """Background snapshots (once per process), unless JOBTRACKER_TRENDS=0. Checks daily whether one is due."""
    global _started
    if _started or not config.TRENDS:
        return
    _started = True

    def loop():
        time.sleep(300)  # let the app start (and the mail check run) first
        while True:
            try:
                if due():
                    result = run_once()
                    log.info("Keyword trends stored: %s", result)
            except Exception as e:
                log.warning("Keyword trends failed: %s", e)
            time.sleep(86400)

    threading.Thread(target=loop, daemon=True, name="keyword-trends").start()
