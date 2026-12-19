"""Saved flashcards: the cards worth keeping beyond their deck, a library across all applications.

A new prep replaces an interview's deck (the old versions stay stored but are no longer shown), so the good cards are
copied here: those the user gave a 👍, answered more than once without flagging them (they worked on them: "learnt"
when the latest answer was right, "still weak" otherwise), and those asked in a real interview. A 👎 or the user's
removal keeps a card out. Saving is automatic: `sync` runs after every answer and rating, and `library` first
catches up on every deck (so the answers given before this existed count too).

Each saved card has its own review schedule: still weak → due now; missed → again tomorrow, partly → in 3 days,
knew → 7 days, then twice as long each time it is known again. The next preps get the saved cards (see
`for_prep`): learnt concepts aren't asked again as they were, weak and asked ones come back.
"""
from __future__ import annotations

from datetime import date, timedelta

from ..models import Flashcard, SavedCard, SavedCardBook, SavedCardReview
from ..storage import UserDocument
from . import companies, flashcards, prep

store = UserDocument("saved_cards.json", SavedCardBook)

FIRST_INTERVAL = 7
AGAIN = {"missed": 1, "partly": 3}
CARD_FIELDS = ("area", "layer", "topic", "question", "answer", "key_points", "basis")


def _key(question: str) -> str:
    return flashcards._key(question)


def _today() -> str:
    return date.today().isoformat()


