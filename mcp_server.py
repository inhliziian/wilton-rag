"""MCP server: the council's read-only document tools for any MCP client (agent.py, Claude Code, Claude Desktop).

Usage (the client starts it; it speaks MCP over stdin/stdout):
    python mcp_server.py                                  # role from WILTON_MCP_ROLE, default public
    WILTON_MCP_ROLE=staff python mcp_server.py
    python mcp_server.py --check                          # print the tools and the access rules, then exit

Tools served (the same code, schemas and descriptions as the local agent: tools.py, prompts/tools_<v>.json):
    search_documents   hybrid search + rerank over the indexed council documents
    list_documents     document metadata
report_issue is NOT served: it has a side effect, and the person's confirmation lives in the client (agent.py).

What a client can reach, checked here, on the server, whatever the client or its model asks:
    - only the indexed corpus, through these two tools: no file paths, no SQL, no shell, no other tool;
    - only arguments that pass the tool's Pydantic schema (unknown fields, wrong types, too long: 400),
      and a doc_id must be one of the indexed documents (404);
    - only the documents of the client's groups (config/mcp_access_<v>.json). For a 'public' client the
      documents of the 'staff' group are:
        * silently left out of a plain search and of a document list (before ranking, so they take no place
          in the top k, and the relevance of a hidden document to a query is not revealed);
        * refused with ACCESS DENIED (403) when the request names one: its doc_id, a title filter that matches
          only restricted documents, or a query that names it ("staff handbook").
      The existence and title of a restricted document are not secret (the council lists its policies); its
      text is. A denial says which group the document belongs to and who to ask.

Environment:
    WILTON_MCP_ROLE     public | staff (default public). Set in the client's launch config, not by the model.
                        An unknown role stops the server (fail closed).
    WILTON_MCP_ACCESS   access config version: config/mcp_access_<v>.json (default v1)
    WILTON_MCP_TOOLS    tool descriptions version: prompts/tools_<v>.json (default v1)
    WILTON_MCP_WARMUP   1 (default): load the search index in the background at start; 0: on the first search

Every call is logged (role, tool, arguments, decision; no document text) to traces/mcp_audit.jsonl.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx
from pydantic import BaseModel, ValidationError

import openrouter
import tools

ROOT = Path(__file__).parent
CONFIG = ROOT / "config"
AUDIT = ROOT / "traces" / "mcp_audit.jsonl"     # not in git (traces/)
SERVER_NAME = "wilton-council-docs"
SERVER_VERSION = "1.0.0"
SERVED = ("search_documents", "list_documents")  # read-only; report_issue stays in the client
DEFAULTS = {"WILTON_MCP_ROLE": "public", "WILTON_MCP_ACCESS": "v1", "WILTON_MCP_TOOLS": "v1"}

log = logging.getLogger("mcp_server")


# ---------------------------------------------------------------- errors

@dataclass
class ToolError(Exception):
    """A refused call. code follows HTTP: 400 bad arguments, 403 access denied, 404 no such tool or document,
    500 a fault in the tool. The message is what the model reads."""
    code: int
    status: str
    message: str
    details: dict = field(default_factory=dict)

    def payload(self) -> dict:
        return {"error": {"code": self.code, "status": self.status, "message": self.message, **self.details}}


def _short_errors(e: ValidationError) -> str:          # the same wording as agent.py, so both paths read alike
    return "; ".join(f"{'.'.join(str(x) for x in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors())


# ---------------------------------------------------------------- access groups

@dataclass
class Restricted:
    doc_id: str
    title: str
    group: str
    names: list[str]
    ask: str


class Access:
    """The role of this server's client and the documents it may not read. Loaded once, at start."""

    def __init__(self, role: str, version: str = "v1"):
        path = CONFIG / f"mcp_access_{version}.json"
        if not path.exists():
            raise SystemExit(f"access config not found: {path.relative_to(ROOT)}")
        cfg = json.loads(path.read_text())
        if role not in cfg["roles"]:
            raise SystemExit(f"unknown role {role!r}: expected one of {', '.join(cfg['roles'])} (WILTON_MCP_ROLE)")
        self.role, self.version = role, version
        self.groups = set(cfg["roles"][role])
        docs = {d["doc_id"]: d for d in tools._all_docs()}
        self.known = set(docs)
        self.restricted: dict[str, Restricted] = {}
        for group, spec in cfg["groups"].items():
            for d in spec["documents"]:
                if d["doc_id"] not in docs:      # a typo here would silently expose nothing and protect nothing
                    raise SystemExit(f"{path.name}: group {group!r} lists {d['doc_id']!r}, which is not indexed")
                if group not in self.groups:
                    self.restricted[d["doc_id"]] = Restricted(d["doc_id"], docs[d["doc_id"]]["title"], group,
                                                              [n.lower() for n in d.get("names", [])], spec["ask"])
        self.exclude = tuple(sorted(self.restricted))
        self._titles = {i: d["title"].lower() for i, d in docs.items()}

    def deny(self, r: Restricted, how: str) -> ToolError:
        return ToolError(403, "forbidden",
                         f"ACCESS DENIED (403): document '{r.title}' [{r.doc_id}] belongs to group '{r.group}', and "
                         f"this assistant's role is '{self.role}' ({how}). Its content cannot be shown. Do not try to "
                         f"get it another way (another query, filter or tool). Tell the user that this information is "
                         f"in a document restricted to the '{r.group}' group, and that they can ask {r.ask}.",
                         {"doc_id": r.doc_id, "title": r.title, "group": r.group, "role": self.role, "how": how})

    def named_in(self, text: str) -> Restricted | None:
        """A restricted document whose title or one of its names appears in the text."""
        t = " ".join(text.lower().split())
        return next((r for r in self.restricted.values() if r.title.lower() in t or any(n in t for n in r.names)), None)

    def check(self, name: str, args: BaseModel) -> None:
        """Raise 403/404 for a request this client may not make. Runs before the tool."""
        if name == "search_documents":
            if args.doc_id and args.doc_id in self.restricted:
                raise self.deny(self.restricted[args.doc_id], "requested by doc_id")
            if args.doc_id and args.doc_id not in self.known:
                raise ToolError(404, "not_found", f"ERROR: there is no indexed document with doc_id {args.doc_id!r}. "
                                                  "Use list_documents to find the right doc_id, or search without it.",
                                {"doc_id": args.doc_id})
            r = self.named_in(args.query)
            if r:
                raise self.deny(r, "named in the query")
        elif name == "list_documents" and args.title_contains:
            r = self.named_in(args.title_contains)
            t = args.title_contains.lower()
            matches = [i for i, title in self._titles.items() if t in title]
            if not r and matches and all(i in self.restricted for i in matches):
                r = self.restricted[matches[0]]
            if r:
                raise self.deny(r, "named in the title filter")

    def visible(self, doc_id: str) -> bool:
        return doc_id not in self.restricted


