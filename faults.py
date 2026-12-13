"""Fault injection: make tools fail on purpose, to test how the agent handles a broken service.

Switched on by the FAULTS environment variable (or agent.py --faults). Off when it is empty.

    FAULTS=503                       every tool call answers HTTP 503
    FAULTS=search_documents:429      only search_documents answers 429 (with Retry-After: 1)
    FAULTS=timeout                   the tool hangs (sleeps 60 s); the agent's tool timeout must catch it
    FAULTS=schema                    the tool works, but its response format changed (a field renamed / gone)
    FAULTS=report_issue:dropx1       the request arrives and the tool runs, but the connection drops before the
                                     answer comes back: the caller does not know it worked (idempotency test)
    FAULTS=503x1                     only the first call fails, the next ones work (tests the retry)
    FAULTS=search_documents:503x2,list_documents:schema     several faults, comma separated

Each item is [tool:]kind[xN]: kind is timeout, 429, 503, schema, drop or empty; xN = only the first N calls fail.
The counters are per Injector, and the agent makes a new Injector for every question.

The wrapper replaces what the tool returns. It does not change the tool, the executor or the agent: they
must cope with the fault the same way they would with a real broken service.
"""

from __future__ import annotations

import copy
import os
import re
import time
from dataclasses import dataclass

KINDS = ("timeout", "429", "503", "schema", "drop", "empty")
HANG_SECONDS = 60          # a "timeout" fault sleeps this long; the agent gives up much earlier


class ToolHTTPError(Exception):
    """What a remote tool's client raises on an HTTP error (simulated here)."""

    def __init__(self, status: int, retry_after: float | None = None):
        self.status, self.retry_after = status, retry_after
        super().__init__(f"HTTP {status}" + (" Too Many Requests" if status == 429 else
                                             " Service Unavailable" if status == 503 else ""))


@dataclass
class Fault:
    kind: str
    tool: str | None = None    # None = every tool
    times: int | None = None   # None = every call
    used: int = 0

    def applies(self, tool: str) -> bool:
        return (self.tool in (None, tool)) and (self.times is None or self.used < self.times)


ITEM = re.compile(r"^(?:(?P<tool>[a-z_]+):)?(?P<kind>timeout|429|503|schema|drop|empty)(?:x(?P<times>\d+))?$")


def parse(spec: str | None) -> list[Fault]:
    faults = []
    for item in filter(None, (x.strip() for x in (spec or "").split(","))):
        m = ITEM.match(item)
        if not m:
            raise ValueError(f"bad fault {item!r}: expected [tool:]kind[xN], kind one of {', '.join(KINDS)}")
        faults.append(Fault(m["kind"], m["tool"], int(m["times"]) if m["times"] else None))
    return faults


def empty_result(tool: str, result: dict) -> dict:
    """The same response format with no hits, as if the query matched nothing (step 3: search again)."""
    if tool == "search_documents":
        return {**result, "results": [], "note": "No passages matched this query."}
    if tool == "list_documents":
        return {**result, "total": 0, "documents": []}
    return result


def break_schema(tool: str, result: dict) -> dict:
    """The response format changed: the field the model needs is renamed or gone."""
    r = copy.deepcopy(result)
    if tool == "search_documents":
        for hit in r.get("results", []):       # the passage text moved to a new field name
            hit["content"] = hit.pop("text", None)
    elif tool == "list_documents":
        r.pop("total", None)                    # a field disappeared
    elif r:
        k = next(iter(r))
        r[f"{k}_v2"] = r.pop(k)
    return r


class Injector:
    def __init__(self, spec: str | None = None):
        self.faults = parse(os.environ.get("FAULTS", "") if spec is None else spec)

    def __bool__(self) -> bool:
        return bool(self.faults)

    def describe(self) -> str:
        return ",".join(f"{f.tool + ':' if f.tool else ''}{f.kind}{'x' + str(f.times) if f.times else ''}"
                        for f in self.faults)

    def wrap(self, tool: str, fn):
        """fn(args) -> dict, with the first matching fault applied to this call (if any)."""
        def wrapped(args):
            fault = next((f for f in self.faults if f.applies(tool)), None)
            if fault is None:
                return fn(args)
            fault.used += 1
            if fault.kind == "timeout":
                time.sleep(HANG_SECONDS)
                return fn(args)
            if fault.kind == "drop":
                fn(args)                       # the server did the work ...
                raise ConnectionResetError("connection dropped before the response arrived")   # ... the answer is lost
            if fault.kind == "empty":           # a valid answer with nothing in it: the agent should try again
                return empty_result(tool, fn(args))
            if fault.kind in ("429", "503"):
                raise ToolHTTPError(int(fault.kind), retry_after=1.0 if fault.kind == "429" else None)
            return break_schema(tool, fn(args))
        return wrapped
