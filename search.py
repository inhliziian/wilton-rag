"""Hybrid search: BM25 + vector (Chroma), merged with RRF, then reranked. Metadata filters on all paths.

Usage:
    python search.py "How much does an adult burial cost?"
    python search.py "petty cash" --mode vector --k 3
    python search.py "tree works" --type policy --since 2025 --include-old

Each stage (embed, bm25, vector, rerank) is timed into the run's openrouter ledger: the agent's traces show it.

Modes (compared in evals/retrieval_eval.py):
    vector         embeddings only
    bm25           keywords only
    hybrid         BM25 + vector, Reciprocal Rank Fusion
    hybrid_rerank  hybrid top-N, then a cross-encoder reranker (default)
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from dataclasses import dataclass, field

import chromadb
from rank_bm25 import BM25Okapi

import openrouter
from index import CHROMA, DEFAULT_MODEL, collection_name, embed_text, load_chunks

DEFAULT_RERANKER = "cohere/rerank-v3.5"
CANDIDATES = 30      # how many each retriever returns before fusion / rerank
RRF_K = 60           # standard RRF constant: score = sum 1 / (RRF_K + rank)
MODES = ("vector", "bm25", "hybrid", "hybrid_rerank")
log = logging.getLogger("search")

STOP = set("""a an and are as at be by can do does for from has have how i if in is it its me my of on or our
should that the their there this to was we what when where which who why will with you your""".split())


def tokenize(text: str) -> list[str]:
    """Lowercase words, keeping clause numbers (9.1), money (315) and codes (fc291) intact."""
    toks = re.findall(r"\d+(?:\.\d+)+|[a-z0-9]+(?:['’-][a-z0-9]+)*", text.lower().replace("£", " "))
    out = []
    for t in toks:
        out.append(t)
        if "-" in t:                       # "glyphosate-based" also counts as "glyphosate", "based"
            out += t.split("-")
    return [t for t in out if t not in STOP]


@dataclass
class Filters:
    current_only: bool = True                 # hide superseded policy versions by default
    doc_type: str | None = None
    since_year: int | None = None
    format: str | None = None
    doc_id: str | None = None                 # one document only (the agent's search_documents tool)
    exclude_doc_ids: tuple[str, ...] = ()     # never these documents (access groups: mcp_server.py)

    def match(self, c: dict) -> bool:
        if self.current_only and not c.get("is_current", True):
            return False
        if self.doc_type and c.get("doc_type") != self.doc_type:
            return False
        if self.since_year and int((c.get("date") or "0")[:4]) < self.since_year:
            return False
        if self.format and c.get("format") != self.format:
            return False
        if self.doc_id and c.get("doc_id") != self.doc_id:
            return False
        if self.exclude_doc_ids and c.get("doc_id") in self.exclude_doc_ids:
            return False
        return True

    def chroma_where(self) -> dict | None:
        conds = []
        if self.current_only:
            conds.append({"is_current": True})
        if self.doc_type:
            conds.append({"doc_type": self.doc_type})
        if self.since_year:
            conds.append({"year": {"$gte": self.since_year}})
        if self.format:
            conds.append({"format": self.format})
        if self.doc_id:
            conds.append({"doc_id": self.doc_id})
        if self.exclude_doc_ids:
            conds.append({"doc_id": {"$nin": list(self.exclude_doc_ids)}})
        if not conds:
            return None
        return conds[0] if len(conds) == 1 else {"$and": conds}


@dataclass
class Hit:
    chunk: dict
    score: float                               # score of the last stage that ranked it
    ranks: dict = field(default_factory=dict)  # stage -> rank (1-based), for debugging and the report

    @property
    def chunk_id(self) -> str:
        return self.chunk["chunk_id"]


class Searcher:
    def __init__(self, chunks: str = "structured", model: str = DEFAULT_MODEL, reranker: str = DEFAULT_RERANKER):
        self.model, self.reranker = model, reranker
        self.chunks = load_chunks(chunks)
        self.by_id = {c["chunk_id"]: c for c in self.chunks}
        self.bm25 = BM25Okapi([tokenize(embed_text(c)) for c in self.chunks])
        client = chromadb.PersistentClient(path=str(CHROMA))
        name = collection_name(chunks, model)
        try:
            self.col = client.get_collection(name)
        except Exception:
            raise SystemExit(f"no Chroma collection {name!r} - run `python index.py --chunks {chunks} --model {model}`")
        log.debug("searcher ready: %s chunks, %s, reranker %s", chunks, model, reranker)

    # --- single retrievers -------------------------------------------------
    def vector(self, query: str, filters: Filters, n: int = CANDIDATES) -> list[Hit]:
        with openrouter.timed("embed"):
            qvec = openrouter.embed([query], self.model)[0]
        with openrouter.timed("vector"):
            res = self.col.query(query_embeddings=[qvec], n_results=n, where=filters.chroma_where())
        return [Hit(self.by_id[i], 1 - d, {"vector": r}) for r, (i, d)
                in enumerate(zip(res["ids"][0], res["distances"][0]), 1)]

    def keyword(self, query: str, filters: Filters, n: int = CANDIDATES) -> list[Hit]:
        with openrouter.timed("bm25"):
            scores = self.bm25.get_scores(tokenize(query))
            order = sorted((i for i, c in enumerate(self.chunks) if filters.match(c) and scores[i] > 0),
                           key=lambda i: -scores[i])[:n]
        return [Hit(self.chunks[i], float(scores[i]), {"bm25": r}) for r, i in enumerate(order, 1)]

    # --- fusion and rerank -------------------------------------------------
    @staticmethod
    def rrf(*lists: list[Hit]) -> list[Hit]:
        merged: dict[str, Hit] = {}
        for hits in lists:
            for rank, h in enumerate(hits, 1):
                m = merged.setdefault(h.chunk_id, Hit(h.chunk, 0.0, {}))
                m.score += 1 / (RRF_K + rank)
                m.ranks.update(h.ranks)
        return sorted(merged.values(), key=lambda h: -h.score)

    def rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        if not hits:
            return []
        with openrouter.timed("rerank"):
            order = openrouter.rerank(query, [embed_text(h.chunk) for h in hits], self.reranker)
        out = []
        for rank, (idx, score) in enumerate(order, 1):
            h = hits[idx]
            out.append(Hit(h.chunk, score, {**h.ranks, "fused": idx + 1, "rerank": rank}))
        return out

    def search(self, query: str, k: int = 5, mode: str = "hybrid_rerank", filters: Filters | None = None) -> list[Hit]:
        filters = filters or Filters()
        if mode == "vector":
            return self.vector(query, filters)[:k]
        if mode == "bm25":
            return self.keyword(query, filters)[:k]
        fused = self.rrf(self.keyword(query, filters), self.vector(query, filters))
        if mode == "hybrid":
            return fused[:k]
        if mode == "hybrid_rerank":
            return self.rerank(query, fused[:CANDIDATES])[:k]
        raise ValueError(f"unknown mode {mode!r}, expected one of {MODES}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("query")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--mode", choices=MODES, default="hybrid_rerank")
    ap.add_argument("--chunks", choices=("structured", "fixed"), default="structured")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--reranker", default=DEFAULT_RERANKER)
    ap.add_argument("--type", dest="doc_type", choices=("policy", "financial", "governance", "foi_response", "web_page"))
    ap.add_argument("--since", type=int, metavar="YEAR", help="only documents dated YEAR or later")
    ap.add_argument("--include-old", action="store_true", help="also search superseded policy versions")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    s = Searcher(args.chunks, args.model, args.reranker)
    f = Filters(current_only=not args.include_old, doc_type=args.doc_type, since_year=args.since)
    hits = s.search(args.query, args.k, args.mode, f)
    print(f"\n{args.query!r}  mode={args.mode} chunks={args.chunks} filters={f}\n")
    for i, h in enumerate(hits, 1):
        c = h.chunk
        where = c["title"] + (f" > {c['section']}" if c.get("section") else "") + (f" (p.{c['page']})" if c.get("page") else "")
        print(f"{i}. [{h.score:.3f}] {where}")
        print(f"   {c['chunk_id']}  date={c.get('date')}  ranks={h.ranks}")
        print("   " + re.sub(r"\s+", " ", c["text"])[:220] + "...\n")
    print(f"API cost: {openrouter.cost_summary()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
