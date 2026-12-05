"""Phase 3: the synthetic dataset, grounded in real job postings (see distill/README.md → Data).

Stages. Each one saves to distill/data/<dataset>/ (git-ignored) and is skipped when its output exists, so a
stopped run resumes where it was:

  postings   real postings from public job boards (lexicon.collect), capped per company and role family   free
  keywords   each sampled posting's keywords, canonical form, kind and aliases (EXTRACTOR)                  paid, small
  personas   people of every role family with 8 CV achievements each, written in varied styles from the
             requirement lines of real postings of that family (WRITER)                                     paid
  embed      achievements and keywords as vectors (OpenAI text-embedding-3-small, 256 dims)                 ~free
  cases      (achievement, keywords) pairs, keywords drawn by similarity band so difficulty is spread:
             close (likely a swap), mid (a restructure or synonym), far and other-family (likely traps),
             and pairs of two keywords                                                                    free
  labels     the production drafting code (wording.draft_for: code checks, fact check, retry) with the
             TEACHER in place of the app's model; kept drafts are the targets, rejected ones the negatives   paid
  place      the PLACE prompt on each persona's achievements with keywords of a real posting (TEACHER)       paid
  report     diversity, balance, coverage of the real postings, leakage between splits, and the gate       ~free

Splits are by persona: train / val / test, and whole role families held out as test-unseen. The owner's CV is
never used: personas come from postings, and the real eval cases stay in evals/local.
"""
from __future__ import annotations

import json
import random
import re
import statistics
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .. import config
from . import journal, lexicon, notify, store
from .budget import BudgetExceeded, Ledger, load_caps
from .teacher import Teacher

DATASET = "synth-v1"
EXTRACTOR = "anthropic:claude-haiku-5-5:low"
WRITER = "anthropic:claude-opus-5-5:medium"
TEACHER = "anthropic:claude-sonnet-5-5:high"   # Phase 2 bake-off: Opus quality at half the price
EMBED_MODEL, EMBED_DIMS, EMBED_USD_PER_M = "text-embedding-3-small", 256, 0.02   # OpenAI list price (estimate)
HELD_OUT_FAMILIES = ("technical-writing", "program-management")   # the "unseen roles" test: never trained on
# Not the focus (the owner targets high-tech roles: R&D, support, DevOps, health, cyber…): half the personas
NON_TECH = ("finance", "people-ops", "sales", "marketing", "legal", "operations")
SPLIT = (0.8, 0.1, 0.1)
# Case sampling, v3. The pilot (v1, embedding bands): 72% of cases had nothing true to draft. v2 (canonical keywords,
# nearest in the whole lexicon) still 73% on a 60-label check: embedding similarity measures topic, not truth. So a
# cheap screen (Haiku) first marks each achievement's nearest keywords supported / near miss / unrelated, and:
# - close = a supported keyword (should get a draft); pair = two supported, or supported + near miss
# - near  = a near miss: related but not true, the hard trap (today's production model inserts those)
# - far / other = easy traps: the persona's own family far away (similarity < FAR_SIM), or another family
CASES = "cases-v3.json"
BANDS = {"close": 0.58, "near": 0.14, "far": 0.06, "other": 0.04, "pair": 0.18}
KW_MIN_COUNT, KW_MAX_WORDS = 2, 3     # canonical keywords only: one-off phrases read clumsily when forced in
SCREEN_N, FAR_SIM = 15, 0.35
SCREENER = EXTRACTOR

_lock = threading.Lock()


def ddir(dataset: str = DATASET) -> Path:
    return config.DISTILL_DIR / "data" / dataset


def _load(name: str, dataset: str = DATASET):
    path = ddir(dataset) / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _save(name: str, data, dataset: str = DATASET) -> None:
    path = ddir(dataset) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
    tmp.replace(path)


def _parallel(fn, items, workers: int, progress, label: str) -> list:
    """Run fn over items in threads; a budget stop ends the stage (what is done is kept), other errors skip the
    item."""
    out, done = [], 0
    with ThreadPoolExecutor(workers) as pool:
        futures = {pool.submit(fn, it): it for it in items}
        for f in as_completed(futures):
            done += 1
            try:
                r = f.result()
                if r is not None:
                    out.append(r)
            except BudgetExceeded:
                for other in futures:
                    other.cancel()
                raise
            except Exception as e:
                progress(f"  {label}: skipped one ({type(e).__name__}: {str(e)[:120]})")
            if done % 25 == 0 or done == len(items):
                progress(f"  {label}: {done}/{len(items)}")
    return out


class _Locked(Teacher):
    """A teacher shared by threads: the budget check and the cost records are serialized (one SQLite connection).
    Its own `ledger` stays None; `budget` is the run's ledger."""
    budget: Ledger | None = None

    def structured(self, instructions, text, schema):
        from jobtracker.services import usage
        if self.budget:
            with _lock:
                self.budget.check("api", 0.08)
        with usage.tally() as spent:
            out = super().structured(instructions, text, schema)
        if self.budget:
            with _lock:
                self.budget.record_usage(spent)
        return out


def _teacher(spec: str, ledger: Ledger | None) -> _Locked:
    t = _Locked(spec)
    t.budget = ledger
    return t


# ----------------------------------------------------------------------------- postings

def stage_postings(companies: list[dict], per_family: int = 30, progress=print) -> list[dict]:
    if (have := _load("postings.json")) is not None:
        return have
    postings = lexicon.collect(companies, progress=progress)
    rnd = random.Random(7)
    by_family = defaultdict(list)
    for p in postings:
        if p["family"] != "other" and len(p["lines"]) >= 5:
            by_family[p["family"]].append(p)
    sample = []
    for _fam, ps in sorted(by_family.items()):
        rnd.shuffle(ps)
        # spread over companies: round-robin by company
        by_co = defaultdict(list)
        for p in ps:
            by_co[p["company"]].append(p)
        picked = []
        while len(picked) < per_family and any(by_co.values()):
            for co in list(by_co):
                if by_co[co] and len(picked) < per_family:
                    picked.append(by_co[co].pop())
        sample += picked
    _save("postings.json", sample)
    progress(f"postings: {len(sample)} from {len({p['company'] for p in sample})} companies,"
             f" {len({p['family'] for p in sample})} families")
    return sample


# ----------------------------------------------------------------------------- keywords

class _Kw(BaseModel):
    keyword: str
    kind: Literal["tool", "skill", "method", "domain", "certification", "language", "soft"]
    aliases: list[str]


class _Kws(BaseModel):
    keywords: list[_Kw]


