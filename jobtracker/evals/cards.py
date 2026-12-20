"""`python -m jobtracker eval cards`: how well the card index (services/card_index.py) groups and finds cards.

    eval cards [--cases evals/local/cards/cases.json] [--repeat 1] [--keep-verdicts] --yes

The cases are synthetic flashcard decks from fields unrelated to the owner's (fictional companies, textbook
concepts), with an answer key (evals/local: git-ignored, as datasets stay out of the public repo):
    cards     each with its `concept` id: cards with the same id test the same thing
    syllabus  a job's domain-map item and the concepts it is about ([] = nothing should match)
    queries   a free search and its relevant concepts
Every card is treated as answered, so every pair counts. The run uses the real embeddings and the real judge
(costs a few cents: --yes), in a data folder of its own (evals/local/cards/data: the embedding cache is kept, the
judge's verdicts are cleared before each repeat unless --keep-verdicts). Scores:

  Grouping (are the cards of one concept one concept, and only those?)
    merge_precision   predicted same-concept pairs that are right: a wrong merge hides a weak card behind a
                      learnt one, the worst error
    merge_recall      true same-concept pairs that were merged (a miss only repeats a concept)
    bands             every pair of one family by cosine band (auto-merged, judged, apart): how many are truly the
                      same concept, to see where the thresholds sit
    judge             the judge's verdicts on the pairs of the band, against the answer key
  Syllabus (the prep brief: which known concepts a domain-map item brings back)
    recall            relevant concepts brought back
    precision         concepts brought back that are relevant
    distractor_hits   concepts brought back for an item nothing should match
  Search (cards.search)
    mrr, recall_at_5  per query, for keyword only, meaning only, and both fused (what the app uses)
Each section is also scored without embeddings (keyword only), the app's fallback.

Results: evals/local/cards/runs/ (git-ignored).
"""
from __future__ import annotations

import argparse
import itertools
import json
import statistics
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest import mock

from .. import config, users
from ..services import card_index, card_vectors, concept_judge

HOME = config.ROOT / "evals" / "local" / "cards"
CASES = HOME / "cases.json"
RUNS = HOME / "runs"
DATA = HOME / "data"
ANSWERED = "2026-12-01T10:00:00"


def rows(data: dict) -> list[card_index.Row]:
    """The cards as index rows, each answered (so every pair is worth grouping), with its concept id on `basis`."""
    out = []
    for name, f in data["fields"].items():
        for c in f["cards"]:
            out.append(card_index.Row("card", c["question"], c["answer"], [], c["topic"], "technical", c["layer"],
                                      f"{name}/{c['concept']}", c["company"], c["company"], "Technical",
                                      "Technical", "learnt", answered_at=ANSWERED))
    return out


def concept_id(r: card_index.Row) -> str:
    return r.basis


def _ratio(hits: int, total: int) -> float | None:
    return round(hits / total, 3) if total else None


# ------------------------------------------------------------------ grouping

def score_grouping(index: card_index.Index) -> dict:
    """Pairwise: predicted same concept (one Concept object) against the answer key (same concept id)."""
    cards = [i for i, r in enumerate(index.rows) if r.kind == "card"]
    tp = fp = fn = 0
    wrong, missed = [], []
    for a, b in itertools.combinations(cards, 2):
        ra, rb = index.rows[a], index.rows[b]
        truth = concept_id(ra) == concept_id(rb)
        predicted = index.concept_of[a] is index.concept_of[b]
        tp += truth and predicted
        fp += predicted and not truth
        fn += truth and not predicted
        if predicted != truth:
            (wrong if predicted else missed).append(_pair(index, a, b))
    return {"merge_precision": _ratio(tp, tp + fp), "merge_recall": _ratio(tp, tp + fn),
            "wrong_merges": len(wrong), "missed_merges": len(missed),
            "concepts": len({id(index.concept_of[i]) for i in cards}),
            "true_concepts": len({concept_id(index.rows[i]) for i in cards}),
            "_wrong": wrong, "_missed": missed}


def _pair(index: card_index.Index, a: int, b: int) -> dict:
    sim = float(index.vecs[a] @ index.vecs[b]) if index.vecs is not None else None
    return {"cosine": None if sim is None else round(sim, 3), "a": index.rows[a].question,
            "b": index.rows[b].question, "a_concept": concept_id(index.rows[a]), "b_concept": concept_id(index.rows[b])}


def family_pairs(index: card_index.Index) -> list[tuple[int, int, float]]:
    """Every pair of cards that could be one concept (same family), with its cosine."""
    cards = [i for i, r in enumerate(index.rows) if r.kind == "card"]
    return [(a, b, float(index.vecs[a] @ index.vecs[b])) for a, b in itertools.combinations(cards, 2)
            if card_index._family(index.rows[a]) == card_index._family(index.rows[b])]


