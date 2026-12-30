"""Flashcards: a deck per interview (written with its prep) to check what the candidate knows before a high-level
interview: the company and its product, the role, the technical notions the job needs, their stories.

For each card the user either marks themself (knew it, partly, missed), or types an answer and lets the cheap model
check it against the expected answer and its key points. The latest answer per card counts. The readiness score of
the interview is the share of the deck known: knew = 1, partly = 0.5, missed or not answered yet = 0, so it only
rises by going through the deck. One exception, `carried`: a foundation card not answered here whose concept the
user answered right in another deck, recently (card_index.elsewhere: under 14 days, or its saved card not due for
review yet), counts as known until it is answered here; company, role, behavioral and applied cards never do, as
they are about this company. A card the user flagged 👎 (irrelevant, wrong answer…) leaves the score, and goes
to the review queue as a flag. It is split like the deck itself, a funnel: `qualified` is the score on the
foundation cards (the field's general knowledge: am I qualified for the role?), `fit` on the applied ones (the field
in this company's situation, the company, the role: do I fit it?).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from .. import telemetry
from ..logs import log
from ..models import Flashcard, FlashcardBook, FlashcardRating, FlashcardReview
from ..storage import UserDocument
from . import companies, interviews, llm, prep, profile

store = UserDocument("flashcards.json", FlashcardBook)

POINTS = {"knew": 1.0, "partly": 0.5, "missed": 0.0}
READY, CLOSE = 80, 50   # readiness levels: ready from 80%, getting there from 50%
AREAS = ["company", "role", "technical", "behavioral"]


def _key(question: str) -> str:
    return " ".join(question.lower().split())


def _cards(company_id: str, step_id: str) -> list[Flashcard]:
    """The interview's deck: its prep's cards, then the approved cards of domain research (research.py)."""
    p = prep.get(company_id, step=step_id)
    cards = list(p.step_result.flashcards) if p and p.status == "done" and p.step_result else []
    from . import research  # (it reads the decks)
    seen = {_key(c.question) for c in cards}
    return cards + [c for c in research.approved_cards(company_id, step_id) if _key(c.question) not in seen]


all_cards = _cards


def _latest(company_id: str, step_id: str) -> dict[str, FlashcardReview]:
    out = {}
    for r in store.load().reviews:
        if r.company_id == company_id and r.step == step_id:
            out[_key(r.question)] = r   # oldest first: the latest wins
    return out


def _ratings(company_id: str, step_id: str) -> dict[str, FlashcardRating]:
    return {_key(r.question): r for r in store.load().ratings if r.company_id == company_id and r.step == step_id}


def _kept(cards: list[Flashcard], ratings: dict[str, FlashcardRating]) -> list[Flashcard]:
    """The cards that count: all but those the user flagged 👎."""
    return [c for c in cards if getattr(ratings.get(_key(c.question)), "rating", "") != "down"]


def _card(cards: list[Flashcard], ref: str | int) -> Flashcard:
    """A card by its number in the deck (1-based) or its question."""
    if isinstance(ref, int) or str(ref).strip().isdigit():
        i = int(ref) - 1
        if 0 <= i < len(cards):
            return cards[i]
        raise ValueError(f"The deck has {len(cards)} cards (got card {ref})")
    found = next((c for c in cards if _key(c.question) == _key(str(ref))), None)
    if found is None:
        raise ValueError(f"No flashcard with that question: {ref!r}")
    return found


def credited(card: Flashcard, latest: dict[str, FlashcardReview], elsewhere: dict[str, dict]) -> bool:
    """A foundation card not answered in this deck whose concept was answered right elsewhere, recently enough
    (card_index.elsewhere): it counts as known until it is answered here."""
    key = _key(card.question)
    return card.layer == "foundation" and key not in latest and bool(elsewhere.get(key, {}).get("fresh"))


def readiness(cards: list[Flashcard], latest: dict[str, FlashcardReview], elsewhere: dict[str, dict] | None = None) -> dict:
    """The share of the deck known (0-100), overall, per area and per topic. `carried`: foundation cards counted as
    known from another deck (`credited`)."""
    elsewhere = elsewhere or {}

    def score(group: list[Flashcard]) -> dict:
        seen = [latest[_key(c.question)] for c in group if _key(c.question) in latest]
        carried = sum(credited(c, latest, elsewhere) for c in group)
        pts = sum(POINTS[r.verdict] for r in seen) + carried
        return {"score": round(100 * pts / len(group)) if group else 0, "total": len(group), "reviewed": len(seen),
                "knew": sum(r.verdict == "knew" for r in seen), "partly": sum(r.verdict == "partly" for r in seen),
                "missed": sum(r.verdict == "missed" for r in seen), "carried": carried}
    overall = score(cards)
    overall["level"] = ("none" if not cards else "ready" if overall["score"] >= READY
                        else "close" if overall["score"] >= CLOSE else "not_yet")
    foundation = [c for c in cards if c.layer == "foundation"]
    overall["qualified"] = score(foundation) if foundation else None
    overall["fit"] = score([c for c in cards if c.layer != "foundation"]) if foundation else None
    overall["by_area"] = {a: score([c for c in cards if c.area == a]) for a in AREAS if any(c.area == a for c in cards)}
    overall["by_topic"] = {t: score([c for c in cards if c.topic == t]) for t in dict.fromkeys(c.topic for c in cards)}
    weak = [t for t, s in overall["by_topic"].items() if s["score"] < CLOSE]
    overall["review_first"] = sorted(weak, key=lambda t: overall["by_topic"][t]["score"])
    return overall


def deck(company: str, step: str) -> dict:
    """An interview's deck: what the job needs (the domain map), every card with its latest answer, and the
    readiness score."""
    c = companies.resolve(company)
    node = interviews.step_node(c, step)
    cards, latest, ratings = _cards(c.id, node.id), _latest(c.id, node.id), _ratings(c.id, node.id)
    seen_elsewhere = _elsewhere(c.id, node.id)
    p = prep.get(c.id, step=node.id)
    domains = list(p.step_result.domains) if p and p.status == "done" and p.step_result else []
    from . import research
    names = {d.name.lower() for d in domains}
    domains += [d for d in research.added_domains(c.id) if d.name.lower() not in names]
    def review(card):
        r = latest.get(_key(card.question))
        return r.model_dump(mode="json") if r else None
    from . import saved_cards  # it reads the decks
    asked = {_key(x.question) for x in saved_cards.store.load().cards if x.asked}
    def rating(card):
        r = ratings.get(_key(card.question))
        return {"rating": r.rating, "reasons": r.reasons, "comment": r.comment} if r else None
    return {"company_id": c.id, "step": node.id, "step_name": node.name,
            "domains": [d.model_dump(mode="json") for d in domains],
            "cards": [{"n": i, **card.model_dump(mode="json"), "review": review(card), "rating": rating(card),
                       "asked": _key(card.question) in asked, "elsewhere": seen_elsewhere.get(_key(card.question)),
                       "credited": credited(card, latest, seen_elsewhere)}
                      for i, card in enumerate(cards, 1)],
            "readiness": readiness(_kept(cards, ratings), latest, seen_elsewhere)}


def _elsewhere(company_id: str, step_id: str) -> dict[str, dict]:
    """card_index.elsewhere, or nothing if it fails (the deck still opens, scored on its own answers)."""
    from . import card_index  # it reads the decks
    try:
        return card_index.elsewhere(company_id, step_id)
    except Exception as e:
        log.warning("Cards answered elsewhere unavailable: %s", e)
        return {}


def summary(company_id: str, step_id: str) -> dict | None:
    """The readiness score alone (None when the interview has no deck yet)."""
    cards = _kept(_cards(company_id, step_id), _ratings(company_id, step_id))
    if not cards:
        return None
    r = readiness(cards, _latest(company_id, step_id), _elsewhere(company_id, step_id))
    return {**{k: r[k] for k in ("score", "level", "total", "reviewed", "carried", "review_first")},
            "qualified": r["qualified"] and r["qualified"]["score"], "fit": r["fit"] and r["fit"]["score"]}


def _save(review: FlashcardReview) -> None:
    with store.transaction() as book:
        book.reviews.append(review)
    _keep(review.company_id, review.step)


def _keep(company_id: str, step_id: str) -> None:
    """Save the cards worth keeping (saved_cards.py) after an answer or a rating."""
    from . import saved_cards
    saved_cards.sync(company_id, step_id)


def mark(company: str, step: str, card: str | int, verdict: str) -> dict:
    """The user's own verdict on a card: knew, partly or missed."""
    if verdict not in POINTS:
        raise ValueError(f"verdict must be knew, partly or missed (got {verdict!r})")
    c = companies.resolve(company)
    node = interviews.step_node(c, step)
    found = _card(_cards(c.id, node.id), card)
    _save(FlashcardReview(company_id=c.id, step=node.id, question=found.question, verdict=verdict, by="self"))
    return deck(c.id, node.id)


