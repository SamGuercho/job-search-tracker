"""Card index: every flashcard and likely question of every application, searchable, and cards grouped by concept.

Decks live per interview and a card is known by its exact question, so on their own they can't answer "what does
the candidate already know about this field?". The index puts them side by side:

- the saved cards (saved_cards.py), with their state (learnt, weak, new) and whether an interviewer asked them;
- the current deck of every interview (its prep's cards and the approved research cards), without the cards the user
  flagged 👎, with the latest answer to each;
- the likely questions and sensitive points of every interview prep (kind "question").

A card is one row, by its question (a saved card wins over the same card in a deck). The index is built in memory
on each use: a user has a few thousand rows at most. Search is by keyword (SQLite FTS5, BM25) and, when embeddings
are available (card_vectors.py: an OpenAI key), by meaning too, the two rankings fused.

Concepts: with embeddings, cards worded differently but testing the same thing ("What is a hazard rate?", "Define
the hazard function") form one concept, with one state: that of its most recently answered card. A card joins a
concept when it is very close to the concept's first card (SAME_CONCEPT, set high on purpose: a wrong merge
would hide a weak card behind a learnt one, a missed merge only repeats a concept). For pairs a little less close
(from JUDGE_FROM) the cheap model decides (concept_judge.py: each verdict is kept). Without embeddings, each card
is its own concept.

Two uses: `for_brief` picks the concepts that match the new job's domain map (keyword and meaning, per syllabus
concept), for the next interview prep; `search` answers a free query (the assistant's cards.search).

An "applied" card states facts about one company: shown for another company, it is a question pattern, not a fact.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

import numpy as np

from . import card_vectors, companies, concept_judge, flashcards, prep, research, saved_cards

STOPWORDS = set("""a an and are as at be by can do does for from how in is it its of on or the to vs what when where
which who why with your you""".split())
WEIGHTS = (3.0, 1.0, 1.0, 2.0)   # bm25 column weights: question, answer, key_points, topic
PER_CONCEPT = 3                  # cards kept per syllabus concept
# Cosine similarities with card_vectors' model (calibration in its docstring): two cards are one concept from
# SAME_CONCEPT; between JUDGE_FROM and SAME_CONCEPT the cheap model decides (concept_judge.py); a syllabus concept
# or a query is about a card from RELEVANT.
SAME_CONCEPT = 0.62
JUDGE_FROM = 0.52
RELEVANT = 0.45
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
    out: dict[str, Row] = {}
    for c in saved_cards.store.load().cards:
        if not c.removed:
            key = flashcards._key(c.question)
            out.setdefault(key, Row(
                "card", c.question, c.answer, list(c.key_points), c.topic, c.area, c.layer, c.basis, c.company_id,
                c.company, c.step, c.step_name, saved_cards.state(c), c.asked, c.why == "liked", c.id,
                c.reviews[-1].at if c.reviews else last_answer.get(key, "") if c.verdict else ""))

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
            out.setdefault(key, Row(
                "card", card.question, card.answer, list(card.key_points), card.topic, card.area, card.layer,
                card.basis, cid, company, sid, step_name(cid, sid), _verdict_state(answer and answer.verdict),
                liked=flags.get((cid, sid, key)) == "up", answered_at=answer.at if answer else ""))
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
        """Each row's concept: a card joins the closest concept whose first card is the same concept (within
        SAME_CONCEPT, or between JUDGE_FROM and SAME_CONCEPT and judged the same), saved and answered cards first
        (so they found the concepts); questions stay on their own. Also the pairs in that band not judged yet,
        closest first."""
        concept_of: list[Concept | None] = [None] * len(self.rows)
        leads: list[int] = []
        unsure: list[tuple[float, str, str]] = []
        order = sorted(range(len(self.rows)), key=lambda i: (self.rows[i].kind != "card", not self.rows[i].known))
        for i in order:
            r = self.rows[i]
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
                                "WHERE cards MATCH ? ORDER BY s LIMIT ?", (match, limit)).fetchall()
        return [i for i, _ in found]

    def meaning(self, texts: list[str], limit: int = 10) -> list[list[int]]:
        """For each text, the row numbers closest in meaning (from RELEVANT), best first ([] without embeddings)."""
        q = card_vectors.embed(texts) if texts and self.vecs is not None and len(self.rows) else None
        if q is None:
            return [[] for _ in texts]
        out = []
        for sims in q @ self.vecs.T:
            best = np.argsort(-sims)[:limit]
            out.append([int(i) for i in best if sims[i] >= RELEVANT])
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
        concept = {id(r): c for r, c in zip(index.rows, index.concept_of, strict=True)}
        results = []
        for r in hits[:limit]:
            c = concept[id(r)]
            extra = {"concept_state": c.state, "other_wordings": [x.question for x in c.rows if x is not r]} \
                if r.kind == "card" and len(c.rows) > 1 else {}
            results.append({**r.view(), **extra})
        return {"results": results, "indexed": len(index.rows), "by_meaning": index.vecs is not None}


def _concepts(company) -> list[str]:
    """The new job's domain map: each domain's name, then its syllabus concepts."""
    shared = prep.get(company.id)
    domains = (list(shared.result.domains) if shared and shared.result else []) + prep._added(company.id)
    return list(dict.fromkeys(x for d in domains for x in [d.name, *d.syllabus]))


ORDER = {"weak": 0, "new": 1, "learnt": 2}


def pick(company, limit: int = 60) -> list[tuple[Concept, list[str]]]:
    """The concepts worth giving the next prep of `company`: known ones (a card saved or answered) that match a
    concept of its domain map, by keyword or meaning, or come from the same application (all of them while it has
    no map). Asked in a real interview first, then weak, new and learnt. Each with the syllabus concepts it matched."""
    syllabus = _concepts(company)
    matched: dict[int, list[str]] = {}
    with Index() as index:
        by_meaning = index.meaning(syllabus, limit=PER_CONCEPT * 4)
        for name, near in zip(syllabus, by_meaning, strict=True):
            hits = list(dict.fromkeys(index.keyword(name, all_words=True, limit=PER_CONCEPT * 4) + near))
            found = 0
            for i in hits:
                c = index.concept_of[i]
                if not c.known:
                    continue
                if name not in matched.setdefault(id(c), []):
                    matched[id(c)].append(name)
                found += 1
                if found == PER_CONCEPT:
                    break
        keep = [c for c in index.concepts() if c.known and (
            not syllabus or id(c) in matched or any(r.company_id == company.id for r in c.rows))]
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
            extra.append(f"also seen as: {' / '.join(x.question for x in c.rows if x is not r)}")
        lines.append(f"- [{', '.join(tags)}] {r.topic}: {r.question} ({'; '.join(extra)})")
    return "\n".join(lines)
