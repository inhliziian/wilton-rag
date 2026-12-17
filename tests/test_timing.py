"""Block 4, step 2a: where the time of a question goes. Stage timings in the search, per tool call, per run,
the model's time to first token, and the same numbers in the API response (what bench.py reads)."""

from __future__ import annotations

import asyncio
import time

import httpx

import agent
import openrouter
import search
from conftest import ALICE, CCTV, ScriptedClient, make_app, run, started


# ---------------------------------------------------------------- openrouter.timed

def test_timed_adds_to_every_active_ledger_and_to_none_outside():
    with openrouter.timed("bm25"):              # no ledger: nothing to record, and no error
        pass
    with openrouter.track() as outer:
        with openrouter.track() as inner:
            with openrouter.timed("rerank"):
                time.sleep(0.02)
        with openrouter.timed("rerank"):
            pass
    assert inner.ms["rerank"] >= 20 and inner.runs["rerank"] == 1
    assert outer.ms["rerank"] >= inner.ms["rerank"] and outer.runs["rerank"] == 2


def test_timed_records_even_when_the_stage_fails():
    with openrouter.track() as led:
        try:
            with openrouter.timed("rerank"):
                raise httpx.ReadTimeout("slow")
        except httpx.ReadTimeout:
            pass
    assert led.runs["rerank"] == 1               # a slow failing reranker still shows where the time went


# ---------------------------------------------------------------- the real Searcher's stages

class _Col:
    def query(self, query_embeddings, n_results, where):
        time.sleep(0.01)
        return {"ids": [["c1", "c2"]], "distances": [[0.1, 0.3]]}


def _searcher(monkeypatch) -> search.Searcher:
    """search.Searcher without Chroma or the network: its own methods, stand-in embedder, reranker and store."""
    chunks = [{"chunk_id": f"c{i}", "doc_id": f"d{i}", "title": "CCTV Policy", "section": "", "text": t,
               "is_current": True} for i, t in enumerate(["cctv recordings kept 30 days", "burial fees adult"], 1)]
    s = search.Searcher.__new__(search.Searcher)
    s.model, s.reranker, s.chunks, s.by_id, s.col = "fake/embed", "fake/rerank", chunks, \
        {c["chunk_id"]: c for c in chunks}, _Col()
    s.bm25 = search.BM25Okapi([search.tokenize(search.embed_text(c)) for c in chunks])

    def embed(texts, model, batch_size=64):
        time.sleep(0.02)
        return [[0.0] * 4 for _ in texts]

    def rerank(query, documents, model, top_n=None):
        time.sleep(0.03)
        return [(i, 1.0 - i / 10) for i in range(len(documents))]

    monkeypatch.setattr(openrouter, "embed", embed)
    monkeypatch.setattr(openrouter, "rerank", rerank)
    return s


def test_search_times_each_stage(monkeypatch):
    s = _searcher(monkeypatch)
    with openrouter.track() as led:
        hits = s.search("how long are cctv recordings kept")
    assert hits and hits[0].chunk_id == "c1"
    assert set(led.ms) == {"embed", "bm25", "vector", "rerank"}
    assert led.ms["embed"] >= 20 and led.ms["vector"] >= 10 and led.ms["rerank"] >= 30


def test_a_mode_without_rerank_records_no_rerank_stage(monkeypatch):
    s = _searcher(monkeypatch)
    with openrouter.track() as led:
        s.search("cctv", mode="bm25")
    assert set(led.ms) == {"bm25"}


# ---------------------------------------------------------------- the stream's time to first token

def test_stream_reports_the_models_time_to_first_token():
    async def body():
        await asyncio.sleep(0.05)                # the model "thinks" before its first token
        yield b'data: {"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]}\n\n'
        yield b'data: {"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0}}\n\n'
        yield b"data: [DONE]\n\n"

    c = openrouter.AsyncOpenRouter(key="test-key", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, content=body())))
    _, usage = run(c.stream_chat_message([], "m/1"))
    assert usage["first_token_ms"] >= 50