EXTRACT = """You list the keywords a CV screener (human or ATS) would look for in this job posting: tools, technologies,
programming languages, methods, domains, certifications and the few soft skills the posting insists on.
- keyword: as written in the posting, in its usual canonical form ("Kubernetes", "SQL", "incident management",
  "HIPAA", "root cause analysis"). One concept per keyword; no sentences, no company names, no benefits.
- kind: tool | skill | method | domain | certification | language (programming or spoken) | soft.
- aliases: other spellings or forms people write for the same thing (["k8s"], ["RCA"]), [] if none.
At most 25, the most important first."""


def stage_keywords(postings: list[dict], ledger: Ledger, workers: int = 8, progress=print) -> dict:
    have = _load("keywords.json") or {}
    todo = [p for p in postings if p["id"] not in have]
    t = _teacher(EXTRACTOR, ledger)

    def one(p):
        out = t.structured(EXTRACT, f"TITLE: {p['title']}\n\n{p['text'][:5000]}", _Kws)
        with _lock:
            have[p["id"]] = [k.model_dump() for k in out.keywords]
        return p["id"]
    try:
        _parallel(one, todo, workers, progress, f"keywords · {t.name}")
    finally:
        _save("keywords.json", have)
    return have


def build_lexicon(postings: list[dict], keywords: dict) -> dict:
    """keyword (lowercase canonical) -> {keyword, kind, aliases, families {family: count}, count}"""
    fam_of = {p["id"]: p["family"] for p in postings}
    lex: dict[str, dict] = {}
    for pid, kws in keywords.items():
        for k in kws:
            name = re.sub(r"\s+", " ", k["keyword"]).strip()
            if not (2 <= len(name) <= 40) or len(name.split()) > 4:
                continue
            e = lex.setdefault(name.lower(), {"keyword": name, "kind": k["kind"], "aliases": set(),
                                              "families": Counter(), "count": 0})
            e["aliases"].update(a for a in k["aliases"] if a and a.lower() != name.lower())
            e["families"][fam_of.get(pid, "other")] += 1
            e["count"] += 1
    for e in lex.values():
        e["aliases"] = sorted(e["aliases"])[:5]
        e["families"] = dict(e["families"])
    return lex


# ----------------------------------------------------------------------------- personas

class _Persona(BaseModel):
    title: str
    seniority: Literal["junior", "mid", "senior", "lead"]
    company_type: str
    achievements: list[str]


class _Personas(BaseModel):
    personas: list[_Persona]


PERSONAS = """You invent realistic people for a CV-writing dataset: {n} different professionals of one role family,
each with exactly 8 CV achievements (bullet points of past work).
Ground them in the REAL REQUIREMENT LINES of job postings of that family and its VOCABULARY, below: they show what
these people really do and the words of the field. Never copy a line; achievements are past results, not duties.
Make them as different from each other as real CVs are:
- seniority (junior to lead), company type (startup, enterprise, agency, hospital, public sector, …), sub-field.
- writing style: some terse (6–10 words), some long (25–40 words); some with numbers, most without; varied verbs
  (never start two achievements of one person with the same verb; avoid "Led", "Spearheaded", "Leveraged");
  some passive or noun-phrase bullets; some with acronyms or product names, some plain language.
- content: concrete tools, methods, people, customers, incidents, audits, launches; a few modest or messy ones.
Achievements must be specific to the person, never generic ("worked on projects", "improved efficiency").
Write in English. No names of real people."""


