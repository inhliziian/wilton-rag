"""Thin OpenRouter client: embeddings, rerank and chat, with cost tracking.

The key is read from OPENROUTER_API_KEY (environment or .env). Every call adds its reported
cost to COSTS, so scripts can print what a run cost.

Two clients, the same request format and error handling:
- the functions below (embed, rerank, chat_message): synchronous, one shared httpx.Client. Used by the CLI, the
  evals and the tools (which the API runs in worker threads, never on the event loop).
- AsyncOpenRouter: httpx.AsyncClient, for the API (api/). Created once in the app's lifespan; chat_message and
  stream_chat_message are coroutines, so one process serves many questions at once.

Costs per run: COSTS sums the whole process, which is wrong when several questions run at the same time (the API).
`with track() as ledger:` collects the costs of the calls made inside it (in this thread or task, and in the worker
threads and tasks it starts, which copy the context); ledgers nest, so a memory summary inside a question counts
for both.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

import httpx

BASE_URL = "https://openrouter.ai/api/v1"
ROOT = Path(__file__).parent
log = logging.getLogger("openrouter")
logging.getLogger("httpx").setLevel(logging.WARNING)   # one line per HTTP call is too noisy

COSTS: dict[str, float] = defaultdict(float)   # model -> USD spent in this process
CALLS: dict[str, int] = defaultdict(int)
RETRY_STATUS = (429, 500, 502, 503, 504)


class Ledger:
    """The cost of one run (a question, a summary): USD and calls per model."""

    def __init__(self) -> None:
        self.costs: dict[str, float] = defaultdict(float)
        self.calls: dict[str, int] = defaultdict(int)

    @property
    def usd(self) -> float:
        return sum(self.costs.values())


_LEDGERS: contextvars.ContextVar[tuple[Ledger, ...]] = contextvars.ContextVar("openrouter_ledgers", default=())


@contextmanager
def track(ledger: Ledger | None = None):
    """Collect the cost of the calls made inside the block (see the module docstring)."""
    ledger = ledger or Ledger()
    token = _LEDGERS.set(_LEDGERS.get() + (ledger,))
    try:
        yield ledger
    finally:
        _LEDGERS.reset(token)


def record(model: str, cost: float) -> None:
    COSTS[model] += cost
    CALLS[model] += 1
    for ledger in _LEDGERS.get():
        ledger.costs[model] += cost
        ledger.calls[model] += 1


class ProviderError(RuntimeError):
    """The provider answered with an error. status: the HTTP status (None: an error inside a 200 or a stream)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _key() -> str:
    _load_env()
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("OPENROUTER_API_KEY is not set: copy .env.example to .env and add your key")
    return key


def _headers(key: str) -> dict:
    return {"Authorization": f"Bearer {key}", "X-Title": "wilton-rag"}


def _client() -> httpx.Client:
    return httpx.Client(base_url=BASE_URL, timeout=120, headers=_headers(_key()))


_CLIENT: httpx.Client | None = None


def _get(path: str) -> dict:
    """A plain GET (e.g. /credits: the account balance). No retries, no cost."""
    global _CLIENT
    _CLIENT = _CLIENT or _client()
    r = _CLIENT.get(path, timeout=15)
    r.raise_for_status()
    return r.json()


def _post(path: str, payload: dict, retries: int = 4, timeout: float | None = None) -> dict:
    """timeout: seconds for one HTTP attempt (default: the client's 120 s)."""
    global _CLIENT
    _CLIENT = _CLIENT or _client()
    for attempt in range(retries):
        r = _CLIENT.post(path, json=payload, **({"timeout": timeout} if timeout else {}))
        if r.status_code in RETRY_STATUS and attempt < retries - 1:
            wait = _retry_wait(r, attempt)
            log.warning("%s %s -> HTTP %d, retry in %.1fs", path, payload.get("model"), r.status_code, wait)
            time.sleep(wait)
            continue
        return _accept(path, payload, r)
    raise RuntimeError("unreachable")


