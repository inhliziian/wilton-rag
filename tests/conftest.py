"""Shared test setup. No test uses the network: the guard below turns any connection into a failure.

The model is never called: API tests replace the agent with FakeAgent through FastAPI's dependency_overrides;
agent tests give arun_agent a scripted client; Redis is fakeredis (in memory). The search index is a stand-in, so
the tests run on a clean checkout, without the documents (which are not in the repository).
"""

from __future__ import annotations

import asyncio
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------- no network

class NetworkBlocked(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any TCP connection or DNS lookup fails the test (local socketpairs of the event loop still work)."""
    real_connect = socket.socket.connect

    def connect(self, address):
        if self.family == getattr(socket, "AF_UNIX", None):
            return real_connect(self, address)
        raise NetworkBlocked(f"a test tried to connect to {address}")

    def getaddrinfo(host, *a, **k):
        raise NetworkBlocked(f"a test tried to resolve {host}")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.delenv("FAULTS", raising=False)
    yield


# ---------------------------------------------------------------- the search index, without documents

CCTV = "CCTV-Policy-APPROVED-August-2026-1"


class FakeSearcher:
    """Stands in for search.Searcher: one passage, and the cost of a rerank call recorded in the worker thread the
    tool runs in (so a test sees whether that cost reaches the right question's ledger). It blocks for BLOCK_S,
    like the real search (BM25, Chroma, sync HTTP to the embedder and reranker): run on the event loop instead of
    a worker thread, it would hold up every other question."""
    RERANK_USD = 0.001
    BLOCK_S = 0.1

    def search(self, query, k=5, mode="hybrid_rerank", filters=None):
        import time
        import openrouter
        from search import Hit
        with openrouter.timed("rerank"):        # timed like the real stage (search.py): the trace shows it
            time.sleep(self.BLOCK_S)
        openrouter.record("fake/rerank", self.RERANK_USD)
        chunk = {"chunk_id": f"{CCTV}#003", "doc_id": CCTV, "title": "CCTV Policy", "section": "Retention",
                 "page": 2, "date": "2026-08-01", "source_url": "https://example.invalid/cctv.pdf",
                 "text": "Recordings are kept for 30 days.", "doc_type": "policy", "is_current": True}
        return [Hit(chunk, 0.9)]


@pytest.fixture
def fake_index(monkeypatch):
    import tools
    monkeypatch.setattr(tools, "_searcher", FakeSearcher())
    yield


# ---------------------------------------------------------------- a scripted model for the real agent loop

class ScriptedClient:
    """Stands in for openrouter.AsyncOpenRouter. Stateless, so concurrent questions do not interfere: the first
    call of a question asks for search_documents, the call after a tool result answers with a citation."""
    MODEL_USD = 0.0005

    def __init__(self, delay: float = 0.0, fail: Exception | None = None, fail_models: set | None = None):
        """fail: raised by every call, or only by calls to a model in fail_models (a provider outage)."""
        self.delay, self.fail, self.fail_models, self.calls = delay, fail, fail_models, []

    def reply(self, messages, kwargs) -> tuple[dict, dict]:
        import openrouter
        self.calls.append({k: v for k, v in kwargs.items() if k != "tools"})
        openrouter.record(kwargs.get("model", "fake/model"), self.MODEL_USD)
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "cost": self.MODEL_USD}
        if kwargs.get("tool_choice") == "none" or messages[-1]["role"] == "tool":
            text = f"CCTV recordings are kept for 30 days [{CCTV}#003]."
            return {"role": "assistant", "content": text}, {**usage, "finish_reason": "stop"}
        call = {"id": f"call_{len(self.calls)}", "type": "function",
                "function": {"name": "search_documents", "arguments": '{"query": "CCTV retention"}'}}
        return {"role": "assistant", "content": "", "tool_calls": [call]}, {**usage, "finish_reason": "tool_calls"}

    async def chat_message(self, messages, model, timeout=None, retries=4, **kwargs):
        await asyncio.sleep(self.delay)
        if self.fail and (self.fail_models is None or model in self.fail_models):
            self.calls.append({"model": model, "failed": True})
            raise self.fail
        return self.reply(messages, {"model": model, **kwargs})

    async def stream_chat_message(self, messages, model, on_delta=None, timeout=None, retries=4, **kwargs):
        msg, usage = await self.chat_message(messages, model, timeout, retries, **kwargs)
        for word in msg["content"].split(" "):
            if on_delta and word:
                on_delta(word + " ")
        return msg, usage

    async def aclose(self):
        pass


# ---------------------------------------------------------------- the API with a fake agent

KEY_ALICE = "alice-test-key-0123456789"
KEY_BOB = "bob-test-key-0123456789ab"
ALICE = {"X-API-Key": KEY_ALICE}
BOB = {"Authorization": f"Bearer {KEY_BOB}"}


def trace_of(question: str, *, answer: str, status: str = "answered", stop: str = "answer", usd: float = 0.0,
             tool_calls: list | None = None, trace_id: str = "t") -> dict:
    return {"trace_id": trace_id, "question": question, "answer": answer, "status": status, "stop": stop,
            "model": "fake/model", "prompt": "agent_test", "tokens_in": 100, "tokens_out": 20, "usd": usd,
            "steps": [{"step": 1}], "tool_calls": tool_calls if tool_calls is not None else
            [{"name": "search_documents", "status": "ok", "step": 1, "ms": 5}],
            "invented_citations": [], "faults": None,
            "sources": [{"source_id": f"{CCTV}#003", "title": "CCTV Policy", "section": "Retention", "page": 2,
                         "date": "2026-08-01", "url": "https://example.invalid/cctv.pdf"}]}


class FakeAgent:
    """Stands in for api.service.RealAgent (dependency_overrides[get_agent]). Records each run; `usd` is what the
    provider would have charged (put on the run's ledger, as real calls do)."""

    def __init__(self, *, answer: str = f"Recordings are kept for 30 days [{CCTV}#003].", status: str = "answered",
                 stop: str = "answer", usd: float = 0.004, delay: float = 0.0, tool_calls: list | None = None,
                 prompt: str = "agent_test", error: Exception | None = None):
        self.model, self.prompt, self.tools_version, self.mode = "fake/model", prompt, "v1", "read_only"
        self.answer, self.status, self.stop, self.usd, self.delay = answer, status, stop, usd, delay
        self.tool_calls, self.error, self.runs, self.saved = tool_calls, error, [], []

    async def save(self, trace):                 # RealAgent writes traces/; here the test can read them
        self.saved.append(trace)

    async def run(self, question, *, trace_id, max_usd, ledger, on_token=None, on_step=None, obs=None):
        self.runs.append({"question": question, "trace_id": trace_id, "max_usd": max_usd})
        await asyncio.sleep(self.delay)
        ledger.costs[self.model] += self.usd
        if self.error:
            raise self.error
        t = trace_of(question, answer=self.answer, status=self.status, stop=self.stop, usd=self.usd,
                     tool_calls=self.tool_calls, trace_id=trace_id)
        if on_step:
            on_step({"step": 1}, t)
        if on_token:
            for word in self.answer.split(" "):
                on_token(2, word + " ")
        return t

    async def aclose(self):
        pass


def make_app(agent=None, server=None, tracing=None, alert_rule=None, alert_http=None, **settings):
    """The API with FakeAgent in place of the agent (dependency_overrides) and an in-memory Redis (`server`:
    share one to play a restart). Langfuse is off unless a test passes `tracing` (never from the environment)."""
    import fakeredis
    from api.app import create_app, get_agent
    from api.settings import Settings
    from observability import Tracing
    server = server or fakeredis.FakeServer()
    s = Settings(api_keys={KEY_ALICE: "alice", KEY_BOB: "bob"}, warm_up=False, save_traces=False, corpus="test",
                 **settings)
    app = create_app(s, redis_factory=lambda _: fakeredis.FakeAsyncRedis(server=server, decode_responses=True),
                     agent_factory=lambda _: None,                 # no real model client is even created
                     tracing_factory=lambda _: tracing or Tracing(None), alert_rule=alert_rule, alert_http=alert_http)
    app.dependency_overrides[get_agent] = lambda: agent or FakeAgent()
    app.state.fake_server = server
    return app


def real_agent(client=None, **settings):
    """api.service.RealAgent (the real agent loop) with a scripted model: for tests of the whole path."""
    from api.service import RealAgent
    from api.settings import Settings
    return RealAgent(Settings(api_keys={}, save_traces=False, warm_up=False, **settings), client or ScriptedClient())


def memory_tracing():
    """observability.Tracing with a real Langfuse client whose spans stay in memory: (tracing, exporter)."""
    from langfuse import Langfuse
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    import observability
    exporter = InMemorySpanExporter()
    import uuid                                  # the SDK keeps one client per public key: a new key per test
    lf = Langfuse(public_key=f"pk-lf-test-{uuid.uuid4().hex}", secret_key="sk-lf-test", base_url="http://127.0.0.1:9",
                  span_exporter=exporter, tracer_provider=TracerProvider(), mask=observability._mask, flush_at=1)
    lf.get_trace_url = lambda trace_id=None: f"http://langfuse.test/trace/{trace_id}"   # no project lookup
    return observability.Tracing(lf), exporter


@asynccontextmanager
async def started(app):
    """The app with its lifespan run, and an HTTP client that calls it in-process (no socket)."""
    import httpx
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as http:
            yield http


def run(coro):
    return asyncio.run(coro)
