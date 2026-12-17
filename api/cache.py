"""Answer cache in Redis.

The key holds everything the answer depends on: the normalised question, the model, the prompt version, the tool
descriptions version, the corpus version (data/manifest.json) and the mode (read-only). A new prompt or a changed
document gives new keys, so an old answer is never served for them; the old keys expire (TTL).

Only a complete, checked answer is stored: status answered or idk, the agent stopped because it answered, no
invented citation, no fault injection. Errors, partial answers (a limit stopped the run), answers given while a
tool was down and 403s are not (README: "What is not cached").

Single flight: when the same question arrives again while it is being answered (a client repeating it in a loop),
the second request waits for the first answer instead of paying for it again (in this process).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import unicodedata

log = logging.getLogger("api.cache")
CACHE_VERSION = "v1"          # bump when the stored format changes


def normalize(question: str) -> str:
    """Case, spacing, Unicode forms and closing punctuation do not change the answer."""
    q = unicodedata.normalize("NFKC", question).casefold()
    q = re.sub(r"\s+", " ", q).strip()
    return re.sub(r"[\s?!.]+$", "", q)


def cache_key(question: str, *, model: str, prompt: str, tools_version: str, corpus: str, mode: str) -> str:
    parts = {"q": normalize(question), "model": model, "prompt": prompt, "tools": tools_version,
             "corpus": corpus, "mode": mode}
    digest = hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]
    return f"answer:{CACHE_VERSION}:{digest}"


def cacheable(trace: dict) -> str | None:
    """None if the run may be cached, else why not (logged)."""
    if trace.get("status") not in ("answered", "idk"):
        return f"status {trace.get('status')}"
    if trace.get("stop") != "answer":
        return f"stop {trace.get('stop')}"
    if trace.get("invented_citations"):
        return "invented citations"
    if trace.get("faults"):
        return "fault injection"
    if any(c.get("name") == "report_issue" for c in trace.get("tool_calls", [])):
        return "side effect"
    return None


STORED = ("answer", "status", "stop", "sources", "model", "prompt")


class AnswerCache:
    def __init__(self, redis, ttl_s: int):
        self.redis, self.ttl_s = redis, ttl_s
        self._inflight: dict[str, asyncio.Future] = {}

    async def get(self, key: str) -> dict | None:
        raw = await self.redis.get(key)
        return json.loads(raw) if raw else None

    async def put(self, key: str, answer: dict) -> None:
        await self.redis.set(key, json.dumps({k: answer[k] for k in STORED}, ensure_ascii=False), ex=self.ttl_s)

    async def single_flight(self, key: str, compute):
        """Run compute() once per key at a time; a request for the same key meanwhile gets the same result.
        Returns (result, shared): shared is True for the requests that waited on another's run."""
        running = self._inflight.get(key)
        if running is not None:
            try:
                return await asyncio.shield(running), True
            except asyncio.CancelledError:
                if not running.cancelled():   # this request itself was cancelled
                    raise
                # the first request was cancelled (its client left): answer this one ourselves, below
        fut = asyncio.get_running_loop().create_future()
        self._inflight[key] = fut
        try:
            result = await compute()
        except asyncio.CancelledError:
            fut.cancel()
            raise
        except BaseException as e:
            if not fut.done():
                fut.set_exception(e)
                fut.exception()               # retrieved: no "exception was never retrieved" warning
            raise
        else:
            fut.set_result(result)
            return result, False
        finally:
            self._inflight.pop(key, None)
