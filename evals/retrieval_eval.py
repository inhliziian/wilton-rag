"""Retrieval quality: recall@k and MRR for several search setups on evals/retrieval.jsonl.

Usage:
    python evals/retrieval_eval.py                 # all setups -> evals/results/retrieval.{md,json}
    python evals/retrieval_eval.py --setups hybrid_rerank

A question is answered by a chunk when the chunk comes from `expected_doc` and contains the
`evidence` phrase (or matches one of the optional `also_ok` alternatives). Matching on text (not on chunk ids) lets the same test set score both the
structured and the fixed-size chunks.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import openrouter  # noqa: E402
from search import Filters, Searcher  # noqa: E402

TESTSET = ROOT / "evals" / "retrieval.jsonl"
RESULTS = ROOT / "evals" / "results"
K = 10
log = logging.getLogger("retrieval_eval")

# (name, chunk set, mode, only current versions)
SETUPS = [
    ("fixed / vector", "fixed", "vector", True),
    ("fixed / hybrid + rerank", "fixed", "hybrid_rerank", True),
    ("structured / bm25", "structured", "bm25", True),
    ("structured / vector", "structured", "vector", True),
    ("structured / hybrid", "structured", "hybrid", True),
    ("structured / hybrid + rerank", "structured", "hybrid_rerank", True),
    ("structured / hybrid + rerank, no version filter", "structured", "hybrid_rerank", False),
]


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def answers(chunk: dict, q: dict) -> bool:
    """`also_ok` lists other documents that answer the question just as well, e.g. the
    cemetery web page and the cemetery policy: [{"doc": ..., "evidence": ...}]."""
    accepted = [{"doc": q["expected_doc"], "evidence": q["evidence"]}] + q.get("also_ok", [])
    return any(chunk["doc_id"] == a["doc"] and norm(a["evidence"]) in norm(chunk["text"]) for a in accepted)


def validate(questions: list[dict], searcher: Searcher) -> None:
    """Every question must have at least one structured chunk that answers it."""
    bad = [q["id"] for q in questions if not any(answers(c, q) for c in searcher.chunks)]
    if bad:
        raise SystemExit(f"test set error: no chunk contains the evidence for {bad}")


def run_setup(name: str, chunks: str, mode: str, current_only: bool, questions: list[dict],
              searchers: dict) -> dict:
    s = searchers.setdefault(chunks, Searcher(chunks))
    rows = []
    for q in questions:
        hits = s.search(q["question"], k=K, mode=mode, filters=Filters(current_only=current_only))
        rank = next((i for i, h in enumerate(hits, 1) if answers(h.chunk, q)), None)
        top = hits[0].chunk if hits else {}
        stale = bool(top) and not top.get("is_current", True)     # top hit is a superseded version
        rows.append({"id": q["id"], "type": q["type"], "rank": rank, "top": top.get("chunk_id"), "stale_top1": stale})
        log.info("  %-4s %-14s rank=%-4s top=%s%s", q["id"], q["type"], rank, top.get("chunk_id"),
                 "  (SUPERSEDED VERSION)" if stale else "")
    n = len(rows)
    metrics = {
        "recall@1": sum(r["rank"] == 1 for r in rows) / n,
        "recall@5": sum(r["rank"] is not None and r["rank"] <= 5 for r in rows) / n,
        "recall@10": sum(r["rank"] is not None for r in rows) / n,
        "mrr@10": sum(1 / r["rank"] for r in rows if r["rank"]) / n,
        "stale_top1": sum(r["stale_top1"] for r in rows),
    }
    return {"setup": name, "chunks": chunks, "mode": mode, "current_only": current_only,
            "metrics": metrics, "questions": rows}


def to_markdown(results: list[dict], n: int, cost: str) -> str:
    lines = [f"# Retrieval eval ({n} questions, `evals/retrieval.jsonl`)", "",
             "A hit = a chunk from the expected document that contains the evidence phrase.", "",
             "| Setup | recall@1 | recall@5 | recall@10 | MRR@10 | superseded version ranked first |",
             "|---|---|---|---|---|---|"]
    for r in results:
        m = r["metrics"]
        lines.append(f"| {r['setup']} | {m['recall@1']:.2f} | {m['recall@5']:.2f} | {m['recall@10']:.2f} | "
                     f"{m['mrr@10']:.2f} | {m['stale_top1']} |")
    lines += ["", "Rank of the first correct chunk per question (`-` = not in the top 10):", "",
              "| Question | type | " + " | ".join(r["setup"] for r in results) + " |",
              "|---|---|" + "---|" * len(results)]
    for i, q in enumerate(results[0]["questions"]):
        ranks = [str(r["questions"][i]["rank"] or "-") for r in results]
        lines.append(f"| {q['id']} | {q['type']} | " + " | ".join(ranks) + " |")
    lines += ["", f"API cost of this run: {cost}", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--setups", nargs="*", help="substring filter on setup names")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")

    questions = [json.loads(l) for l in TESTSET.open() if l.strip()]
    unreviewed = sum(not q.get("reviewed") for q in questions)
    if unreviewed:
        log.warning("%d of %d questions are not marked reviewed by a person yet", unreviewed, len(questions))
    searchers: dict = {}
    validate(questions, searchers.setdefault("structured", Searcher("structured")))

    setups = [s for s in SETUPS if not args.setups or any(f in s[0] for f in args.setups)]
    results = []
    t0 = time.time()
    for name, chunks, mode, current in setups:
        log.info("setup: %s", name)
        r = run_setup(name, chunks, mode, current, questions, searchers)
        m = r["metrics"]
        log.info("  => recall@1 %.2f  recall@5 %.2f  MRR %.2f  stale top-1 %d",
                 m["recall@1"], m["recall@5"], m["mrr@10"], m["stale_top1"])
        results.append(r)

    RESULTS.mkdir(parents=True, exist_ok=True)
    cost = openrouter.cost_summary()
    (RESULTS / "retrieval.json").write_text(json.dumps(results, indent=2) + "\n")
    (RESULTS / "retrieval.md").write_text(to_markdown(results, len(questions), cost))
    print("\n" + to_markdown(results, len(questions), cost))
    log.info("done in %.0fs -> %s", time.time() - t0, (RESULTS / "retrieval.md").relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