class _Check(BaseModel):
    verdict: Literal["knew", "partly", "missed"]
    feedback: str
    missed: list[str]


CHECK_INSTRUCTIONS = """Check a candidate's answer to a question against the expected answer and its key points.
- knew: the answer covers the key points (in any words, with any correct example) and says nothing wrong;
- partly: some key points are there, or it is vague or imprecise, with nothing seriously wrong;
- missed: empty, wrong, or most key points are missing.
`missed`: the key points the answer does not cover, copied exactly from the list ([] if none).
`feedback`: one or two short sentences to the candidate: what was good, then what to add or fix, in {language}
whatever language the question and the answer are in. Judge the substance, not the style or the length."""


def check(company: str, step: str, card: str | int, answer: str) -> dict:
    """Let the AI check a typed answer against the card's expected answer and key points. Saved as the card's latest
    answer (the user can still mark it themself afterwards). Returns the verdict and the updated deck."""
    if not answer.strip():
        raise ValueError("Type your answer first (or mark the card yourself).")
    c = companies.resolve(company)
    node = interviews.step_node(c, step)
    found = _card(_cards(c.id, node.id), card)
    text = (f"Question: {found.question}\n\nExpected answer: {found.answer}\n\nKey points:\n"
            + "\n".join(f"- {k}" for k in found.key_points) + f"\n\nCandidate's answer:\n{answer.strip()[:4_000]}")
    out = llm.structured(CHECK_INSTRUCTIONS.format(language=profile.language()), text, _Check)
    keys = {_key(k): k for k in found.key_points}
    review = FlashcardReview(company_id=c.id, step=node.id, question=found.question, verdict=out.verdict, by="ai",
                             answer=answer.strip(), feedback=out.feedback.strip(),
                             missed=[keys[_key(m)] for m in out.missed if _key(m) in keys])
    _save(review)
    return {"review": review.model_dump(mode="json"), "deck": deck(c.id, node.id)}


