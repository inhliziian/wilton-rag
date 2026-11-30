"""Calibrate the LLM judge against human scores.

Usage:
    python evals/calibrate.py --make 12     # pick 12 saved answers -> evals/human_labels.jsonl (judge scores hidden)
    # ... a person fills "human_score" (0, 1 or 2) and optionally "human_note" for every line ...
    python evals/calibrate.py               # judge the same 12 answer texts, compare -> evals/results/calibration.md

The judge grades the exact answer text the person graded (12 API calls, ~$0.05), so the comparison stays
valid after new eval runs have produced different answers.

Scores mean the same as in prompts/judge_correctness_v1.md: 2 correct, 1 partly correct, 0 wrong.
The judge counts as calibrated when it gives the same score as the person on at least 80% of answers
and Cohen's kappa is at least 0.6 ("substantial agreement").
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAVED = ROOT / "evals" / "results" / "answers.jsonl"
TESTSET = ROOT / "evals" / "answers.jsonl"
LABELS = ROOT / "evals" / "human_labels.jsonl"
OUT = ROOT / "evals" / "results" / "calibration.md"
MIN_AGREEMENT, MIN_KAPPA = 0.8, 0.6


def make(n: int) -> None:
    if LABELS.exists() and any(json.loads(l).get("human_score") is not None for l in LABELS.open()):
        raise SystemExit(f"{LABELS.relative_to(ROOT)} already has human scores; not overwriting it")
    results = [json.loads(l) for l in SAVED.open()]
    qs = {q["id"]: q for q in map(json.loads, TESTSET.open())}
    # Over-sample the hard cases (judge < 2), where a judge is most likely to be wrong, then fill at random.
    hard = [r for r in results if r.get("judge", {}).get("score", 2) < 2]
    rest = [r for r in results if r not in hard]
    random.Random(42).shuffle(rest)
    picked = (hard[: n // 2] + rest)[:n]
    picked.sort(key=lambda r: r["id"])
    with LABELS.open("w", encoding="utf-8") as f:
        for r in picked:
            f.write(json.dumps({"id": r["id"], "question": r["question"], "expected_answer": qs[r["id"]]["expected_answer"],
                                "answer": r["answer"], "human_score": None, "human_note": ""}, ensure_ascii=False) + "\n")
    print(f"wrote {len(picked)} answers to {LABELS.relative_to(ROOT)}: set human_score to 0, 1 or 2 on each line")


def kappa(a: list[int], b: list[int]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(a) | set(b)) / (n * n)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def compare() -> int:
    labels = [json.loads(l) for l in LABELS.open()]
    todo = [l["id"] for l in labels if l.get("human_score") not in (0, 1, 2)]
    if todo:
        raise SystemExit(f"no valid human_score (0/1/2) yet for: {todo}")
    # Re-judge exactly the answer text the person scored: saved results change with every eval run.
    sys.path.insert(0, str(ROOT / "evals"))
    import answer_eval  # noqa: E402
    qs = {q["id"]: q for q in map(json.loads, TESTSET.open())}
    verdicts = {}
    for l in labels:
        q = dict(qs[l["id"]], expected_answer=l["expected_answer"])
        verdicts[l["id"]] = answer_eval.judge_correctness(q, l["answer"])
        print(f"  judged {l['id']}: {verdicts[l['id']]['score']}")
    pairs = [(l["human_score"], verdicts[l["id"]]["score"], dict(l, judge_reason=verdicts[l["id"]]["reason"])) for l in labels]
    h, j = [p[0] for p in pairs], [p[1] for p in pairs]
    agree = sum(x == y for x, y in zip(h, j)) / len(h)
    k = kappa(h, j)
    ok = agree >= MIN_AGREEMENT and k >= MIN_KAPPA
    L = ["# Judge calibration", "", f"{len(h)} answers scored by a person and by the judge (`prompts/judge_correctness_v1.md`).", "",
         f"- Exact agreement: **{agree:.0%}** (target >= {MIN_AGREEMENT:.0%})",
         f"- Within one point: {sum(abs(x - y) <= 1 for x, y in zip(h, j)) / len(h):.0%}",
         f"- Cohen's kappa: **{k:.2f}** (target >= {MIN_KAPPA})",
         f"- Verdict: **{'calibrated' if ok else 'NOT calibrated: fix the judge prompt and re-run'}**", "",
         "Confusion matrix (rows = person, columns = judge):", "", "| person \\ judge | 0 | 1 | 2 |", "|---|---|---|---|"]
    for x in (0, 1, 2):
        L.append(f"| {x} | " + " | ".join(str(sum(1 for a, b in zip(h, j) if a == x and b == y)) for y in (0, 1, 2)) + " |")
    L += ["", "| id | person | judge | person's note | judge's reason |", "|---|---|---|---|---|"]
    L += [f"| {l['id']} | {a} | {b} | {l.get('human_note', '')} | {l['judge_reason']} |" for a, b, l in pairs]
    dis = [(a, b, l) for a, b, l in pairs if a != b]
    if dis:
        L += ["", "## Disagreements", ""]
        for a, b, l in dis:
            L += [f"### {l['id']}: person {a}, judge {b}", "", f"Q: {l['question']}", "", f"Expected: {l['expected_answer']}", "",
                  f"Answer: {l['answer']}", ""]
    OUT.write_text("\n".join(L) + "\n")
    print("\n".join(L[:12]))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--make", type=int, metavar="N", help="create the labelling file with N answers")
    args = ap.parse_args()
    if args.make:
        make(args.make)
        return 0
    return compare()


if __name__ == "__main__":
    sys.exit(main())
