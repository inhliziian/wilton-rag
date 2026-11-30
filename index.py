"""Index: chunks -> embeddings (OpenRouter, cached) -> Chroma vector database.

Usage:
    python index.py                      # structured chunks with the default model
    python index.py --chunks fixed       # the fixed-size baseline (for the retrieval comparison)
    python index.py --model openai/text-embedding-3-small

What gets embedded is a contextual header plus the chunk text:
    "Financial Regulations > 18. Preferred suppliers register\n18.1. The Council may ..."
so a chunk like "- take reasonable care of others" still says which policy it belongs to.

Embeddings are cached in data/index/cache/<model>.npz by sha256(text). Re-running costs nothing
unless a chunk changed; the cache is committed so CI does not re-embed the corpus.
The Chroma database (data/index/chroma/) is rebuilt from the cache in seconds and is not committed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
from pathlib import Path

import chromadb
import numpy as np

import openrouter

ROOT = Path(__file__).parent
DATA = ROOT / "data"
CHUNK_FILES = {"structured": DATA / "chunks.jsonl", "fixed": DATA / "chunks_fixed.jsonl"}
INDEX = DATA / "index"
CACHE = INDEX / "cache"
CHROMA = INDEX / "chroma"

DEFAULT_MODEL = "qwen/qwen3-embedding-8b"
log = logging.getLogger("index")


def slug(model: str) -> str:
    return model.replace("/", "__").replace(":", "_")


def collection_name(chunks: str, model: str) -> str:
    return f"{chunks}__{slug(model)}"[:60]


def embed_text(c: dict) -> str:
    """Contextual header + text. The header is only for retrieval; answers cite c['text']."""
    header = c["title"] + (f" > {c['section']}" if c.get("section") else "")
    return f"{header}\n{c['text']}"


def load_chunks(kind: str) -> list[dict]:
    path = CHUNK_FILES[kind]
    if not path.exists():
        raise SystemExit(f"{path.relative_to(ROOT)} missing - run `python ingest.py` first")
    return [json.loads(l) for l in path.open()]


class EmbeddingCache:
    def __init__(self, model: str):
        self.path = CACHE / f"{slug(model)}.npz"
        self.vectors: dict[str, np.ndarray] = {}
        if self.path.exists():
            z = np.load(self.path)
            self.vectors = dict(zip(z["keys"].tolist(), z["vectors"]))

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    def missing(self, texts: list[str]) -> list[str]:
        seen, out = set(), []
        for t in texts:
            k = self.key(t)
            if k not in self.vectors and k not in seen:
                seen.add(k)
                out.append(t)
        return out

    def add(self, texts: list[str], vectors: list[list[float]]) -> None:
        for t, v in zip(texts, vectors):
            self.vectors[self.key(t)] = np.asarray(v, dtype=np.float16)   # half precision: half the size

    def get(self, text: str) -> np.ndarray:
        return self.vectors[self.key(text)].astype(np.float32)

    def save(self, keep: set[str] | None = None) -> None:
        CACHE.mkdir(parents=True, exist_ok=True)
        items = [(k, v) for k, v in self.vectors.items() if keep is None or k in keep]
        np.savez_compressed(self.path, keys=np.array([k for k, _ in items]),
                            vectors=np.stack([v for _, v in items]))


def chroma_metadata(c: dict) -> dict:
    """Chroma accepts only str/int/float/bool values, no None and no lists."""
    meta = {k: c[k] for k in ("doc_id", "title", "source_url", "format", "doc_type", "date", "version",
                              "section", "page", "is_current", "tokens") if c.get(k) is not None}
    meta["year"] = int(c["date"][:4]) if c.get("date") else 0
    if c.get("clauses"):
        meta["clauses"] = ",".join(c["clauses"])
    return meta


def build(kind: str, model: str) -> None:
    t0 = time.time()
    chunks = load_chunks(kind)
    texts = [embed_text(c) for c in chunks]
    cache = EmbeddingCache(model)
    todo = cache.missing(texts)
    log.info("index %s chunks (%d) with %s: %d cached, %d to embed",
             kind, len(chunks), model, len(texts) - len(todo), len(todo))

    batch = 64
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        cache.add(part, openrouter.embed(part, model))
        log.info("  embedded %d/%d  (%s)", min(i + batch, len(todo)), len(todo), openrouter.cost_summary())
    if todo:
        cache.save()
        log.info("  cache saved: %s (%d vectors)", cache.path.relative_to(ROOT), len(cache.vectors))

    client = chromadb.PersistentClient(path=str(CHROMA))
    name = collection_name(kind, model)
    try:
        client.delete_collection(name)
    except Exception:
        pass
    col = client.create_collection(name, metadata={"hnsw:space": "cosine", "model": model, "chunks": kind})
    vectors = np.stack([cache.get(t) for t in texts])
    for i in range(0, len(chunks), 500):
        part = chunks[i:i + 500]
        col.add(ids=[c["chunk_id"] for c in part], embeddings=vectors[i:i + 500].tolist(),
                documents=[c["text"] for c in part], metadatas=[chroma_metadata(c) for c in part])
    log.info("chroma collection %r: %d vectors, dim %d -> %s", name, col.count(), vectors.shape[1],
             CHROMA.relative_to(ROOT))
    log.info("done in %.1fs, API cost: %s", time.time() - t0, openrouter.cost_summary())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--chunks", choices=sorted(CHUNK_FILES), default="structured")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"OpenRouter embedding model (default {DEFAULT_MODEL})")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    build(args.chunks, args.model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
