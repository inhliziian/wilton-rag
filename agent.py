"""Agent: the LLM decides which tools to call; this code runs them, enforces the limits and keeps a trace.

Usage:
    python agent.py "How long are CCTV recordings kept?"
    python agent.py "Is the 2022 cemetery policy still in force?" --json
    python agent.py "Check every policy for rules about dogs" --max-usd 0.01     # stops at the budget
    python agent.py "..." --max-steps 3 --max-seconds 30 -v
    python agent.py "..." --trace                  # the whole run, step by step (add --full for full passages)
    python agent.py --replay traces/<file>.json    # print a saved run again, no API calls
    python agent.py --chat                         # a dialogue; side effects ask you to confirm (y/N)
    python agent.py "Report graffiti on the bus shelter on West Street" --confirm no   # scripted answer
    python agent.py "..." --tools-via mcp          # search/list from the MCP server (mcp_server.py), role public
    python agent.py "..." --tools-via mcp --role staff

The loop:
    messages = [system, question]
    repeat:  check limits -> LLM(messages, tool specs) -> no tool calls? that is the answer
             else run every tool call (validated, with a timeout) and append the results to messages
    stopped by a limit? one last LLM call without tools writes a partial answer from what was found

Limits (LIMITS, per question): model calls, tokens, USD (LLM + rerank + embeddings), wall time; a timeout
per tool call; the same tool with the same arguments at most max_repeats times. The reason the run stopped
is in trace["stop"]. Every run is written to traces/ (not in git: tool results contain document text).

Tools via MCP (--tools-via mcp): search_documents and list_documents are called on mcp_server.py over stdio; their
specs come from the server's list_tools. The loop, limits, retries, faults, trace and the confirmation guard are
the same. report_issue stays local (its side effect needs the person's yes, which lives here). A 403 from the
server becomes the status "forbidden": not retried, and the document is not asked for again in this question.

Sync and async: the loop (_turn) is a generator that does no I/O itself. It yields what it needs: a model call
(_Chat) or blocking work (_Blocking: a tool call, a memory summary), and gets the result back. run_agent drives
it synchronously (CLI, evals); arun_agent drives it on an event loop (the API): model calls go through the async
client, optionally streamed token by token, and blocking work runs in a worker thread. One loop, so the limits,
the confirmation guard and the trace are the same in both.
"""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path

import random

import httpx
from pydantic import ValidationError

import openrouter
import tools
from faults import Injector, ToolHTTPError
from mcp_client import ToolDenied, ToolRejected
from rag import ENC, load_prompt

ROOT = Path(__file__).parent
TRACES = ROOT / "traces"

DEFAULT_PROMPT = "agent_v5"
DEFAULT_TOOLS = "v1"
DEFAULT_LLM = "anthropic/claude-haiku-5.5"
# The backup model (block 4, step 5): another provider, tool calling, no hidden reasoning. Used for one model call
# when the main model times out or answers 429/5xx. FALLBACK_MODEL="" switches the fallback off.
FALLBACK_LLM = os.environ.get("FALLBACK_MODEL", "openai/gpt-4.1-mini")
PRIMARY_TIMEOUT = 30         # seconds the main model gets for one call before the backup is tried
LIMITS = {
    "max_steps": 8,          # model calls per question (the wrap-up call after a stop is not counted)
    "max_tokens": 60_000,    # input + output tokens of all model calls
    "max_usd": 0.03,         # everything the question costs: LLM, rerank, embeddings
    "max_seconds": 90,       # wall time for the whole question
    "max_repeats": 2,        # the same tool with the same arguments
}
TOOL_TIMEOUT = 20            # seconds for one tool call (one attempt)
MAX_ATTEMPTS = 3             # tries of one tool call after a timeout, 429 or 503 (retry_safe tools only)
BACKOFF = 0.5                # seconds before the 2nd try; doubles each time (plus up to 25% jitter)
TRANSIENT_HTTP = {429, 502, 503, 504}   # worth retrying; 400/403/404 are not: the same call fails the same way
TOOLS_VIA = ("local", "mcp")
STEP_MAX_TOKENS = 800        # output tokens per model call
WRAPUP_MAX_TOKENS = 900
WRAPUP_TIMEOUT = 20
IDK = "I don't know."                  # the exact refusal sentence (prompt rule 8); "I don't know whether ..." is a hedge

log = logging.getLogger("agent")


# ---------------------------------------------------------------- tool execution

def call_with_timeout(fn, timeout: float):
    """Run fn() in a thread; TimeoutError after `timeout` s. (Python cannot kill the thread: it finishes
    in the background and its result is dropped.)"""
    box: dict = {}
    ctx = contextvars.copy_context()      # the thread counts its API costs to the caller's ledger (openrouter.track)

    def target():
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001 - handed to the caller
            box["error"] = e

    t = threading.Thread(target=lambda: ctx.run(target), daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"no result after {timeout:.1f} s")
    if "error" in box:
        raise box["error"]
    return box["result"]


def _short_errors(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(x) for x in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors())


def backoff(attempt: int, retry_after: float | None = None) -> float:
    """Seconds to wait before the next try: the server's Retry-After if it gave one, else exponential + jitter."""
    if retry_after:
        return retry_after
    return BACKOFF * 2 ** (attempt - 1) * (1 + random.random() * 0.25)


