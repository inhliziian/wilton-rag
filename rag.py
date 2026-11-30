"""RAG: question -> hybrid search + rerank -> token-budgeted context -> LLM answer with citations.

Usage:
    python rag.py "What should a councillor do if offered a gift?"
    python rag.py "..." --show-context          # also print the chunks the LLM saw
    python rag.py "..." --prompt answer_v1 --json

"I don't know" has two layers:
    1. retrieval gate: if the best rerank score is below MIN_SCORE, no LLM call is made;
    2. the prompt: the LLM must answer exactly "I don't know." when the sources lack the answer.
Every sentence of an answer must end with a source number like [2]; parse_citations() checks that.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import tiktoken

import openrouter
from search import Filters, Hit, Searcher

ROOT = Path(__file__).parent
PROMPTS = ROOT / "prompts"

DEFAULT_PROMPT = "answer_v3"
DEFAULT_LLM = "anthropic/claude-haiku-5.5"
CANDIDATES = 10        # reranked hits considered for the context
MAX_CHUNKS = 6         # at most this many chunks in the context ...
CONTEXT_BUDGET = 2500  # ... and at most this many tokens of source text (headers included)
MIN_SCORE = 0.25       # retrieval gate, from the score check in README (answerable >= 0.35, most unanswerable < 0.2)
IDK = "I don't know"

ENC = tiktoken.get_encoding("cl100k_base")   # an approximation of the LLM's tokenizer, good enough for a budget
log = logging.getLogger("rag")


@dataclass
class Source:
    n: int
    chunk_id: str
    title: str
    section: str | None
    page: int | None
    date: str | None
    url: str
    score: float
    tokens: int

    def label(self) -> str:
        sec = (self.section or "").split(" > ")[-1]
        parts = [self.title] + ([sec] if sec else []) + ([f"p.{self.page}"] if self.page else [])
        return ", ".join(parts) + (f" ({self.date})" if self.date else "")


@dataclass
class Answer:
    question: str
    text: str
    status: str                     # answered | idk_retrieval | idk_llm
    sources: list[Source]           # what the LLM saw, numbered as in the prompt
    cited: list[int]                # source numbers the answer actually uses
    invalid_citations: list[int]    # numbers that do not exist in the context
    uncited_sentences: list[str]    # factual sentences without a [n]
    top_score: float
    context_tokens: int
    prompt: str
    model: str
    usage: dict = field(default_factory=dict)

    @property
    def cited_sources(self) -> list[Source]:
        return [s for s in self.sources if s.n in self.cited]


# --- prompts ---------------------------------------------------------------
def load_prompt(name: str) -> tuple[str, str]:
    """prompts/<name>.md has a '## system' and a '## user' section; the user part has {sources} {question}."""
    text = (PROMPTS / f"{name}.md").read_text()
    parts = re.split(r"^## (system|user)\s*$", text, flags=re.M)
    sections = {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    if set(sections) != {"system", "user"}:
        raise SystemExit(f"prompt {name}: needs exactly a '## system' and a '## user' section")
    return sections["system"], sections["user"]


# --- context -----------------------------------------------------------------
def source_block(n: int, h: Hit) -> str:
    c = h.chunk
    head = f"[{n}] {c['title']}" + (f" > {c['section']}" if c.get("section") else "")
    meta = ", ".join(x for x in (f"page {c['page']}" if c.get("page") else "", f"dated {c['date']}" if c.get("date") else "") if x)
    return f"{head}" + (f" ({meta})" if meta else "") + f"\n{c['text'].strip()}"


def select_context(hits: list[Hit], budget: int = CONTEXT_BUDGET, max_chunks: int = MAX_CHUNKS) -> list[tuple[Hit, int]]:
    """Best-first, skip a chunk that does not fit (a smaller one further down may still fit)."""
    chosen, used = [], 0
    for h in hits:
        t = len(ENC.encode(source_block(0, h)))
        if used + t > budget:
            log.debug("skip %s (%d tokens, %d used)", h.chunk_id, t, used)
            continue
        chosen.append((h, t))
        used += t
        if len(chosen) == max_chunks:
            break
    return chosen


# --- citations -----------------------------------------------------------------
CITE = re.compile(r"\[(\d+)\]")


def sentences(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.strip().lstrip("-*• ").strip()
        out += [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", line) if s.strip()]
    return out


def parse_citations(text: str, n_sources: int) -> tuple[list[int], list[int], list[str]]:
    nums = [int(m) for m in CITE.findall(text)]
    cited = sorted({n for n in nums if 1 <= n <= n_sources})
    invalid = sorted({n for n in nums if not 1 <= n <= n_sources})
    uncited = []
    for s in sentences(text):
        if CITE.search(s) or s.startswith(IDK) or s.endswith(":") or len(s.split()) < 4:
            continue
        uncited.append(s)
    return cited, invalid, uncited


# --- answer --------------------------------------------------------------------
def answer(question: str, searcher: Searcher, prompt: str = DEFAULT_PROMPT, model: str = DEFAULT_LLM,
           filters: Filters | None = None, min_score: float = MIN_SCORE) -> Answer:
    hits = searcher.search(question, k=CANDIDATES, mode="hybrid_rerank", filters=filters or Filters())
    top = hits[0].score if hits else 0.0
    base = dict(question=question, top_score=top, prompt=prompt, model=model)

    if top < min_score:
        log.info("retrieval gate: top score %.3f < %.2f -> I don't know", top, min_score)
        return Answer(text=f"{IDK}. The council documents I can search do not cover this question.",
                      status="idk_retrieval", sources=[], cited=[], invalid_citations=[], uncited_sentences=[],
                      context_tokens=0, **base)

    chosen = select_context(hits)
    sources = [Source(n, h.chunk_id, h.chunk["title"], h.chunk.get("section"), h.chunk.get("page"),
                      h.chunk.get("date"), h.chunk["source_url"], round(h.score, 3), t)
               for n, (h, t) in enumerate(chosen, 1)]
    system, user = load_prompt(prompt)
    context = "\n\n".join(source_block(s.n, h) for s, (h, _) in zip(sources, chosen))
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user.format(sources=context, question=question)}]
    # No extended thinking: a short cited answer from given sources does not need it, and thinking tokens
    # count against max_tokens (with them on, an answer was once cut off mid-sentence).
    text, usage = openrouter.chat(messages, model, temperature=0, max_tokens=600, reasoning={"enabled": False})
    text = text.strip()
    if usage.get("finish_reason") == "length":
        log.warning("answer cut off at max_tokens")
        text += " [answer truncated]"

    cited, invalid, uncited = parse_citations(text, len(sources))
    status = "idk_llm" if text.startswith(IDK) else "answered"
    if status == "idk_llm":
        uncited = []     # "The sources do not say X" describes a gap; there is nothing to cite
    if invalid:
        log.warning("answer cites sources that do not exist: %s", invalid)
    if status == "answered" and uncited:
        log.warning("%d sentence(s) without a citation", len(uncited))
    return Answer(text=text, status=status, sources=sources, cited=cited, invalid_citations=invalid,
                  uncited_sentences=uncited, context_tokens=sum(s.tokens for s in sources), usage=usage, **base)


def render(a: Answer, show_context: bool = False) -> str:
    out = [f"Q: {a.question}", "", a.text, ""]
    if a.cited_sources:
        out.append("Sources:")
        out += [f"  [{s.n}] {s.label()}\n      {s.url}" for s in a.cited_sources]
    if a.uncited_sentences:
        out.append("\nWARNING, sentences without a citation:")
        out += [f"  - {s}" for s in a.uncited_sentences]
    if a.invalid_citations:
        out.append(f"\nWARNING, cited sources that do not exist: {a.invalid_citations}")
    out.append(f"\n[{a.status}] top rerank score {a.top_score:.3f} | context {len(a.sources)} chunks, "
               f"{a.context_tokens} tokens | prompt {a.prompt} | {a.model}")
    if show_context:
        out.append("\nContext given to the LLM:")
        out += [f"  [{s.n}] {'*' if s.n in a.cited else ' '} {s.score:.3f} {s.tokens:4d} tok  {s.chunk_id}  {s.label()}"
                for s in a.sources]
        out.append("  (* = cited in the answer)")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("question")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT, help="file name in prompts/ without .md")
    ap.add_argument("--model", default=DEFAULT_LLM)
    ap.add_argument("--include-old", action="store_true", help="also use superseded policy versions")
    ap.add_argument("--show-context", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    a = answer(args.question, Searcher("structured"), args.prompt, args.model, Filters(current_only=not args.include_old))
    print(json.dumps(asdict(a), indent=2, ensure_ascii=False) if args.json else render(a, args.show_context))
    print(f"\nAPI cost: {openrouter.cost_summary()}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