def reset(company: str, step: str) -> dict:
    """Forget every answer of the deck (the readiness score goes back to 0)."""
    c = companies.resolve(company)
    node = interviews.step_node(c, step)
    with store.transaction() as book:
        book.reviews = [r for r in book.reviews if not (r.company_id == c.id and r.step == node.id)]
    return deck(c.id, node.id)


def rate(company: str, step: str, card: str | int, rating: str | None, reasons: list[str] | None = None,
         comment: str = "") -> dict:
    """The user's 👍/👎 on a card itself (rating None removes it). The card is recorded once as a run in telemetry
    (`flashcard:<id>`, with the card, its domain and the prep that wrote it), and the rating is given on that run:
    a 👎 becomes one flag per reason in the review queue, like a chat reply's."""
    c = companies.resolve(company)
    node = interviews.step_node(c, step)
    cards = _cards(c.id, node.id)
    found = _card(cards, card)
    key = _key(found.question)
    reasons = [r for r in reasons or [] if r in telemetry.flags.CARD_REASONS] if rating == "down" else []
    comment = comment.strip()[:2000] if rating == "down" else ""
    with store.transaction() as book:
        old = next((r for r in book.ratings if r.company_id == c.id and r.step == node.id and _key(r.question) == key),
                   None)
        book.ratings = [r for r in book.ratings if r is not old]
        turn_id = old.turn_id if old else ""
        if rating:
            book.ratings.append(FlashcardRating(company_id=c.id, step=node.id, question=found.question, rating=rating,
                                                reasons=reasons, comment=comment, turn_id=turn_id))
    if rating and not turn_id:
        turn_id = _record(c, node, found, cards.index(found) + 1)
        with store.transaction() as book:
            for r in book.ratings:
                if r.company_id == c.id and r.step == node.id and _key(r.question) == key:
                    r.turn_id = turn_id
    _keep(c.id, node.id)
    if turn_id:
        telemetry.emit("feedback.given", conversation_id=turn_id.rpartition(":")[0], turn_id=turn_id,
                       rating=rating or "", reasons=reasons, comment=comment)
    return deck(c.id, node.id)


def _record(company, node, card: Flashcard, n: int) -> str:
    """The card as a one-turn run in telemetry, so the monitor shows what was flagged and where it came from."""
    p = prep.get(company.id, step=node.id)
    r = p.step_result if p and p.step_result else None
    domain = next((d for d in (r.domains if r else []) if d.name == card.topic), None)
    with telemetry.run("flashcard", card.question, company=company.name, step=node.name) as turn_id:
        if turn_id:
            telemetry.emit("flashcard.card", n=n, card=card.model_dump(mode="json"),
                           domain=domain.model_dump(mode="json") if domain else None,
                           interview_format=node.format(), deck_size=len(r.flashcards) if r else 0,
                           prep={"id": p.id, "by": p.by, "finished_at": p.finished_at} if p else None)
            telemetry.set_turn("completed", title=f"Flashcard: {card.question}"[:120])
    return turn_id
