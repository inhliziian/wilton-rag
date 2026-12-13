"""Thin OpenRouter client: embeddings, rerank and chat, with cost tracking.

The key is read from OPENROUTER_API_KEY (environment or .env). Every call adds its reported
cost to COSTS, so scripts can print what a run cost.
"""

from __future__ import annotations

import logging
import os
import time
from collections import defaultdict
from pathlib import Path

import httpx

BASE_URL = "https://openrouter.ai/api/v1"
ROOT = Path(__file__).parent
log = logging.getLogger("openrouter")
logging.getLogger("httpx").setLevel(logging.WARNING)   # one line per HTTP call is too noisy

COSTS: dict[str, float] = defaultdict(float)   # model -> USD spent in this process
CALLS: dict[str, int] = defaultdict(int)


def _load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _client() -> httpx.Client:
    _load_env()
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("OPENROUTER_API_KEY is not set: copy .env.example to .env and add your key")
    return httpx.Client(base_url=BASE_URL, timeout=120,
                        headers={"Authorization": f"Bearer {key}", "X-Title": "wilton-rag"})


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
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
            wait = 2 ** attempt
            log.warning("%s %s -> HTTP %d, retry in %ds", path, payload.get("model"), r.status_code, wait)
            time.sleep(wait)
            continue
        data = r.json()
        if r.status_code != 200 or "error" in data:
            raise RuntimeError(f"{path} {payload.get('model')}: HTTP {r.status_code} {data.get('error', data)}")
        model = payload.get("model", "?")
        COSTS[model] += float((data.get("usage") or {}).get("cost") or 0)
        CALLS[model] += 1
        return data
    raise RuntimeError("unreachable")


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


def cost_summary() -> str:
    if not COSTS:
        return "no API calls"
    parts = [f"{m}: {CALLS[m]} call(s) ${COSTS[m]:.4f}" for m in COSTS]
    return f"total ${sum(COSTS.values()):.4f} ({'; '.join(parts)})"
