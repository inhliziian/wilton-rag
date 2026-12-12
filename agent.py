"""Agent: the LLM decides which tools to call; this code runs them, enforces the limits and keeps a trace.

Usage:
    python agent.py "How long are CCTV recordings kept?"
    python agent.py "Is the 2022 cemetery policy still in force?" --json
    python agent.py "Check every policy for rules about dogs" --max-usd 0.01     # stops at the budget
    python agent.py "..." --max-steps 3 --max-seconds 30 -v

The loop:
    messages = [system, question]
    repeat:  check limits -> LLM(messages, tool specs) -> no tool calls? that is the answer
             else run every tool call (validated, with a timeout) and append the results to messages
    stopped by a limit? one last LLM call without tools writes a partial answer from what was found

Limits (LIMITS, per question): model calls, tokens, USD (LLM + rerank + embeddings), wall time; a timeout
per tool call; the same tool with the same arguments at most max_repeats times. The reason the run stopped
is in trace["stop"]. Every run is written to traces/ (not in git: tool results contain document text).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx
from pydantic import ValidationError

import openrouter
import tools
from rag import ENC, load_prompt

ROOT = Path(__file__).parent
TRACES = ROOT / "traces"

DEFAULT_PROMPT = "agent_v1"
DEFAULT_TOOLS = "v1"
DEFAULT_LLM = "anthropic/claude-haiku-5.5"
LIMITS = {
    "max_steps": 8,          # model calls per question (the wrap-up call after a stop is not counted)
    "max_tokens": 60_000,    # input + output tokens of all model calls
    "max_usd": 0.03,         # everything the question costs: LLM, rerank, embeddings
    "max_seconds": 90,       # wall time for the whole question
    "max_repeats": 2,        # the same tool with the same arguments
}
TOOL_TIMEOUT = 20            # seconds for one tool call
STEP_MAX_TOKENS = 800        # output tokens per model call
WRAPUP_MAX_TOKENS = 900
WRAPUP_TIMEOUT = 20
IDK = "I don't know"

log = logging.getLogger("agent")


# ---------------------------------------------------------------- tool execution

def call_with_timeout(fn, timeout: float):
    """Run fn() in a thread; TimeoutError after `timeout` s. (Python cannot kill the thread: it finishes
    in the background and its result is dropped.)"""
    box: dict = {}

    def target():
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001 - handed to the caller
            box["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"no result after {timeout:.1f} s")
    if "error" in box:
        raise box["error"]
    return box["result"]


def _short_errors(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(x) for x in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors())


def execute(name: str, raw_args: str, timeout: float = TOOL_TIMEOUT) -> dict:
    """Run one tool call. Never raises: every problem becomes a status and a text the model can act on.

    status: ok | unknown_tool | invalid_args | timeout | error | schema_error
    """
    t0 = time.perf_counter()
    rec = {"name": name, "raw_args": raw_args, "args": None, "status": "ok", "result": None, "error": None}

    def done(status: str, text: str, error: str | None = None) -> dict:
        rec.update(status=status, content=text, error=error, ms=round((time.perf_counter() - t0) * 1000))
        return rec

    tool = tools.TOOLS.get(name)
    if tool is None:
        return done("unknown_tool", f"ERROR: there is no tool {name!r}. Available tools: {', '.join(tools.TOOLS)}.",
                    f"unknown tool {name}")
    try:
        rec["args"] = json.loads(raw_args or "{}")
        args = tool.args.model_validate(rec["args"])
    except json.JSONDecodeError as e:
        return done("invalid_args", f"ERROR: the arguments are not valid JSON ({e.msg}). Call {name} again with a "
                                    "JSON object.", str(e))
    except ValidationError as e:
        msg = _short_errors(e)
        return done("invalid_args", f"ERROR: invalid arguments for {name}: {msg}. Fix them and call again.", msg)

    try:
        raw = call_with_timeout(lambda: tool.fn(args), timeout)
    except TimeoutError as e:
        return done("timeout", f"ERROR: {name} did not answer in time ({e}).", str(e))
    except Exception as e:  # noqa: BLE001 - a broken tool must not break the agent
        return done("error", f"ERROR: {name} failed: {type(e).__name__}: {e}", f"{type(e).__name__}: {e}")

    try:
        result = tool.out.model_validate(raw).model_dump()
    except ValidationError as e:
        msg = _short_errors(e)
        return done("schema_error", f"ERROR: {name} returned data in an unexpected format, so it cannot be used "
                                    "(a fault in the tool, not in your arguments).", f"response schema: {msg}")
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


def returned_sources(trace: dict) -> dict[str, dict]:
    """Every id a tool returned -> its metadata: search hits by source_id, documents by doc_id."""
    out = {}
    for c in trace["tool_calls"]:
        if not c["result"]:
            continue
        if c["name"] == "search_documents":
            for h in c["result"]["results"]:
                out[h["source_id"]] = {k: h[k] for k in ("source_id", "title", "section", "page", "date", "url")}
        elif c["name"] == "list_documents":
            for d in c["result"]["documents"]:
                out.setdefault(d["doc_id"], {"source_id": d["doc_id"], "title": d["title"], "section": None,
                                             "page": None, "date": d["date"], "url": d["url"]})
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

def run_agent(question: str, prompt: str = DEFAULT_PROMPT, tools_version: str = DEFAULT_TOOLS,
              model: str = DEFAULT_LLM, limits: dict | None = None, on_step=None) -> dict:
    limits = {**LIMITS, **(limits or {})}
    system, user = load_prompt(prompt)
    specs = tools.tool_specs(tools.load_descriptions(tools_version))
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user.replace("{question}", question)}]
    trace = {"question": question, "answer": None, "status": None, "stop": None, "prompt": prompt,
             "tools_version": tools_version, "model": model, "limits": limits, "steps": [], "tool_calls": [],
             "tokens_in": 0, "tokens_out": 0, "usd": 0.0, "usd_llm": 0.0, "seconds": 0.0, "messages": messages}
    t0, usd0, llm0 = time.time(), sum(openrouter.COSTS.values()), openrouter.COSTS[model]
    calls_made: Counter = Counter()

    def account(usage: dict, step: dict):
        step.update(tokens_in=usage.get("prompt_tokens", 0), tokens_out=usage.get("completion_tokens", 0),
                    finish_reason=usage.get("finish_reason"))
        trace["tokens_in"] += step["tokens_in"]
        trace["tokens_out"] += step["tokens_out"]
        trace["usd"] = sum(openrouter.COSTS.values()) - usd0
        trace["usd_llm"] = openrouter.COSTS[model] - llm0

    while trace["stop"] is None:
        elapsed = time.time() - t0
        reason = check_limits(trace, limits, elapsed, estimate_tokens(messages, specs))
        if reason:
            trace["stop"] = reason
            break
        step = {"step": len(trace["steps"]) + 1}
        m0 = time.time()
        try:
            msg, usage = openrouter.chat_message(
                messages, model, tools=specs, temperature=0, max_tokens=STEP_MAX_TOKENS,
                reasoning={"enabled": False},        # thinking tokens would eat max_tokens (REPORT.md E4)
                timeout=max(limits["max_seconds"] - elapsed, 1), retries=2)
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
            elapsed = time.time() - t0
            remaining = limits["max_seconds"] - elapsed
            if not trace["stop"]:
                trace["stop"] = tool_limits(trace, limits, elapsed)
            if not trace["stop"] and calls_made[key] >= limits["max_repeats"]:
                trace["stop"] = f"max_repeats: {c['name']} with the same arguments asked a {calls_made[key] + 1}th time"
            if trace["stop"]:
                rec = {"name": c["name"], "raw_args": c["args"], "args": None, "status": "not_run", "result": None,
                       "error": trace["stop"], "ms": 0, "content": f"NOT RUN: the agent was stopped ({trace['stop']})."}
            else:
                calls_made[key] += 1
                rec = execute(c["name"], c["args"], timeout=min(TOOL_TIMEOUT, remaining))
            rec.update(step=step["step"], id=c["id"])
            trace["usd"] = sum(openrouter.COSTS.values()) - usd0      # the tools cost money too (rerank)
            trace["tool_calls"].append(rec)
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": rec["content"]})
            log.debug("step %d: %s(%s) -> %s", step["step"], c["name"], c["args"], rec["status"])
        if on_step:
            on_step(step, trace)

    if trace["stop"] != "answer" and not trace["stop"].startswith("answer:"):
        wrap_up(trace, messages, specs, model, usd0, llm0, time.time() - t0)

    trace["seconds"] = round(time.time() - t0, 1)
    cited, invented = citations(trace["answer"], trace)
    trace.update(cited=cited, invented_citations=invented, sources=sources_of(trace, cited))
    if trace["status"] is None:
        if trace["stop"].startswith("answer: truncated"):
            trace["status"] = "partial"
        else:
            trace["status"] = "idk" if (trace["answer"] or "").startswith(IDK) else "answered"
    return trace


def wrap_up(trace: dict, messages: list, specs: list, model: str, usd0: float, llm0: float, elapsed: float) -> None:
    """A limit stopped the run: one model call WITHOUT tools turns what was found into a partial answer.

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
        try:
            msg, usage = openrouter.chat_message(messages, model, tools=specs, tool_choice="none", temperature=0,
                                                 max_tokens=WRAPUP_MAX_TOKENS, reasoning={"enabled": False},
                                                 timeout=WRAPUP_TIMEOUT, retries=1)
            messages.append(msg)
            trace["wrapup"] = {"tokens_in": usage.get("prompt_tokens", 0), "tokens_out": usage.get("completion_tokens", 0)}
            trace["tokens_in"] += trace["wrapup"]["tokens_in"]
            trace["tokens_out"] += trace["wrapup"]["tokens_out"]
            trace["usd"] = sum(openrouter.COSTS.values()) - usd0
            trace["usd_llm"] = openrouter.COSTS[model] - llm0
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
    path = TRACES / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}.json"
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
        else:
            summary = rec["error"] or ""
        print(f"  step {step['step']}: {rec['name']}({rec['raw_args']}) -> {rec['status']}: {summary} ({rec['ms']} ms)",
              file=sys.stderr)