def score_bands(index: card_index.Index, pairs: list[tuple[int, int, float]]) -> dict:
    """How many pairs of each cosine band are truly the same concept."""
    def band(sim: float) -> str:
        return ("auto" if sim >= card_index.SAME_CONCEPT else "judged" if sim >= card_index.JUDGE_FROM
                else "near" if sim >= card_index.JUDGE_FROM - 0.07 else "apart")
    out: dict[str, Counter] = {b: Counter() for b in ("auto", "judged", "near", "apart")}
    for a, b, sim in pairs:
        out[band(sim)]["same" if concept_id(index.rows[a]) == concept_id(index.rows[b]) else "different"] += 1
    same_sims = sorted(sim for a, b, sim in pairs if concept_id(index.rows[a]) == concept_id(index.rows[b]))
    diff_sims = sorted(sim for a, b, sim in pairs if concept_id(index.rows[a]) != concept_id(index.rows[b]))
    return {"by_band": {b: dict(c) for b, c in out.items()},
            "same_min": round(same_sims[0], 3) if same_sims else None,
            "same_median": round(statistics.median(same_sims), 3) if same_sims else None,
            "different_max": round(diff_sims[-1], 3) if diff_sims else None,
            "thresholds": {"same_concept": card_index.SAME_CONCEPT, "judge_from": card_index.JUDGE_FROM}}


def score_judge(index: card_index.Index, pairs: list[tuple[int, int, float]], verdicts: dict[str, bool]) -> dict:
    """The judge's verdicts on the band's pairs against the answer key."""
    confusion, errors = Counter(), []
    for a, b, sim in pairs:
        if not card_index.JUDGE_FROM <= sim < card_index.SAME_CONCEPT:
            continue
        ra, rb = index.rows[a], index.rows[b]
        got = verdicts.get(concept_judge.key(ra.text(), rb.text()))
        truth = concept_id(ra) == concept_id(rb)
        confusion[(truth, got)] += 1
        if got is not None and got != truth:
            errors.append(_pair(index, a, b) | {"judge_said": "same" if got else "different"})
    judged = sum(n for (_, got), n in confusion.items() if got is not None)
    right = confusion[(True, True)] + confusion[(False, False)]
    return {"pairs": sum(confusion.values()), "judged": judged, "accuracy": _ratio(right, judged),
            "false_same": confusion[(False, True)], "false_different": confusion[(True, False)],
            "_errors": errors}


# ------------------------------------------------------------------ syllabus and search

def _concept_ids(concept: card_index.Concept) -> set[str]:
    return {concept_id(r) for r in concept.rows}


def score_syllabus(index: card_index.Index, data: dict) -> dict:
    """Each field's syllabus items, matched against every field's cards (as for a new job's prep brief)."""
    items = [(name, s) for name, f in data["fields"].items() for s in f["syllabus"]]
    matched = card_index.match_syllabus(index, [s["name"] for _, s in items])
    found = returned = useful = relevant = hits = 0
    misses = []
    for name, s in items:
        want = {f"{name}/{c}" for c in s["relevant"]}
        got = matched[s["name"]]
        got_ids = set().union(*(_concept_ids(c) for c in got)) if got else set()
        if not want:
            hits += len(got)
            if got:
                misses.append({"item": s["name"], "should_match": [], "matched": sorted(got_ids)})
            continue
        relevant += len(want)
        found += len(want & got_ids)
        returned += len(got)
        useful += sum(bool(_concept_ids(c) & want) for c in got)
        if want - got_ids or any(not (_concept_ids(c) & want) for c in got):
            misses.append({"item": s["name"], "should_match": sorted(want), "matched": sorted(got_ids)})
    return {"recall": _ratio(found, relevant), "precision": _ratio(useful, returned), "distractor_hits": hits,
            "_misses": misses}


def _ranked(index: card_index.Index, ranking: list[int]) -> list[str]:
    """Row numbers as concept ids, each once, best first."""
    return list(dict.fromkeys(concept_id(index.rows[i]) for i in ranking))


def score_search(index: card_index.Index, data: dict) -> dict:
    queries = [(name, q) for name, f in data["fields"].items() for q in f["queries"]]
    modes = {
        "keyword": lambda t: index.keyword(t, limit=50),
        "meaning": lambda t: index.meaning([t], limit=50)[0],
        "fused": lambda t: [index.rows.index(r) for r in index.query(t, limit=50)],
    }
    out = {}
    for mode, run in modes.items():
        rr, recall, misses = [], [], []
        for name, q in queries:
            want = {f"{name}/{c}" for c in q["relevant"]}
            ranked = _ranked(index, run(q["text"]))
            first = next((n for n, c in enumerate(ranked, 1) if c in want), None)
            rr.append(1 / first if first else 0)
            recall.append(len(want & set(ranked[:5])) / len(want))
            if not first or first > 1:
                misses.append({"query": q["text"], "want": sorted(want), "first_hit_rank": first, "top3": ranked[:3]})
        out[mode] = {"mrr": round(statistics.mean(rr), 3), "recall_at_5": round(statistics.mean(recall), 3),
                     "_misses": misses}
    return out