def _retry_wait(r: httpx.Response, attempt: int) -> float:
    """The provider's Retry-After if it gave a short one, else 1, 2, 4 ... s."""
    try:
        return min(float(r.headers.get("retry-after", "")), 10.0)
    except ValueError:
        return float(2 ** attempt)


def _accept(path: str, payload: dict, r: httpx.Response) -> dict:
    """A final (not retried) response: its JSON, with the cost recorded; an error raises ProviderError."""
    try:
        data = r.json()
    except ValueError:
        data = {"error": r.text[:200]}
    if r.status_code != 200 or "error" in data:
        raise ProviderError(f"{path} {payload.get('model')}: HTTP {r.status_code} {data.get('error', data)}",
                            r.status_code if r.status_code != 200 else None)
    record(payload.get("model", "?"), float((data.get("usage") or {}).get("cost") or 0))
    return data


def embed(texts: list[str], model: str, batch_size: int = 64) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        data = _post("/embeddings", {"model": model, "input": texts[i:i + batch_size]})
        rows = sorted(data["data"], key=lambda d: d["index"])
        out += [r["embedding"] for r in rows]
    return out


def rerank(query: str, documents: list[str], model: str, top_n: int | None = None) -> list[tuple[int, float]]:
    """Return (index into documents, relevance score), best first."""
    payload = {"model": model, "query": query, "documents": documents}
    if top_n:
        payload["top_n"] = top_n
    data = _post("/rerank", payload)
    return [(r["index"], float(r["relevance_score"])) for r in data["results"]]


def chat_message(messages: list[dict], model: str, timeout: float | None = None, retries: int = 4,
                 **kwargs) -> tuple[dict, dict]:
    """One chat call -> (assistant message, usage). Pass tools=[...] for tool calling.

    The message is ready to append to `messages`: {"role": "assistant", "content": str, "tool_calls": [...]}
    (tool_calls only when the model asked for tools). usage has prompt_tokens, completion_tokens, cost
    (USD, as OpenRouter reports it) and finish_reason ("tool_calls", "stop", "length").
    timeout and retries apply to each HTTP attempt (the agent passes the time it has left).
    """
    data = _post("/chat/completions", {"model": model, "messages": messages, **kwargs}, retries, timeout)
    return _message(data)


def _message(data: dict) -> tuple[dict, dict]:
    choice = data["choices"][0]
    usage = dict(data.get("usage") or {}, finish_reason=choice.get("finish_reason"))
    m = choice["message"]
    msg = {"role": "assistant", "content": m.get("content") or ""}
    if m.get("tool_calls"):
        msg["tool_calls"] = [{"id": c["id"], "type": "function",
                              "function": {"name": c["function"]["name"],
                                           "arguments": c["function"].get("arguments") or "{}"}}
                             for c in m["tool_calls"]]
    return msg, usage


def chat(messages: list[dict], model: str, **kwargs) -> tuple[str, dict]:
    """Returns (text, usage); usage["finish_reason"] is "length" when max_tokens cut the reply."""
    msg, usage = chat_message(messages, model, **kwargs)
    return msg["content"], usage