def _in(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def state(card: SavedCard) -> str:
    """learnt (the latest answer was right), weak, or new (saved with a 👍 or as asked, never answered)."""
    return "new" if card.verdict is None else "learnt" if card.verdict == "knew" else "weak"


def _decks(company_id: str, step: str) -> dict[str, Flashcard]:
    """Every card of every version of an interview's deck, by question (the newest version wins)."""
    out = {}
    for p in prep.store.load().preps:
        if p.company_id == company_id and p.step == step and p.status == "done" and p.step_result:
            out.update({_key(c.question): c for c in p.step_result.flashcards})
    return out


def sync(company_id: str, step: str) -> None:
    """Save the cards of one interview that deserve it, and drop the ones the user has since flagged 👎."""
    book = flashcards.store.load()
    reviews: dict[str, list] = {}
    for r in book.reviews:
        if r.company_id == company_id and r.step == step:
            reviews.setdefault(_key(r.question), []).append(r)
    ratings = {_key(r.question): r for r in book.ratings if r.company_id == company_id and r.step == step}
    if not reviews and not ratings:
        return
    cards = _decks(company_id, step)
    company = next((c for c in companies.store.load().companies if c.id == company_id), None)
    step_name = next((n.name for n in company.process.nodes if n.id == step), "") if company else ""
    with store.transaction() as saved:
        kept = {_key(c.question): c for c in saved.cards}
        for key, card in cards.items():
            rating = ratings.get(key)
            answers = reviews.get(key, [])
            have = kept.get(key)
            if rating and rating.rating == "down":
                if have and not have.asked and have.company_id == company_id and have.step == step:
                    saved.cards.remove(have)
                    kept.pop(key)
                continue
            liked = bool(rating and rating.rating == "up")
            if not liked and len(answers) < 2:
                continue
            verdict = answers[-1].verdict if answers else None
            if have:
                if have.removed:
                    continue
                if liked and have.why == "retried":
                    have.why = "liked"
                if verdict and not have.reviews:   # the deck's answers count until it is reviewed in the library
                    have.verdict = verdict
                    have.due = have.due if verdict == "knew" else min(have.due or _today(), _today())
                continue
            new = SavedCard(**card.model_dump(include=set(CARD_FIELDS)), company_id=company_id,
                            company=company.name if company else "", step=step, step_name=step_name,
                            why="liked" if liked else "retried", verdict=verdict,
                            interval=FIRST_INTERVAL if verdict == "knew" else 0,
                            due=_in(FIRST_INTERVAL) if verdict == "knew" else _today())
            saved.cards.append(new)
            kept[key] = new


def sync_all() -> None:
    """Catch up on every deck with answers or ratings (also those given before saving existed)."""
    book = flashcards.store.load()
    for company_id, step in dict.fromkeys([(r.company_id, r.step) for r in book.reviews] +
                                          [(r.company_id, r.step) for r in book.ratings]):
        sync(company_id, step)


def _view(c: SavedCard) -> dict:
    return {**c.model_dump(mode="json", exclude={"reviews"}), "state": state(c), "is_due": (c.due or "") <= _today(),
            "answers": len(c.reviews)}


def library() -> dict:
    """The saved cards (not removed), due ones first, with counts and their topics."""
    sync_all()
    cards = [c for c in store.load().cards if not c.removed]
    cards.sort(key=lambda c: ((c.due or "") > _today(), state(c) == "learnt", c.due or "", c.topic))
    return {"cards": [_view(c) for c in cards],
            "counts": {"total": len(cards), "due": sum((c.due or "") <= _today() for c in cards),
                       "weak": sum(state(c) == "weak" for c in cards), "learnt": sum(state(c) == "learnt" for c in cards),
                       "asked": sum(c.asked for c in cards)},
            "topics": list(dict.fromkeys(c.topic for c in cards))}


def _find(saved: SavedCardBook, id: str) -> SavedCard:
    found = next((c for c in saved.cards if c.id == id), None)
    if found is None:
        raise ValueError(f"No saved card {id!r}")
    return found


def mark(id: str, verdict: str) -> dict:
    """An answer to a saved card in the library: knew, partly or missed. Sets its next review."""
    if verdict not in flashcards.POINTS:
        raise ValueError(f"verdict must be knew, partly or missed (got {verdict!r})")
    with store.transaction() as saved:
        c = _find(saved, id)
        c.reviews.append(SavedCardReview(verdict=verdict))
        c.verdict = verdict
        if verdict == "knew":
            c.interval = c.interval * 2 if c.interval else FIRST_INTERVAL
            c.due = _in(c.interval)
        else:
            c.interval = 0
            c.due = _in(AGAIN[verdict])
    return library()


def update(id: str, asked: bool | None = None, removed: bool | None = None) -> dict:
    """Mark a saved card as asked in a real interview, or take it out of the library (removed: true) / back."""
    with store.transaction() as saved:
        c = _find(saved, id)
        if asked is not None:
            c.asked = asked
        if removed is not None:
            c.removed = removed
    return library()


def set_asked(company: str, step: str, card: str | int, asked: bool) -> dict:
    """After an interview: this card of its deck was (or wasn't) asked. An asked card is saved (asked cards are the
    best proof a card was relevant). Returns the questions of the deck that are marked asked."""
    c = companies.resolve(company)
    node = flashcards.interviews.step_node(c, step)
    found = flashcards._card(flashcards._cards(c.id, node.id), card)
    key = _key(found.question)
    with store.transaction() as saved:
        have = next((x for x in saved.cards if _key(x.question) == key), None)
        if have:
            have.asked = asked
            if asked:
                have.removed = False
        elif asked:
            saved.cards.append(SavedCard(**found.model_dump(include=set(CARD_FIELDS)), company_id=c.id, company=c.name,
                                         step=node.id, step_name=node.name, why="asked", asked=True, due=_today()))
    return asked_in(c.id, node.id)


def asked_in(company_id: str, step: str) -> dict:
    """The questions of an interview's deck marked as asked in it, and how much of the deck that is."""
    questions = {_key(c.question) for c in flashcards._cards(company_id, step)}
    asked = [c.question for c in store.load().cards if c.asked and _key(c.question) in questions]
    return {"asked": asked, "deck": len(questions)}


def for_prep(limit: int = 60) -> str:
    """The saved cards as context for the next interview prep (weak and asked first)."""
    cards = [c for c in store.load().cards if not c.removed]
    if not cards:
        return ""
    cards.sort(key=lambda c: (not c.asked, state(c) == "learnt", c.why != "liked"))  # weak, new, then learnt
    lines = []
    for c in cards[:limit]:
        tags = [{"new": "not answered yet"}.get(state(c), state(c))]
        tags += (["asked in a real interview"] if c.asked else []) + (["liked"] if c.why == "liked" else [])
        lines.append(f"- [{', '.join(tags)}] {c.topic}: {c.question}")
    return "\n".join(lines)
