"""Card index: every flashcard and likely question of every application, searchable, and cards grouped by concept.

Decks live per interview and a card is known by its exact question, so on their own they can't answer "what does
the candidate already know about this field?". The index puts them side by side:

- the saved cards (saved_cards.py), with their state (learnt, weak, new) and whether an interviewer asked them;
- the current deck of every interview (its prep's cards and the approved research cards), without the cards the user
  flagged 👎, with the latest answer to each;
- the likely questions and sensitive points of every interview prep (kind "question").

A card is one row per deck, by its question (a saved card wins over the same card of its own deck; the same question
in two decks is two rows, of one concept). The index is built in memory on each use: a user has a few thousand rows
at most. Search is by keyword (SQLite FTS5, BM25) and, when embeddings
are available (card_vectors.py: an OpenAI key), by meaning too, the two rankings fused.

Concepts: with embeddings, cards worded differently but testing the same thing ("What is a hazard rate?", "Define
the hazard function") form one concept, with one state: that of its most recently answered card. A card joins a
concept (of the same family: foundation cards across all decks, applied cards within one company) when it asks the
same question, or is very close to the concept's first card (SAME_CONCEPT, set high on purpose: a wrong merge would
hide a weak card behind a learnt one, a missed merge only repeats a concept). For pairs a little less close (from
JUDGE_FROM) the cheap model decides (concept_judge.py: each verdict is kept). Without embeddings, only the same
question makes one concept.

Two uses: `for_brief` picks the concepts that match the new job's domain map (keyword and meaning, per syllabus
concept), for the next interview prep; `search` answers a free query (the assistant's cards.search).

An "applied" card states facts about one company: shown for another company, it is a question pattern, not a fact.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from .. import users
from ..logs import log
from . import card_vectors, companies, concept_judge, flashcards, prep, research, saved_cards

STOPWORDS = set("""a an and are as at be by can do does for from how in is it its of on or the to vs what when where
which who why with your you""".split())
WEIGHTS = (3.0, 1.0, 1.0, 2.0)   # bm25 column weights: question, answer, key_points, topic
PER_CONCEPT = 3                  # cards kept per syllabus concept
# Cosine similarities with card_vectors' model, set on `eval cards` (2026-12-20): two cards are one concept from
# SAME_CONCEPT (different concepts reached 0.68 there); between JUDGE_FROM and SAME_CONCEPT the cheap model decides
# (concept_judge.py). A syllabus concept or a query is about a card close to its best match: within RELEVANT_MARGIN
# of it, and above RELEVANT_FLOOR (a short text scores 0.26 to 0.72 on its right card: no fixed bar works).
SAME_CONCEPT = 0.72
JUDGE_FROM = 0.52
RELEVANT_FLOOR = 0.35
RELEVANT_MARGIN = 0.06
RRF_K = 60                       # reciprocal rank fusion of the keyword and meaning rankings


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
    answered_at: str = ""        # the latest answer to it
    due: str = ""                # a saved card's next review (YYYY-MM-DD)

    @property
    def known(self) -> bool:
        """Saved or answered: its state says something about the candidate."""
        return self.kind == "card" and bool(self.saved_id or self.state != "new")

    def text(self) -> str:
        """What is embedded: the topic, question and expected answer."""
        return "\n".join(x for x in (f"{self.topic}: {self.question}" if self.topic else self.question, self.answer) if x)

    def view(self) -> dict:
        out = {k: v for k, v in self.__dict__.items() if v not in ("", [], False) or k in ("kind", "question")}
        out.pop("company_id", None)
        return out


@dataclass
class Concept:
    rows: list[Row]

    @property
    def lead(self) -> Row:
        """The card that stands for it: asked in an interview, else the latest answered, else the first."""
        return max(self.rows, key=lambda r: (r.asked, r.answered_at, bool(r.saved_id)))

    @property
    def state(self) -> str:
        answered = [r for r in self.rows if r.answered_at]
        return max(answered, key=lambda r: r.answered_at).state if answered else self.lead.state

    @property
    def asked(self) -> bool:
        return any(r.asked for r in self.rows)

    @property
    def liked(self) -> bool:
        return any(r.liked for r in self.rows)

    @property
    def known(self) -> bool:
        return any(r.known for r in self.rows)


def _family(r: Row) -> tuple:
    """The cards that can be one concept: foundation cards (the field's general knowledge) across every deck; applied
    cards (the field at one company, the company, the role) only within the same company, and never with foundation
    cards: an applied card on a learnt concept is a new thing to know, as the prep brief asks for."""
    return ("foundation",) if r.layer == "foundation" else (r.layer, r.company_id)


def _verdict_state(verdict: str | None) -> str:
    return "new" if verdict is None else "learnt" if verdict == "knew" else "weak"


def rows() -> list[Row]:
    """Every card and question, saved cards first (one row per question)."""
    names = {c.id: c for c in companies.store.load().companies}
    step_name = lambda cid, sid: next((n.name for n in names[cid].process.nodes if n.id == sid), "") \
        if cid in names else ""  # noqa: E731
    book = flashcards.store.load()
    answers = {(r.company_id, r.step, flashcards._key(r.question)): r for r in book.reviews}  # latest wins
    last_answer = {flashcards._key(r.question): r.at for r in book.reviews}
    flags = {(r.company_id, r.step, flashcards._key(r.question)): r.rating for r in book.ratings}
    out: dict[tuple, Row] = {}
    for c in saved_cards.store.load().cards:
        if not c.removed:
            key = flashcards._key(c.question)
            out.setdefault((c.company_id, c.step, key), Row(
                "card", c.question, c.answer, list(c.key_points), c.topic, c.area, c.layer, c.basis, c.company_id,
                c.company, c.step, c.step_name, saved_cards.state(c), c.asked, c.why == "liked", c.id,
                c.reviews[-1].at if c.reviews else last_answer.get(key, "") if c.verdict else "", c.due))

    latest: dict[tuple[str, str], object] = {}
    for p in sorted(prep.store.load().preps, key=lambda p: p.requested_at):
        if p.step and p.status == "done" and p.step_result:
            latest[(p.company_id, p.step)] = p
    pairs = list(latest) + [(j.company_id, j.step) for j in research.store.load().jobs if j.step]
    for cid, sid in dict.fromkeys(pairs):
        company = names[cid].name if cid in names else ""
        p = latest.get((cid, sid))
        deck = list(p.step_result.flashcards) if p else []
        deck += research.approved_cards(cid, sid)
        for card in deck:
            key = flashcards._key(card.question)
            if flags.get((cid, sid, key)) == "down":
                continue
            answer = answers.get((cid, sid, key))
            out.setdefault((cid, sid, key), Row(
                "card", card.question, card.answer, list(card.key_points), card.topic, card.area, card.layer,
                card.basis, cid, company, sid, step_name(cid, sid), _verdict_state(answer and answer.verdict),
                liked=flags.get((cid, sid, key)) == "up", answered_at=answer.at if answer else ""))
        for q in (p.step_result.likely_questions + p.step_result.sensitive_points) if p else []:
            out.setdefault(("question", flashcards._key(q.question)), Row(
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
        self.vecs = card_vectors.embed([r.text() for r in self.rows])   # None: keyword only
        self.concept_of = self._group()

    def __enter__(self) -> Index:
        return self

    def __exit__(self, *exc) -> None:
        self.db.close()

    def _group(self) -> list[Concept]:
        """Group, ask the judge about the pairs too close to call, and group again with its verdicts (pairs left
        unjudged by its budget wait for the next build)."""
        concept_of, unsure = self._group_with(concept_judge.known())
        if unsure and concept_judge.judge(unsure):
            concept_of, _ = self._group_with(concept_judge.known())
        return concept_of

    def _group_with(self, verdicts: dict[str, bool]) -> tuple[list[Concept], list[tuple[str, str]]]:
        """Each row's concept: a card joins the closest concept of its family (`_family`) whose first card is the
        same concept (within SAME_CONCEPT, or between JUDGE_FROM and SAME_CONCEPT and judged the same), saved and
        answered cards first (so they found the concepts); questions stay on their own. Also the pairs in that band
        not judged yet, closest first."""
        concept_of: list[Concept | None] = [None] * len(self.rows)
        leads_of: dict[tuple, list[int]] = {}
        lead_by_question: dict[tuple, int] = {}
        unsure: list[tuple[float, str, str]] = []
        order = sorted(range(len(self.rows)), key=lambda i: (self.rows[i].kind != "card", not self.rows[i].known))
        for i in order:
            r = self.rows[i]
            family = _family(r)
            leads = leads_of.setdefault(family, [])
            twin = lead_by_question.get((family, flashcards._key(r.question))) if r.kind == "card" else None
            if twin is not None:                       # the same question in another deck
                concept_of[twin].rows.append(r)
                concept_of[i] = concept_of[twin]
                continue
            if r.kind == "card" and self.vecs is not None and leads:
                sims = self.vecs[leads] @ self.vecs[i]
                same = []
                for n in np.argsort(-sims):
                    sim, lead = float(sims[n]), self.rows[leads[n]]
                    if sim < JUDGE_FROM:
                        break
                    if sim >= SAME_CONCEPT:
                        same.append(n)
                        continue
                    verdict = verdicts.get(concept_judge.key(lead.text(), r.text()))
                    if verdict:
                        same.append(n)
                    elif verdict is None and (lead.known or r.known):
                        unsure.append((sim, lead.text(), r.text()))
                if same:
                    concept = concept_of[leads[same[0]]]
                    concept.rows.append(r)
                    concept_of[i] = concept
                    continue
            concept_of[i] = Concept([r])
            if r.kind == "card":
                leads.append(i)
                lead_by_question[(family, flashcards._key(r.question))] = i
        return concept_of, [(a, b) for _, a, b in sorted(unsure, key=lambda x: -x[0])]

    def concepts(self) -> list[Concept]:
        return list({id(c): c for c in self.concept_of}.values())

    def keyword(self, text: str, all_words: bool = False, limit: int = 10) -> list[int]:
        """Row numbers best matching `text` by keyword. all_words: every word must be in the row (for a short
        concept name); else any word counts, the rarer ones more."""
        words = [w for w in re.findall(r"\w+", text.lower()) if w not in STOPWORDS]
        if not words:
            return []
        match = (" AND " if all_words else " OR ").join(f'"{w}"' for w in dict.fromkeys(words))
        found = self.db.execute(f"SELECT rowid, bm25(cards, {', '.join(map(str, WEIGHTS))}) AS s FROM cards "
                                "WHERE cards MATCH ? ORDER BY s, rowid LIMIT ?", (match, limit)).fetchall()
        return [i for i, _ in found]

    def meaning(self, texts: list[str], limit: int = 10) -> list[list[int]]:
        """For each text, the row numbers closest in meaning (near its best match: RELEVANT_MARGIN, RELEVANT_FLOOR),
        best first ([] without embeddings)."""
        q = card_vectors.embed(texts) if texts and self.vecs is not None and len(self.rows) else None
        if q is None:
            return [[] for _ in texts]
        out = []
        for sims in q @ self.vecs.T:
            best = np.argsort(-sims, kind="stable")[:limit]   # equal: in row order, saved cards first
            bar = max(RELEVANT_FLOOR, float(sims[best[0]]) - RELEVANT_MARGIN) if len(best) else 1.0
            out.append([int(i) for i in best if sims[i] >= bar])
        return out

    def query(self, text: str, limit: int = 10) -> list[Row]:
        """The best rows for a free query: the keyword and meaning rankings fused (reciprocal rank fusion)."""
        score: dict[int, float] = {}
        for ranking in (self.keyword(text, limit=limit), self.meaning([text], limit=limit)[0]):
            for rank, i in enumerate(ranking):
                score[i] = score.get(i, 0) + 1 / (RRF_K + rank)
        return [self.rows[i] for i in sorted(score, key=lambda i: -score[i])]


def search(query: str, company: str = "", kind: str = "", limit: int = 10) -> dict:
    """The cards and likely questions matching `query`, best first (`company`: only that application's). Each card
    with its concept's state and the other wordings of it the candidate has seen."""
    cid = companies.resolve(company).id if company else ""
    with Index() as index:
        hits = [r for r in index.query(query, limit=max(limit * 5, 50))
                if (not cid or r.company_id == cid) and (not kind or r.kind == kind)]
        hits = list({flashcards._key(r.question): r for r in reversed(hits)}.values())[::-1]  # one per question
        concept = {id(r): c for r, c in zip(index.rows, index.concept_of, strict=True)}
        results = []
        for r in hits[:limit]:
            c = concept[id(r)]
            others = list(dict.fromkeys(x.question for x in c.rows if x.question != r.question))
            extra = {"concept_state": c.state, "other_wordings": others} \
                if r.kind == "card" and len(c.rows) > 1 else {}
            results.append({**r.view(), **extra})
        return {"results": results, "indexed": len(index.rows), "by_meaning": index.vecs is not None}


def _concepts(company) -> list[str]:
    """The new job's domain map: each domain's name, then its syllabus concepts."""
    shared = prep.get(company.id)
    domains = (list(shared.result.domains) if shared and shared.result else []) + prep._added(company.id)
    return list(dict.fromkeys(x for d in domains for x in [d.name, *d.syllabus]))


ORDER = {"weak": 0, "new": 1, "learnt": 2}


def match_syllabus(index: Index, names: list[str], company_id: str = "") -> dict[str, list[Concept]]:
    """For each syllabus concept, the PER_CONCEPT best concepts the candidate knows (a card saved or answered) that
    it is about, by keyword (every word) or meaning, best first. Only foundation concepts, and applied ones of
    `company_id`: another company's applied cards state its facts."""
    def eligible(c: Concept) -> bool:
        return c.known and (_family(c.rows[0]) == ("foundation",) or c.rows[0].company_id == company_id)

    out: dict[str, list[Concept]] = {}
    for name, near in zip(names, index.meaning(names, limit=PER_CONCEPT * 4), strict=True):
        found: list[Concept] = []
        for i in dict.fromkeys(index.keyword(name, all_words=True, limit=PER_CONCEPT * 4) + near):
            c = index.concept_of[i]
            if eligible(c) and all(c is not x for x in found):
                found.append(c)
                if len(found) == PER_CONCEPT:
                    break
        out[name] = found
    return out


def pick(company, limit: int = 60) -> list[tuple[Concept, list[str]]]:
    """The concepts worth giving the next prep of `company`: known ones that match a concept of its domain map
    (`match_syllabus`), or come from the same application (all of them while it has no map). Asked in a real
    interview first, then weak, new and learnt. Each with the syllabus concepts it matched."""
    syllabus = _concepts(company)
    matched: dict[int, list[str]] = {}
    with Index() as index:
        for name, concepts in match_syllabus(index, syllabus, company.id).items():
            for c in concepts:
                matched.setdefault(id(c), []).append(name)
        own = lambda c: any(r.company_id == company.id for r in c.rows)  # noqa: E731
        keep = [c for c in index.concepts() if c.known and (
            id(c) in matched or own(c) or (not syllabus and _family(c.rows[0]) == ("foundation",)))]
    keep.sort(key=lambda c: (not c.asked, ORDER.get(c.state, 1), not c.liked, -len(matched.get(id(c), []))))
    return [(c, matched.get(id(c), [])) for c in keep[:limit]]


def for_brief(company, limit: int = 60) -> str:
    """`pick` as lines for the prep brief: one line per concept."""
    lines = []
    for c, names in pick(company, limit):
        r = c.lead
        tags = [{"new": "not answered yet"}.get(c.state, c.state)]
        tags += (["asked in a real interview"] if c.asked else []) + (["liked"] if c.liked else [])
        where = f"from {r.company}" if r.company_id != company.id else "this application"
        extra = [where] + ([f"matches: {', '.join(names)}"] if names else [])
        if len(c.rows) > 1:
            others = list(dict.fromkeys(x.question for x in c.rows if x.question != r.question))
            if others:
                extra.append(f"also seen as: {' / '.join(others)}")
        lines.append(f"- [{', '.join(tags)}] {r.topic}: {r.question} ({'; '.join(extra)})")
    return "\n".join(lines)


# ------------------------------------------------------------------ answered elsewhere

FRESH_DAYS = 14    # a right answer not on a saved card's schedule counts as fresh this long
_cache: dict[str, tuple[tuple, dict]] = {}
_locks: dict[str, threading.Lock] = {}   # one per user: a slow first build (API calls) blocks only that user


def _fresh(r: Row) -> bool:
    """A right answer that still holds: its saved card isn't due for review yet, or it is under FRESH_DAYS old."""
    if r.state != "learnt":
        return False
    if r.saved_id and r.due:
        return r.due > date.today().isoformat()
    return r.answered_at[:10] >= (date.today() - timedelta(days=FRESH_DAYS)).isoformat()


def _sources() -> tuple:
    """What the map is built from (their modification times): it is rebuilt when one changes."""
    paths = [saved_cards.store.path, prep.store.path, flashcards.store.path, research.store.path,
             companies.store.path, concept_judge.store.path, users.data_dir() / card_vectors.FILENAME]
    return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in paths) + (date.today().isoformat(),)


def _build() -> dict[tuple[str, str, str], dict]:
    out = {}
    with Index() as index:
        for c in index.concepts():
            answered = [r for r in c.rows if r.kind == "card" and r.answered_at]
            if not answered:
                continue
            for r in c.rows:
                others = [x for x in answered if (x.company_id, x.step) != (r.company_id, r.step)]
                if not others:
                    continue
                x = max(others, key=lambda x: x.answered_at)
                out[(r.company_id, r.step, flashcards._key(r.question))] = {
                    "state": x.state, "fresh": _fresh(x), "company": x.company, "step_name": x.step_name,
                    "question": x.question, "same_company": x.company_id == r.company_id, "at": x.answered_at[:10]}
    return out


def elsewhere(company_id: str, step: str) -> dict[str, dict]:
    """For the cards of one interview's deck (by question key): the latest answer to the same concept in another
    deck (another company, or another interview of this one): its state, whether it is still fresh (`_fresh`),
    where and when. Cached until the cards, answers or embeddings change."""
    where = str(users.data_dir())
    with _locks.setdefault(where, threading.Lock()):
        hit = _cache.get(where)
        if hit and hit[0] == _sources():
            built = hit[1]
        else:
            built = _build()
            _cache[where] = (_sources(), built)   # after the build: it may have written vectors or verdicts
    return {k[2]: v for k, v in built.items() if k[0] == company_id and k[1] == step}


def warm() -> None:
    """Build the map in the background (new cards get embedded and judged there), so the deck opens at once."""
    if not card_vectors.available():
        return
    user = users.current()

    def run() -> None:
        try:
            with users.acting_as(user):
                elsewhere("", "")
        except Exception as e:
            log.warning("Card index warm-up failed: %s", e)

    threading.Thread(target=run, daemon=True, name="card-index-warm").start()