def test_a_stream_with_no_token_has_no_first_token_time():
    c = openrouter.AsyncOpenRouter(key="test-key", transport=httpx.MockTransport(lambda r: httpx.Response(
        200, content=b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')))
    _, usage = run(c.stream_chat_message([], "m/1"))
    assert usage["first_token_ms"] is None


# ---------------------------------------------------------------- the agent's trace

def test_the_trace_says_where_the_time_went(fake_index):
    t0 = time.perf_counter()
    trace = run(agent.arun_agent("How long are CCTV recordings kept?", ScriptedClient(delay=0.02), read_only=True,
                                 on_token=lambda step, text: None))
    wall_ms = (time.perf_counter() - t0) * 1000
    tool = trace["tool_calls"][0]
    assert tool["stages_ms"]["rerank"] >= 100 and tool["usd"] > 0       # FakeSearcher blocks 0.1 s in "rerank"
    t = trace["timing"]
    assert t["rerank_ms"] == tool["stages_ms"]["rerank"]
    assert t["tools_ms"] >= t["rerank_ms"] and t["llm_ms"] == sum(st["ms"] for st in trace["steps"]) >= 40
    assert len(t["first_token_ms"]) == len(trace["steps"])
    assert 0 < trace["ttft_ms"] <= wall_ms              # not trace["seconds"]: rounded to 0.1 s (flaky, P45)
    assert set(trace["usd_by_model"]) == {"fake/rerank", agent.DEFAULT_LLM}
    assert abs(sum(trace["usd_by_model"].values()) - trace["usd"]) < 1e-6
    text = agent.render(trace)
    assert "rerank" in text and "TIME" in text and "time to first token sent" in text
    assert "rerank" in agent.render_trace(trace)                  # per tool call, in the step view
    assert "first_token" not in agent.timing_line(trace)        # a list, not a search stage


def test_without_streaming_there_is_no_ttft(fake_index):
    trace = run(agent.arun_agent("How long are CCTV recordings kept?", ScriptedClient(), read_only=True))
    assert trace["ttft_ms"] is None and trace["timing"]["rerank_ms"] >= 100


def test_each_question_gets_only_its_own_stage_times(fake_index):
    """Concurrent questions: the stage times come through the run's own ledger (contextvars), as costs do."""
    async def main():
        return await asyncio.gather(*(agent.arun_agent(f"q {i}?", ScriptedClient(), read_only=True)
                                      for i in range(5)))
    traces = run(main())
    assert all(t["timing"]["rerank_ms"] < 5 * 100 for t in traces)      # not the sum of all five
    assert all(len(t["tool_calls"]) == 1 and t["tool_calls"][0]["stages_ms"]["rerank"] >= 100 for t in traces)


# ---------------------------------------------------------------- the API response

def test_the_api_returns_timing_and_cost_by_model(fake_index):
    from api.service import RealAgent
    from api.settings import Settings
    real = RealAgent(Settings(api_keys={}, save_traces=False, warm_up=False), ScriptedClient())
    app = make_app(agent=real, daily_usd=5.0)

    async def main():
        async with started(app) as http:
            fresh = (await http.post("/v1/ask", json={"question": "How long are CCTV recordings kept?"},
                                     headers=ALICE)).json()
            cached = (await http.post("/v1/ask", json={"question": "How long are CCTV recordings kept?"},
                                      headers=ALICE)).json()
            return fresh, cached

    fresh, cached = run(main())
    assert fresh["cached"] is False and fresh["timing"]["rerank_ms"] >= 100
    assert fresh["timing"]["ttft_ms"] is None                       # the plain endpoint does not stream
    assert set(fresh["usage"]["usd_by_model"]) == {"fake/rerank", agent.DEFAULT_LLM}
    assert cached["cached"] is True and cached["timing"]["rerank_ms"] == 0 and cached["usage"]["usd_by_model"] == {}
    assert f"{CCTV}#003" in fresh["answer"]


def test_the_stream_reports_time_to_first_token(fake_index):
    from api.service import RealAgent
    from api.settings import Settings
    from test_api import events_of
    real = RealAgent(Settings(api_keys={}, save_traces=False, warm_up=False), ScriptedClient())

    async def main():
        async with started(make_app(agent=real, daily_usd=5.0)) as http:
            return await http.post("/v1/ask/stream", json={"question": "How long are CCTV recordings kept?"},
                                   headers=ALICE)

    events = events_of(run(main()).text)
    done = dict(events)["done"]
    assert done["timing"]["ttft_ms"] is not None and 0 < done["timing"]["ttft_ms"] <= done["seconds"] * 1000 + 20   # seconds is rounded
