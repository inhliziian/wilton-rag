"""The agent's MCP client: starts mcp_server.py over stdio and calls its tools from synchronous code.

    from mcp_client import McpTools
    with McpTools(role="public") as m:
        m.specs()                                         # OpenAI-format tool specs, from the server's list_tools
        m.call("list_documents", {"title_contains": "cemetery"})

agent.py is synchronous (threads for timeouts), the MCP SDK is async. One background thread runs an event loop
that owns the connection for its whole life; call() hands a coroutine to that loop and waits for the result.

A call's outcome becomes what agent.execute() already understands:
    ok                     the tool's result (a dict, the structured content)
    403                    ToolDenied     -> status "forbidden", never retried
    400 / 404              ToolRejected   -> status "invalid_args", the server's message goes to the model
    429 / 5xx              ToolHTTPError  -> retried with backoff (search and list are retry-safe)
    connection lost        ConnectionError -> retried
The server reports what a call cost (embeddings, rerank) in the result's _meta; it is added to
openrouter.COSTS under "mcp:<tool>", so the agent's USD limit still counts it.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from pathlib import Path

import openrouter
from faults import ToolHTTPError

ROOT = Path(__file__).parent
SERVER = ROOT / "mcp_server.py"
CONNECT_TIMEOUT = 60            # seconds: start the server process and list its tools


class ToolDenied(ToolHTTPError):
    """403 from the server: the client's role may not read this document."""

    def __init__(self, error: dict):
        self.error = error
        ToolHTTPError.__init__(self, 403)
        self.args = (error.get("message", "ACCESS DENIED (403)"),)

    def __str__(self) -> str:
        return self.error.get("message", "ACCESS DENIED (403)")


class ToolRejected(ToolHTTPError):
    """400/404 from the server: bad arguments, an unknown document or tool."""

    def __init__(self, error: dict):
        self.error = error
        ToolHTTPError.__init__(self, int(error.get("code", 400)))

    def __str__(self) -> str:
        return self.error.get("message", f"HTTP {self.status}")


class McpTools:
    """A live connection to one mcp_server.py process with one role."""

    def __init__(self, role: str | None = None, env: dict | None = None, command: list[str] | None = None):
        self.role = role or os.environ.get("WILTON_MCP_ROLE", "public")
        self._env = {**(env or {}), "WILTON_MCP_ROLE": self.role}
        self._command = command or [sys.executable, str(SERVER)]
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name=f"mcp-{self.role}")
        self._thread.start()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._client = None
        self._stop: asyncio.Event | None = None
        self.tools: list = []
        self.server_info: dict = {}
        self._main = asyncio.run_coroutine_threadsafe(self._run(), self._loop)
        if not self._ready.wait(CONNECT_TIMEOUT):
            self.close()
            raise ConnectionError(f"MCP server did not start within {CONNECT_TIMEOUT} s")
        if self._error:
            self.close()
            raise ConnectionError(f"MCP server failed to start: {self._error}") from self._error
        self.names = [t.name for t in self.tools]

    async def _run(self) -> None:
        """Owns the connection: enter it, signal ready, wait for close() (anyio needs one task to enter and exit)."""
        from mcp import Client, StdioServerParameters
        self._stop = asyncio.Event()
        try:
            params = StdioServerParameters(command=self._command[0], args=self._command[1:], env=self._env,
                                           cwd=str(ROOT))
            async with Client(params) as client:
                self._client = client
                self.tools = (await client.list_tools()).tools
                info = client.server_info
                self.server_info = {"name": info.name if info else None, "version": info.version if info else None,
                                    "role": self.role}
                self._ready.set()
                await self._stop.wait()
        except BaseException as e:  # noqa: BLE001 - reported to the caller of __init__
            self._error = e
        finally:
            self._ready.set()

    def specs(self, names: list[str] | None = None) -> list[dict]:
        """The server's tools in the OpenAI function format the agent sends to the model."""
        return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                  "parameters": t.input_schema}}
                for t in self.tools if names is None or t.name in names]

    def call(self, name: str, arguments: dict) -> dict:
        if self._error or self._client is None:
            raise ConnectionError(f"MCP connection is closed ({self._error})")
        fut = asyncio.run_coroutine_threadsafe(self._client.call_tool(name, arguments), self._loop)
        try:
            res = fut.result()
        except Exception as e:  # noqa: BLE001 - the process died or the pipe broke: a lost connection
            if type(e).__name__ in ("MCPError",):
                raise ToolHTTPError(500) from e
            raise ConnectionError(f"MCP call failed: {type(e).__name__}: {e}") from e
        meta = res.meta or {}
        if meta.get("usd"):
            openrouter.COSTS[f"mcp:{name}"] += float(meta["usd"])
        if res.is_error:
            error = (res.structured_content or {}).get("error") or {
                "code": 500, "message": " ".join(getattr(c, "text", "") for c in res.content)}
            code = int(error.get("code", 500))
            if code == 403:
                raise ToolDenied(error)
            if code in (400, 404, 422):
                raise ToolRejected(error)
            raise ToolHTTPError(code)
        if res.structured_content is not None:
            return res.structured_content
        return json.loads(res.content[0].text)

    def close(self) -> None:
        if self._stop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._stop.set)
            try:
                self._main.result(timeout=10)
            except Exception:  # noqa: BLE001
                pass
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)

    def __enter__(self) -> "McpTools":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


_shared: dict[str, McpTools] = {}
_shared_lock = threading.Lock()


def shared(role: str | None = None) -> McpTools:
    """One connection per role for the whole process (the eval runs many questions over it)."""
    role = role or os.environ.get("WILTON_MCP_ROLE", "public")
    with _shared_lock:
        if role not in _shared:
            _shared[role] = McpTools(role)
        return _shared[role]