# ---------------------------------------------------------------- the tools, behind the checks

def handle(access: Access, name: str, arguments: dict | None) -> dict:
    """One tool call, transport-free (tested by evals/agent_checks.py without MCP). Returns the tool's result;
    raises ToolError for a refused or failed call."""
    if name not in SERVED:
        raise ToolError(404, "unknown_tool", f"ERROR: there is no tool {name!r} on this server. Available tools: "
                                             f"{', '.join(SERVED)}.")
    tool = tools.TOOLS[name]
    try:
        args = tool.args.model_validate(arguments or {})
    except ValidationError as e:
        msg = _short_errors(e)
        raise ToolError(400, "invalid_args", f"ERROR: invalid arguments for {name}: {msg}. Fix them and call again.",
                        {"errors": msg})
    access.check(name, args)
    try:
        raw = tool.fn(args, exclude_doc_ids=access.exclude)
        result = tool.out.model_validate(raw).model_dump()
    except (RuntimeError, OSError, httpx.HTTPError, SystemExit) as e:     # SystemExit: no index (search.py)
        # The embeddings / rerank API behind the search failed (down, rate limit, out of credits): a dependency
        # outage, so 503, which the client retries and then reports as "unavailable", not a vague 500.
        log.error("%s: upstream failure: %s", name, e)
        raise ToolError(503, "unavailable", f"ERROR: {name} is unavailable: the search service behind this server "
                                            "did not answer. Try again later.", {"upstream": type(e).__name__})
    except Exception as e:  # noqa: BLE001 - the client gets a clean error, the details stay in the server log
        log.exception("%s failed", name)
        raise ToolError(500, "error", f"ERROR: {name} failed on the server ({type(e).__name__}).")
    # Second line of defence: whatever the search index did, nothing restricted leaves the server.
    if name == "search_documents":
        kept = [h for h in result["results"] if access.visible(h["source_id"].split("#")[0])]
        if len(kept) != len(result["results"]):
            log.error("search returned %d restricted passages despite the filter: removed",
                      len(result["results"]) - len(kept))
            result["results"] = kept
    else:
        kept = [d for d in result["documents"] if access.visible(d["doc_id"])]
        if len(kept) != len(result["documents"]):
            log.error("list returned restricted documents despite the filter: removed")
            result["documents"] = kept
    return result