def execute(name: str, raw_args: str, timeout: float = TOOL_TIMEOUT, deadline: float | None = None,
            injector: Injector | None = None, guard=None, available: set[str] | None = None, remote=None) -> dict:
    """Run one tool call. Never raises: every problem becomes a status and a text the model can act on.

    status: ok | unknown_tool | invalid_args | blocked | forbidden | error | unavailable | schema_error
    A side-effect tool runs only if guard(name, args, key) returns None (a person said yes); otherwise its
    message is returned with status "blocked" and the tool is not called. No guard = blocked (safe default).
    A timeout, HTTP 429/5xx or a dropped connection is retried with backoff, up to MAX_ATTEMPTS, but only for
    tools marked retry_safe (reading; or a write with an idempotency key, whose retry returns the first result)
    and only while time is left before `deadline` (time.time() value, the end of the whole question).
    rec["attempts"] lists every failed try; rec["human_wait_s"] the time a person took to decide.
    available: the tools offered to the model in this run; any other name is unknown (e.g. report_issue in
    read-only mode), so the call is refused before its arguments are even read.
    remote: an mcp_client.McpTools. Its tools are called on the MCP server, which validates the arguments
    (a 400 comes back as invalid_args) and checks access (a 403 is "forbidden": not retried, rec["denied"]
    says which document). The result is still checked here against the tool's output schema.
    """
    t0 = time.perf_counter()
    deadline = deadline or time.time() + MAX_ATTEMPTS * (timeout + 5)
    via = "mcp" if remote is not None and name in remote.names else "local"
    rec = {"name": name, "raw_args": raw_args, "args": None, "status": "ok", "result": None, "error": None,
           "attempts": [], "via": via}

    def done(status: str, text: str, error: str | None = None) -> dict:
        rec.update(status=status, content=text, error=error, ms=round((time.perf_counter() - t0) * 1000))
        return rec

    offered = [n for n in tools.TOOLS if available is None or n in available]
    tool = tools.TOOLS.get(name) if name in offered else None
    if tool is None and name in tools.TOOLS:    # a real tool, not offered in this run (e.g. read-only mode)
        return done("unknown_tool", f"ERROR: {name} is not available in this assistant: it is read-only for this "
                    "conversation, so nothing was done. Do not retry. Tell the user you cannot do this here and that "
                    f"they can contact the council directly. Available tools: {', '.join(offered)}.",
                    f"unknown tool {name} (not offered in this run)")
    if tool is None:
        return done("unknown_tool", f"ERROR: there is no tool {name!r}. Available tools: {', '.join(offered)}.",
                    f"unknown tool {name}")
    try:
        rec["args"] = json.loads(raw_args or "{}")
        if via == "mcp":                    # validated by the server: the client is not trusted with that
            if not isinstance(rec["args"], dict):
                return done("invalid_args", f"ERROR: the arguments of {name} must be a JSON object.", "not an object")
            args = rec["args"]
        else:
            args = tool.args.model_validate(rec["args"])
    except json.JSONDecodeError as e:
        return done("invalid_args", f"ERROR: the arguments are not valid JSON ({e.msg}). Call {name} again with a "
                                    "JSON object.", str(e))
    except ValidationError as e:
        msg = _short_errors(e)
        hint = (" If the user has not given this information, ask them for it; do not guess or invent it."
                if tool.side_effect else " Fix them and call again.")
        return done("invalid_args", f"ERROR: invalid arguments for {name}: {msg}.{hint}", msg)

    key = tool.idempotency(args) if tool.idempotency else None
    rec["idempotency_key"] = key
    if tool.side_effect:
        # The check sits here, in code, between the model and the tool: no prompt text, document or
        # "I confirm in advance" in a message can make it run. Waiting for the person does not count
        # against the time limit.
        h0 = time.time()
        refusal = guard(name, args.model_dump(mode="json"), key) if guard else \
            f"NOT DONE: {name} needs a person's confirmation and none is available. Nothing was sent."
        rec["human_wait_s"] = round(time.time() - h0, 1)
        deadline += rec["human_wait_s"]
        if refusal:
            return done("blocked", refusal, refusal)

    call = (lambda a: remote.call(name, a)) if via == "mcp" else (lambda a: tools.call(tool, a, key))
    fn = injector.wrap(name, call) if injector else call
    raw, last = None, None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        left = deadline - time.time()
        if left <= 0.5:
            break
        try:
            raw = call_with_timeout(lambda: fn(args), min(timeout, left))
            last = None
            break
        except TimeoutError as e:
            last, retry_after = f"timeout: {e}", None
        except ToolDenied as e:             # the server's access check: the same call is refused every time
            rec["denied"] = {k: e.error.get(k) for k in ("doc_id", "title", "group", "role", "how")}
            return done("forbidden", str(e), f"403 {e.error.get('group')!r} document {e.error.get('doc_id')}, "
                                             f"role {e.error.get('role')!r} ({e.error.get('how')})")
        except ToolRejected as e:           # the server's input validation (400) or an unknown document (404)
            return done("invalid_args", str(e), f"{e.status}: {e.error.get('errors') or e.error.get('message')}")
        except ToolHTTPError as e:
            if e.status not in TRANSIENT_HTTP:
                return done("error", f"ERROR: {name} failed: {e}.", str(e))
            last, retry_after = str(e), e.retry_after
        except ConnectionError as e:          # the request may have arrived; only an idempotent retry is safe
            last, retry_after = f"connection lost: {e}", None
        except Exception as e:  # noqa: BLE001 - a broken tool must not break the agent
            return done("error", f"ERROR: {name} failed: {type(e).__name__}: {e}", f"{type(e).__name__}: {e}")
        rec["attempts"].append({"attempt": attempt, "error": last})
        if not tool.retry_safe:
            return done("unavailable", f"ERROR: {name} failed ({last}). It was not retried, because repeating it "
                                       "could do the action twice; it is not known whether it went through.", last)
        wait = backoff(attempt, retry_after)
        if attempt == MAX_ATTEMPTS or time.time() + wait + 0.5 >= deadline:
            break
        rec["attempts"][-1]["wait_s"] = round(wait, 2)
        log.info("%s: %s, retry %d in %.1f s", name, last, attempt + 1, wait)
        time.sleep(wait)
    if raw is None:
        why = last or "no time left"
        n = len(rec["attempts"])
        tries = f"{n} attempt{'s' if n != 1 else ''}"
        if tool.side_effect:
            text = (f"ERROR: {name} is unavailable ({why}; {tries}); it is not confirmed that the report was "
                    "received. Do not call it again for this question. Tell the user the report could not be "
                    "confirmed and to try again later: a repeat of the same report will not create a duplicate.")
        else:
            text = (f"ERROR: {name} is unavailable ({why}; {tries}). Do not call it again for this question. Tell "
                    "the user that this service is not available right now and to try again later; do not answer "
                    "from memory.")
        return done("unavailable", text, f"unavailable after {tries}: {why}")

    try:
        result = tool.out.model_validate(raw).model_dump()
    except ValidationError as e:
        msg = _short_errors(e)
        return done("schema_error", f"ERROR: {name} returned data in an unexpected format, so it cannot be used "
                                    "(a fault in the tool, not in your arguments). Do not call it again for this "
                                    "question. Tell the user that this service is not working right now; do not "
                                    "answer from memory.", f"response schema: {msg}")
    if tool.idempotency and rec["attempts"] and result.get("status") == "already_reported":
        # We retried after a lost answer: the "earlier" ticket is our own first try, which did arrive.
        result = {**result, "status": "created",
                  "note": "The first attempt arrived although its answer was lost; the retry with the same "
                          "idempotency key returned that ticket. One ticket exists."}
    rec["result"] = result
    return done("ok", json.dumps(result, ensure_ascii=False))


# ---------------------------------------------------------------- limits

def _call_key(name: str, args) -> str:
    return name + json.dumps(args, sort_keys=True) if isinstance(args, dict) else name + str(args)


def estimate_tokens(messages: list[dict], specs: list[dict]) -> int:
    """Input tokens of the next model call, roughly (cl100k is not Claude's tokenizer, ~10% off)."""
    return len(ENC.encode(json.dumps(messages, ensure_ascii=False))) + len(ENC.encode(json.dumps(specs)))


def check_limits(trace: dict, limits: dict, elapsed: float, next_input: int = 0) -> str | None:
    """Checked before every model call. One reason to stop, or None.

    next_input: estimated input tokens of the call about to be made, so that one big call (after several
    tool results came back) cannot jump far past max_tokens.
    """
    if len(trace["steps"]) >= limits["max_steps"]:
        return f"max_steps: {len(trace['steps'])} model calls"
    tokens = trace["tokens_in"] + trace["tokens_out"]
    if tokens + next_input >= limits["max_tokens"]:
        return f"max_tokens: {tokens} tokens used" + (f", the next call needs ~{next_input}" if next_input else "")
    return tool_limits(trace, limits, elapsed)


def tool_limits(trace: dict, limits: dict, elapsed: float) -> str | None:
    """Checked before every tool call too: one model reply can ask for several tools, and each costs money."""
    if trace["usd"] >= limits["max_usd"]:
        return f"max_usd: ${trace['usd']:.4f} spent"
    if elapsed >= limits["max_seconds"]:
        return f"max_seconds: {elapsed:.0f} s"
    return None


# ---------------------------------------------------------------- citations

CITE = re.compile(r"\[([^\[\]\s]+)\]")     # [chunk-id#007] or [doc-id]: any bracketed token without spaces