# ------------------------------------------------------------------ run

@contextmanager
def _data_folder(folder: Path):
    """Everything the index writes (embedding cache, judge verdicts, usage) in the eval's own folder."""
    folder.mkdir(parents=True, exist_ok=True)
    with mock.patch.object(users, "data_dir", lambda: folder):
        yield


def _public(d):
    """A summary without the detail lists (keys starting with _)."""
    if isinstance(d, dict):
        return {k: _public(v) for k, v in d.items() if not k.startswith("_")}
    return d


def _details(d, prefix=""):
    if isinstance(d, dict):
        for k, v in d.items():
            yield from ((f"{prefix}{k}", x) for x in v) if k.startswith("_") else _details(v, f"{prefix}{k}.")


def evaluate(data: dict, keep_verdicts: bool = False) -> dict:
    """One run: judge every pair of the band, then score grouping, syllabus and search, with and without
    embeddings."""
    if not keep_verdicts:
        concept_judge.store.save(concept_judge.store.model())
    items = rows(data)
    vecs = card_vectors.embed([r.text() for r in items])
    if vecs is None:
        raise RuntimeError("No embeddings: an OpenAI key is needed (OPENAI_API_KEY)")
    band = [(a.text(), b.text()) for (a, va), (b, vb) in itertools.combinations(zip(items, vecs, strict=True), 2)
            if card_index._family(a) == card_index._family(b)
            and card_index.JUDGE_FROM <= float(va @ vb) < card_index.SAME_CONCEPT]
    with mock.patch.object(concept_judge, "MAX_CALLS", 10_000):
        concept_judge.judge(band)        # every pair of the band, not only those the grouping asks about
    with card_index.Index(items) as probe:
        pairs = family_pairs(probe)
        result = {"with_embeddings": {
            "grouping": score_grouping(probe), "bands": score_bands(probe, pairs),
            "judge": score_judge(probe, pairs, concept_judge.known()),
            "syllabus": score_syllabus(probe, data), "search": score_search(probe, data)}}
    with mock.patch.object(card_vectors, "embed", lambda texts: None), card_index.Index(rows(data)) as plain:
        result["keyword_only"] = {"grouping": score_grouping(plain), "syllabus": score_syllabus(plain, data),
                                  "search": {"keyword": score_search(plain, data)["keyword"]}}
    return result


def _mean(runs: list[dict]):
    """The mean of each number over the runs (the rest from the first)."""
    first = runs[0]
    if isinstance(first, dict):
        return {k: _mean([r[k] for r in runs]) for k in first}
    if isinstance(first, (int, float)) and not isinstance(first, bool) and all(r is not None for r in runs):
        return round(statistics.mean(runs), 3)
    return first


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m jobtracker eval cards")
    ap.add_argument("--cases", default=str(CASES))
    ap.add_argument("--repeat", type=int, default=1, help="runs (the judge is asked again each time)")
    ap.add_argument("--keep-verdicts", action="store_true", help="reuse the judge's verdicts of the last run")
    ap.add_argument("--yes", action="store_true", help="run with the real models (costs a few cents)")
    args = ap.parse_args(argv)
    path = Path(args.cases)
    if not path.exists():
        print(f"No cases at {path}: the decks are local only (evals/local is git-ignored).")
        return 1
    data = json.loads(path.read_text(encoding="utf-8"))
    n = sum(len(f["cards"]) for f in data["fields"].values())
    print(f"{len(data['fields'])} fields, {n} cards, {args.repeat} run(s): embeddings {card_vectors.MODEL} "
          f"(cached in {DATA}), judge {config.OPENAI_MODEL}.")
    if not args.yes:
        print("Add --yes to run them.")
        return 1
    with _data_folder(DATA):
        runs = [evaluate(data, args.keep_verdicts) for _ in range(args.repeat)]
    summary = _mean([_public(r) for r in runs])
    RUNS.mkdir(parents=True, exist_ok=True)
    out = RUNS / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps({"summary": summary, "runs": runs}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print("\nTo look at (first run):")
    for where, item in itertools.islice(_details(runs[0]), 60):
        print(f"  {where}: {json.dumps(item, ensure_ascii=False)}")
    print(f"\nDetails: {out}")
    return 0
