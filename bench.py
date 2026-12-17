"""Benchmark (block 4, step 2): latency and cost of real questions through the API's stream.

    python bench.py --label before                  # 20 questions x 2 runs, ~$0.12, ~8 min
    python bench.py --label after --runs 2
    python bench.py --url http://localhost:8000 --key <API key>      # against a running API (compose) instead

By default it starts the real API in this process (a free port on 127.0.0.1, the real agent and OpenRouter, an
in-memory Redis, the answer cache OFF, Langfuse off) and asks over real HTTP, so the numbers include the stream:

    ttft_client    request sent -> first token of the ANSWER (the last model step that streamed text): what a user
                   waits for. Not the first byte (`meta` comes first), and not the first token of any step: the
                   model often writes a line ("Let me search ...") before it calls a tool, and the UI drops it
    ttft_any       request sent -> first `token` event of any step (that preamble included), for comparison
    e2e            request sent -> last byte
    server stages  from the `done` event: model, tools, and inside the search embed / bm25 / vector / rerank
    cost           usage.usd_by_model of each answer: the LLM, the query embedding and the reranker apart

Questions are the first N of evals/answers.jsonl (different questions, committed with the evals). Sequential, one
at a time, so the latencies are not queueing. The first request of the process is "cold" (connections, the first
search) and is reported apart; percentiles are over the warm ones. With 2 x 20 - 1 = 39 warm samples, p99 is
close to the maximum: read it as "the worst case seen", not as a stable estimate.

Writes evals/results/bench_<label>.json (per request: ids, timings, costs; no answer text) and bench_<label>.md.
"""

from __future__ import annotations

import argparse
import json
import logging
import socket
import statistics
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).parent
RESULTS = ROOT / "evals" / "results"
log = logging.getLogger("bench")
STAGES = ("llm_ms", "tools_ms", "embed_ms", "bm25_ms", "vector_ms", "rerank_ms")


