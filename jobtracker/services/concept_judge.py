"""Same concept or not: the cheap model decides for card pairs whose embeddings are too close to call.

Embeddings alone separate the clear cases (card_index.SAME_CONCEPT), but between JUDGE_FROM and SAME_CONCEPT
same-concept and different-concept pairs mix: on `eval cards` (103 synthetic cards, 54 concepts, 6 fields), true
pairs score from 0.56 and different ones up to 0.68 ("What are employer social contributions?" vs the employee's
share). Pairs in that band go to the cheap model, in batches. Measured 2026-12-20 on the eval's 84 band pairs, two
runs: at medium effort 91% right, no wrong merge, 7.5 true pairs called different per run (the safe side: a missed
merge only repeats a concept); at low effort 89%, with about 4 wrong merges per run.

Each verdict is kept (concept_verdicts.json), so a pair is asked once. A build of the index asks at most
MAX_CALLS batches: the rest wait for the next build. A failed call leaves its pairs unjudged (not the same).
"""
from __future__ import annotations

import hashlib

from pydantic import BaseModel

from ..logs import log
from ..models import ConceptVerdict, ConceptVerdictBook
from ..storage import UserDocument
from . import llm, usage

store = UserDocument("concept_verdicts.json", ConceptVerdictBook)

BATCH = 40        # pairs per call
MAX_CALLS = 2     # calls per index build
MAX_CHARS = 600   # of each card's text
EFFORT = "medium"  # low merged 4 wrong pairs per `eval cards` run, medium none (2026-12-20), for about $0.02 a run

INSTRUCTIONS = """For each numbered pair of flashcards, say whether both test the same concept: someone who answers
one well can answer the other well, whatever the wording. Most pairs are NOT the same, even within one field:
- two distinct notions that are often taught together, or that mirror each other (one side and the other side of
  something, a rule and its exception);
- one card about a part, an input, a step or a single case of what the other covers (a component of a
  calculation, one check among a family of checks);
- one card that needs clearly more knowledge than the other.
Answer same only when the expected answers state the same idea. Each card is its topic, question and expected
answer. Return one verdict per pair."""


class _Pair(BaseModel):
    pair: int
    same: bool


class _SameConcept(BaseModel):
    pairs: list[_Pair]


def key(a: str, b: str) -> str:
    return hashlib.sha1("\n\x00\n".join(sorted((a, b))).encode()).hexdigest()


def known() -> dict[str, bool]:
    """Every verdict so far, by pair key."""
    return {v.pair: v.same for v in store.load().verdicts}


def _ask(pairs: list[tuple[str, str]]) -> dict[int, bool]:
    """One call: verdicts by pair number (1-based)."""
    text = "\n\n".join(f"PAIR {i}\nA: {a[:MAX_CHARS]}\nB: {b[:MAX_CHARS]}" for i, (a, b) in enumerate(pairs, 1))
    out = llm.structured(INSTRUCTIONS, text, _SameConcept, effort=EFFORT)
    return {p.pair: p.same for p in out.pairs}


def judge(pairs: list[tuple[str, str]]) -> dict[str, bool]:
    """Ask the pairs not judged yet (the first MAX_CALLS * BATCH, in the given order) and keep the verdicts. Returns
    the new verdicts by pair key."""
    have = known()
    todo = list({key(a, b): (a, b) for a, b in pairs if key(a, b) not in have}.values())[:BATCH * MAX_CALLS]
    if not todo or not llm.available():
        return {}
    new: dict[str, bool] = {}
    with usage.feature("cards.concepts"):
        for i in range(0, len(todo), BATCH):
            part = todo[i:i + BATCH]
            try:
                answers = _ask(part)
            except Exception as e:
                log.warning("Concept judge failed (%s): those cards stay apart for now", e)
                break
            new.update({key(*p): answers[n] for n, p in enumerate(part, 1) if n in answers})
    if new:
        with store.transaction() as book:
            book.verdicts += [ConceptVerdict(pair=k, same=v) for k, v in new.items()]
    return new
