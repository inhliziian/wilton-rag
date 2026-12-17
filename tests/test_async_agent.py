"""1a: the agent on an event loop. The real loop (agent._turn) with a scripted model and a stand-in index."""

from __future__ import annotations

import asyncio
import time

import httpx

import agent
import openrouter
from conftest import CCTV, FakeSearcher, ScriptedClient, run


def test_async_agent_answers_with_a_checked_citation(fake_index):
    client = ScriptedClient()
    trace = run(agent.arun_agent("How long are CCTV recordings kept?", client, read_only=True))
    assert trace["status"] == "answered" and trace["stop"] == "answer"
    assert trace["cited"] == [f"{CCTV}#003"] and trace["invented_citations"] == []
    assert [c["name"] for c in trace["tool_calls"]] == ["search_documents"]
    assert trace["tool_calls"][0]["status"] == "ok"
    assert all(c["reasoning"] == {"enabled": False} and c["max_tokens"] for c in client.calls)   # CLAUDE.md rule
    assert trace["trace_id"] and len(trace["steps"]) == 2


def test_sync_and_async_drivers_run_the_same_loop(fake_index, monkeypatch):
    """run_agent (CLI, evals) and arun_agent (API) drive one generator: same steps, tools, answer and cost."""
    sync_client = ScriptedClient()
    monkeypatch.setattr(openrouter, "chat_message",
                        lambda messages, model, **kw: sync_client.reply(messages, {"model": model, **kw}))
    a = agent.run_agent("How long are CCTV recordings kept?", read_only=True)
    b = run(agent.arun_agent("How long are CCTV recordings kept?", ScriptedClient(), read_only=True))
    keep = lambda t: (t["answer"], t["status"], t["stop"], t["cited"], t["tokens_in"], t["tokens_out"],  # noqa: E731
                      round(t["usd"], 9), [(c["name"], c["status"]) for c in t["tool_calls"]],
                      [s["tool_calls"] for s in t["steps"]])
    assert keep(a) == keep(b)


def test_concurrent_questions_do_not_wait_for_each_other(fake_index):
    """20 questions at once, each two model calls of 0.2 s: on an event loop they overlap (about 0.4 s in all).
    A sync client inside async code would serve them one by one (about 8 s)."""
    client = ScriptedClient(delay=0.2)

    async def main():
        t0 = time.perf_counter()
        traces = await asyncio.gather(*(agent.arun_agent(f"CCTV question {i}?", client, read_only=True)
                                        for i in range(20)))
        return traces, time.perf_counter() - t0

    traces, seconds = run(main())
    assert all(t["status"] == "answered" for t in traces)
    assert seconds < 2.0, f"20 concurrent questions took {seconds:.1f} s: something blocks the event loop"


def test_each_question_pays_only_its_own_costs(fake_index):
    """COSTS is per process; with 20 questions at once, each trace must still show only its own calls, including
    the rerank cost recorded in the tool's worker thread (the ledger travels with the context)."""
    before = sum(openrouter.COSTS.values())

    async def main():
        return await asyncio.gather(*(agent.arun_agent(f"q{i}?", ScriptedClient(delay=0.01), read_only=True)
                                      for i in range(20)))

    traces = run(main())
    one = 2 * ScriptedClient.MODEL_USD + FakeSearcher.RERANK_USD
    assert all(abs(t["usd"] - one) < 1e-9 for t in traces), sorted({round(t["usd"], 6) for t in traces})
    assert abs(sum(openrouter.COSTS.values()) - before - 20 * one) < 1e-9


def test_streaming_sends_the_answer_token_by_token(fake_index):
    tokens = []
    trace = run(agent.arun_agent("How long are CCTV recordings kept?", ScriptedClient(), read_only=True,
                                 on_token=lambda step, text: tokens.append((step, text))))
    assert len(tokens) > 3 and {s for s, _ in tokens} == {2}
    assert "".join(t for _, t in tokens).strip() == trace["answer"]


def test_a_limit_still_stops_the_async_run_with_a_wrap_up(fake_index):
    client = ScriptedClient()
    trace = run(agent.arun_agent("q?", client, read_only=True, limits={"max_steps": 1}))
    assert trace["stop"].startswith("max_steps") and trace["status"] == "partial"
    assert client.calls[-1].get("tool_choice") == "none"           # the wrap-up call, through the async client


def test_a_provider_error_ends_the_run_cleanly(fake_index):
    err = openrouter.ProviderError("/chat/completions m: HTTP 503 down", 503)
    trace = run(agent.arun_agent("q?", ScriptedClient(fail=err), read_only=True))
    assert trace["stop"].startswith("model_error: ProviderError") and trace["status"] == "partial"


def test_a_model_timeout_is_the_time_limit(fake_index):
    trace = run(agent.arun_agent("q?", ScriptedClient(fail=httpx.ReadTimeout("slow")), read_only=True))
    assert trace["stop"].startswith("max_seconds")


def test_read_only_api_mode_offers_no_side_effect(fake_index):
    client = ScriptedClient()
    seen = {}
    orig = client.reply
    client.reply = lambda m, kw: (seen.setdefault("tools", [t["function"]["name"] for t in kw["tools"]]),
                                  orig(m, kw))[1]
    run(agent.arun_agent("Report graffiti on West Street", client, read_only=True))
    assert "report_issue" not in seen["tools"]