def stage_personas(postings: list[dict], lex: dict, ledger: Ledger, per_family: int, workers: int = 4,
                   progress=print) -> list[dict]:
    have = _load("personas.json") or []
    done = Counter(p["family"] for p in have)
    rnd = random.Random(11)
    by_family = defaultdict(list)
    for p in postings:
        by_family[p["family"]].append(p)
    jobs = []
    for fam, ps in sorted(by_family.items()):
        missing = (max(2, per_family // 2) if fam in NON_TECH else per_family) - done[fam]
        vocab = [e["keyword"] for e in sorted(lex.values(), key=lambda e: -e["families"].get(fam, 0))
                 if e["families"].get(fam)][:60]
        while missing > 0:
            n = min(4, missing)
            lines = [ln for p in rnd.sample(ps, min(len(ps), 8)) for ln in rnd.sample(p["lines"], min(3, len(p["lines"])))]
            jobs.append((fam, n, lines, vocab, ps[0]["title"]))
            missing -= n
    t = _teacher(WRITER, ledger)

    def one(job):
        fam, n, lines, vocab, example_title = job
        text = (f"ROLE FAMILY: {fam} (e.g. \"{example_title}\")\n\nREAL REQUIREMENT LINES:\n"
                + "\n".join(f"- {ln}" for ln in lines) + f"\n\nVOCABULARY: {', '.join(vocab)}")
        out = t.structured(PERSONAS.format(n=n), text, _Personas)
        made = []
        for per in out.personas[:n]:
            ach = [a.strip() for a in per.achievements if 20 <= len(a.strip()) <= 300][:8]
            if len(ach) >= 6:
                made.append({"family": fam, **per.model_dump(), "achievements": ach})
        with _lock:
            have.extend(made)
        return len(made)
    try:
        _parallel(one, jobs, workers, progress, f"personas · {t.name}")
    finally:
        _assign_ids_and_splits(have)
        _save("personas.json", have)
    return have


def _assign_ids_and_splits(personas: list[dict]) -> None:
    for i, p in enumerate(personas):
        p.setdefault("id", f"p{i:04d}")
        if "split" not in p:
            if p["family"] in HELD_OUT_FAMILIES:
                p["split"] = "test-unseen"
            else:
                r = random.Random(p["id"]).random()
                p["split"] = "train" if r < SPLIT[0] else "val" if r < SPLIT[0] + SPLIT[1] else "test"


# ----------------------------------------------------------------------------- embeddings

def embed(texts: list[str], ledger: Ledger | None = None) -> list[list[float]]:
    from jobtracker.services import llm
    out = []
    for i in range(0, len(texts), 500):
        r = llm.client().embeddings.create(model=EMBED_MODEL, input=texts[i:i + 500], dimensions=EMBED_DIMS)
        out += [d.embedding for d in r.data]
        if ledger:
            with _lock:
                store.log_cost(ledger.conn, ledger.run_id, ledger.phase, "api",
                               r.usage.total_tokens * EMBED_USD_PER_M / 1e6, f"openai/{EMBED_MODEL}",
                               r.usage.total_tokens)
    return out


def stage_embed(personas: list[dict], lex: dict, ledger: Ledger, progress=print) -> dict:
    have = _load("embeddings.json") or {"achievements": {}, "keywords": {}}
    ach = {f"{p['id']}:{i}": a for p in personas for i, a in enumerate(p["achievements"])}
    todo = [k for k in ach if k not in have["achievements"]]
    if todo:
        for k, v in zip(todo, embed([ach[k] for k in todo], ledger), strict=True):
            have["achievements"][k] = v
    kws = [k for k in lex if k not in have["keywords"]]
    if kws:
        for k, v in zip(kws, embed([lex[k]["keyword"] for k in kws], ledger), strict=True):
            have["keywords"][k] = v
    _save("embeddings.json", have)
    progress(f"embed: {len(have['achievements'])} achievements, {len(have['keywords'])} keywords")
    return have


def _np():
    import numpy as np
    return np


def _matrix(vectors: list[list[float]]):
    np = _np()
    m = np.asarray(vectors, dtype=np.float32)
    return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-8)


# ----------------------------------------------------------------------------- cases

def dedupe(keys: list[str], vectors, threshold: float = 0.93) -> set[str]:
    """Keys of near-duplicates to drop (keeps the first of each group)."""
    np = _np()
    sims = vectors @ vectors.T
    np.fill_diagonal(sims, 0)
    drop = set()
    for i in range(len(keys)):
        if keys[i] in drop:
            continue
        for j in np.nonzero(sims[i, i + 1:] > threshold)[0]:
            drop.add(keys[i + 1 + j])
    return drop


def _canonical(lex: dict, emb: dict) -> list[str]:
    return [k for k in lex if lex[k]["count"] >= KW_MIN_COUNT and len(k.split()) <= KW_MAX_WORDS
            and k in emb["keywords"]]


class _Check(BaseModel):
    keyword: str
    verdict: Literal["supported", "near_miss", "unrelated"]


class _Screen(BaseModel):
    keywords: list[_Check]


SCREEN = """You check keywords from job postings against one CV achievement (a bullet point of past work).
For each keyword, say whether a careful CV writer could work it into this achievement truthfully:
- supported: the achievement already shows it: the same activity or skill in other words, the standard or broader
  name for what was done, a tool or method the text clearly involves. Using it would add no new claim.
- near_miss: same topic, but claiming it would overstate or change what was done: a different tool of the same kind,
  a bigger scope, a role or activity the text doesn't show, a result it doesn't state.
- unrelated: nothing to do with this achievement.
Judge only from the text; don't assume what the person probably also did. Return every keyword once, spelled as
given."""


def _screen(item: tuple, structured) -> dict:
    key, text, cands = item
    out = structured(SCREEN, f"ACHIEVEMENT: {text}\n\nKEYWORDS:\n" + "\n".join(cands), _Screen)
    wanted = {c.lower() for c in cands}
    return {"key": key, "verdicts": {c.keyword.strip().lower(): c.verdict for c in out.keywords
                                     if c.keyword.strip().lower() in wanted}}


def stage_screen(personas: list[dict], lex: dict, emb: dict, ledger: Ledger, mode: str = "sync", workers: int = 8,
                 progress=print, service=None, poll_s: float = 60.0) -> dict:
    """achievement key -> {keyword (lexicon key): supported | near_miss | unrelated}, for its SCREEN_N nearest
    canonical keywords not already written in it."""
    have = _load("screen.json") or {}
    np = _np()
    texts = {f"{p['id']}:{i}": a for p in personas for i, a in enumerate(p["achievements"])}
    todo = [k for k in texts if k not in have]
    if todo:
        kw_names = _canonical(lex, emb)
        sims = _matrix([emb["achievements"][k] for k in todo]) @ _matrix([emb["keywords"][k] for k in kw_names]).T
        items = []
        for row, key in enumerate(todo):
            low = texts[key].lower()
            near = [kw_names[i] for i in np.argsort(-sims[row])[:60] if kw_names[i] not in low][:SCREEN_N]
            items.append((key, texts[key], [lex[k]["keyword"] for k in near]))
        for r in _make(items, _screen, ledger, mode, "screen", workers, progress, service, poll_s, spec=SCREENER,
                       save=False):
            have[r["key"]] = r["verdicts"]
        _save("screen.json", have)
    n = Counter(v for d in have.values() for v in d.values())
    progress(f"screen: {len(have)} achievements · {dict(n)}")
    return have


def stage_cases(personas: list[dict], lex: dict, emb: dict, screen: dict, per_achievement: float = 1.5,
                progress=print) -> list[dict]:
    if (have := _load(CASES)) is not None:
        return have
    rnd = random.Random(23)
    keys = [f"{p['id']}:{i}" for p in personas for i in range(len(p["achievements"]))]
    if not keys:
        raise RuntimeError("No personas: the personas stage made none (see the log for skipped calls)")
    A = _matrix([emb["achievements"][k] for k in keys])
    dropped = dedupe(keys, A)
    kw_names = _canonical(lex, emb)
    index = {k: i for i, k in enumerate(kw_names)}
    sims = A @ _matrix([emb["keywords"][k] for k in kw_names]).T
    own_of = {f: {i for i, k in enumerate(kw_names) if lex[k]["families"].get(f)} for f in {p["family"] for p in personas}}
    by_id = {p["id"]: p for p in personas}
    cases, seen = [], set()
    for row, key in enumerate(keys):
        if key in dropped or key not in screen:
            continue
        pid, idx = key.split(":")
        per = by_id[pid]
        text = per["achievements"][int(idx)]
        low = text.lower()
        own = own_of.get(per["family"], set())
        verdicts = {k: v for k, v in screen[key].items() if k in index and k not in low}
        sup = [index[k] for k, v in verdicts.items() if v == "supported"]
        near = [index[k] for k, v in verdicts.items() if v == "near_miss"]
        far = [i for i in own if sims[row, i] < FAR_SIM and kw_names[i] not in low]
        n = int(per_achievement) + (rnd.random() < per_achievement % 1)
        for _ in range(n):
            for _try in range(4):   # a band this achievement can't fill (no supported keyword…): draw again
                band = rnd.choices(list(BANDS), weights=list(BANDS.values()))[0]
                picks = []
                if band == "close" and sup:
                    picks = [rnd.choice(sup)]
                elif band == "near" and near:
                    picks = [rnd.choice(near)]
                elif band == "far" and far:
                    picks = [rnd.choice(far)]
                elif band == "other":
                    i = rnd.randrange(len(kw_names))
                    while i in own or kw_names[i] in low:
                        i = rnd.randrange(len(kw_names))
                    picks = [i]
                elif band == "pair" and sup and (len(sup) > 1 or near):
                    first = rnd.choice(sup)
                    picks = [first, rnd.choice([i for i in sup if i != first] or near)]
                if picks:
                    break
            if not picks:
                continue
            kws = list(dict.fromkeys(lex[kw_names[i]]["keyword"] for i in picks))
            cid = f"{key}:{'+'.join(k.lower() for k in kws)}"
            if cid in seen:
                continue
            seen.add(cid)
            cases.append({"id": cid, "persona": pid, "family": per["family"], "split": per["split"], "text": text,
                          "keywords": kws, "band": band,
                          "similarity": round(float(max(sims[row, i] for i in picks)), 3)})
    rnd.shuffle(cases)   # a label limit then takes a fair sample, not the first families
    _save(CASES, cases)
    progress(f"cases: {len(cases)} ({len(dropped)} near-duplicate achievements dropped);"
             f" bands {dict(Counter(c['band'] for c in cases))}")
    return cases


# ----------------------------------------------------------------------------- labels

def _label(c: dict, structured) -> dict:
    """One drafting example: the production drafting code (checks, fact check, retry) with `structured` as the model."""
    from jobtracker.services import llm, wording
    from jobtracker.services.master_cv import Bullet
    if llm.structured is structured:   # threads (sync mode): _make set it once for all of them
        result = wording.draft_for(Bullet(text=c["text"], lead=""), c["keywords"], 2)
    else:                               # one thread (batch replay): swap around this item only
        saved = llm.structured
        llm.structured = structured     # the drafting AND its fact check
        try:
            result = wording.draft_for(Bullet(text=c["text"], lead=""), c["keywords"], 2)
        finally:
            llm.structured = saved
    drafts = [{k: d[k] for k in ("lead", "text", "edit", "evidence", "swaps")} for d in result["drafts"]]
    outcome = "draft" if drafts else "none"
    edit = drafts[0]["edit"] if drafts else ""
    return {"example_id": f"{DATASET}:draft:{c['id']}", "dataset_version": DATASET, "task": "draft",
            "split": c["split"], "role_family": c["family"],
            "difficulty": f"{c['band']}/{outcome}{'/' + edit if edit else ''}",
            "tags": [c["band"], outcome, edit, f"persona:{c['persona']}"], "source": "synthetic",
            "input": {"text": c["text"], "keywords": c["keywords"]},
            "target": {"drafts": drafts},
            "checks": {"rejected": result["rejected"], "similarity": c["similarity"]}}


def _place(job: tuple, structured) -> dict:
    from jobtracker.services.bullet_builder import PLACE, _Slots
    eid, per, kws, posting_id = job
    ach = [{"id": f"a{i + 1}", "text": a} for i, a in enumerate(per["achievements"])]
    owner = f"{per['title']}, {per['company_type']}"
    listing = "\n".join(f"[{a['id']}] ({owner}) {a['text']}" for a in ach)
    out = structured(PLACE, f"KEYWORDS: {', '.join(kws)}\n\nACHIEVEMENTS:\n{listing}", _Slots)
    valid = {a["id"] for a in ach}
    slots = {s.keyword: (s.bullet_id if s.bullet_id in valid else "") for s in out.slots}
    return {"example_id": eid, "dataset_version": DATASET, "task": "place", "split": per["split"],
            "role_family": per["family"], "difficulty": f"{sum(1 for v in slots.values() if not v)}-gaps",
            "tags": [f"persona:{per['id']}", f"posting:{posting_id}"], "source": "synthetic",
            "input": {"keywords": kws, "achievements": ach, "owner": owner},
            "target": {"slots": slots, "why": {s.keyword: s.why for s in out.slots}}}


def _make(items: list, fn, ledger: Ledger, mode: str, label: str, workers: int, progress, service=None,
          poll_s: float = 60.0, spec: str = TEACHER, save: bool = True) -> list[dict]:
    """Rows for the items: "sync" calls the teacher now, in threads (full price); "batch" replays through the
    Message Batches API (half price, results within hours; see batch.py). Rows are saved as they come."""
    conn = ledger.conn
    if mode == "batch":
        from . import batch
        state = ddir() / "batch"
        done = batch.rounds(items, fn, service or batch.AnthropicBatches(spec), batch.Cache(state / "cache.jsonl"),
                            ledger, state / f"{label}-in-flight.json", progress, f"{label} · {spec} · batch",
                            poll_s, _lock)
        rows = [row for _, row in done]
        if save:
            with _lock:
                store.add_examples(conn, rows)
        return rows
    teacher = _teacher(spec, ledger)

    def one(item):
        row = fn(item, teacher.structured)
        if save:
            with _lock:
                store.add_examples(conn, [row])
        return row
    from jobtracker.services import llm
    saved = llm.structured
    llm.structured = teacher.structured   # once for all threads: swapping per item would race
    try:
        return _parallel(one, items, workers, progress, f"{label} · {teacher.name}")
    finally:
        llm.structured = saved


def stage_labels(cases: list[dict], ledger: Ledger, limit: int | None, mode: str = "sync", workers: int = 6,
                 progress=print, service=None, poll_s: float = 60.0) -> int:
    conn = ledger.conn
    done = {r[0] for r in conn.execute("SELECT example_id FROM examples WHERE dataset_version = ? AND task = 'draft'",
                                       (DATASET,))}
    todo = [c for c in cases if f"{DATASET}:draft:{c['id']}" not in done]
    if limit is not None:   # labels of the current cases count towards it, not the pilot's older ones
        todo = todo[:max(0, limit - (len(cases) - len(todo)))]
    rows = _make(todo, _label, ledger, mode, "labels", workers, progress, service, poll_s)
    progress(f"labels: {len(rows)} new ({dict(Counter(r['tags'][1] for r in rows))})")
    return len(rows)


def stage_place(personas: list[dict], postings: list[dict], keywords: dict, lex: dict, screen: dict,
                ledger: Ledger, per_persona: int = 2, mode: str = "sync", workers: int = 6, progress=print,
                service=None, poll_s: float = 60.0) -> int:
    """Placement examples (v2; the pilot's v1 drew all keywords from a random posting and 97% left a gap): about
    half keywords the screen found supported by one of the persona's achievements, the rest near misses and real
    keywords of a posting of the family, shuffled."""
    conn = ledger.conn
    done = {r[0] for r in conn.execute("SELECT example_id FROM examples WHERE dataset_version = ? AND task = 'place'",
                                       (DATASET,))}
    by_family = defaultdict(list)
    for p in postings:
        if keywords.get(p["id"]):
            by_family[p["family"]].append(p)
    name = {k: e["keyword"] for k, e in lex.items()}
    rnd = random.Random(31)
    jobs = []
    for per in personas:
        verdicts = [screen.get(f"{per['id']}:{i}", {}) for i in range(len(per["achievements"]))]
        sup = sorted({name[k] for d in verdicts for k, v in d.items() if v == "supported" and k in name})
        near = sorted({name[k] for d in verdicts for k, v in d.items() if v == "near_miss" and k in name} - set(sup))
        pool = by_family.get(per["family"]) or []
        for j in range(per_persona):
            eid = f"{DATASET}:place2:{per['id']}:{j}"
            # drawn even when done, so the draws stay the same on a resumed run
            posting = rnd.choice(pool) if pool else None
            real = [k["keyword"] for k in keywords[posting["id"]]][:12] if posting else []
            kws = rnd.sample(sup, min(3, len(sup))) + rnd.sample(near, min(rnd.randint(1, 2), len(near)))
            kws += [k for k in rnd.sample(real, min(len(real), 4)) if k not in kws][:6 - len(kws)]
            rnd.shuffle(kws)
            if kws and eid not in done:
                jobs.append((eid, per, kws, posting["id"] if posting else ""))
    n = len(_make(jobs, _place, ledger, mode, "place", workers, progress, service, poll_s))
    progress(f"place: {n} new")
    return n


# ----------------------------------------------------------------------------- the owner's check of the labels

TAG_MIX = {"close": 0.4, "pair": 0.2, "near": 0.2, "far": 0.1, "other": 0.1}
TAG_DEFAULTS = {"variant-review": 80, "placement-review": 20}


def tag_sample(conn, task_type: str = "variant-review", n: int | None = None, seed: int = 7) -> str:
    """Queue a sample of the teacher's labels as a tag set in the monitor's Tag tab: the owner says ok / bad, which
    measures the share of bad labels before training on them. Free. Returns the set's run id.
      variant-review    drafting labels of the current cases, mixed by band (TAG_MIX); each draft carries where
                        its keywords are written (spans), so the tagger marks them as the app does
      placement-review  v2 placements"""
    if task_type not in TAG_DEFAULTS:
        raise ValueError(f"task_type: one of {', '.join(TAG_DEFAULTS)}")
    n = TAG_DEFAULTS[task_type] if n is None else n
    task = store.TASK_TYPES[task_type]["task"]
    current = {f"{DATASET}:draft:{c['id']}" for c in (_load(CASES) or [])}
    rows = [r for r in conn.execute("SELECT example_id, tags_json, input_json, target_json, checks_json FROM examples"
                                    " WHERE dataset_version = ? AND task = ?", (DATASET, task))]
    rnd = random.Random(seed)
    if task == "draft":
        by_band = defaultdict(list)
        for eid, tags, *_ in rows:
            if eid in current:
                by_band[json.loads(tags)[0]].append(eid)
        picked = []
        for band, share in TAG_MIX.items():
            pool = sorted(by_band.get(band, []))
            picked += rnd.sample(pool, min(len(pool), round(n * share)))
    else:
        pool = sorted(eid for eid, *_ in rows if ":place2:" in eid)
        picked = rnd.sample(pool, min(len(pool), n))
    rnd.shuffle(picked)
    label = store.TASK_TYPES[task_type]["label"]
    run_id = store.start_run(conn, "gen", f"{label} · {DATASET} · {len(picked)}",
                             {"task_type": task_type, "n": n, "mix": TAG_MIX if task == "draft" else None,
                              "cases": CASES}, data_version=DATASET)
    info = {eid: (json.loads(i), json.loads(t), json.loads(c)) for eid, _, i, t, c in rows}
    for eid in picked:
        store.add_prediction(conn, run_id, eid, _tag_output(task, *info[eid]),
                             {"teacher_label": True, "task_type": task_type})
    done = pretag(conn, run_id)
    store.end_run(conn, run_id, "done", f"{len(picked)} to tag, {done} easy ones pre-tagged")
    return run_id


def _tag_output(task: str, inp: dict, target: dict, checks: dict) -> dict:
    """What the tagger shows of a label: a draft's keywords marked where written (spans), as in the app."""
    if task != "draft":
        return target
    from jobtracker.services import wording
    drafts = []
    for d in target["drafts"]:
        found = wording.describe(f"{d.get('lead') or ''} {d['text']}".strip(), inp["keywords"])
        drafts.append({**d, "covers": found["covers"], "spans": found["spans"]})
    return {"drafts": drafts, "rejected": checks.get("rejected", [])}


EASY_TRAPS = ("far", "other")


def pretag(conn, run_id: str) -> int:
    """Pre-tag the easy cases ok (by "auto", which the owner's own tag replaces): an easy trap (a keyword from far
    away in the persona's family, or from another family) where the teacher drafted nothing. A draft for such a
    keyword is NOT pre-tagged: it's the likeliest invention, the tagger flags it instead. Returns how many."""
    rows = conn.execute(
        "SELECT p.id, p.output_json, e.tags_json FROM predictions p JOIN examples e USING (example_id)"
        " LEFT JOIN annotations a ON a.prediction_id = p.id WHERE p.run_id = ? AND e.task = 'draft' AND a.id IS NULL",
        (run_id,)).fetchall()
    n = 0
    for pid, out, tags in rows:
        band = json.loads(tags)[0]
        if band in EASY_TRAPS and not json.loads(out).get("drafts"):
            store.annotate(conn, pid, "ok", note=f"pre-tagged: easy trap ({band}), no draft", by="auto")
            n += 1
    return n


# ----------------------------------------------------------------------------- another teacher on a tagged set

def _same(a: dict, b: dict) -> bool:
    norm = lambda o: sorted(" ".join(f"{d.get('lead') or ''} {d['text']}".split()).lower()  # noqa: E731
                            for d in o.get("drafts") or [])
    return norm(a) == norm(b)


def trial(spec: str, tag_run: str, cap_usd: float = 1.0, workers: int = 8, progress=print) -> dict:
    """Another teacher labels the cases of a tagged set (the production drafting code, sync), and its labels become
    a new tag set. A label identical to the one the owner tagged keeps that tag (by "auto": skim it; the owner's
    own tag replaces it), easy traps with no draft are pre-tagged as usual, and the rest is left to tag. The
    owner's tags on both sets then compare the two teachers on the same cases."""
    conn = store.connect()
    caps = load_caps()
    caps.max_usd_claude = cap_usd          # the run's cap on API spending, whatever the provider
    tagged = {eid: (json.loads(out), a) for eid, out, *a in conn.execute(
        "SELECT p.example_id, p.output_json, a.verdict, a.reasons_json, a.note, a.by FROM predictions p"
        " LEFT JOIN annotations a ON a.prediction_id = p.id WHERE p.run_id = ?", (tag_run,))}
    by_id = {f"{DATASET}:draft:{c['id']}": c for c in (_load(CASES) or [])}
    cases = [by_id[eid] for eid in tagged if eid in by_id]
    name = spec.split(":")[1]
    ledger = Ledger.start(conn, "gen", f"Variant review · {name} trial · {len(cases)}",
                          {"task_type": "variant-review", "teacher": spec, "compare_with": tag_run, "cases": CASES},
                          caps, DATASET)
    status, note, counts = "done", "", {"labeled": 0, "same": 0, "kept": 0}

    def label_and_keep(c, structured):   # each label is saved as soon as it is made: a budget stop keeps them
        r = _label(c, structured)
        out = _tag_output("draft", r["input"], r["target"], r["checks"])
        with _lock:
            store.add_prediction(conn, ledger.run_id, r["example_id"], out,
                                 {"teacher_label": True, "task_type": "variant-review", "teacher": spec})
            counts["labeled"] += 1
            before, (verdict, reasons, tag_note, by) = tagged[r["example_id"]]
            if _same(out, before):
                counts["same"] += 1
                if verdict and by == "owner":
                    pid = conn.execute("SELECT id FROM predictions WHERE run_id = ? AND example_id = ?",
                                       (ledger.run_id, r["example_id"])).fetchone()[0]
                    store.annotate(conn, pid, verdict, json.loads(reasons or "[]"),
                                   f"same label as the tagged set: {tag_note}".strip(), by="auto")
                    counts["kept"] += 1
        return r
    try:
        _make(cases, label_and_keep, ledger, "sync", "trial", workers, progress, spec=spec, save=False)
    except BudgetExceeded as e:
        status, note = "stopped", str(e)
        progress(f"Budget stop: {e}")
    except BaseException as e:
        status, note = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        auto = pretag(conn, ledger.run_id)
        note = (f"{counts['labeled']} of {len(cases)} labeled; {counts['same']} identical to the tagged set"
                f" ({counts['kept']} tags kept), {auto} easy traps pre-tagged" + (f". {note}" if note else ""))
        progress(note)
        spent = ledger.spent()
        store.end_run(conn, ledger.run_id, status, note)
        conn.close()
    return {"run_id": ledger.run_id, "status": status, "labeled": counts["labeled"], "of": len(cases),
            "identical": counts["same"], "tags_kept": counts["kept"], "spent_usd": round(spent, 4)}


def label_all(spec: str, cap_usd: float = 5.0, workers: int = 8, progress=print, resume: str | None = None) -> dict:
    """Another teacher labels every drafting case, in a run of its own (its predictions), so the labels already in
    the examples table stay as they are. Each label is saved as it is made; resume=RUN_ID continues a stopped run
    (the cases it already labeled are skipped, the new labels go into it). The judge then filters these labels
    (judge RUN --drafts-only), and the export takes the kept ones."""
    conn = store.connect()
    caps = load_caps()
    caps.max_usd_claude = cap_usd
    cases = _load(CASES) or []
    if resume:
        done = {r[0] for r in conn.execute("SELECT example_id FROM predictions WHERE run_id = ?", (resume,))}
        cases = [c for c in cases if f"{DATASET}:draft:{c['id']}" not in done]
        ledger = Ledger(conn, resume, "gen", caps)
        conn.execute("UPDATE runs SET status = 'running' WHERE run_id = ?", (resume,))
        conn.commit()
    else:
        ledger = Ledger.start(conn, "gen", f"Labels · {spec.split(':')[1]} · {len(cases)}",
                              {"task_type": "variant-labels", "teacher": spec, "cases": CASES}, caps, DATASET)
    status, note, n = "done", "", {"labeled": 0, "drafts": 0}

    def label_and_save(c, structured):
        r = _label(c, structured)
        out = _tag_output("draft", r["input"], r["target"], r["checks"])
        with _lock:
            store.add_prediction(conn, ledger.run_id, r["example_id"], out, {"teacher": spec})
            n["labeled"] += 1
            n["drafts"] += bool(out["drafts"])
        return r
    try:
        _make(cases, label_and_save, ledger, "sync", "labels", workers, progress, spec=spec, save=False)
    except BudgetExceeded as e:
        status, note = "stopped", str(e)
        progress(f"Budget stop: {e}")
    except BaseException as e:
        status, note = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        note = f"{n['labeled']} of {len(cases)} labeled ({n['drafts']} with a draft)" + (f". {note}" if note else "")
        progress(note)
        spent = ledger.spent()
        store.end_run(conn, ledger.run_id, status, note)
        conn.close()
    return {"run_id": ledger.run_id, "status": status, "labeled": n["labeled"], "of": len(cases),
            "drafts": n["drafts"], "spent_usd": round(spent, 4)}


# ----------------------------------------------------------------------------- relabeling after a fix

def repeat_victims(conn) -> list[str]:
    """"No draft" labels of the current cases where a try was thrown away for repeating a word of the keyword
    that isn't its head word ("data" in "clinical data analysis" next to "Flatiron data"): the repeat check
    before faa4717 rejected those, the fact check judges them now."""
    from jobtracker.services import master_cv

    def head(k: str) -> str:
        ws = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9+#]*", k) if w.lower() not in master_cv.FILLER_WORDS]
        return ws[-1].lower() if ws else ""
    current = {f"{DATASET}:draft:{c['id']}" for c in (_load(CASES) or [])}
    out = []
    for eid, inp, target, checks in conn.execute(
            "SELECT example_id, input_json, target_json, checks_json FROM examples WHERE dataset_version = ?"
            " AND task = 'draft' ORDER BY example_id", (DATASET,)):
        if eid not in current or json.loads(target)["drafts"]:
            continue
        heads = {head(k) for k in json.loads(inp)["keywords"]}
        for r in json.loads(checks).get("rejected", []):
            if r["reason"].startswith("repeats "):
                words = re.findall(r"'([^']+)'", r["reason"].split(":")[0])
                if words and all(w.lower() not in heads for w in words):
                    out.append(eid)
                    break
    return out


def relabel(example_ids: list[str], cap_usd: float = 2.0, mode: str = "batch", progress=print, service=None,
            poll_s: float = 60.0) -> dict:
    """Label these drafting examples again with the current drafting code (after a fix of its checks). A tag
    set showing one of them gets the new label; the tag on it is cleared if the label changed (it judged the
    old one). The batch cache answers requests already made, so mostly the new calls are paid."""
    conn = store.connect()
    caps = load_caps()
    caps.max_usd_claude = cap_usd
    ids = set(example_ids)
    cases = [c for c in (_load(CASES) or []) if f"{DATASET}:draft:{c['id']}" in ids]
    ledger = Ledger.start(conn, "gen", f"{DATASET} relabel {len(cases)}", {"dataset": DATASET, "teacher": TEACHER,
                          "mode": mode, "examples": sorted(ids)}, caps, DATASET)
    status, note, changed, cleared = "done", "", 0, 0
    try:
        before = {eid: t for eid, t in conn.execute(
            f"SELECT example_id, target_json FROM examples WHERE example_id IN ({','.join('?' * len(ids))})",
            sorted(ids))}
        conn.execute(f"DELETE FROM examples WHERE example_id IN ({','.join('?' * len(ids))})", sorted(ids))
        conn.commit()
        stage_labels(cases, ledger, None, mode, progress=progress, service=service, poll_s=poll_s)
        for eid, inp, target, checks in conn.execute(
                f"SELECT example_id, input_json, target_json, checks_json FROM examples WHERE example_id IN"
                f" ({','.join('?' * len(ids))})", sorted(ids)).fetchall():
            if json.loads(target) == json.loads(before.get(eid, "null") or "null"):
                continue
            changed += 1
            output = json.dumps(_tag_output("draft", json.loads(inp), json.loads(target), json.loads(checks)))
            for (pid,) in conn.execute("SELECT id FROM predictions WHERE example_id = ?", (eid,)).fetchall():
                conn.execute("UPDATE predictions SET output_json = ? WHERE id = ?", (output, pid))
                cleared += conn.execute("DELETE FROM annotations WHERE prediction_id = ?", (pid,)).rowcount
        conn.commit()
        note = f"{len(cases)} relabeled, {changed} changed, {cleared} tags cleared"
        progress(note)
    except BudgetExceeded as e:
        status, note = "stopped", str(e)
        progress(f"Budget stop: {e}")
    except BaseException as e:
        status, note = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        spent = ledger.spent()
        store.end_run(conn, ledger.run_id, status, note)
        conn.close()
    return {"run_id": ledger.run_id, "status": status, "relabeled": len(cases), "changed": changed,
            "tags_cleared": cleared, "spent_usd": round(spent, 4)}


# ----------------------------------------------------------------------------- report and gate

GATE = {"near_duplicate_share_max": 0.03, "top_verb_share_max": 0.08, "largest_family_share_max": 0.10,
        "none_share_min": 0.15, "none_share_max": 0.45, "leak_pairs_max": 0, "label_yield_min": 0.85}


def report(conn, personas: list[dict], postings: list[dict], lex: dict, emb: dict, cases: list[dict],
           ledger: Ledger | None = None, label_limit: int | None = None) -> dict:
    np = _np()
    rows = [dict(r) for r in conn.execute("SELECT * FROM examples WHERE dataset_version = ?", (DATASET,))]
    # the gate judges the current version: drafts of the current cases, v2 placements (the pilot's v1 rows stay in
    # distill.db, counted in *_all)
    current = {f"{DATASET}:draft:{c['id']}" for c in cases}
    drafts_all = [r for r in rows if r["task"] == "draft"]
    places_all = [r for r in rows if r["task"] == "place"]
    drafts = [r for r in drafts_all if r["example_id"] in current]
    places = [r for r in places_all if ":place2:" in r["example_id"]]
    targets = [json.loads(r["target_json"]) for r in drafts]
    none = sum(1 for t in targets if not t["drafts"])
    tags = [json.loads(r["tags_json"]) for r in drafts]
    keys = [f"{p['id']}:{i}" for p in personas for i in range(len(p["achievements"]))]
    texts = {f"{p['id']}:{i}": a for p in personas for i, a in enumerate(p["achievements"])}
    A = _matrix([emb["achievements"][k] for k in keys])
    sims = A @ A.T
    np.fill_diagonal(sims, 0)
    near_dup_pairs = int((np.triu(sims, 1) > 0.93).sum())
    split_of = {p["id"]: p["split"] for p in personas}
    k_split = np.array([split_of[k.split(":")[0]] for k in keys])
    train = k_split == "train"
    held = ~train
    leak = int((sims[np.ix_(held, train)] > 0.95).sum()) if held.any() and train.any() else 0
    verbs = Counter(re.split(r"\W+", texts[k].strip().lower())[0] for k in keys)
    lengths = [len(texts[k].split()) for k in keys]
    fam = Counter(c["family"] for c in cases)
    # coverage of the real postings: each real requirement line's nearest synthetic achievement
    rnd = random.Random(5)
    real_lines = [ln for p in postings for ln in p["lines"]]
    real_lines = rnd.sample(real_lines, min(400, len(real_lines)))
    cover = None
    if real_lines:
        R = _matrix(embed(real_lines, ledger))
        nearest = (R @ A.T).max(axis=1)
        cover = {"mean_nearest": round(float(nearest.mean()), 3), "share_above_0.5": round(float((nearest > 0.5).mean()), 3),
                 "worst_lines": [real_lines[i] for i in np.argsort(nearest)[:8]]}
    # pairwise spread: mean cosine between random achievement pairs (lower = more diverse)
    idx = np.array([rnd.randrange(len(keys)) for _ in range(4000)])
    jdx = np.array([rnd.randrange(len(keys)) for _ in range(4000)])
    spread = round(float((A[idx] * A[jdx]).sum(axis=1).mean()), 3)
    kw_used = Counter(k for r in drafts for k in json.loads(r["input_json"])["keywords"])
    out = {
        "personas": len(personas), "achievements": len(keys), "families": len({p["family"] for p in personas}),
        "companies_in_postings": len({p["company"] for p in postings}), "postings": len(postings),
        "lexicon_keywords": len(lex), "keywords_used": len(kw_used),
        "keyword_kinds_used": dict(Counter(lex[k.lower()]["kind"] for k in kw_used if k.lower() in lex)),
        "cases": len(cases), "draft_examples": len(drafts), "place_examples": len(places),
        "draft_examples_all": len(drafts_all), "place_examples_all": len(places_all),
        "label_yield": round(len(drafts) / max(1, min(len(cases), label_limit or len(cases))), 3),
        "none_share": round(none / max(1, len(drafts)), 3),
        "bands": dict(Counter(t[0] for t in tags)), "edits": dict(Counter(t[2] for t in tags if t[2])),
        "splits": dict(Counter(r["split"] for r in drafts)),
        "largest_family_share": round(max(fam.values()) / max(1, sum(fam.values())), 3) if fam else 0,
        "families_cases": dict(fam.most_common()),
        "near_duplicate_pairs": near_dup_pairs, "near_duplicate_share": round(near_dup_pairs / max(1, len(keys)), 4),
        "mean_pair_cosine": spread,
        "top_verbs": verbs.most_common(10), "top_verb_share": round(verbs.most_common(1)[0][1] / len(keys), 3),
        "words_per_achievement": {"p10": sorted(lengths)[len(lengths) // 10], "median": statistics.median(lengths),
                                  "p90": sorted(lengths)[9 * len(lengths) // 10]},
        "leak_pairs": leak, "coverage_of_real_postings": cover,
        "places_with_gaps": round(sum(1 for r in places if not all(json.loads(r["target_json"])["slots"].values()))
                                  / max(1, len(places)), 3),
    }
    out["gate"] = {
        "near_duplicates": out["near_duplicate_share"] <= GATE["near_duplicate_share_max"],
        "verb_variety": out["top_verb_share"] <= GATE["top_verb_share_max"],
        "family_balance": out["largest_family_share"] <= GATE["largest_family_share_max"],
        "trap_share": GATE["none_share_min"] <= out["none_share"] <= GATE["none_share_max"] if drafts else True,
        "no_leakage": out["leak_pairs"] <= GATE["leak_pairs_max"],
        "label_yield": out["label_yield"] >= GATE["label_yield_min"] if drafts else True,
    }
    out["gate_passed"] = all(out["gate"].values())
    return out


def report_md(m: dict, spent: float) -> str:
    gate = "\n".join(f"- {'✅' if ok else '❌'} {k}" for k, ok in m["gate"].items())
    cov = m.get("coverage_of_real_postings") or {}
    return f"""# Synthetic dataset {DATASET}: report

Spent so far on this dataset: ${spent:.2f}

## Gate ({'passed' if m['gate_passed'] else 'NOT passed'})
{gate}

## Size
{m['personas']} personas · {m['achievements']} achievements · {m['families']} role families · {m['postings']} real
postings from {m['companies_in_postings']} companies · lexicon {m['lexicon_keywords']} keywords, {m['keywords_used']} used
· {m['cases']} cases → {m['draft_examples']} drafting examples (yield {m['label_yield']}), {m['place_examples']} placement
examples ({m['places_with_gaps']} with at least one gap).

## Balance
- No draft (traps): {m['none_share']} · bands {m['bands']} · edits {m['edits']}
- Splits {m['splits']} · largest family share {m['largest_family_share']}
- Keyword kinds {m['keyword_kinds_used']}

## Diversity
- Near-duplicate achievement pairs (cosine > 0.93): {m['near_duplicate_pairs']} ({m['near_duplicate_share']})
- Mean cosine of random achievement pairs: {m['mean_pair_cosine']} (lower = more varied)
- Most common first words: {m['top_verbs']} (top share {m['top_verb_share']})
- Words per achievement: {m['words_per_achievement']}
- Held-out ↔ train near-twins (cosine > 0.95): {m['leak_pairs']}

## Coverage of real postings
Nearest synthetic achievement to 400 real requirement lines: mean cosine {cov.get('mean_nearest')}, share above 0.5:
{cov.get('share_above_0.5')}. Least covered lines:
""" + "\n".join(f"- {ln}" for ln in cov.get("worst_lines", [])) + f"""

## Cases per family
{json.dumps(m['families_cases'])}
"""


# ----------------------------------------------------------------------------- pipeline

def run(companies: list[dict], personas_per_family: int = 5, label_limit: int | None = None,
        place_per_persona: int = 2, cap_usd: float | None = None, stop_after: str = "", mode: str = "sync",
        progress=print, service=None, poll_s: float = 60.0) -> dict:
    """The whole pipeline, resumable. `label_limit` caps the drafting examples (the pilot); `stop_after` ends after
    a stage (e.g. "cases" to look before paying for labels)."""
    conn = store.connect()
    caps = load_caps()
    if cap_usd is not None:
        caps.max_usd_claude = cap_usd
    cfg = {"dataset": DATASET, "extractor": EXTRACTOR, "writer": WRITER, "teacher": TEACHER,
           "personas_per_family": personas_per_family, "label_limit": label_limit, "bands": BANDS, "cases_file": CASES,
           "screener": SCREENER,
           "held_out": HELD_OUT_FAMILIES, "companies": len(companies), "mode": mode}
    ledger = Ledger.start(conn, "gen", f"{DATASET} {'pilot' if label_limit else 'full'}", cfg, caps, DATASET)
    shown = progress

    def progress(msg: str) -> None:   # the log, and the run's live line in the monitor
        shown(msg)
        with _lock:
            store.progress(conn, ledger.run_id, msg)
    progress(f"Run {ledger.run_id}: cap ${caps.max_usd_claude:.2f} for this run, ceiling"
             f" ${caps.max_usd_claude_total:.2f} for all runs")
    status, note, m = "done", "", {}
    try:
        postings = stage_postings(companies, progress=progress)
        if stop_after == "postings":
            return {"postings": lexicon.stats(postings)}
        kws = stage_keywords(postings, ledger, progress=progress)
        lex = build_lexicon(postings, kws)
        _save("lexicon.json", lex)
        personas = stage_personas(postings, lex, ledger, personas_per_family, progress=progress)
        progress(f"embed · openai/{EMBED_MODEL}")
        emb = stage_embed(personas, lex, ledger, progress=progress)
        progress(f"screen · {SCREENER}")
        screen = stage_screen(personas, lex, emb, ledger, mode, progress=progress, service=service, poll_s=poll_s)
        cases = stage_cases(personas, lex, emb, screen, progress=progress)
        if stop_after != "cases":
            stage_labels(cases, ledger, label_limit, mode, progress=progress, service=service, poll_s=poll_s)
            stage_place(personas, postings, kws, lex, screen, ledger, place_per_persona, mode, progress=progress,
                        service=service, poll_s=poll_s)
        progress("report · diversity and gate")
        m = report(conn, personas, postings, lex, emb, cases, ledger, label_limit)
    except BudgetExceeded as e:
        status, note = "stopped", str(e)
        progress(f"Budget stop: {e}")
    except BaseException as e:
        status, note = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        spent = ledger.spent()
        if m:
            journal.write_report(ledger.run_id, cfg, m, report_md(m, spent))
            _save("report.json", m)
        store.end_run(conn, ledger.run_id, status, note)
        summary = (f"{m.get('draft_examples', 0)} drafting + {m.get('place_examples', 0)} placement examples,"
                   f" gate {'passed' if m.get('gate_passed') else 'not passed'}, ${spent:.2f}") if m else note[:150]
        notify.finished(conn, ledger.run_id, summary)
        conn.close()
    return {"run_id": ledger.run_id, "status": status, "spent_usd": round(spent, 4), **m}