def render(trace: dict) -> str:
    out = ["", trace["answer"] or "(no answer)", ""]
    if trace["sources"]:
        out.append("Sources:")
        out += [f"  [{s['source_id']}] {s['title']}" + (f", {s['section'].split(' > ')[-1]}" if s["section"] else "")
                + (f", p.{s['page']}" if s["page"] else "") + (f" ({s['date']})" if s["date"] else "") + f"\n      {s['url']}"
                for s in trace["sources"]]
    if trace["invented_citations"]:
        out.append(f"\nWARNING, cited ids that no tool returned: {trace['invented_citations']}")
    tools_used = ", ".join(f"{n} x{k}" for n, k in Counter(c["name"] for c in trace["tool_calls"]).items()) or "none"
    out.append(f"\n[{trace['status']}] stop: {trace['stop']} | {len(trace['steps'])} model calls | tools: {tools_used} | "
               f"{trace['tokens_in'] + trace['tokens_out']} tokens | ${trace['usd']:.4f} "
               f"(LLM ${trace['usd_llm']:.4f}) | {trace['seconds']} s")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("question")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--tools", default=DEFAULT_TOOLS, help="tool descriptions version: prompts/tools_<v>.json")
    ap.add_argument("--model", default=DEFAULT_LLM)
    for k, v in LIMITS.items():
        ap.add_argument(f"--{k.replace('_', '-')}", type=type(v), default=v)
    ap.add_argument("--json", action="store_true", help="print the whole trace")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    tools.warm_up()            # load the index before the clock starts
    limits = {k: getattr(args, k) for k in LIMITS}
    trace = run_agent(args.question, args.prompt, args.tools, args.model, limits, on_step=show_step)
    path = save_trace(trace)
    print(json.dumps(trace, indent=1, ensure_ascii=False, default=str) if args.json else render(trace))
    print(f"\ntrace: {path.relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