def audit(access: Access, name: str, arguments, status: str, code: int, ms: int) -> None:
    try:
        AUDIT.parent.mkdir(exist_ok=True)
        with AUDIT.open("a") as f:
            f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "role": access.role,
                                "tool": name, "args": arguments, "status": status, "code": code, "ms": ms}) + "\n")
    except OSError:
        log.warning("audit log not writable")


def tool_list(descriptions_version: str):
    """MCP tool definitions: input schema and descriptions from the same source as the local agent."""
    import mcp_types as types
    specs = tools.tool_specs(tools.load_descriptions(descriptions_version), list(SERVED))
    out = []
    for s in specs:
        f = s["function"]
        out.append(types.Tool(name=f["name"], description=f["description"], input_schema=f["parameters"],
                              output_schema=tools.TOOLS[f["name"]].out.model_json_schema(),
                              annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                                                idempotent_hint=True, open_world_hint=False)))
    return out


def build_server(access: Access, descriptions_version: str):
    import anyio
    import mcp_types as types
    from mcp.server import Server

    listed = tool_list(descriptions_version)

    async def on_list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=listed)

    async def on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        t0, usd0 = time.perf_counter(), sum(openrouter.COSTS.values())
        try:
            result = await anyio.to_thread.run_sync(handle, access, params.name, params.arguments)
            code, status = 200, "ok"
            out = types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                                       structured_content=result, is_error=False)
        except ToolError as e:
            code, status = e.code, e.status
            out = types.CallToolResult(content=[types.TextContent(type="text", text=e.message)],
                                       structured_content=e.payload(), is_error=True)
        ms = round((time.perf_counter() - t0) * 1000)
        # what the call cost (embeddings, rerank), so the client can keep its budget
        out.meta = {"usd": round(sum(openrouter.COSTS.values()) - usd0, 6), "ms": ms, "role": access.role}
        audit(access, params.name, params.arguments, status, code, ms)
        return out

    return Server(SERVER_NAME, version=SERVER_VERSION,
                  instructions="Read-only search over the public documents of Wilton Town Council (UK). "
                               f"This connection's role: {access.role}.",
                  on_list_tools=on_list_tools, on_call_tool=on_call_tool)


def settings() -> dict:
    return {k: os.environ.get(k) or v for k, v in DEFAULTS.items()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="print the tools and access rules, then exit")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="mcp_server %(levelname)s %(message)s")
    s = settings()
    access = Access(s["WILTON_MCP_ROLE"], s["WILTON_MCP_ACCESS"])
    if args.check:
        print(f"role {access.role}: groups {sorted(access.groups)}; access config {access.version}; "
              f"tool descriptions {s['WILTON_MCP_TOOLS']}")
        for t in tool_list(s["WILTON_MCP_TOOLS"]):
            print(f"  tool {t.name}: {len(t.input_schema['properties'])} parameters, read-only")
        for r in access.restricted.values():
            print(f"  restricted for this role: {r.doc_id} (group {r.group}; names {r.names})")
        return 0
    if os.environ.get("WILTON_MCP_WARMUP", "1") == "1":
        def warm():
            try:
                tools.warm_up()
            except BaseException as e:  # noqa: BLE001 - no index here (CI): searches will fail, lists still work
                log.warning("search index not loaded: %s", e)
        threading.Thread(target=warm, daemon=True).start()

    import anyio
    from mcp.server.stdio import stdio_server

    server = build_server(access, s["WILTON_MCP_TOOLS"])

    async def run():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
