"""1a: the async OpenRouter client, against a mock transport (no network)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

import openrouter
from conftest import run

CHAT = {"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "cost": 0.0002}}


def client_with(handler) -> openrouter.AsyncOpenRouter:
    return openrouter.AsyncOpenRouter(key="test-key", transport=httpx.MockTransport(handler))


def test_chat_message_returns_message_usage_and_records_cost():
    async def main():
        c = client_with(lambda r: httpx.Response(200, json=CHAT))
        with openrouter.track() as ledger:
            msg, usage = await c.chat_message([{"role": "user", "content": "hi"}], "m/1", max_tokens=5)
        await c.aclose()
        return msg, usage, ledger

    msg, usage, ledger = run(main())
    assert msg == {"role": "assistant", "content": "hello"} and usage["finish_reason"] == "stop"
    assert ledger.costs["m/1"] == 0.0002 and ledger.calls["m/1"] == 1


def test_a_503_is_retried_then_succeeds():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["model"])
        if len(seen) == 1:
            return httpx.Response(503, json={"error": "busy"}, headers={"Retry-After": "0"})
        return httpx.Response(200, json=CHAT)

    msg, _ = run(client_with(handler).chat_message([], "m/1"))
    assert msg["content"] == "hello" and len(seen) == 2


def test_a_400_is_a_provider_error_with_its_status():
    c = client_with(lambda r: httpx.Response(400, json={"error": {"message": "bad"}}))
    with pytest.raises(openrouter.ProviderError) as e:
        run(c.chat_message([], "m/1"))
    assert e.value.status == 400 and "HTTP 400" in str(e.value)       # the eval's INFRA regex reads "HTTP 40x"


def test_the_timeout_covers_the_whole_call():
    async def slow(request):
        await asyncio.sleep(1)
        return httpx.Response(200, json=CHAT)

    with pytest.raises(httpx.TimeoutException):
        run(client_with(slow).chat_message([], "m/1", timeout=0.1))


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"


def test_stream_collects_text_tool_calls_and_usage():
    body = b": OPENROUTER PROCESSING\n\n" + sse(
        {"choices": [{"delta": {"content": "Let me "}}]},
        {"choices": [{"delta": {"content": "check."}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "search_",
                                                                                   "arguments": '{"query"'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "documents",
                                                                         "arguments": ': "cctv"}'}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 9, "cost": 0.0003}})
    deltas = []

    async def main():
        c = client_with(lambda r: httpx.Response(200, content=body, headers={"content-type": "text/event-stream"}))
        with openrouter.track() as ledger:
            out = await c.stream_chat_message([], "m/1", on_delta=deltas.append)
        return out, ledger

    (msg, usage), ledger = run(main())
    assert deltas == ["Let me ", "check."] and msg["content"] == "Let me check."
    assert msg["tool_calls"] == [{"id": "c1", "type": "function",
                                  "function": {"name": "search_documents", "arguments": '{"query": "cctv"}'}}]
    assert usage["finish_reason"] == "tool_calls" and usage["completion_tokens"] == 9 and not usage["cost_missing"]
    assert ledger.costs["m/1"] == 0.0003


def test_stream_without_usage_says_so():
    body = sse({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]})
    c = client_with(lambda r: httpx.Response(200, content=body))
    _, usage = run(c.stream_chat_message([], "m/1"))
    assert usage["cost_missing"] is True                       # nothing fails silently


def test_an_error_inside_the_stream_raises():
    body = sse({"choices": [{"delta": {"content": "par"}}]}, {"error": {"message": "overloaded", "code": 502}})
    c = client_with(lambda r: httpx.Response(200, content=body))
    with pytest.raises(openrouter.ProviderError, match="error in stream"):
        run(c.stream_chat_message([], "m/1"))


def test_stream_retries_a_503_before_the_first_byte():
    n = []

    def handler(request):
        n.append(1)
        if len(n) == 1:
            return httpx.Response(503, text="busy", headers={"Retry-After": "0"})
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}],
                                                "usage": {"cost": 0}}))

    msg, _ = run(client_with(handler).stream_chat_message([], "m/1"))
    assert msg["content"] == "ok" and len(n) == 2
