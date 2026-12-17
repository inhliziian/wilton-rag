"""Langfuse traces of the agent (block 4, step 4; P14). On only when LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are
set (LANGFUSE_BASE_URL: default https://cloud.langfuse.com); otherwise every call here does nothing.

One question = one Langfuse trace (its id is derived from the API's trace id, so the X-Trace-Id of a response, the
log line, the trace file and the Langfuse trace all match):

    ask (agent)                       question in, answer + status + sources out; cost, tokens, timing, fallbacks
      guardrail: input                PII masked, injection rules checked (a blocked question ends here)
      cache                           a hit ends here
      llm step 1 (generation)         model, messages in, message out, tokens, cost, time to first token
      search_documents (retriever)    arguments in, passages out, status, retries
        embed / bm25 / vector / rerank    the search stages, live (openrouter.timed)
      llm step 2 (generation)
      guardrail: output               links / images removed from the answer

The observations are made while the run happens (the drivers in agent.py call RunObs), so their times are real.
Everything sent to Langfuse goes through guardrails.mask_deep first (the SDK's mask hook): personal data that got
past the input mask still does not leave as plain text. Tracing never breaks a question: every call is guarded,
and the SDK sends in a background thread.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

import guardrails

log = logging.getLogger("observability")


def _safe(fn):
    """A tracing call that fails is logged, never raised; it returns NOTHING (a handle that does nothing)."""
    def wrapped(*a, **kw):
        try:
            out = fn(*a, **kw)
            return NOTHING if out is None else out
        except Exception as e:  # noqa: BLE001
            log.warning("langfuse: %s failed: %s: %s", fn.__name__, type(e).__name__, e)
            return NOTHING
    wrapped.__name__ = fn.__name__
    return wrapped


class _Nothing:
    """Stands in for any observation handle when tracing is off."""

    def __getattr__(self, name):
        return lambda *a, **kw: NOTHING

    def __bool__(self) -> bool:
        return False


NOTHING = _Nothing()


def _mask(*, data, **_):
    return guardrails.mask_deep(data)


def _passages(rec: dict) -> dict:
    """A tool call's result for the trace: the whole result (passages included: a private Langfuse project stores
    them, P14), the status and the error."""
    return {"status": rec.get("status"), "error": rec.get("error"), "result": rec.get("result")}


class RunObs:
    """The observations of one question. Methods return handles with .done(...) / .fail(...)."""

    def __init__(self, root, trace_id: str, lf_trace_id: str):
        self.root, self.trace_id, self.lf_trace_id = root, trace_id, lf_trace_id

    @_safe
    def guardrail(self, name: str, *, input, output, blocked: bool = False, changed: bool = False) -> None:
        o = self.root.start_observation(name=f"guardrail: {name}", as_type="guardrail", input=input, output=output,
                                        level="ERROR" if blocked else "WARNING" if changed else "DEFAULT")
        o.end()

    @_safe
    def event(self, name: str, *, output=None, level: str = "DEFAULT") -> None:
        o = self.root.start_observation(name=name, as_type="span", output=output, level=level)
        o.end()

    @_safe
    def chat(self, step: int | None, kwargs: dict):
        started = datetime.now(timezone.utc)
        o = self.root.start_observation(
            name=f"llm step {step}" if step else "llm wrap-up", as_type="generation", model=kwargs.get("model"),
            input=kwargs.get("messages"),
            model_parameters={k: kwargs[k] for k in ("max_tokens", "temperature", "tool_choice") if k in kwargs})
        return _Chat(o, started)

    @_safe
    def tool(self, name: str, args):
        o = self.root.start_observation(name=name, as_type="retriever" if name == "search_documents" else "tool",
                                        input=args)
        return _Tool(o)

    @_safe
    def finish(self, trace: dict | None = None, *, output=None, level: str = "DEFAULT", error: str | None = None):
        if trace is not None:
            output = {"answer": trace.get("answer"), "status": trace.get("status"), "stop": trace.get("stop"),
                      "sources": [s.get("source_id") for s in trace.get("sources") or []]}
            level = "DEFAULT" if trace.get("status") in ("answered", "idk") else "WARNING"
            self.root.update(output=output, level=level, metadata={
                "usd": trace.get("usd"), "usd_by_model": trace.get("usd_by_model"),
                "tokens_in": trace.get("tokens_in"), "tokens_out": trace.get("tokens_out"),
                "timing": trace.get("timing"), "ttft_ms": trace.get("ttft_ms"), "fallbacks": trace.get("fallbacks"),
                "prompt": trace.get("prompt"), "tools_version": trace.get("tools_version")})
        else:
            self.root.update(output=output, level="ERROR" if error else level, status_message=error)
        self.root.end()


class _Chat:
    def __init__(self, o, started: datetime):
        self.o, self.started = o, started

    @_safe
    def done(self, res) -> None:
        msg, usage = res
        first = usage.get("first_token_ms")
        self.o.update(
            model=usage.get("model") or None, output=msg,
            usage_details={"input": usage.get("prompt_tokens", 0), "output": usage.get("completion_tokens", 0)},
            cost_details={"total": float(usage.get("cost") or 0)},
            completion_start_time=self.started + timedelta(milliseconds=first) if first is not None else None,
            metadata={"finish_reason": usage.get("finish_reason"), "fallback_from": usage.get("fallback_from")},
            level="WARNING" if usage.get("fallback_from") else "DEFAULT")
        self.o.end()

    @_safe
    def fail(self, e: BaseException) -> None:
        self.o.update(level="ERROR", status_message=f"{type(e).__name__}: {e}"[:500])
        self.o.end()


class _Tool:
    def __init__(self, o):
        self.o = o

    def stage(self, stage: str):
        """openrouter.STAGE_LISTENERS: a child span per search stage, started now, ended by the returned function."""
        try:
            child = self.o.start_observation(name=stage, as_type="embedding" if stage == "embed" else "span")
        except Exception as e:  # noqa: BLE001
            log.warning("langfuse: stage %s: %s", stage, e)
            return lambda ms: None
        return lambda ms: child.end()

    @_safe
    def done(self, rec) -> None:
        if not isinstance(rec, dict):                 # memory.add returns events, not a tool record
            self.o.update(output=rec)
        else:
            self.o.update(output=_passages(rec), level="DEFAULT" if rec.get("status") == "ok" else "ERROR",
                          status_message=rec.get("error"),
                          metadata={"ms": rec.get("ms"), "stages_ms": rec.get("stages_ms"), "usd": rec.get("usd"),
                                    "attempts": rec.get("attempts"), "untrusted": (rec.get("result") or {}).get("untrusted")})
        self.o.end()

    @_safe
    def fail(self, e: BaseException) -> None:
        self.o.update(level="ERROR", status_message=f"{type(e).__name__}: {e}"[:500])
        self.o.end()


class Tracing:
    """The process's Langfuse client (or nothing). start() opens the trace of one question."""

    def __init__(self, client=None):
        self.lf = client

    @property
    def enabled(self) -> bool:
        return self.lf is not None

    @classmethod
    def from_env(cls) -> "Tracing":
        if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
            log.info("Langfuse tracing off (no LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY)")
            return cls(None)
        try:
            from langfuse import Langfuse
            client = Langfuse(mask=_mask, environment=os.environ.get("LANGFUSE_ENVIRONMENT", "local"))
        except Exception as e:  # noqa: BLE001 - a bad key or URL must not stop the API
            log.error("Langfuse tracing off: %s: %s", type(e).__name__, e)
            return cls(None)
        log.info("Langfuse tracing on: %s", os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST")
                 or "https://cloud.langfuse.com")
        return cls(client)

    def lf_trace_id(self, trace_id: str) -> str | None:
        if not self.enabled:
            return None
        from langfuse import Langfuse
        return Langfuse.create_trace_id(seed=trace_id)

    def start(self, *, trace_id: str, question: str, client: str, route: str, meta: dict | None = None):
        """The root observation of one question; NOTHING when tracing is off. question: already masked."""
        if not self.enabled:
            return NOTHING
        try:
            from langfuse import propagate_attributes
            tid = self.lf_trace_id(trace_id)
            with propagate_attributes(trace_name="ask", user_id=client, tags=[route],
                                      metadata={"trace_id": trace_id}):
                root = self.lf.start_observation(trace_context={"trace_id": tid}, name="ask", as_type="agent",
                                                 input={"question": question}, metadata=meta or {})
            return RunObs(root, trace_id, tid)
        except Exception as e:  # noqa: BLE001
            log.warning("langfuse: start failed: %s: %s", type(e).__name__, e)
            return NOTHING

    def url(self, trace_id: str) -> str | None:
        """The trace's page in Langfuse (blocking the first time: it asks Langfuse for the project id)."""
        if not self.enabled:
            return None
        try:
            return self.lf.get_trace_url(trace_id=self.lf_trace_id(trace_id))
        except Exception as e:  # noqa: BLE001
            log.warning("langfuse: trace url: %s", e)
            return None

    def shutdown(self) -> None:
        if self.enabled:
            try:
                self.lf.shutdown()
            except Exception as e:  # noqa: BLE001
                log.warning("langfuse: shutdown: %s", e)