class AsyncOpenRouter:
    """The async chat client of the API: one httpx.AsyncClient (connection pool) for the whole process.

    Create it once (the API's lifespan) and close it with aclose(). Same request format, retries and errors as
    chat_message above, with asyncio.sleep between retries, so a waiting call never blocks other requests.
    timeout: seconds for the whole call (one attempt), including a stream from first to last token.
    """

    def __init__(self, key: str | None = None, base_url: str = BASE_URL, max_connections: int = 100,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.http = httpx.AsyncClient(base_url=base_url, timeout=120, headers=_headers(key or _key()),
                                      limits=httpx.Limits(max_connections=max_connections),
                                      transport=transport)

    async def aclose(self) -> None:
        await self.http.aclose()

    async def chat_message(self, messages: list[dict], model: str, timeout: float | None = None, retries: int = 4,
                           **kwargs) -> tuple[dict, dict]:
        payload = {"model": model, "messages": messages, **kwargs}
        for attempt in range(retries):
            r = await _within(self.http.post("/chat/completions", json=payload), timeout)
            if r.status_code in RETRY_STATUS and attempt < retries - 1:
                wait = _retry_wait(r, attempt)
                log.warning("chat %s -> HTTP %d, retry in %.1fs", model, r.status_code, wait)
                await asyncio.sleep(wait)
                continue
            return _message(_accept("/chat/completions", payload, r))
        raise RuntimeError("unreachable")

    async def stream_chat_message(self, messages: list[dict], model: str, on_delta=None, timeout: float | None = None,
                                  retries: int = 4, **kwargs) -> tuple[dict, dict]:
        """The same result as chat_message, but the answer text comes as a stream: on_delta(text) is called for
        every piece as it arrives (the API forwards them to the client: time to first token).

        Only a failure before the first byte is retried (429/5xx): after that, part of the answer is already out.
        usage comes in the last event of the stream; if it is missing, usage["cost_missing"] is True (and logged).
        """
        payload = {"model": model, "messages": messages, **kwargs, "stream": True}
        for attempt in range(retries):
            try:
                return await _within(self._stream(payload, on_delta), timeout)
            except _Retry as e:
                if attempt == retries - 1:
                    raise ProviderError(f"/chat/completions {model}: HTTP {e.status} {e.body}", e.status) from None
                log.warning("chat stream %s -> HTTP %d, retry in %.1fs", model, e.status, e.wait)
                await asyncio.sleep(e.wait)
        raise RuntimeError("unreachable")

    async def _stream(self, payload: dict, on_delta) -> tuple[dict, dict]:
        model = payload["model"]
        async with self.http.stream("POST", "/chat/completions", json=payload) as r:
            if r.status_code != 200:
                body = (await r.aread()).decode(errors="replace")[:300]
                if r.status_code in RETRY_STATUS:
                    raise _Retry(r.status_code, body, _retry_wait(r, 0))
                raise ProviderError(f"/chat/completions {model}: HTTP {r.status_code} {body}", r.status_code)
            text: list[str] = []
            calls: dict[int, dict] = {}
            finish, usage = None, None
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue                       # blank lines and ": OPENROUTER PROCESSING" comments
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                if "error" in chunk:               # the provider failed after the stream started
                    raise ProviderError(f"/chat/completions {model}: error in stream {chunk['error']}")
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        text.append(delta["content"])
                        if on_delta:
                            on_delta(delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        c = calls.setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": ""})
                        c["id"] = tc.get("id") or c["id"]
                        fn = tc.get("function") or {}
                        c["name"] += fn.get("name") or ""
                        c["arguments"] += fn.get("arguments") or ""
                    finish = choice.get("finish_reason") or finish
        if usage is None:
            log.warning("chat stream %s: no usage in the stream, its cost is not counted", model)
        record(model, float((usage or {}).get("cost") or 0))
        msg = {"role": "assistant", "content": "".join(text)}
        if calls:
            msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                  "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                 for _, c in sorted(calls.items())]
        return msg, dict(usage or {}, finish_reason=finish, cost_missing=usage is None)


class _Retry(Exception):
    def __init__(self, status: int, body: str, wait: float):
        self.status, self.body, self.wait = status, body, wait


async def _within(aw, timeout: float | None):
    """Await with a limit on the whole call; a timeout is an httpx.TimeoutException, as in the sync client."""
    if not timeout:
        return await aw
    try:
        return await asyncio.wait_for(aw, timeout)
    except asyncio.TimeoutError:
        raise httpx.ReadTimeout(f"no complete answer within {timeout:.1f} s") from None


def cost_summary() -> str:
    if not COSTS:
        return "no API calls"
    parts = [f"{m}: {CALLS[m]} call(s) ${COSTS[m]:.4f}" for m in COSTS]
    return f"total ${sum(COSTS.values()):.4f} ({'; '.join(parts)})"
