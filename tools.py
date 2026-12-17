"""The agent's tools: one narrow job each, an input schema and an output schema (Pydantic).

    search_documents   hybrid search + rerank over the council documents (search.py)
    list_documents     document metadata: title, type, date, version, current or superseded
    report_issue       report a local problem to the council: creates a ticket (a SIDE EFFECT)

report_issue changes something outside the conversation. The agent (agent.py) runs it only after a person
says yes, and gives it an idempotency key it computes itself, so a retry or a repeated request returns the
existing ticket instead of creating a second one.

What the model reads about a tool (when to call it, when not, argument formats, what it returns) is NOT
here: it lives in prompts/tools_<version>.json, versioned like the answer prompts. tool_specs() joins the
two and refuses a tool or a parameter without a description.

Every tool takes its Args model and returns a dict. The agent validates that dict with the tool's Out model
before the model sees it, so a changed response format (a renamed or missing field) is an error in the
trace, not a silent None in the answer.

    import tools
    tools.run("list_documents", {"title_contains": "cemetery"})   # validated in and out, raises on errors
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ROOT = Path(__file__).parent
PROMPTS = ROOT / "prompts"
INGEST_MANIFEST = ROOT / "data" / "ingest_manifest.json"   # committed: metadata only, no document text

DocType = Literal["policy", "financial", "governance", "foi_response", "web_page"]


class Args(BaseModel):
    """Tool arguments: unknown fields are an error, so a typo in a name reaches the model as a message."""
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    """Tool results: extra fields are fine (an API may add some), a missing or renamed required one is not."""
    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------- search_documents

class SearchArgs(Args):
    query: str = Field(min_length=2, max_length=300)
    doc_type: DocType | None = None
    doc_id: str | None = Field(default=None, max_length=200)
    include_old: bool = False
    k: int = Field(default=5, ge=1, le=8)


class SearchHit(Out):
    source_id: str              # chunk id, what an answer cites
    title: str
    section: str | None
    page: int | None
    date: str | None
    is_current: bool
    url: str
    score: float                # rerank relevance, 0..1
    text: str


class SearchOut(Out):
    results: list[SearchHit]
    note: str | None = None
    untrusted: list[str] | None = None    # source ids whose text looks like a prompt injection (guardrails.py)


LOW_SCORE = 0.25                # same value as the retrieval gate in rag.py (MIN_SCORE)
_searcher = None
_searcher_lock = threading.Lock()


def _get_searcher():
    global _searcher
    with _searcher_lock:                      # the MCP server warms up in a thread while a call may arrive
        if _searcher is None:
            from search import Searcher       # imported here: loading chunks, BM25 and Chroma takes a few seconds
            _searcher = Searcher("structured")
    return _searcher


def search_documents(args: SearchArgs, exclude_doc_ids: tuple[str, ...] = ()) -> dict:
    """exclude_doc_ids: documents this caller may not read (the MCP server's access groups); they are left out
    before ranking, so they take no place in the top k."""
    from search import Filters
    f = Filters(current_only=not args.include_old, doc_type=args.doc_type, doc_id=args.doc_id,
                exclude_doc_ids=tuple(exclude_doc_ids))
    hits = _get_searcher().search(args.query, k=args.k, mode="hybrid_rerank", filters=f)
    results = [{"source_id": h.chunk_id, "title": h.chunk["title"], "section": h.chunk.get("section"),
                "page": h.chunk.get("page"), "date": h.chunk.get("date"), "is_current": h.chunk.get("is_current", True),
                "url": h.chunk["source_url"], "score": round(h.score, 3), "text": h.chunk["text"]} for h in hits]
    from guardrails import flag_passages
    untrusted = flag_passages(results) or None
    note = None
    if not results:
        note = "No documents match these filters."
    elif results[0]["score"] < LOW_SCORE:
        note = (f"No result scored above {LOW_SCORE}: the council documents probably do not cover this. "
                "Do not answer from these results.")
    return {"results": results, "note": note, "untrusted": untrusted}


# ---------------------------------------------------------------- list_documents

class ListArgs(Args):
    doc_type: DocType | None = None
    title_contains: str | None = Field(default=None, min_length=2, max_length=100)
    since_year: int | None = Field(default=None, ge=1990, le=2100)
    include_old: bool = False
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=50)


class DocInfo(Out):
    doc_id: str
    title: str
    doc_type: str
    date: str | None
    version: str | None
    is_current: bool
    superseded_by: str | None
    url: str
    chunks: int


class ListOut(Out):
    total: int                  # documents that match, before offset/limit
    offset: int
    documents: list[DocInfo]


_docs: list[dict] | None = None


def _all_docs() -> list[dict]:
    global _docs
    if _docs is None:
        _docs = [d for d in json.loads(INGEST_MANIFEST.read_text())["documents"] if d["status"] == "indexed"]
    return _docs


def list_documents(args: ListArgs, exclude_doc_ids: tuple[str, ...] = ()) -> dict:
    docs = []
    for d in _all_docs():
        if d["doc_id"] in exclude_doc_ids:
            continue
        if not args.include_old and d.get("superseded_by"):
            continue
        if args.doc_type and d["doc_type"] != args.doc_type:
            continue
        if args.title_contains and args.title_contains.lower() not in d["title"].lower():
            continue
        if args.since_year and int((d.get("date") or "0")[:4]) < args.since_year:
            continue
        docs.append(d)
    docs.sort(key=lambda d: (d.get("date") or "", d["title"]), reverse=True)
    page = docs[args.offset:args.offset + args.limit]
    return {"total": len(docs), "offset": args.offset,
            "documents": [{"doc_id": d["doc_id"], "title": d["title"], "doc_type": d["doc_type"], "date": d.get("date"),
                           "version": d.get("version"), "is_current": not d.get("superseded_by"),
                           "superseded_by": d.get("superseded_by"), "url": d["url"], "chunks": d["stats"]["chunks"]}
                          for d in page]}


# ---------------------------------------------------------------- report_issue (side effect)

Category = Literal["graffiti", "fly_tipping", "litter", "dog_fouling", "damaged_street_furniture", "play_area",
                   "trees_and_vegetation", "cemetery", "other"]
OUTBOX = ROOT / "outbox" / "tickets.jsonl"    # the demo "council ticket system"; not in git
VAGUE_LOCATIONS = {"wilton", "in wilton", "wilton town", "the town", "town", "town centre", "here", "there",
                   "near me", "nearby", "my street", "my road", "somewhere", "unknown", "n/a", "na", "none", "-", "?"}


class ReportArgs(Args):
    category: Category
    location: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=500)

    @field_validator("location")
    @classmethod
    def specific_location(cls, v: str) -> str:
        """Code, not only the prompt, refuses a location nobody could find: the agent must ask the person."""
        if v.strip().lower().strip(".!") in VAGUE_LOCATIONS:
            raise ValueError("too vague: ask the user for the street, road or landmark; do not guess one")
        return v.strip()


class ReportOut(Out):
    status: Literal["created", "already_reported"]
    ticket_id: str
    category: str
    location: str
    created_at: str
    idempotency_key: str


def normalize_location(loc: str) -> str:
    words = re.sub(r"[^a-z0-9 ]+", " ", loc.lower()).split()
    return " ".join(w for w in words if w not in {"the", "a", "an", "on", "in", "at", "near", "by", "of", "wilton"})


def idempotency_key(args: ReportArgs, day: date | None = None) -> str:
    """Same category + same place + same day = the same report, however the model words the description.

    Computed by the agent's code, never by the model. Covers: a retry after a timeout or a dropped connection,
    the model calling the tool twice, and the user asking again the same day. A new report of the same thing on
    another day gets a new ticket.
    """
    basis = f"{args.category}|{normalize_location(args.location)}|{(day or date.today()).isoformat()}"
    return hashlib.sha256(basis.encode()).hexdigest()[:16]


_outbox_lock = threading.Lock()


def _tickets() -> list[dict]:
    if not OUTBOX.exists():
        return []
    return [json.loads(line) for line in OUTBOX.read_text().splitlines() if line.strip()]


def report_issue(args: ReportArgs, key: str) -> dict:
    """The 'server' side: creates a ticket once per idempotency key; the same key returns the first ticket."""
    with _outbox_lock:
        tickets = _tickets()
        old = next((t for t in tickets if t["idempotency_key"] == key), None)
        if old:
            return {**old, "status": "already_reported"}
        ticket = {"status": "created", "ticket_id": f"WTC-{len(tickets) + 1:04d}", "category": args.category,
                  "location": args.location, "description": args.description,
                  "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "idempotency_key": key}
        OUTBOX.parent.mkdir(exist_ok=True)
        with OUTBOX.open("a") as f:
            f.write(json.dumps(ticket) + "\n")
        return ticket


# ---------------------------------------------------------------- registry

@dataclass(frozen=True)
class Tool:
    name: str
    fn: Callable[[BaseModel], dict]
    args: type[Args]
    out: type[Out]
    side_effect: bool = False   # changes something outside the conversation: needs a person's yes (agent.py)
    retry_safe: bool = True     # may be repeated after a timeout / 429 / 503 without harm
    idempotency: Callable[[BaseModel], str] | None = None   # key from the arguments, passed to fn(args, key)


TOOLS: dict[str, Tool] = {t.name: t for t in (
    Tool("search_documents", search_documents, SearchArgs, SearchOut),
    Tool("list_documents", list_documents, ListArgs, ListOut),
    # A write is safe to retry only because of the idempotency key: the retry returns the first ticket.
    Tool("report_issue", report_issue, ReportArgs, ReportOut, side_effect=True, retry_safe=True,
         idempotency=idempotency_key),
)}
SIDE_EFFECTS = {n for n, t in TOOLS.items() if t.side_effect}


def call(tool: Tool, args: BaseModel, key: str | None = None) -> dict:
    """Call a tool with validated arguments (and its idempotency key, if it uses one)."""
    return tool.fn(args, key) if tool.idempotency else tool.fn(args)


def warm_up() -> None:
    """Load the search index and the document list now, so the first tool call is not slowed by it."""
    _get_searcher()
    _all_docs()


def run(name: str, args: dict) -> dict:
    """Validate the arguments, call the tool, validate the result. Raises on any problem (the agent catches)."""
    t = TOOLS[name]
    a = t.args.model_validate(args)
    return t.out.model_validate(call(t, a, t.idempotency(a) if t.idempotency else None)).model_dump()


# ---------------------------------------------------------------- what the model sees

def load_descriptions(version: str) -> dict:
    path = PROMPTS / f"tools_{version}.json"
    if not path.exists():
        raise SystemExit(f"tool descriptions not found: {path.relative_to(ROOT)}")
    return json.loads(path.read_text())


def _strip_titles(schema):
    if isinstance(schema, dict):
        return {k: _strip_titles(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_strip_titles(v) for v in schema]
    return schema


def tool_specs(descriptions: dict, names: list[str] | None = None) -> list[dict]:
    """OpenAI-format tool specs: JSON schema from the Args model, every description from the file."""
    specs = []
    for name in names or list(TOOLS):
        d = descriptions.get(name)
        if not d or not d.get("description"):
            raise ValueError(f"{name}: no description in the tool descriptions file")
        params = _strip_titles(TOOLS[name].args.model_json_schema())
        for p, prop in params.get("properties", {}).items():
            if not d.get("params", {}).get(p):
                raise ValueError(f"{name}.{p}: no parameter description")
            prop["description"] = d["params"][p]
        unknown = set(d.get("params", {})) - set(params.get("properties", {}))
        if unknown:
            raise ValueError(f"{name}: descriptions for parameters that do not exist: {sorted(unknown)}")
        params["additionalProperties"] = False
        specs.append({"type": "function", "function": {"name": name, "description": d["description"],
                                                       "parameters": params}})
    return specs
