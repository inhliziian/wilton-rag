"""Answer quality: deterministic checks + LLM judge (correctness) + faithfulness, with CI thresholds.

Usage:
    python evals/answer_eval.py                  # live: answer all questions, judge them, save results
    python evals/answer_eval.py --offline        # no API calls: re-score the saved answers (CI without a key)
    python evals/answer_eval.py --check          # also exit 1 if a metric is below evals/thresholds.json
    python evals/answer_eval.py --ids a16 u04    # only some questions (results are not saved)

Live mode writes evals/results/answers.jsonl (every answer with its context and judge verdicts),
answers.md (report) and answers_summary.json. Offline mode re-runs the deterministic checks on the saved
answers, so changes to the test set, the checks or the thresholds are tested without spending money.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import openrouter  # noqa: E402
import rag  # noqa: E402
from search import Hit, Searcher  # noqa: E402

TESTSET = ROOT / "evals" / "answers.jsonl"
RESULTS = ROOT / "evals" / "results"
SAVED = RESULTS / "answers.jsonl"
THRESHOLDS = ROOT / "evals" / "thresholds.json"
JUDGE_MODEL = "anthropic/claude-sonnet-5.5"
CORRECTNESS_PROMPT = "judge_correctness_v2"
FAITHFULNESS_PROMPT = "judge_faithfulness_v1"
WORKERS = 3
log = logging.getLogger("answer_eval")


# --- deterministic checks ----------------------------------------------------------
def norm(s: str) -> str:
    s = s.lower().replace(" ", " ").replace("–", "-").replace("’", "'")
    s = re.sub(r"(?<=\d),(?=\d{3})", "", s)          # 5,000 -> 5000
    return " " + re.sub(r"\s+", " ", s) + " "


def doc_of(chunk_id: str) -> str:
    return chunk_id.rsplit("#", 1)[0]


def deterministic(q: dict, r: dict) -> dict:
    """Checks that need no model. Every check is True (pass) or False; 'pass' = all of them."""
    idk = r["status"] in ("idk_retrieval", "idk_llm")
    if not q["answerable"]:
        checks = {"said_idk": idk}
    else:
        text = norm(r["answer"])
        cited_docs = {doc_of(s["chunk_id"]) for s in r["sources"] if s["n"] in r["cited"]}
        checks = {
            "answered": not idk,
            "cites_expected_doc": bool(cited_docs & set(q["expected_docs"])),
            "no_forbidden_doc": not (cited_docs & set(q.get("forbidden_docs", []))),
            "key_facts": all(any(norm(alt).strip() in text for alt in group) for group in q.get("must_include", [])),
            "no_wrong_facts": not any(norm(bad).strip() in text for bad in q.get("must_not_include", [])),
            "fully_cited": not r["uncited_sentences"] and not r["invalid_citations"],
        }
    return {"checks": checks, "pass": all(checks.values())}


# --- LLM judges ----------------------------------------------------------------------
def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"no JSON in judge reply: {text[:200]!r}")
    return json.loads(m.group(0))


def _ask(prompt: str, **fields) -> dict:
    system, user = rag.load_prompt(prompt)
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user.format(**fields)}]
    for attempt in range(2):
        # Sonnet 5.5 on OpenRouter cannot turn reasoning off; keep it low and leave room for it before the JSON
        text, _ = openrouter.chat(msgs, JUDGE_MODEL, temperature=0, max_tokens=4000, reasoning={"effort": "low"})
        try:
            return _json(text)
        except (ValueError, json.JSONDecodeError) as e:
            log.warning("judge reply not JSON (attempt %d): %s", attempt + 1, e)
    return {}


def judge_correctness(q: dict, answer: str) -> dict:
    v = _ask(CORRECTNESS_PROMPT, question=q["question"], expected=q["expected_answer"], answer=answer)
    return {"score": v.get("score"), "reason": v.get("reason", "judge failed")}


def judge_faithfulness(answer: str, context: str) -> dict:
    """Every sentence with a [n] citation is checked against the context. No cited sentence -> nothing to check."""
    claims = [s for s in rag.sentences(answer) if rag.CITE.search(s)]
    if not claims:
        return {"claims": 0, "supported": 0, "verdicts": []}
    listing = "\n".join(f"{i}. {s}" for i, s in enumerate(claims, 1))
    v = _ask(FAITHFULNESS_PROMPT, sources=context, sentences=listing).get("sentences", [])
    verdicts = [{"sentence": claims[x["i"] - 1], "verdict": x.get("verdict"), "reason": x.get("reason", "")}
                for x in v if isinstance(x.get("i"), int) and 1 <= x["i"] <= len(claims)]
    return {"claims": len(claims), "supported": sum(x["verdict"] == "supported" for x in verdicts), "verdicts": verdicts}


# --- one question ----------------------------------------------------------------------
def run_one(q: dict, searcher: Searcher, prompt: str, use_judge: bool) -> dict:
    a = rag.answer(q["question"], searcher, prompt)
    context = "\n\n".join(rag.source_block(s.n, Hit(searcher.by_id[s.chunk_id], s.score)) for s in a.sources)
    r = {"id": q["id"], "question": q["question"], "answer": a.text, "status": a.status, "top_score": round(a.top_score, 3),
         "cited": a.cited, "invalid_citations": a.invalid_citations, "uncited_sentences": a.uncited_sentences,
         "sources": [{"n": s.n, "chunk_id": s.chunk_id, "label": s.label(), "score": s.score} for s in a.sources],
         "context": context, "context_tokens": a.context_tokens, "prompt": prompt, "model": a.model}
    if use_judge:
        r["judge"] = judge_correctness(q, a.text)
        r["faithfulness"] = judge_faithfulness(a.text, context) if context else {"claims": 0, "supported": 0, "verdicts": []}
        r["judge_model"] = JUDGE_MODEL
    log.info("%-4s %-13s %-13s judge=%s faithful=%s/%s", q["id"], q["type"], a.status,
             r.get("judge", {}).get("score"), r.get("faithfulness", {}).get("supported"), r.get("faithfulness", {}).get("claims"))
    return r


# --- metrics ---------------------------------------------------------------------------
def metrics(questions: list[dict], results: dict[str, dict]) -> dict:
    rows = [(q, results[q["id"]], deterministic(q, results[q["id"]])) for q in questions]
    ans = [(q, r, d) for q, r, d in rows if q["answerable"]]
    una = [(q, r, d) for q, r, d in rows if not q["answerable"]]
    rate = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    m = {
        "questions": len(rows), "answerable": len(ans), "unanswerable": len(una),
        "deterministic_pass": rate([d["pass"] for _, _, d in rows]),
        "cites_expected_doc": rate([d["checks"]["cites_expected_doc"] for _, _, d in ans]),
        "key_facts": rate([d["checks"]["key_facts"] for _, _, d in ans]),
        "wrong_facts": sum(not d["checks"]["no_wrong_facts"] for _, _, d in ans),
        "forbidden_doc_cited": sum(not d["checks"]["no_forbidden_doc"] for _, _, d in ans),
        "fully_cited": rate([d["checks"]["fully_cited"] for _, _, d in ans]),
        "idk_recall": rate([d["checks"]["said_idk"] for _, _, d in una]),          # unanswerable -> "I don't know"
        "false_idk": rate([not d["checks"]["answered"] for _, _, d in ans]),      # answerable -> "I don't know" (bad)
        "idk_by_gate": sum(r["status"] == "idk_retrieval" for _, r, _ in una),
    }
    by_type = defaultdict(list)
    for q, _, d in rows:
        by_type[q["type"]].append(d["pass"])
    m["pass_by_type"] = {t: rate(v) for t, v in sorted(by_type.items())}
    judged = [r for _, r, _ in rows if r.get("judge", {}).get("score") is not None]
    if judged:
        scores = [r["judge"]["score"] for r in judged]
        m["judge_correct"] = rate([s == 2 for s in scores])
        m["judge_mean_score"] = round(sum(scores) / len(scores) / 2, 3)          # 0..1
        m["judge_wrong"] = sum(s == 0 for s in scores)
        claims = sum(r["faithfulness"]["claims"] for r in judged)
        m["faithfulness"] = round(sum(r["faithfulness"]["supported"] for r in judged) / claims, 3) if claims else None
        m["unfaithful_answers"] = sum(r["faithfulness"]["supported"] < r["faithfulness"]["claims"] for r in judged)
    return m


def check_thresholds(m: dict) -> list[str]:
    fails = []
    for key, rule in json.loads(THRESHOLDS.read_text()).items():
        if key.startswith("_"):
            continue
        val = m.get(key)
        if val is None:
            fails.append(f"{key}: no value (judge not run?)")
        elif "min" in rule and val < rule["min"]:
            fails.append(f"{key} = {val} < min {rule['min']}")
        elif "max" in rule and val > rule["max"]:
            fails.append(f"{key} = {val} > max {rule['max']}")
    return fails


def report(questions: list[dict], results: dict, m: dict, fails: list[str], cost: str) -> str:
    L = [f"# Answer eval ({m['questions']} questions: {m['answerable']} answerable, {m['unanswerable']} unanswerable)", "",
         f"Prompt `{next(iter(results.values()))['prompt']}`, answer model `{next(iter(results.values()))['model']}`, "
         f"judge `{JUDGE_MODEL}`.", "", "| Metric | Value | What it means |", "|---|---|---|"]
    desc = {
        "deterministic_pass": "share of questions passing every code check",
        "cites_expected_doc": "answerable: cites a correct document",
        "key_facts": "answerable: contains the key facts (numbers, limits)",
        "wrong_facts": "answerable: answers containing a known wrong fact (old version / other document)",
        "forbidden_doc_cited": "answerable: answers citing a superseded or wrong-audience document",
        "fully_cited": "answerable: every sentence has a valid [n]",
        "idk_recall": "unanswerable: said \"I don't know\"",
        "false_idk": "answerable: wrongly said \"I don't know\"",
        "idk_by_gate": "unanswerable: stopped by the retrieval gate (no LLM call)",
        "judge_correct": "LLM judge: share scored 2 (correct)",
        "judge_mean_score": "LLM judge: mean score / 2",
        "judge_wrong": "LLM judge: answers scored 0 (wrong)",
        "faithfulness": "cited sentences supported by their sources",
        "unfaithful_answers": "answers with at least one unsupported sentence",
    }
    for k, d in desc.items():
        if k in m:
            L.append(f"| {k} | {m[k]} | {d} |")
    L += ["", "Pass rate by question type: " + ", ".join(f"{t} {v}" for t, v in m["pass_by_type"].items()), ""]
    L += ["## Threshold check", ""] + ([f"- FAIL {f}" for f in fails] or ["All thresholds met."]) + [""]
    L += ["## Per question", "", "| id | type | status | code checks | judge | faithful | failed checks |", "|---|---|---|---|---|---|---|"]
    for q in questions:
        r, d = results[q["id"]], deterministic(q, results[q["id"]])
        f = r.get("faithfulness", {})
        failed = ", ".join(k for k, v in d["checks"].items() if not v)
        L.append(f"| {q['id']} | {q['type']} | {r['status']} | {'pass' if d['pass'] else 'FAIL'} | "
                 f"{r.get('judge', {}).get('score', '-')} | {f.get('supported', '-')}/{f.get('claims', '-')} | {failed} |")
    L += ["", "## Failures in detail", ""]
    for q in questions:
        r, d = results[q["id"]], deterministic(q, results[q["id"]])
        f = r.get("faithfulness", {})
        bad = [v for v in f.get("verdicts", []) if v["verdict"] != "supported"]
        if d["pass"] and r.get("judge", {}).get("score", 2) == 2 and not bad:
            continue
        L += [f"### {q['id']}: {q['question']}", "", f"Expected: {q['expected_answer']}", "", f"Answer ({r['status']}): {r['answer']}", ""]
        if not d["pass"]:
            L.append("Failed checks: " + ", ".join(k for k, v in d["checks"].items() if not v))
        if "judge" in r:
            L.append(f"Judge: {r['judge']['score']}, {r['judge']['reason']}")
        L += [f"Unsupported: \"{v['sentence']}\": {v['reason']}" for v in bad] + [""]
    L += [f"API cost of this run: {cost}", ""]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--offline", action="store_true", help="no API calls: re-score evals/results/answers.jsonl")
    ap.add_argument("--check", action="store_true", help="exit 1 if a metric is below evals/thresholds.json")
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--prompt", default=rag.DEFAULT_PROMPT)
    ap.add_argument("--ids", nargs="*")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")

    questions = [json.loads(l) for l in TESTSET.open() if l.strip()]
    if args.ids:
        questions = [q for q in questions if q["id"] in args.ids]
    unreviewed = sum(not q.get("reviewed") for q in questions)
    if unreviewed:
        log.warning("%d of %d questions are not marked reviewed by a person yet", unreviewed, len(questions))

    t0 = time.time()
    if args.offline:
        if not SAVED.exists():
            raise SystemExit(f"{SAVED.relative_to(ROOT)} missing: run the live eval once")
        results = {r["id"]: r for r in map(json.loads, SAVED.open())}
        missing = [q["id"] for q in questions if q["id"] not in results]
        if missing:
            raise SystemExit(f"no saved answers for {missing}: run the live eval to answer new questions")
        log.info("offline: re-scoring %d saved answers, no API calls", len(questions))
    else:
        searcher = Searcher("structured")
        with ThreadPoolExecutor(WORKERS) as pool:
            out = list(pool.map(lambda q: run_one(q, searcher, args.prompt, not args.no_judge), questions))
        results = {r["id"]: r for r in out}

    m = metrics(questions, results)
    fails = check_thresholds(m) if (args.check or not args.ids) else []
    cost = "none (offline)" if args.offline else openrouter.cost_summary()
    md = report(questions, results, m, fails, cost)
    if not args.offline and not args.ids:
        RESULTS.mkdir(parents=True, exist_ok=True)
        with SAVED.open("w", encoding="utf-8") as f:
            for q in questions:
                # "context" (the document text the model saw) is not saved: the documents are not published
                saved = {k: v for k, v in results[q["id"]].items() if k != "context"}
                f.write(json.dumps(saved, ensure_ascii=False) + "\n")
        (RESULTS / "answers.md").write_text(md)
        (RESULTS / "answers_summary.json").write_text(json.dumps(m, indent=2) + "\n")
        log.info("saved %s, answers.md, answers_summary.json", SAVED.relative_to(ROOT))
    print("\n" + md.split("## Per question")[0])
    log.info("done in %.0fs, cost %s", time.time() - t0, cost)
    if args.check and fails:
        log.error("threshold check FAILED: %s", "; ".join(fails))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
