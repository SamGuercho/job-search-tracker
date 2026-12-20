"""Card index: every flashcard and likely question of every application, searchable by keyword (SQLite FTS5, BM25).

Decks live per interview and a card is known by its exact question, so on their own they can't answer "what does
the candidate already know about this field?". The index puts them side by side:

- the saved cards (saved_cards.py), with their state (learnt, weak, new) and whether an interviewer asked them;
- the current deck of every interview (its prep's cards and the approved research cards), without the cards the user
  flagged 👎, with the latest answer to each;
- the likely questions and sensitive points of every interview prep (kind "question").

A card is one row, by its question (a saved card wins over the same card in a deck). The index is built in memory
on each use: a user has a few thousand rows at most, so there is nothing to keep in step.

Two uses: `for_brief` picks the saved and answered cards that match the new job's domain map (a query per syllabus
concept), for the next interview prep; `search` answers a free query (the assistant's cards.search).

An "applied" card states facts about one company: shown for another company, it is a question pattern, not a fact.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from . import companies, flashcards, prep, research, saved_cards

STOPWORDS = set("""a an and are as at be by can do does for from how in is it its of on or the to vs what when where
which who why with your you""".split())
WEIGHTS = (3.0, 1.0, 1.0, 2.0)   # bm25 column weights: question, answer, key_points, topic
PER_CONCEPT = 3                  # cards kept per syllabus concept


@dataclass
class Row:
    kind: str                    # card | question
    question: str
    answer: str = ""
    key_points: list[str] = field(default_factory=list)
    topic: str = ""
    area: str = ""
    layer: str = ""
    basis: str = ""
    company_id: str = ""
    company: str = ""
    step: str = ""
    step_name: str = ""
    state: str = ""              # learnt | weak | new (cards); "" for questions
    asked: bool = False          # asked in a real interview
    liked: bool = False
    saved_id: str = ""           # the saved card's id (cards.saved.mark), when saved

    def view(self) -> dict:
        out = {k: v for k, v in self.__dict__.items() if v not in ("", [], False) or k in ("kind", "question")}
        out.pop("company_id", None)
        return out


def _verdict_state(verdict: str | None) -> str:
    return "new" if verdict is None else "learnt" if verdict == "knew" else "weak"


def rows() -> list[Row]:
    """Every card and question, saved cards first (one row per question)."""
    names = {c.id: c for c in companies.store.load().companies}
    step_name = lambda cid, sid: next((n.name for n in names[cid].process.nodes if n.id == sid), "") \
        if cid in names else ""  # noqa: E731
    out: dict[str, Row] = {}
    for c in saved_cards.store.load().cards:
        if not c.removed:
            out.setdefault(flashcards._key(c.question), Row(
                "card", c.question, c.answer, list(c.key_points), c.topic, c.area, c.layer, c.basis, c.company_id,
                c.company, c.step, c.step_name, saved_cards.state(c), c.asked, c.why == "liked", c.id))

    latest: dict[tuple[str, str], object] = {}
    for p in sorted(prep.store.load().preps, key=lambda p: p.requested_at):
        if p.step and p.status == "done" and p.step_result:
            latest[(p.company_id, p.step)] = p
    pairs = list(latest) + [(j.company_id, j.step) for j in research.store.load().jobs if j.step]
    book = flashcards.store.load()
    answers = {(r.company_id, r.step, flashcards._key(r.question)): r.verdict for r in book.reviews}  # latest wins
    flags = {(r.company_id, r.step, flashcards._key(r.question)): r.rating for r in book.ratings}
    for cid, sid in dict.fromkeys(pairs):
        company = names[cid].name if cid in names else ""
        p = latest.get((cid, sid))
        deck = list(p.step_result.flashcards) if p else []
        deck += research.approved_cards(cid, sid)
        for card in deck:
            key = flashcards._key(card.question)
            if flags.get((cid, sid, key)) == "down":
                continue
            out.setdefault(key, Row(
                "card", card.question, card.answer, list(card.key_points), card.topic, card.area, card.layer,
                card.basis, cid, company, sid, step_name(cid, sid), _verdict_state(answers.get((cid, sid, key))),
                liked=flags.get((cid, sid, key)) == "up"))
        for q in (p.step_result.likely_questions + p.step_result.sensitive_points) if p else []:
            out.setdefault(flashcards._key(q.question), Row(
                "question", q.question, q.how_to_answer, [q.why], "", "", "", "", cid, company, sid,
                step_name(cid, sid)))
    return list(out.values())


class Index:
    def __init__(self, items: list[Row] | None = None):
        self.rows = rows() if items is None else items
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE VIRTUAL TABLE cards USING fts5(question, answer, key_points, topic, "
                        "tokenize='porter unicode61')")
        self.db.executemany("INSERT INTO cards(rowid, question, answer, key_points, topic) VALUES (?, ?, ?, ?, ?)",
                            [(i, r.question, r.answer, "\n".join(r.key_points), r.topic)
                             for i, r in enumerate(self.rows)])

    def __enter__(self) -> Index:
        return self

    def __exit__(self, *exc) -> None:
        self.db.close()

    def query(self, text: str, all_words: bool = False, limit: int = 10) -> list[tuple[Row, float]]:
        """The best rows for `text` (best first, with their BM25 score: lower is better). all_words: every word must
        be in the row (for a short concept name); else any word counts, the rarer ones more."""
        words = [w for w in re.findall(r"\w+", text.lower()) if w not in STOPWORDS]
        if not words:
            return []
        match = (" AND " if all_words else " OR ").join(f'"{w}"' for w in dict.fromkeys(words))
        found = self.db.execute(f"SELECT rowid, bm25(cards, {', '.join(map(str, WEIGHTS))}) AS s FROM cards "
                                "WHERE cards MATCH ? ORDER BY s LIMIT ?", (match, limit)).fetchall()
        return [(self.rows[i], s) for i, s in found]


def search(query: str, company: str = "", kind: str = "", limit: int = 10) -> dict:
    """The cards and likely questions matching `query`, best first (`company`: only that application's)."""
    cid = companies.resolve(company).id if company else ""
    with Index() as index:
        hits = [r for r, _ in index.query(query, limit=max(limit * 5, 50))
                if (not cid or r.company_id == cid) and (not kind or r.kind == kind)]
        return {"results": [r.view() for r in hits[:limit]], "indexed": len(index.rows)}


def _concepts(company) -> list[str]:
    """The new job's domain map: each domain's name, then its syllabus concepts."""
    shared = prep.get(company.id)
    domains = (list(shared.result.domains) if shared and shared.result else []) + prep._added(company.id)
    return list(dict.fromkeys(x for d in domains for x in [d.name, *d.syllabus]))


ORDER = {"weak": 0, "new": 1, "learnt": 2}


def pick(company, limit: int = 60) -> list[tuple[Row, list[str]]]:
    """The cards worth giving the next prep of `company`: saved or answered ones (with a state worth knowing) that
    match a concept of its domain map, or come from the same application (all of them while it has no map). Asked
    in a real interview first, then weak, new and learnt. Each with the concepts it matched."""
    useful = lambda r: r.kind == "card" and (r.saved_id or r.state != "new")  # noqa: E731
    matched: dict[int, list[str]] = {}
    concepts = _concepts(company)
    with Index() as index:
        for concept in concepts:
            hits = [r for r, _ in index.query(concept, all_words=True, limit=PER_CONCEPT * 4) if useful(r)]
            for r in hits[:PER_CONCEPT]:
                matched.setdefault(id(r), []).append(concept)
    keep = [r for r in index.rows if useful(r) and (not concepts or id(r) in matched or r.company_id == company.id)]
    keep.sort(key=lambda r: (not r.asked, ORDER.get(r.state, 1), not r.liked, -len(matched.get(id(r), []))))
    return [(r, matched.get(id(r), [])) for r in keep[:limit]]


def for_brief(company, limit: int = 60) -> str:
    """`pick` as lines for the prep brief."""
    lines = []
    for r, concepts in pick(company, limit):
        tags = [{"new": "not answered yet"}.get(r.state, r.state)]
        tags += (["asked in a real interview"] if r.asked else []) + (["liked"] if r.liked else [])
        where = f"from {r.company}" if r.company_id != company.id else "this application"
        extra = [where] + ([f"matches: {', '.join(concepts)}"] if concepts else [])
        lines.append(f"- [{', '.join(tags)}] {r.topic}: {r.question} ({'; '.join(extra)})")
    return "\n".join(lines)