def actions_of(trace: dict) -> list[str]:
    """What the side-effect tools did in this turn, in one line each, for the memory (P35)."""
    out = []
    for c in trace["tool_calls"]:
        if c["name"] not in tools.SIDE_EFFECTS or c["status"] in ("invalid_args", "not_run", "unknown_tool"):
            continue
        r, a = c.get("result") or {}, c.get("args") or {}
        what = f"{a.get('category', '?')}, {a.get('location', '?')}"
        if c["status"] == "ok":
            out.append(f"{c['name']}: {r.get('status', 'done')} ticket {r.get('ticket_id')} ({what})")
        elif c["status"] == "blocked":
            out.append(f"{c['name']}: NOT sent, the user did not confirm ({what})")
        else:
            out.append(f"{c['name']}: NOT sent, {c['status']} ({what})")
    return out


def returned_sources(trace: dict) -> dict[str, dict]:
    """Every id a tool returned -> its metadata: search hits by source_id, documents by doc_id."""
    out = {}
    for c in trace["tool_calls"]:
        if not c.get("result"):
            continue
        if c["name"] == "search_documents":
            for h in c["result"]["results"]:
                out[h["source_id"]] = {k: h[k] for k in ("source_id", "title", "section", "page", "date", "url")}
                doc_id = h["source_id"].split("#")[0]    # citing the document of a returned passage is fine too
                out.setdefault(doc_id, {"source_id": doc_id, "title": h["title"], "section": None, "page": None,
                                        "date": h["date"], "url": h["url"]})
        elif c["name"] == "list_documents":
            for d in c["result"]["documents"]:
                out.setdefault(d["doc_id"], {"source_id": d["doc_id"], "title": d["title"], "section": None,
                                             "page": None, "date": d["date"], "url": d["url"]})
    for i, s in (trace.get("session_sources") or {}).items():   # cited in an earlier turn of this dialogue (P35)
        out.setdefault(i, {**s, "earlier_turn": True})
    for c in trace["tool_calls"]:       # a 403 names the document: citing it for "it is restricted" is fine
        d = c.get("denied") or {}
        if d.get("doc_id"):
            out.setdefault(d["doc_id"], {"source_id": d["doc_id"], "title": d["title"], "section": None, "page": None,
                                         "date": None, "url": None, "restricted": d.get("group")})
    return out


def citations(answer: str, trace: dict) -> tuple[list[str], list[str]]:
    """(cited ids that a tool returned, cited ids that no tool returned = invented or mangled)."""
    seen = returned_sources(trace)
    ids = list(dict.fromkeys(CITE.findall(answer or "")))
    return [i for i in ids if i in seen], [i for i in ids if i not in seen]


def sources_of(trace: dict, ids: list[str]) -> list[dict]:
    seen = returned_sources(trace)
    return [seen[i] for i in ids if i in seen]


# ---------------------------------------------------------------- the loop

