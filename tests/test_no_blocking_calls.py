"""1a: no blocking call inside `async def` (the assignment's "sync client in async def" mistake).

Reads the source: every coroutine in the API, the async client and the async agent driver is searched for calls
that block the event loop. A function passed to asyncio.to_thread is not a call here (it runs in a worker thread),
and the bodies of nested sync functions and lambdas are skipped for the same reason.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted((ROOT / "api").glob("*.py")) + [ROOT / "openrouter.py", ROOT / "agent.py", ROOT / "observability.py"]

BLOCKING = {
    "time.sleep", "requests.get", "requests.post", "requests.request", "urllib.request.urlopen",
    "httpx.Client", "httpx.get", "httpx.post", "httpx.request",
    "openrouter.chat_message", "openrouter.chat", "openrouter.embed", "openrouter.rerank", "openrouter._post",
    "openrouter._get", "agent.run_agent", "agent.execute", "agent.save_trace", "agent.wrap_up",
    "tools.warm_up", "tools.run", "tools.call", "tools.search_documents", "execute", "run_agent", "save_trace",
    "open", "input", "subprocess.run", "chat_with_fallback", "agent.chat_with_fallback",
}
# methods that block whatever object they are called on: file I/O, and the Langfuse calls that do HTTP
BLOCKING_METHODS = {"read_text", "read_bytes", "write_text", "write_bytes", "get_trace_url", "auth_check"}


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{dotted(node.value)}.{node.attr}"
    return ""


def calls_in(fn: ast.AsyncFunctionDef):
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.Lambda, ast.AsyncFunctionDef)):
            continue                      # runs elsewhere (a thread, a callback) or is checked on its own
        if isinstance(node, ast.Call):
            yield node
        stack.extend(ast.iter_child_nodes(node))


def blocking_calls() -> list[str]:
    found = []
    for path in FILES:
        tree = ast.parse(path.read_text())
        for fn in (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)):
            for call in calls_in(fn):
                name = dotted(call.func)
                if name in BLOCKING or name.rsplit(".", 1)[-1] in BLOCKING_METHODS:
                    found.append(f"{path.name}:{call.lineno} {fn.name}() calls {name}")
    return found


def test_no_blocking_call_in_any_coroutine():
    assert blocking_calls() == []


def test_the_check_finds_a_blocking_call():
    """The check itself must fail on bad code."""
    bad = ast.parse("async def handler():\n    import time\n    time.sleep(1)\n    x = openrouter.chat_message([], 'm')\n"
                    "    await asyncio.to_thread(openrouter.embed, ['a'], 'm')\n")
    names = [dotted(c.func) for c in calls_in(bad.body[0])]
    assert "time.sleep" in names and "openrouter.chat_message" in names
    assert "openrouter.embed" not in names          # passed to to_thread, not called on the loop