def questions(n: int) -> list[tuple[str, str]]:
    out = []
    for line in (ROOT / "evals" / "answers.jsonl").read_text().splitlines():
        d = json.loads(line)
        out.append((d["id"], d["question"]))
    return out[:n]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_local_api() -> tuple[str, str, object]:
    """The real API (api/app.py) on 127.0.0.1 in a background thread: real agent, fakeredis, cache off."""
    import fakeredis
    import uvicorn

    from api.app import create_app
    from api.settings import Settings
    from observability import Tracing

    key = "bench-" + "0" * 20
    s = Settings.from_env()
    s = Settings(**{**s.__dict__, "api_keys": {key: "bench"}, "cache_enabled": False, "save_traces": True,
                    "daily_usd": 10.0, "rate_per_minute": 1000, "ui_enabled": False, "alert_webhook": ""})
    server_redis = fakeredis.FakeServer()
    app = create_app(s, redis_factory=lambda _: fakeredis.FakeAsyncRedis(server=server_redis, decode_responses=True),
                     tracing_factory=lambda _: Tracing(None))
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(600):                          # the index loads at startup (warm_up)
        try:
            if httpx.get(url + "/health", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    else:
        raise SystemExit("the local API did not start")
    return url, key, server


def ask(http: httpx.Client, url: str, key: str, question: str) -> dict:
    t0 = time.perf_counter()
    first_by_step: dict = {}                      # step -> ms of its first token
    done, error = None, None
    with http.stream("POST", url + "/v1/ask/stream", json={"question": question},
                     headers={"X-API-Key": key}, timeout=180) as r:
        if r.status_code != 200:
            return {"http": r.status_code, "error": r.read().decode()[:200], "e2e_ms": (time.perf_counter() - t0) * 1000}
        event = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                if event == "token":
                    step = json.loads(line[6:])["step"]
                    first_by_step.setdefault(step, (time.perf_counter() - t0) * 1000)
                elif event == "done":
                    done = json.loads(line[6:])
                elif event == "error":
                    error = json.loads(line[6:])
    e2e = (time.perf_counter() - t0) * 1000
    if done is None:
        return {"http": 200, "error": json.dumps(error)[:200], "e2e_ms": e2e}
    t, u = done["timing"], done["usage"]
    answer_first = list(first_by_step.values())[-1] if first_by_step else None     # the last step that streamed
    return {"http": 200, "status": done["status"], "trace_id": done["trace_id"], "e2e_ms": round(e2e),
            "ttft_client_ms": round(answer_first) if answer_first is not None else None,
            "ttft_any_ms": round(min(first_by_step.values())) if first_by_step else None,
            "cached_tokens": u.get("cached_tokens", 0),
            "ttft_server_ms": t.get("ttft_ms"), **{k: t.get(k, 0) for k in STAGES},
            "usd": u["usd"], "usd_by_model": u["usd_by_model"], "tokens_in": u["tokens_in"],
            "tokens_out": u["tokens_out"], "model_calls": u["model_calls"], "tool_calls": u["tool_calls"],
            "fallback_model": done.get("fallback_model"), "seconds": done["seconds"]}


def pct(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (no interpolation: with few samples it says which sample it is)."""
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    return v[min(len(v) - 1, max(0, int(round(q * len(v) + 0.5)) - 1))]


def summary(rows: list[dict]) -> dict:
    ok = [r for r in rows if r.get("status")]
    warm = [r for r in ok if not r["cold"]]
    out = {"requests": len(rows), "ok": len(ok), "errors": len(rows) - len(ok), "warm": len(warm),
           "cold": next(({k: r.get(k) for k in ("ttft_client_ms", "e2e_ms", "embed_ms", "vector_ms", "rerank_ms",
                                                  "llm_ms")} for r in ok if r["cold"]), None)}
    lat = {}
    for key in ("ttft_client_ms", "ttft_any_ms", "e2e_ms", *STAGES):
        vals = [r.get(key) for r in warm if r.get(key) is not None]
        lat[key] = {"p50": pct(vals, .5), "p90": pct(vals, .9), "p99": pct(vals, .99),
                    "mean": round(statistics.fmean(vals)) if vals else None}
    out["latency_ms"] = lat
    n = len(ok) or 1
    by_model: dict[str, float] = {}
    for r in ok:
        for m, v in r["usd_by_model"].items():
            by_model[m] = by_model.get(m, 0) + v
    out["usd_per_question"] = round(sum(r["usd"] for r in ok) / n, 6)
    out["usd_per_1000_by_model"] = {m: round(v / n * 1000, 3) for m, v in sorted(by_model.items())}
    out["usd_per_1000"] = round(sum(r["usd"] for r in ok) / n * 1000, 3)
    out["tokens_in_per_question"] = round(sum(r["tokens_in"] for r in ok) / n)
    out["tokens_out_per_question"] = round(sum(r["tokens_out"] for r in ok) / n)
    out["cached_tokens_per_question"] = round(sum(r.get("cached_tokens") or 0 for r in ok) / n)
    out["searches_per_question"] = round(sum(r["tool_calls"] for r in ok) / n, 2)
    out["model_calls_per_question"] = round(sum(r["model_calls"] for r in ok) / n, 2)
    out["status"] = {s: sum(r["status"] == s for r in ok) for s in sorted({r["status"] for r in ok})}
    out["fallbacks"] = sum(bool(r.get("fallback_model")) for r in ok)
    return out


def markdown(label: str, meta: dict, s: dict) -> str:
    L = s["latency_ms"]
    fmt = lambda v: "-" if v is None else f"{v / 1000:.2f}"  # noqa: E731
    lines = [f"# Benchmark: {label}", "",
             f"{meta['date']} · {s['requests']} requests ({meta['questions']} questions x {meta['runs']} runs, "
             f"sequential) · model {meta['model']} · prompt {meta['prompt']} · cache off · {meta['target']}", "",
             f"Errors: {s['errors']} · status: {s['status']} · fallbacks: {s['fallbacks']}", "",
             "Latency of the warm requests, seconds (p99 of ~40 samples is close to the maximum):", "",
             "| | p50 | p90 | p99 | mean |", "|---|---|---|---|---|"]
    names = {"ttft_client_ms": "time to first answer token (client)", "ttft_any_ms": "- first token of any step",
             "e2e_ms": "end to end (client)",
             "llm_ms": "model calls (sum)", "tools_ms": "tool calls (sum)", "embed_ms": "- query embedding",
             "bm25_ms": "- BM25", "vector_ms": "- vector search", "rerank_ms": "- rerank"}
    for k, name in names.items():
        v = L[k]
        lines.append(f"| {name} | {fmt(v['p50'])} | {fmt(v['p90'])} | {fmt(v['p99'])} | {fmt(v['mean'])} |")
    if s["cold"]:
        c = s["cold"]
        lines += ["", f"Cold first request: first token {fmt(c['ttft_client_ms'])} s, end to end {fmt(c['e2e_ms'])} s "
                      f"(embedding {fmt(c['embed_ms'])} s, vector {fmt(c['vector_ms'])} s, rerank {fmt(c['rerank_ms'])} s, "
                      f"model {fmt(c['llm_ms'])} s)."]
    lines += ["", f"Cost: ${s['usd_per_question']:.5f} per question, **${s['usd_per_1000']:.2f} per 1000 questions**; "
                  f"{s['tokens_in_per_question']} input tokens ({s['cached_tokens_per_question']} read from the "
                  f"prompt cache) / {s['tokens_out_per_question']} output tokens, "
                  f"{s['model_calls_per_question']} model calls and {s['searches_per_question']} searches per question.",
              "", "| per 1000 questions | USD |", "|---|---|"]
    lines += [f"| {m} | {v:.3f} |" for m, v in s["usd_per_1000_by_model"].items()]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True, help="name of the result files (before, after, ...)")
    ap.add_argument("--questions", type=int, default=20)
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--url", help="a running API instead of a local one (its cache should be off: CACHE_ENABLED=0)")
    ap.add_argument("--key", help="API key for --url")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "api", "agent", "openrouter", "observability"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    import openrouter
    openrouter._load_env()
    d = openrouter._get("/credits")["data"]
    left, need = d["total_credits"] - d["total_usage"], args.questions * args.runs * 0.004
    log.info("OpenRouter credits left $%.2f, this run needs about $%.2f", left, need)
    if left < 2 * need:
        raise SystemExit(f"not enough credits: ${left:.2f} left, about ${need:.2f} needed (x2 margin)")

    if args.url:
        url, key, server, target = args.url.rstrip("/"), args.key, None, args.url
    else:
        url, key, server = start_local_api()
        target = "local API in-process (fakeredis)"
    import agent
    qs = questions(args.questions)
    rows = []
    with httpx.Client() as http:
        for run_no in range(1, args.runs + 1):
            for qid, q in qs:
                row = {"id": qid, "run": run_no, "cold": not rows, **ask(http, url, key, q)}
                rows.append(row)
                log.info("run %d %-5s %-9s first token %6s ms, e2e %6s ms, $%s", run_no, qid, row.get("status") or
                         row.get("error"), row.get("ttft_client_ms"), row.get("e2e_ms"), row.get("usd"))
    if server is not None:
        server.should_exit = True
    s = summary(rows)
    meta = {"date": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "questions": len(qs),
            "runs": args.runs, "model": agent.DEFAULT_LLM, "prompt": agent.DEFAULT_PROMPT, "target": target,
            "fallback_model": agent.FALLBACK_LLM}
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"bench_{args.label}.json").write_text(json.dumps({"meta": meta, "summary": s, "rows": rows}, indent=1))
    (RESULTS / f"bench_{args.label}.md").write_text(markdown(args.label, meta, s))
    print(markdown(args.label, meta, s))
    return 0 if s["errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