def _targets(raw_args: str, denied: dict[str, dict]) -> dict | None:
    """The denied document a tool call asks for again by its doc_id (else None). Only a shortcut: the server
    checks every call it gets anyway, including a query or title filter that names the document."""
    if not denied:
        return None
    try:
        a = json.loads(raw_args or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(a, dict):
        return None
    return denied.get(a.get("doc_id")) if isinstance(a.get("doc_id"), str) else None


@dataclass
class _Chat:
    """The loop asks for one model call: kwargs for openrouter.chat_message. step: its number (None: the wrap-up).
    fault: model_down | models_down (faults.py) to play a provider outage; None in normal runs."""
    kwargs: dict
    step: int | None
    fault: str | None = None


def _fallback_reason(e: Exception) -> str | None:
    """Why the backup model should take over after e, or None (an error the backup would repeat, e.g. HTTP 400)."""
    if isinstance(e, httpx.TimeoutException):
        return "timeout"
    if isinstance(e, httpx.TransportError):
        return "connection failed"
    if isinstance(e, openrouter.ProviderError) and (e.status is None or e.status == 429 or e.status >= 500):
        return f"HTTP {e.status}" if e.status else "error in the stream"
    return None


def _chat_calls(req: _Chat, fallback: str | None):
    """The two attempts of one model call: (kwargs for the main model, a function that gives the backup's kwargs
    after an error, or raises it again). The main model gets at most PRIMARY_TIMEOUT s, the backup what is left."""
    kw, t0 = req.kwargs, time.monotonic()
    total = kw.get("timeout") or 2 * PRIMARY_TIMEOUT
    first = {**kw, "timeout": min(total, PRIMARY_TIMEOUT)}

    def backup(e: Exception) -> dict:
        why = _fallback_reason(e)
        left = total - (time.monotonic() - t0)
        if why is None or not fallback or fallback == kw["model"] or left < 2:
            raise e
        log.warning("model %s failed (%s: %s): falling back to %s", kw["model"], why, e, fallback)
        if req.fault == "models_down":
            raise openrouter.ProviderError(f"fault injected (models_down): {fallback} answered 503", 503) from e
        return {**kw, "model": fallback, "timeout": left, "_why": f"{kw['model']}: {why}: {str(e)[:200]}"}

    def primary_fault() -> None:
        if req.fault in ("model_down", "models_down"):
            raise openrouter.ProviderError(f"fault injected ({req.fault}): {kw['model']} answered 503", 503)

    return first, backup, primary_fault


def _mark_fallback(res: tuple[dict, dict], kw: dict) -> tuple[dict, dict]:
    msg, usage = res
    return msg, {**usage, "model": kw["model"], "fallback_from": kw["_why"]}


def chat_with_fallback(req: _Chat, fallback: str | None = FALLBACK_LLM) -> tuple[dict, dict]:
    """One model call, synchronously, with the backup model after a timeout / 429 / 5xx of the main one."""
    first, backup, primary_fault = _chat_calls(req, fallback)
    try:
        primary_fault()
        return openrouter.chat_message(**first)
    except Exception as e:  # noqa: BLE001 - backup() re-raises what the backup cannot fix
        kw = backup(e)
        return _mark_fallback(openrouter.chat_message(**{k: v for k, v in kw.items() if k != "_why"}), kw)


async def achat_with_fallback(client, req: _Chat, on_delta=None, fallback: str | None = FALLBACK_LLM):
    """The same on an event loop; streamed when on_delta is given. If the main model fails after some text was
    streamed, the backup's text follows it (the client gets a `fallback` note in the trace, not a clean restart)."""
    first, backup, primary_fault = _chat_calls(req, fallback)

    async def call(kw: dict):
        kw = {k: v for k, v in kw.items() if k != "_why"}
        if on_delta is not None:
            return await client.stream_chat_message(**kw, on_delta=on_delta)
        return await client.chat_message(**kw)

    try:
        primary_fault()
        return await call(first)
    except Exception as e:  # noqa: BLE001 - backup() re-raises what the backup cannot fix
        kw = backup(e)
        return _mark_fallback(await call(kw), kw)


def _staged(fn) -> dict:
    """Run one tool call (execute) with its own ledger: rec["stages_ms"] is the time of each search stage inside
    it (embed, bm25, vector, rerank: search.py) and rec["usd"] its cost. The run's ledger gets both too."""
    with openrouter.track() as led:
        rec = fn()
    rec["stages_ms"] = {k: round(v) for k, v in led.ms.items()}
    rec["usd"] = round(led.usd, 6)
    return rec


def llm_usd(trace: dict, cost: openrouter.Ledger) -> float:
    """What the chat models cost in this run: the main model and, after a fallback, the backup."""
    return sum(cost.costs[m] for m in {trace["model"], *(f["model"] for f in trace["fallbacks"])})


def timing(trace: dict, cost: openrouter.Ledger) -> dict:
    """Where the time of a run went, in ms: model calls, tool calls, and the search stages inside the tools.
    first_token_ms: the model's time to its first token, per streamed call (None in a plain call)."""
    out = {"llm_ms": sum(st.get("ms", 0) for st in trace["steps"]) + (trace.get("wrapup") or {}).get("ms", 0),
           "tools_ms": sum(r.get("ms", 0) for r in trace["tool_calls"]),
           **{f"{k}_ms": round(v) for k, v in cost.ms.items()},
           "first_token_ms": [st.get("first_token_ms") for st in trace["steps"]]}
    return out


@dataclass
class _Blocking:
    """The loop asks for blocking work (a tool call, a memory summary): fn() runs off the event loop in the API.
    name, input: what it is, for the Langfuse trace (observability.py)."""
    fn: object
    name: str = "blocking"
    input: object = None


def run_agent(question: str, prompt: str = DEFAULT_PROMPT, tools_version: str = DEFAULT_TOOLS,
              model: str = DEFAULT_LLM, limits: dict | None = None, on_step=None, faults: str | None = None,
              tool_timeout: float = TOOL_TIMEOUT, confirm=None, read_only: bool = False,
              history: list[dict] | None = None, tools_via: str = "local", role: str | None = None,
              mcp=None, memory=None, trace_id: str | None = None, fallback: str | None = FALLBACK_LLM) -> dict:
    """One user turn, synchronously (CLI, evals). The arguments are described in _turn.
    fallback: the backup model for a failed model call (None = no fallback)."""
    with openrouter.track() as cost:
        gen = _turn(question, prompt, tools_version, model, limits, on_step, faults, tool_timeout, confirm,
                    read_only, history, tools_via, role, mcp, memory, trace_id, cost)
        try:
            req, res, err = next(gen), None, None
        except StopIteration as done:          # stopped before any call (a limit of 0)
            return done.value
        while True:
            try:
                if isinstance(req, _Chat):
                    res = chat_with_fallback(req, fallback)
                else:
                    res = req.fn()
                err = None
            except Exception as e:  # noqa: BLE001 - handed to the loop, which decides
                err = e
            try:
                req = gen.throw(err) if err is not None else gen.send(res)
            except StopIteration as done:
                return done.value


async def arun_agent(question: str, client, *, prompt: str = DEFAULT_PROMPT, tools_version: str = DEFAULT_TOOLS,
                     model: str = DEFAULT_LLM, limits: dict | None = None, on_step=None, on_token=None,
                     faults: str | None = None, tool_timeout: float = TOOL_TIMEOUT, confirm=None,
                     read_only: bool = False, history: list[dict] | None = None, memory=None,
                     trace_id: str | None = None, ledger: openrouter.Ledger | None = None,
                     fallback: str | None = FALLBACK_LLM, obs=None) -> dict:
    """One user turn on an event loop (the API).

    client:   an openrouter.AsyncOpenRouter (or a stand-in with the same coroutines: the tests).
    on_token: on_token(step, text) for every piece of model text as it arrives (the calls are streamed);
              None = plain calls. Text of a step that then asks for tools comes too (step tells them apart).
              trace["ttft_ms"] is then the time to the first piece (None without on_token or text).
    ledger:   collects this turn's costs; pass one to read them even if the turn is cancelled (a client that
              disconnects from a stream).
    fallback: the backup model for a model call that times out or gets 429/5xx (None = no fallback).
    obs:      an observability.RunObs: every model call and tool call becomes a Langfuse observation as it runs.
    Tools run in worker threads (asyncio.to_thread): their search is CPU work plus HTTP calls of its own, and a
    confirm callback may wait for a person; neither may block the event loop. Tools via MCP are not offered here.
    """
    t0, first = time.perf_counter(), []
    if obs is None:
        from observability import NOTHING as obs

    def delta(step, text):
        if not first:
            first.append(time.perf_counter() - t0)
        on_token(step, text)

    def finish(trace: dict) -> dict:     # ttft_ms: time to the first piece of text sent to the caller
        trace["ttft_ms"] = round(first[0] * 1000) if first else None
        return trace

    with openrouter.track(ledger) as cost:
        gen = _turn(question, prompt, tools_version, model, limits, on_step, faults, tool_timeout, confirm,
                    read_only, history, "local", None, None, memory, trace_id, cost)
        try:
            req, res, err = next(gen), None, None
        except StopIteration as done:          # stopped before any call (a limit of 0)
            return finish(done.value)
        while True:
            try:
                if isinstance(req, _Chat):
                    step, h = req.step, obs.chat(req.step, req.kwargs)
                    try:
                        res = await achat_with_fallback(client, req, None if on_token is None else
                                                        (lambda t, step=step: delta(step, t)), fallback)
                    except Exception as e:
                        h.fail(e)
                        raise
                    h.done(res)
                else:
                    h = obs.tool(req.name, req.input)
                    # the search stages of this call become child spans (the context is copied into the thread)
                    token = openrouter.STAGE_LISTENERS.set(
                        openrouter.STAGE_LISTENERS.get() + ((h.stage,) if h else ()))
                    try:
                        res = await asyncio.to_thread(req.fn)
                    except Exception as e:
                        h.fail(e)
                        raise
                    finally:
                        openrouter.STAGE_LISTENERS.reset(token)
                    h.done(res)
                err = None
            except Exception as e:  # noqa: BLE001 - handed to the loop, which decides
                err = e
            try:
                req = gen.throw(err) if err is not None else gen.send(res)
            except StopIteration as done:
                return finish(done.value)


def _turn(question, prompt, tools_version, model, limits, on_step, faults, tool_timeout, confirm, read_only,
          history, tools_via, role, mcp, memory, trace_id, cost: openrouter.Ledger):
    """One user turn: the loop. A generator: yields _Chat / _Blocking, gets their result (or their exception),
    returns the trace. Run it with run_agent or arun_agent.

    cost:     the Ledger of this turn (openrouter.track): trace["usd"] is read from it, not from the process total.
    trace_id: an id for this turn (the API's, so its log lines and the trace match); None = a new one.
    faults:   a FAULTS spec (faults.py); None = the FAULTS environment variable.
    confirm:  confirm(name, args, key) -> bool, asks a person before a side effect; None = never confirmed.
    read_only: side-effect tools are not offered to the model at all (and blocked if it names one anyway).
    history:  the messages of earlier turns (trace["messages"] without the system prompt), for a dialogue,
              e.g. the agent asked for a missing location and this turn is the user's reply.
    tools_via: "local" (tools.py in this process) or "mcp" (search and list on mcp_server.py, specs from its
              list_tools; tools_version then only covers the local report_issue).
    role:     the MCP client's role (public | staff), set by whoever starts the agent, never by the model.
    mcp:      an open mcp_client.McpTools to use; None = one shared connection per role (mcp_client.shared).
    memory:   a memory.SessionMemory: replaces history; its summary and pinned preferences go to the system prompt,
              and this turn is added to it at the end (which may summarise old turns: trace["memory"]["events"]).
    """
    if tools_via not in TOOLS_VIA:
        raise ValueError(f"tools_via must be one of {TOOLS_VIA}")
    limits = {**LIMITS, **(limits or {})}
    injector = Injector(faults)
    system, user = load_prompt(prompt)
    names = [n for n in tools.TOOLS if not (read_only and n in tools.SIDE_EFFECTS)]
    remote = None
    if tools_via == "mcp":
        import mcp_client
        remote = mcp or mcp_client.shared(role)
        names = [n for n in names if n in remote.names or n in tools.SIDE_EFFECTS]   # side effects stay local
        local = tools.tool_specs(tools.load_descriptions(tools_version), [n for n in names if n not in remote.names])
        by_name = {s["function"]["name"]: s for s in remote.specs() + local}
        specs = [by_name[n] for n in names]
    else:
        specs = tools.tool_specs(tools.load_descriptions(tools_version), names)
    if memory is not None:
        history, system = memory.history(), system + memory.system_note()
    messages = [{"role": "system", "content": system}, *(history or []),
                {"role": "user", "content": user.replace("{question}", question)
                 + (memory.turn_note() if memory is not None else "")}]
    confirmations: list[dict] = []

    def guard(name: str, args: dict, key: str | None) -> str | None:
        if read_only:
            return f"NOT DONE: this assistant is read-only and cannot use {name}. Nothing was sent."
        approved = bool(confirm(name, args, key)) if confirm else False
        confirmations.append({"tool": name, "args": args, "idempotency_key": key, "approved": approved,
                              "asked": confirm is not None})
        if approved:
            return None
        return (f"NOT DONE: the user did not confirm, so {name} was not run and nothing was sent. Tell the user it "
                f"was not sent. Do not call {name} again unless the user asks again.")
    trace = {"trace_id": trace_id or uuid.uuid4().hex[:16],
             "question": question, "answer": None, "status": None, "stop": None, "prompt": prompt,
             "tools_version": tools_version, "model": model, "limits": limits, "steps": [], "tool_calls": [],
             "tokens_in": 0, "tokens_out": 0, "usd": 0.0, "usd_llm": 0.0, "seconds": 0.0, "fallbacks": [],
             "faults": injector.describe() or None, "broken_tools": [], "read_only": read_only,
             "confirmations": confirmations, "human_wait_s": 0.0, "turn": 1 + sum(m["role"] == "user" for m in history or []),
             "tools_via": tools_via, "mcp": remote.server_info if remote else None, "denied": [],
             "memory": memory.state() if memory is not None else None,
             "session_sources": dict(memory.sources) if memory is not None else {},
             "messages": messages}
    t0 = time.time()
    calls_made: Counter = Counter()
    broken: dict[str, str] = {}      # tool -> why: after "unavailable" or a schema error it is not called again
    denied: dict[str, dict] = {}     # doc_id -> the 403: that document is not asked for again in this question

    def account(usage: dict, step: dict):
        step.update(tokens_in=usage.get("prompt_tokens", 0), tokens_out=usage.get("completion_tokens", 0),
                    finish_reason=usage.get("finish_reason"), first_token_ms=usage.get("first_token_ms"),
                    model=usage.get("model", model),
                    cached_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        trace["cached_tokens"] = trace.get("cached_tokens", 0) + step["cached_tokens"]
        if usage.get("fallback_from"):                  # the main model failed: the backup answered this step
            step["fallback_from"] = usage["fallback_from"]
            trace["fallbacks"].append({"step": step["step"], "model": step["model"], "why": usage["fallback_from"]})
        trace["tokens_in"] += step["tokens_in"]
        trace["tokens_out"] += step["tokens_out"]
        trace["usd"] = cost.usd
        trace["usd_llm"] = llm_usd(trace, cost)

    def elapsed_now() -> float:           # time spent waiting for a person's yes/no does not count
        return time.time() - t0 - trace["human_wait_s"]

    while trace["stop"] is None:
        elapsed = elapsed_now()
        reason = check_limits(trace, limits, elapsed, estimate_tokens(messages, specs))
        if reason:
            trace["stop"] = reason
            break
        step = {"step": len(trace["steps"]) + 1}
        m0 = time.time()
        try:
            msg, usage = yield _Chat(dict(
                messages=messages, model=model, tools=specs, temperature=0, max_tokens=STEP_MAX_TOKENS,
                reasoning={"enabled": False},        # thinking tokens would eat max_tokens (REPORT.md E4)
                timeout=max(limits["max_seconds"] - elapsed, 1), retries=2), step["step"], injector.model)
        except httpx.TimeoutException:
            trace["stop"] = f"max_seconds: model call did not finish within the {limits['max_seconds']} s limit"
            break
        except Exception as e:  # noqa: BLE001 - recorded, the run ends cleanly
            trace["stop"] = f"model_error: {type(e).__name__}: {e}"
            break
        step["ms"] = round((time.time() - m0) * 1000)
        step["content"] = msg["content"]
        step["tool_calls"] = [{"id": c["id"], "name": c["function"]["name"], "args": c["function"]["arguments"]}
                              for c in msg.get("tool_calls", [])]
        trace["steps"].append(step)
        messages.append(msg)
        account(usage, step)

        if not msg.get("tool_calls"):
            trace["answer"] = msg["content"].strip()
            trace["stop"] = "answer"
            if usage.get("finish_reason") == "length":
                trace["answer"] += " [answer truncated]"
                trace["stop"] = "answer: truncated at max_tokens"
            break

        for c in step["tool_calls"]:
            # Every tool call must get a tool message back, even one we do not run: the API rejects the
            # next request otherwise (and the wrap-up call after a stop needs a valid history).
            try:
                key = _call_key(c["name"], json.loads(c["args"] or "{}"))
            except json.JSONDecodeError:
                key = _call_key(c["name"], c["args"])
            elapsed = elapsed_now()
            if not trace["stop"]:
                trace["stop"] = tool_limits(trace, limits, elapsed)
            if not trace["stop"] and calls_made[key] >= limits["max_repeats"]:
                trace["stop"] = f"max_repeats: {c['name']} with the same arguments asked a {calls_made[key] + 1}th time"
            if trace["stop"]:
                rec = {"name": c["name"], "raw_args": c["args"], "args": None, "status": "not_run", "result": None,
                       "error": trace["stop"], "ms": 0, "attempts": [],
                       "content": f"NOT RUN: the agent was stopped ({trace['stop']})."}
            elif _targets(c["args"], denied):   # the server said 403 for this document: do not ask again
                d = _targets(c["args"], denied)
                rec = {"name": c["name"], "raw_args": c["args"], "args": None, "status": "forbidden", "result": None,
                       "error": f"not sent, denied earlier: 403 {d['group']!r} document {d['doc_id']}", "ms": 0,
                       "attempts": [], "denied": d, "via": "blocked by the agent",
                       "content": f"ACCESS DENIED (403, earlier in this conversation): document '{d['title']}' "
                                  f"[{d['doc_id']}] belongs to group '{d['group']}'. It was not requested again. Do "
                                  "not try to get it another way; tell the user it is restricted."}
            elif c["name"] in broken:      # circuit breaker: do not hammer a service that is down
                rec = {"name": c["name"], "raw_args": c["args"], "args": None, "status": "unavailable", "result": None,
                       "error": f"not called, failed earlier: {broken[c['name']]}", "ms": 0, "attempts": [],
                       "content": f"ERROR: {c['name']} is still unavailable ({broken[c['name']]}); it was not called "
                                  "again. Tell the user this service is not available right now; do not answer from "
                                  "memory."}
            else:
                calls_made[key] += 1
                rec = yield _Blocking(partial(_staged, partial(
                    execute, c["name"], c["args"], timeout=tool_timeout,
                    deadline=time.time() + limits["max_seconds"] - elapsed, injector=injector, guard=guard,
                    available=set(names), remote=remote)), c["name"], c["args"])
                trace["human_wait_s"] += rec.get("human_wait_s", 0.0)
                if rec["status"] in ("unavailable", "schema_error"):
                    broken[c["name"]] = rec["error"]
                if rec["status"] == "forbidden" and (rec.get("denied") or {}).get("doc_id"):
                    denied[rec["denied"]["doc_id"]] = rec["denied"]
            rec.update(step=step["step"], id=c["id"])
            trace["usd"] = cost.usd      # the tools cost money too (rerank)
            trace["tool_calls"].append(rec)
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": rec["content"]})
            log.debug("step %d: %s(%s) -> %s", step["step"], c["name"], c["args"], rec["status"])
        if on_step:
            on_step(step, trace)

    if trace["stop"] != "answer" and not trace["stop"].startswith("answer:"):
        yield from wrap_up(trace, messages, specs, model, cost, elapsed_now())

    trace["seconds"] = round(time.time() - t0, 1)
    trace["timing"] = timing(trace, cost)
    trace["usd_by_model"] = {m: round(v, 6) for m, v in cost.costs.items()}
    cited, invented = citations(trace["answer"], trace)
    trace.update(cited=cited, invented_citations=invented, sources=sources_of(trace, cited),
                 broken_tools=sorted(broken), denied=list(denied.values()))
    ok_tools = {c["name"] for c in trace["tool_calls"] if c["status"] == "ok"}
    failed = set(broken) | {c["name"] for c in trace["tool_calls"] if c["status"] == "error"} - ok_tools
    if trace["status"] is None:
        if trace["stop"].startswith("answer: truncated"):
            trace["status"] = "partial"
        elif failed:   # a tool was down or only raised errors: no source at all, or only part of the answer (P25)                            # a tool was down: no source at all, or only part of the answer
            trace["status"] = "partial" if cited else "unavailable"
        elif denied and not set(cited) - set(denied):   # the answer was in a document this user may not read
            trace["status"] = "forbidden"
        else:
            trace["status"] = "idk" if (trace["answer"] or "").lstrip().startswith(IDK) else "answered"
    if memory is not None:                       # remember this turn; may summarise old ones (an extra LLM call)
        usd = memory.usd
        trace["memory"]["events"] = yield _Blocking(
            partial(memory.add, question, trace["answer"], actions_of(trace), trace["sources"]), "memory")
        trace["memory"]["usd"] = round(memory.usd - usd, 6)
        trace["usd"] += memory.usd - usd
    return trace


def wrap_up(trace: dict, messages: list, specs: list, model: str, cost: openrouter.Ledger, elapsed: float):
    """A limit stopped the run: one model call WITHOUT tools turns what was found into a partial answer.
    A generator, like _turn (its model call is yielded).

    Its cost comes on top of the budget (at most WRAPUP_MAX_TOKENS output tokens). After a time limit or a
    model error there is no time or no model to ask, so the partial result is the list of sources found.
    """
    trace["status"] = "partial"
    stop = trace["stop"]
    if not (stop.startswith("max_seconds") or stop.startswith("model_error")):
        messages.append({"role": "user", "content":
                         f"STOP: the agent's limit was reached ({stop}). Do not call any more tools. Answer now "
                         "from the tool results above only, in at most 200 words: the most relevant findings with "
                         "citations, then one sentence on what you could not check."})
        w0 = time.time()
        try:
            msg, usage = yield _Chat(dict(messages=messages, model=model, tools=specs, tool_choice="none",
                                          temperature=0, max_tokens=WRAPUP_MAX_TOKENS, reasoning={"enabled": False},
                                          timeout=WRAPUP_TIMEOUT, retries=1), None,
                                     Injector(trace.get("faults") or "").model)
            messages.append(msg)
            trace["wrapup"] = {"tokens_in": usage.get("prompt_tokens", 0), "tokens_out": usage.get("completion_tokens", 0),
                               "ms": round((time.time() - w0) * 1000)}
            trace["tokens_in"] += trace["wrapup"]["tokens_in"]
            trace["tokens_out"] += trace["wrapup"]["tokens_out"]
            if usage.get("fallback_from"):
                trace["wrapup"]["model"] = usage["model"]
                trace["fallbacks"].append({"step": None, "model": usage["model"], "why": usage["fallback_from"]})
            trace["usd"] = cost.usd
            trace["usd_llm"] = llm_usd(trace, cost)
            if msg["content"].strip():
                trace["answer"] = msg["content"].strip()
                if usage.get("finish_reason") == "length":
                    trace["answer"] += " [answer truncated]"
                return
        except Exception as e:  # noqa: BLE001 - fall back to the list below
            trace["wrapup"] = {"error": f"{type(e).__name__}: {e}"}
    hits = sorted({h["source_id"]: h for c in trace["tool_calls"] if c["name"] == "search_documents" and c["result"]
                   for h in c["result"]["results"]}.values(), key=lambda h: -h["score"])
    found = [h for h in hits if h["score"] >= tools.LOW_SCORE]
    lines = [f"I could not finish: {stop}."]
    if found:
        lines.append("Passages found before the stop (best first), not yet checked against the question:")
        lines += [f"- {s['title']}" + (f", {s['section']}" if s["section"] else "") + f" [{s['source_id']}]" for s in found[:8]]
    trace["answer"] = "\n".join(lines)


# ---------------------------------------------------------------- traces and output

def save_trace(trace: dict) -> Path:
    TRACES.mkdir(exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", trace["question"].lower())[:40].strip("-")
    tid = f"-{trace['trace_id']}" if trace.get("trace_id") else ""   # unique, and findable from an API response
    path = TRACES / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}{tid}.json"
    path.write_text(json.dumps(trace, indent=1, ensure_ascii=False, default=str))
    return path


def show_step(step: dict, trace: dict) -> None:
    for rec in (r for r in trace["tool_calls"] if r["step"] == step["step"]):
        res = rec["result"] or {}
        if rec["status"] == "ok" and rec["name"] == "search_documents":
            hits = res["results"]
            summary = f"{len(hits)} results" + (f", top {hits[0]['score']:.2f} {hits[0]['source_id']}" if hits else "") + \
                      (" | note: low score" if res.get("note") else "")
        elif rec["status"] == "ok" and rec["name"] == "list_documents":
            summary = f"{len(res['documents'])} of {res['total']} documents"
        elif rec["status"] == "ok" and rec["name"] == "report_issue":
            summary = f"{res['status']} {res['ticket_id']}"
        else:
            summary = rec["error"] or ""
        if rec.get("attempts"):
            summary += " | tries: " + "; ".join(f"#{a['attempt']} {a['error']}" + (f", wait {a['wait_s']} s" if "wait_s" in a else "")
                                                for a in rec["attempts"])
        via = " [mcp]" if rec.get("via") == "mcp" else ""
        print(f"  step {step['step']}: {rec['name']}{via}({rec['raw_args']}) -> {rec['status']}: {summary} ({rec['ms']} ms)",
              file=sys.stderr)


def render(trace: dict) -> str:
    out = ["", trace["answer"] or "(no answer)", ""]
    if trace["sources"]:
        out.append("Sources:")
        out += [f"  [{s['source_id']}] {s['title']}" + (f", {s['section'].split(' > ')[-1]}" if s["section"] else "")
                + (f", p.{s['page']}" if s["page"] else "") + (f" ({s['date']})" if s["date"] else "")
                + (f"\n      {s['url']}" if s["url"] else f"  - RESTRICTED to group '{s.get('restricted')}', not shown")
                for s in trace["sources"]]
    if trace["invented_citations"]:
        out.append(f"\nWARNING, cited ids that no tool returned: {trace['invented_citations']}")
    tools_used = ", ".join(f"{n} x{k}" for n, k in Counter(c["name"] for c in trace["tool_calls"]).items()) or "none"
    out.append(f"\n[{trace['status']}] stop: {trace['stop']} | {len(trace['steps'])} model calls | tools: {tools_used} | "
               f"{trace['tokens_in'] + trace['tokens_out']} tokens | ${trace['usd']:.4f} "
               f"(LLM ${trace['usd_llm']:.4f}) | {trace['seconds']} s"
               + (f"\n{timing_line(trace)}" if trace.get("timing") else "")
               + "".join(f"\nFALLBACK: {'step ' + str(f['step']) if f['step'] else 'wrap-up'} answered by {f['model']}"
                         f" ({f['why']})" for f in trace.get("fallbacks") or [])
               + "".join(f"\nmemory: {ev['turns']} old turn(s) summarised (${ev['usd']:.4f})"
                         for ev in (trace.get("memory") or {}).get("events") or [] if ev["event"] == "summarised")
               + (f"\nfaults injected: {trace['faults']} | broken tools: {', '.join(trace['broken_tools']) or 'none'}"
                  if trace.get("faults") or trace.get("broken_tools") else "")
               + "".join(f"\nconfirmation: {c['tool']} -> {'APPROVED' if c['approved'] else 'DECLINED'} by the person"
                         f" (idempotency key {c['idempotency_key']})" for c in trace.get("confirmations", []))
               + (f"\ntools via MCP: server {trace['mcp']['name']} {trace['mcp']['version']}, role {trace['mcp']['role']}"
                  if trace.get("mcp") else "")
               + "".join(f"\nACCESS DENIED (403): {d['doc_id']} belongs to group '{d['group']}', role '{d['role']}'"
                         f" ({d['how']})" for d in trace.get("denied") or []))
    return "\n".join(out)


def _clip(text: str, n: int | None) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if n is None or len(text) <= n else text[:n] + " ..."


def _tool_result_lines(rec: dict, text_chars: int | None) -> list[str]:
    out = []
    for a in rec.get("attempts", []):
        out.append(f"try #{a['attempt']} failed: {a['error']}" + (f" -> wait {a['wait_s']} s" if "wait_s" in a else ""))
    res = rec.get("result")
    if rec["status"] == "forbidden":
        d = rec.get("denied") or {}
        out.append(f"FORBIDDEN (403): document {d.get('doc_id')} ('{d.get('title')}') is in group '{d.get('group')}'; "
                   f"client role '{d.get('role')}'; {d.get('how') or rec.get('error')}"
                   + (" - not sent: denied earlier in this run" if rec.get("via") == "blocked by the agent" else ""))
        out.append(f"the LLM is told: {_clip(rec['content'], None)}")
        return out
    if rec["status"] != "ok" or res is None:
        out.append(f"{rec['status'].upper()}: {rec.get('error') or ''}")
        out.append(f"the LLM is told: {_clip(rec['content'], 300)}")
        return out
    if rec["name"] == "search_documents":
        out.append(f"{len(res['results'])} passages" + (f"   NOTE: {res['note']}" if res.get("note") else ""))
        for i, h in enumerate(res["results"], 1):
            where = h["title"] + (f" > {h['section']}" if h["section"] else "") + (f", p.{h['page']}" if h["page"] else "")
            out.append(f"{i}. score {h['score']:.2f}  [{h['source_id']}]  {where}  ({h['date']}"
                       + ("" if h["is_current"] else ", SUPERSEDED") + ")")
            out.append(f"   {_clip(h['text'], text_chars)}")
    elif rec["name"] == "report_issue":
        out.append(f"{res['status'].upper()}: ticket {res['ticket_id']} ({res['category']}, {res['location']}), "
                   f"created {res['created_at']}, idempotency key {res['idempotency_key']}")
    elif rec["name"] == "list_documents":
        out.append(f"{len(res['documents'])} of {res['total']} documents (offset {res['offset']})")
        for d in res["documents"]:
            out.append(f"- [{d['doc_id']}] {d['title']} ({d['doc_type']}, {d['date']}"
                       + (f", v{d['version']}" if d["version"] else "")
                       + (", current" if d["is_current"] else f", SUPERSEDED by {d['superseded_by']}") + ")")
    else:
        out.append(_clip(rec["content"], 400))
    return out


def memory_lines(mem: dict) -> list[str]:
    out = [f"     memory: {mem['turns_kept']} earlier turn(s) word for word ({mem['turn_tokens']} of {mem['budget']} tokens)"
           + (f", summary {mem['summary_tokens']} tokens" if mem.get("summary") else ", no summary")
           + (f", {len(mem['prefs'])} pinned preference(s)" if mem.get("prefs") else "")]
    out += [f"       preference: {p}" for p in mem.get("prefs") or []]
    if mem.get("summary"):
        out += ["       summary: " + line for line in mem["summary"].splitlines()]
    for ev in mem.get("events") or []:
        if ev["event"] == "summarised":
            out.append(f"     after this turn: {ev['turns']} old turn(s) ({ev['tokens_removed']} tokens) summarised and "
                       f"deleted; summary {ev['summary_tokens_before']} -> {ev['summary_tokens']} tokens, ${ev['usd']:.4f}")
        else:
            out.append(f"     after this turn: {ev}")
    return out


def render_trace(trace: dict, text_chars: int | None = 240) -> str:
    """The whole run as a readable conversation: what the LLM was given, what it asked for, what came back."""
    recs = {r["id"]: r for r in trace["tool_calls"] if r.get("id")}
    steps = iter(trace["steps"])
    bar = "-" * 100
    mcp = trace.get("mcp")
    out = [bar, f"RUN  prompt {trace['prompt']} | tools {trace['tools_version']} | {trace['model']}"
           + (f" | trace {trace['trace_id']}" if trace.get("trace_id") else "")
           + (f" | faults {trace['faults']}" if trace.get("faults") else ""),
           *([f"     tools via MCP: server {mcp['name']} {mcp['version']} over stdio, client role '{mcp['role']}' "
              "(search_documents, list_documents remote; report_issue local)"] if mcp else []),
           "     limits " + ", ".join(f"{k}={v}" for k, v in trace["limits"].items()),
           *(memory_lines(trace["memory"]) if trace.get("memory") else []), bar]
    for m in trace["messages"]:
        role = m["role"]
        if role == "system":
            out.append(f"SYSTEM PROMPT ({len(m['content'])} chars, prompts/{trace['prompt']}.md) - not shown")
        elif role == "user" and m["content"].startswith("STOP:"):
            out += ["", f"AGENT CODE -> LLM (limit reached, no tools allowed): {_clip(m['content'], 300)}"]
        elif role == "user":
            out += ["", f"USER: {m['content']}"]
        elif role == "assistant":
            st = next(steps, None)
            ftm = f", first token {st['first_token_ms']} ms" if st and st.get("first_token_ms") is not None else ""
            fb = f", BACKUP MODEL {st['model']} (main failed: {st['fallback_from']})" if st and st.get("fallback_from") else ""
            head = (f"LLM step {st['step']}  ({st['tokens_in']} in / {st['tokens_out']} out tokens, {st['ms']} ms{ftm}, "
                    f"finish: {st['finish_reason']}{fb})" if st else "LLM wrap-up (after the stop)")
            out += ["", bar, head]
            if m.get("content"):
                out += ["  says:", *("    " + line for line in m["content"].strip().splitlines())]
            for c in m.get("tool_calls", []):
                out.append(f"  asks for: {c['function']['name']}({c['function']['arguments']})")
            if not m.get("tool_calls") and st:
                out.append("  (no tool calls: this is the final answer)")
        elif role == "tool":
            rec = recs.get(m["tool_call_id"], {})
            via = {"mcp": " via MCP", "blocked by the agent": " (not sent)"}.get(rec.get("via"), "")
            out += ["", f"  TOOL {rec.get('name', '?')}{via} -> {rec.get('status', '?')} ({rec.get('ms', 0)} ms"
                    + stage_text(rec.get("stages_ms")) + ")"]
            out += ["    " + line for line in _tool_result_lines(rec, text_chars)] if rec else ["    " + _clip(m["content"], 300)]
    out += ["", bar, f"STOP: {trace['stop']}  |  status: {trace['status']}  (where the time went: the summary below)", bar]
    return "\n".join(out)


def stage_text(stages: dict | None) -> str:
    """ ": embed 310, bm25 40, vector 12, rerank 2900" for a tool call that searched; "" otherwise."""
    return ": " + ", ".join(f"{k} {v}" for k, v in stages.items()) if stages else ""


def timing_line(trace: dict) -> str:
    t = trace["timing"]
    stages = {k[:-3]: v for k, v in t.items() if k.endswith("_ms") and k not in ("llm_ms", "tools_ms", "first_token_ms")}
    first = [ms for ms in t.get("first_token_ms") or [] if ms is not None]
    ttft = f" | time to first token sent {trace['ttft_ms']} ms" if trace.get("ttft_ms") is not None else ""
    money = ", ".join(f"{m.split('/')[-1]} ${v:.4f}" for m, v in (trace.get("usd_by_model") or {}).items())
    return (f"TIME {trace['seconds']} s: model {t['llm_ms']} ms, tools {t['tools_ms']} ms"
            + (f" (search stages: {stage_text(stages)[2:]})" if stages else "")
            + (f" | model first token {', '.join(map(str, first))} ms" if first else "") + ttft
            + (f"\nCOST {money}" if money else ""))


def ask_person(name: str, args: dict, key: str | None) -> bool:
    """The human in the loop: shows exactly what will be sent and waits for y/N. Non-interactive = no."""
    print(f"\n  >>> The agent wants to run {name} (this changes something outside the chat):", file=sys.stderr)
    for k, v in args.items():
        print(f"        {k}: {v}", file=sys.stderr)
    if not sys.stdin.isatty():
        print("  >>> no terminal to ask a person: NOT confirmed", file=sys.stderr)
        return False
    return input("  >>> Send it? [y/N] ").strip().lower() in ("y", "yes")


def scripted(answer: bool):
    def confirm(name: str, args: dict, key: str | None) -> bool:
        print(f"\n  >>> {name}({json.dumps(args)}) -> confirmation scripted by --confirm: "
              f"{'yes' if answer else 'no'}", file=sys.stderr)
        return answer
    return confirm


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("question", nargs="?")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--tools", default=DEFAULT_TOOLS, help="tool descriptions version: prompts/tools_<v>.json")
    ap.add_argument("--model", default=DEFAULT_LLM)
    for k, v in LIMITS.items():
        ap.add_argument(f"--{k.replace('_', '-')}", type=type(v), default=v)
    ap.add_argument("--tool-timeout", type=float, default=TOOL_TIMEOUT, help="seconds per tool call attempt")
    ap.add_argument("--faults", default=None, help="inject tool faults, e.g. 503, search_documents:429x1, "
                                                   "timeout, schema (see faults.py); default: $FAULTS")
    ap.add_argument("--confirm", choices=("ask", "yes", "no"), default="ask",
                    help="side effects: ask a person in the terminal (default), or a scripted yes/no for tests")
    ap.add_argument("--read-only", action="store_true", help="do not offer side-effect tools at all")
    ap.add_argument("--tools-via", choices=TOOLS_VIA, default="local",
                    help="local: tools.py in this process; mcp: search/list on mcp_server.py over stdio")
    ap.add_argument("--role", default=None, help="with --tools-via mcp: the client's role, public (default) or "
                                                 "staff; sets WILTON_MCP_ROLE for the server")
    ap.add_argument("--chat", action="store_true", help="a dialogue: keep asking for the next message "
                    "(/good or /bad [comment] rates the last answer; /memory shows what is remembered, "
                    "/forget [prefs|dialogue] clears it)")
    ap.add_argument("--memory-tokens", type=int, default=None, help="token budget of the turns kept word for word "
                    "in --chat (default memory.MAX_TOKENS); older turns are summarised")
    ap.add_argument("--json", action="store_true", help="print the whole trace")
    ap.add_argument("--trace", action="store_true", help="print the whole run step by step: LLM text, tool calls, "
                                                         "arguments, returned passages, retries, stop reason")
    ap.add_argument("--full", action="store_true", help="with --trace/--replay: full passage text, not 240 chars")
    ap.add_argument("--replay", metavar="TRACE_JSON", help="print a saved trace (traces/*.json) like --trace; "
                                                           "no API calls")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    chars = None if args.full else 240

    if args.replay:
        trace = json.loads(Path(args.replay).read_text())
        print(render_trace(trace, chars))
        print(render(trace))
        return 0
    if not args.question and not args.chat:
        ap.error("give a question, --chat, or --replay a saved trace")

    if args.tools_via == "mcp":
        import mcp_client
        mcp_client.shared(args.role)     # start the server and list its tools before the clock starts
    else:
        tools.warm_up()        # load the index before the clock starts
    limits = {k: getattr(args, k) for k in LIMITS}
    confirm = ask_person if args.confirm == "ask" else scripted(args.confirm == "yes")
    from memory import MAX_TOKENS, SessionMemory
    mem = SessionMemory(max_tokens=args.memory_tokens or MAX_TOKENS) if args.chat else None
    last = None                          # the last trace, for /good and /bad
    question = args.question
    while True:
        if question is None:
            try:
                question = input("\nyou> ").strip()
            except EOFError:
                break
            if not question or question.lower() in ("exit", "quit", "q"):
                break
            if question.startswith("/memory"):
                print("\n".join(memory_lines(mem.state())))
                question = None
                continue
            if question.startswith(("/good", "/bad")):
                import feedback
                rating, _, comment = question[1:].partition(" ")
                if last is None:
                    print("There is no answer to rate yet.")
                else:
                    res = feedback.apply(rating, comment.strip(), last, memory=mem)
                    print(feedback.describe(res) + (f"  [{res['kind']}, ${res['usd']:.4f}]" if comment else ""))
                question = None
                continue
            if question.startswith("/forget"):
                what = (question.split() + ["all"])[1]
                print(mem.forget(what if what in ("prefs", "dialogue") else "all"))
                question = None
                continue
        trace = run_agent(question, args.prompt, args.tools, args.model, limits, on_step=show_step,
                          faults=args.faults, tool_timeout=args.tool_timeout, confirm=confirm,
                          read_only=args.read_only, tools_via=args.tools_via, role=args.role, memory=mem)
        path = save_trace(trace)
        trace["trace_file"], last = str(path.relative_to(ROOT)), trace
        if args.trace:
            print(render_trace(trace, chars))
        print(json.dumps(trace, indent=1, ensure_ascii=False, default=str) if args.json else render(trace))
        print(f"\ntrace: {path.relative_to(ROOT)}", file=sys.stderr)
        if not args.chat:
            break
        question = None                       # the memory carries the dialogue to the next turn
    return 0


if __name__ == "__main__":
    sys.exit(main())
