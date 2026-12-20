"""Embeddings of flashcards and syllabus concepts, cached per user (card_vectors.npz in the user's data folder).

A card is embedded once, as its topic, question and expected answer: the question alone doesn't tell two concepts of
one field apart (measured 2026-12-20 on 16 pairs across payroll, survival analysis, nursing, accounting, logistics,
law and SQL: with text-embedding-3-small on questions, same-concept pairs scored 0.51 to 0.85 and different-concept
pairs up to 0.62; text-embedding-3-large at 1024 dimensions on question + answer separated them better). On the
larger `eval cards` set the two still overlap (0.56 to 0.68): card_index's thresholds and the judge handle that.
That costs about $0.13 per million tokens: a few cents for thousands of cards, each embedded once.

`embed` returns None (no OpenAI key, or the call failed): the card index then works by keyword only.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import threading

import numpy as np

from .. import users
from ..logs import log
from . import llm, usage

MODEL = "text-embedding-3-large"
DIMS = 1024
FILENAME = "card_vectors.npz"
BATCH = 256          # inputs per request
MAX_CHARS = 4_000    # a card is far shorter; anything longer is cut

_lock = threading.Lock()


def _key(text: str) -> str:
    return hashlib.sha1(f"{MODEL}/{DIMS}\n{text}".encode()).hexdigest()


def _path():
    return users.data_dir() / FILENAME


def _load() -> dict[str, np.ndarray]:
    path = _path()
    if not path.exists():
        return {}
    try:
        with np.load(path) as f:
            return dict(zip(f["keys"].tolist(), f["vecs"], strict=True))
    except Exception as e:  # a damaged cache is rebuilt
        log.warning("Card vectors unreadable (%s): starting again", e)
        return {}


def _save(cache: dict[str, np.ndarray]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".npz")
    os.close(fd)
    try:
        np.savez(tmp, keys=np.array(list(cache)), vecs=np.stack(list(cache.values())).astype(np.float16))
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _fetch(texts: list[str]) -> list[list[float]]:
    """One embeddings request (recorded in the usage costs)."""
    response = llm.client().embeddings.create(model=MODEL, input=texts, dimensions=DIMS)
    usage.record_embedding(response, MODEL)
    return [d.embedding for d in sorted(response.data, key=lambda d: d.index)]


def available() -> bool:
    return llm.openai_available()


def embed(texts: list[str]) -> np.ndarray | None:
    """Unit vectors for `texts` (one row each), from the cache or the API; None when embeddings can't be had."""
    if not texts:
        return np.zeros((0, DIMS), dtype=np.float32)
    if not available():
        return None
    texts = [t[:MAX_CHARS] for t in texts]
    keys = [_key(t) for t in texts]
    with _lock:
        cache = _load()
        missing = list(dict.fromkeys(t for t, k in zip(texts, keys, strict=True) if k not in cache))
        if missing:
            try:
                with usage.feature("cards.embed"):
                    for i in range(0, len(missing), BATCH):
                        part = missing[i:i + BATCH]
                        for t, v in zip(part, _fetch(part), strict=True):
                            v = np.asarray(v, dtype=np.float32)
                            cache[_key(t)] = v / (np.linalg.norm(v) or 1.0)
            except Exception as e:
                log.warning("Card embeddings failed (%s): keyword search only", e)
                return None
            finally:
                if cache:
                    _save(cache)
    return np.stack([cache[k] for k in keys]).astype(np.float32)
