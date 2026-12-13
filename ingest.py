"""Ingestion: raw PDF/HTML from data/raw -> clean, structured, chunked text with metadata.

Usage:
    python ingest.py            # normal run, INFO log
    python ingest.py -v         # DEBUG log (headings, removed lines, per-chunk info)

Inputs:  data/manifest.json (written by download.py), data/raw/{pdf,html}/
         data/test_docs/html/*.html: synthetic test documents written for this project (step 3: a prompt
         injection and two dated versions of one rule); marked synthetic=true; skip with --no-test-docs
Outputs: data/processed/docs.jsonl     one clean document per line (text + metadata)
         data/chunks.jsonl             structure-aware chunks (what gets indexed)
         data/chunks_fixed.jsonl       fixed-size baseline chunks (for comparison only)
         data/ingest_manifest.json     per-document status, duplicates, versions, stats

Pipeline per document:
    extract (keep headings, lists, tables) -> strip repeated headers/footers -> normalize
    -> metadata (title, date, version, type) -> dedup + version detection -> chunk
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
import tiktoken
from bs4 import BeautifulSoup, NavigableString, Tag

ROOT = Path(__file__).parent
DATA = ROOT / "data"
MANIFEST_IN = DATA / "manifest.json"
PROCESSED = DATA / "processed"
DOCS_OUT = PROCESSED / "docs.jsonl"
CHUNKS_OUT = DATA / "chunks.jsonl"
CHUNKS_FIXED_OUT = DATA / "chunks_fixed.jsonl"
MANIFEST_OUT = DATA / "ingest_manifest.json"
PII_CONFIG = DATA / "pii.json"
TEST_DOCS = DATA / "test_docs" / "html"

PIPELINE_VERSION = "ingest-v1"
MAX_TOKENS = 450          # upper bound per chunk (see README: chunking strategy)
MIN_TOKENS = 60           # sections smaller than this are merged with the next one
FIXED_TOKENS = 450        # fixed-size baseline, same budget for a fair comparison
FIXED_OVERLAP = 50
NEAR_DUP_JACCARD = 0.90   # shingle overlap above which a document is a near-duplicate
VERSION_TITLE_SIM = 0.6   # title-token overlap for "two versions of the same policy"
REPEAT_LINE_SHARE = 0.4   # a line on >= 40% of pages (top/bottom) is a header/footer

ENC = tiktoken.get_encoding("cl100k_base")
log = logging.getLogger("ingest")


def n_tokens(text: str) -> int:
    return len(ENC.encode(text))


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Doc:
    file: str                 # path relative to data/
    url: str
    format: str
    file_sha256: str
    text: str = ""            # clean markdown-ish text
    title: str = ""
    doc_type: str = ""
    date: str | None = None   # YYYY-MM or YYYY
    date_source: str | None = None
    version: str | None = None
    pages: int = 0
    stats: dict = field(default_factory=dict)
    content_sha256: str = ""
    status: str = "indexed"   # indexed | duplicate | near_duplicate | empty
    duplicate_of: str | None = None
    superseded_by: str | None = None
    supersedes: list[str] = field(default_factory=list)
    synthetic: bool = False   # a test document written for this project, not a council document

    @property
    def doc_id(self) -> str:
        return Path(self.file).stem


# ---------------------------------------------------------------------------
# Lists: markers that sit alone on their line, many bullet styles
# ---------------------------------------------------------------------------

BULLET_CHARS = "•●▪◦■○☐➢➤✓"
BULLET_RE = re.compile(rf"^[ \t]*[{BULLET_CHARS}][ \t]*")
# numbered / lettered / roman markers: 1.  1.1  1.1.  9.8.4  a)  (a)  a.  (iv)
MARKER = r"(?:\d{1,2}(?:\.\d{1,2}){0,3}\.?|\(?[a-z]\)|[a-z]\.|\(?[ivx]{1,4}\))"
ORPHAN_MARKER_RE = re.compile(rf"^[ \t]*([{BULLET_CHARS}]|{MARKER})[ \t]*$")


def fix_lists(lines: list[str], stats: Counter) -> list[str]:
    """Join a marker alone on its line with the next non-empty line; unify bullets to '- '."""
    out: list[str] = []
    pending: str | None = None
    for line in lines:
        if not line.strip():
            if pending is None:
                out.append(line)
            continue  # blank between an orphan marker and its text: drop it
        m = ORPHAN_MARKER_RE.match(line)
        if m and pending is None:
            pending = m.group(1)
            continue
        if pending is not None:
            stats["orphan_markers_joined"] += 1
            h = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
            # "1." + "## Introduction" -> "## 1. Introduction" (keep it a heading)
            line = f"{h.group(1)} {pending} {h.group(2)}" if h else f"{pending} {line.strip()}"
            pending = None
        if BULLET_RE.match(line):
            stats["bullets_unified"] += 1
            line = BULLET_RE.sub("- ", line)
        out.append(line)
    if pending is not None:
        stats["orphan_markers_dropped"] += 1
    return out


# ---------------------------------------------------------------------------
# PDF extraction (PyMuPDF): font-aware headings, tables, page breaks as \f
# ---------------------------------------------------------------------------

TOC_LINE_RE = re.compile(r"\.{5,}\s*\d*\s*$")   # "1. INTRODUCTION ........ 5"
PAGE_NO_RE = re.compile(r"^\s*(page\s*)?\d{1,3}(\s*(of|/)\s*\d{1,3})?\s*$", re.I)


def _body_font_size(doc: pymupdf.Document) -> float:
    sizes: Counter = Counter()
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                for s in line["spans"]:
                    sizes[round(s["size"], 1)] += len(s["text"].strip())
    return sizes.most_common(1)[0][0] if sizes else 11.0


def _table_to_rows(page, table, stats: Counter) -> list[str]:
    """Read each cell with get_textbox (keeps word spaces; table.extract() glues words in some PDFs)."""
    rows = []
    for row in table.rows:
        cells = [re.sub(r"\s+", " ", page.get_textbox(c)).strip() if c else "" for c in row.cells]
        if not any(cells):
            continue
        if any(re.search(r"\.{5,}", c) for c in cells):
            stats["toc_lines_dropped"] += 1   # a table of contents is not a table worth indexing
            continue
        rows.append(cells)
    if not rows:
        return []
    # merged cells leave columns that are empty in every row: drop them
    keep = [i for i in range(max(map(len, rows))) if any(i < len(r) and r[i] for r in rows)]
    return ["| " + " | ".join(r[i] if i < len(r) else "" for i in keep) + " |" for r in rows]


def _in_any(bbox, rects) -> bool:
    x0, y0, x1, y1 = bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return any(r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1 for r in rects)


NESTED_RE = re.compile(r"^o\s+(?=[A-Z])")   # Word's second-level bullet "o Leaving ..."


def is_plain_heading(text: str) -> bool:
    """Short label line: 1-6 words, capitalised, no sentence punctuation, no digits."""
    words = text.split()
    return (1 <= len(words) <= 6 and len(text) <= 60 and text[0].isupper()
            and not re.search(r"[.,;:!?]$|[:;=@/]|\d", text)
            and not BULLET_RE.match(text) and not NESTED_RE.match(text))


def demote_heading_runs(lines: list[str], stats: Counter) -> list[str]:
    """Two or more plain-label '###' lines in a row with no text between them are an address,
    a signature or form labels ('Council Offices' / 'Kingsbury Square' / 'Wilton'), not headings."""
    idx = [i for i, l in enumerate(lines) if l.strip()]
    out = list(lines)
    run: list[int] = []

    def flush():
        if len(run) >= 2:
            for i in run:
                out[i] = out[i][4:]
            stats["headings"] -= len(run)
            stats["heading_runs_demoted"] += len(run)
        run.clear()

    for i in idx:
        if lines[i].startswith("### "):
            run.append(i)
        else:
            flush()
    flush()
    # a heading must introduce body text: a long line or a list item, not "SP2 0HR" or "Signed"
    for k, i in enumerate(idx):
        if not out[i].startswith("### "):
            continue
        nxt = out[idx[k + 1]] if k + 1 < len(idx) else ""
        if not (nxt.startswith(("#", "- ", "|")) or len(nxt) >= 40 or re.match(rf"^{MARKER}\s", nxt)):
            out[i] = out[i][4:]
            stats["headings"] -= 1
            stats["heading_no_body_demoted"] += 1
    return out


def merge_title(pages: list[list[str]], stats: Counter) -> None:
    """'# Wilton Town Council' '# Biodiversity' '# Policy' at the top of page 1 -> one title line."""
    if not pages:
        return
    p = pages[0]
    idx = [i for i, l in enumerate(p) if l.strip()]
    run = []
    for i in idx:
        if p[i].startswith("# "):
            run.append(i)
        else:
            break
    if len(run) > 1:
        title = " ".join(p[i][2:].strip() for i in run)
        for i in reversed(run[1:]):
            del p[i]
        p[run[0]] = "# " + title
        stats["title_lines_merged"] += len(run)


def extract_pdf(path: Path, stats: Counter) -> tuple[list[list[str]], dict]:
    """Return lines per page. Headings become '# '/'## ', tables become '| a | b |' rows."""
    doc = pymupdf.open(path)
    body = _body_font_size(doc)
    pages: list[list[str]] = []
    for page in doc:
        lines: list[str] = []
        try:
            tables = list(page.find_tables().tables)
        except Exception:  # table finder can fail on odd pages; fall back to plain text
            tables = []
        rects = [pymupdf.Rect(t.bbox) for t in tables]
        emitted_tables: set[int] = set()

        for b in page.get_text("dict", sort=True)["blocks"]:
            if b.get("type") != 0:
                continue
            idx = next((i for i, r in enumerate(rects) if _in_any(b["bbox"], [r])), None)
            if idx is not None:
                if idx not in emitted_tables:
                    rows = _table_to_rows(page, tables[idx], stats)
                    if rows:
                        lines += [""] + rows + [""]
                        stats["table_rows"] += len(rows)
                    emitted_tables.add(idx)
                continue

            para: list[str] = []
            text_lines = [l for l in b.get("lines", []) if "".join(s["text"] for s in l["spans"]).strip()]
            first = "".join(s["text"] for s in text_lines[0]["spans"]).strip() if text_lines else ""
            # a block that starts in lowercase continues the previous line ("habitat for" / "invertebrates")
            if first[:1].islower() and lines and lines[-1] == "" and len(lines) > 1 and \
                    lines[-2] and not lines[-2].startswith("#") and not lines[-2].endswith((".", ":")):
                lines.pop()
                para = [lines.pop()]
                stats["wrapped_lines_joined"] += 1
            for line in b.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                text = "".join(s["text"] for s in line["spans"]).strip()
                if TOC_LINE_RE.search(text):
                    stats["toc_lines_dropped"] += 1
                    continue
                size = max(s["size"] for s in spans)
                bold = all(s["flags"] & 16 or "Bold" in s["font"] for s in spans)
                short = len(text) <= 90 and not text.endswith((".", ",", ";", ":"))
                if short and size >= body * 1.35:
                    level = 1
                elif short and (size >= body * 1.12 or (bold and len(text) <= 70)) and not BULLET_RE.match(text):
                    level = 2
                elif len(text_lines) == 1 and is_plain_heading(text):
                    level = 3   # body-size label on its own line: "Background", "The Local Area"
                else:
                    level = 0
                if level:
                    if para:
                        lines.append(" ".join(para))
                        para = []
                    lines += ["", "#" * level + " " + text, ""]
                    stats["headings"] += 1
                    log.debug("    heading h%d: %s", level, text)
                elif text in ("-", "–") or NESTED_RE.match(text):
                    if para:
                        lines.append(" ".join(para))
                    para = ["  - " + NESTED_RE.sub("", text).strip() if NESTED_RE.match(text) else "-"]
                    if NESTED_RE.match(text):
                        stats["nested_bullets"] += 1
                elif BULLET_RE.match(text) or re.match(rf"^{MARKER}\s", text) or ORPHAN_MARKER_RE.match(text):
                    if para:
                        lines.append(" ".join(para))
                    para = [text]           # a list item / clause starts a new line
                else:
                    para.append(text)
            if para:
                lines.append(" ".join(para))
            lines.append("")
        pages.append(demote_heading_runs(lines, stats))
    info = {"pages": doc.page_count, "pdf_title": (doc.metadata or {}).get("title") or "",
            "pdf_mod": (doc.metadata or {}).get("modDate") or "", "body_font": body}
    return pages, info


def strip_headers_footers(pages: list[list[str]], stats: Counter) -> list[list[str]]:
    """Drop lines that repeat at the top/bottom of many pages, and bare page numbers."""
    if len(pages) < 3:
        return [[l for l in p if not PAGE_NO_RE.match(l) or not l.strip()] for p in pages]

    def key(line: str) -> str:
        return re.sub(r"\d+", "#", line.strip().lower())

    edge_counts: Counter = Counter()
    for p in pages:
        content = [l for l in p if l.strip()]
        edges = set(key(l) for l in content[:3] + content[-3:])
        edge_counts.update(edges)
    repeated = {k for k, c in edge_counts.items() if k and c >= max(3, REPEAT_LINE_SHARE * len(pages))}
    for k in repeated:
        log.debug("    header/footer: %r", k[:80])

    out = []
    for p in pages:
        kept = []
        for l in p:
            if l.strip() and (key(l) in repeated or PAGE_NO_RE.match(l)):
                stats["header_footer_lines_dropped"] += 1
                continue
            kept.append(l)
        out.append(kept)
    return out


# ---------------------------------------------------------------------------
# HTML extraction: <main> only, minus hero/breadcrumb/nav/forms/scripts
# ---------------------------------------------------------------------------

DROP_TAGS = ["script", "style", "noscript", "nav", "footer", "header", "form", "aside",
             "button", "svg", "iframe", "input", "select", "template"]
BLOCK_TAGS = {"p", "div", "section", "article", "li", "ul", "ol", "table", "h1", "h2", "h3",
              "h4", "h5", "h6", "blockquote", "figure", "figcaption", "dl", "dt", "dd", "main", "tr"}
BOILERPLATE_RE = re.compile(r"cookie|we use cookies|accept all|skip to content|share this", re.I)


def _inline_text(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ") if isinstance(node, Tag) else str(node))


def _walk_html(node: Tag, out: list[str], stats: Counter) -> None:
    buf: list[str] = []

    def flush():
        text = re.sub(r"\s+", " ", " ".join(buf)).strip()
        buf.clear()
        if text:
            out.append(text)

    for child in node.children:
        if isinstance(child, NavigableString):
            buf.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name
        if name not in BLOCK_TAGS:
            if name == "br":
                flush()
            else:
                buf.append(_inline_text(child))
            continue
        flush()
        if re.fullmatch(r"h[1-6]", name):
            text = _inline_text(child).strip()
            if text:
                out += ["", "#" * int(name[1]) + " " + text, ""]
                stats["headings"] += 1
        elif name == "li":
            text = _inline_text(child).strip()
            if text:
                out.append("- " + text)
        elif name == "table":
            out.append("")
            for tr in child.find_all("tr"):
                cells = [_inline_text(c).strip() for c in tr.find_all(["td", "th"])]
                if any(cells):
                    out.append("| " + " | ".join(cells) + " |")
                    stats["table_rows"] += 1
            out.append("")
        else:
            _walk_html(child, out, stats)
            if name in ("p", "section", "ul", "ol", "div"):
                out.append("")
    flush()


def extract_html(path: Path, stats: Counter) -> tuple[list[str], dict]:
    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "lxml")
    og = soup.find("meta", property="og:title")
    modified = soup.find("meta", property="article:modified_time")
    info = {
        "html_title": (og["content"] if og else (soup.title.string if soup.title else "")) or "",
        "modified": modified["content"] if modified else None,
    }
    main = soup.find("main") or soup.body
    for t in main.find_all(DROP_TAGS):
        t.decompose()
    for t in main.find_all(attrs={"class": re.compile(r"cookie|breadcrumb|share|social", re.I)}):
        t.decompose()
    # site theme: the first <section> is the hero banner (page title), the <p> after it is the breadcrumb
    first = main.find(["section", "div"], recursive=False)
    if first is not None and len(first.get_text(" ", strip=True)) < 120:
        first.decompose()
        stats["hero_dropped"] += 1
    for p in main.find_all("p", recursive=False):
        if re.match(r"^\s*Home\s*\|", p.get_text(" ", strip=True)):
            p.decompose()
            stats["breadcrumb_dropped"] += 1

    lines: list[str] = []
    _walk_html(main, lines, stats)
    kept = []
    for l in lines:
        if BOILERPLATE_RE.search(l) and len(l) < 200:
            stats["boilerplate_lines_dropped"] += 1
            continue
        kept.append(l)
    return kept, info


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

INVISIBLE_RE = re.compile("[­​‌‍⁠﻿ ]")
HYPHEN_BREAK_RE = re.compile(r"(\w)-\s*\n\s*([a-z])")
INLINE_HYPHEN_RE = re.compile(r"\b([A-Za-z]{2,})- ([a-z]{2,})\b")  # "secur- ity" inside a joined line


def normalize(text: str, stats: Counter) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = INVISIBLE_RE.sub(lambda m: " " if m.group() == " " else "", text)
    text = text.replace("‐", "-").replace("‑", "-")
    text, n = HYPHEN_BREAK_RE.subn(r"\1\2", text)
    stats["hyphen_breaks_joined"] += n

    def join_inline(m):
        a, b = m.group(1), m.group(2)
        # only join if the halves are not real words on their own (keep "self- employed" safe)
        if a.lower() in {"self", "non", "co", "re", "pre", "post", "part", "full"}:
            return m.group(0)
        stats["hyphen_breaks_joined"] += 1
        return a + b

    text = INLINE_HYPHEN_RE.sub(join_inline, text)
    text = re.sub(r"[ \t]+", " ", text)
    # strip(" \t") not strip(): keep \f page breaks; keep the indent of nested bullets ("  - ")
    text = "\n".join("  - " + l.strip(" \t")[2:] if re.match(r"^[ \t]+- ", l) else l.strip(" \t")
                      for l in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Personal data: removed before hashing, chunking and indexing
# ---------------------------------------------------------------------------

# Names found by the manual audit are stored only as sha256 of the lower-cased name (data/pii.json), so the
# repository never contains them. They are found by hashing every 2- and 3-word sequence of the text.
PII_NAME_HASHES = ({n["sha256"] for n in json.loads(PII_CONFIG.read_text())["names"]}
                   if PII_CONFIG.exists() else set())
NAME_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def _hash_name(words: list[str]) -> str:
    return hashlib.sha256(" ".join(w.lower() for w in words).encode()).hexdigest()


def find_audited_names(text: str) -> list[tuple[int, int]]:
    """(start, end) spans of 2-3 consecutive words whose hash is in data/pii.json."""
    words = list(NAME_WORD_RE.finditer(text))
    spans = []
    for i in range(len(words)):
        for n in (2, 3):
            seq = words[i:i + n]
            if len(seq) < n or any(not text[a.end():b.start()].isspace() for a, b in zip(seq, seq[1:])):
                continue
            if _hash_name([m.group() for m in seq]) in PII_NAME_HASHES:
                spans.append((seq[0].start(), seq[-1].end()))
    return spans


PROJECT_LEADS_RE = re.compile(r"(?im)^[#\s-]*Project Leads?:.*$\n?")          # councillor names per project
CLLR_RE = re.compile(r"\b(?:Cllr|Clr)\.?\s+[A-Z][\w'-]+(?:\s+(?:[A-Z][\w'-]+|&))*")
ORG_WORDS = r"(?:Wilton|Wiltshire|Salisbury|Town|Council|County|Parish|The|Council\w*)\b"
ROLE_NAME_RE = re.compile(rf"\b((?:Town\s+)?Clerk|Mayor|Chair(?:man)?|RFO),\s+(?!{ORG_WORDS})[A-Z][a-z]+\s+(?!{ORG_WORDS})[A-Z][a-z]+\b")
MOBILE_RE = re.compile(r"\b07\d{3}\s?\d{3}\s?\d{3}\b")                      # personal mobiles
PERSONAL_EMAIL_RE = re.compile(r"\b[\w.+-]+@(?:gmail|hotmail|outlook|yahoo|icloud|btinternet|live)\.[\w.]+", re.I)


def redact_pii(text: str, stats: Counter) -> str:
    text, n = PROJECT_LEADS_RE.subn("", text)
    stats["pii_project_lead_lines"] += n
    text, n = CLLR_RE.subn("a councillor", text)
    stats["pii_councillor_names"] += n
    text, n = ROLE_NAME_RE.subn(r"\1", text)                       # "Clerk, Jane Doe" -> "Clerk"
    stats["pii_role_names"] += n
    text, n = MOBILE_RE.subn("[phone removed]", text)
    stats["pii_mobile_numbers"] += n
    text, n = PERSONAL_EMAIL_RE.subn("[email removed]", text)
    stats["pii_personal_emails"] += n
    spans = find_audited_names(text)
    for a, b in sorted(spans, reverse=True):
        text = text[:a] + "[name removed]" + text[b:]
    stats["pii_known_names"] += len(spans)
    return text


def pii_leftovers(text: str) -> list[str]:
    """Final check on the output: anything here means a rule is missing."""
    hits = CLLR_RE.findall(text) + MOBILE_RE.findall(text) + PERSONAL_EMAIL_RE.findall(text)
    hits += [text[a:b] for a, b in find_audited_names(text)]
    return hits


def content_hash(text: str) -> str:
    canon = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha256(canon.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Metadata: title, type, date, version
# ---------------------------------------------------------------------------

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}
MON_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
NOISE_WORDS = {"approved", "adopted", "final", "redacted", "updated", "revised", "wtc", "online",
               "copy", "fc", "the"}


def _month_num(s: str) -> int:
    s = s.lower()[:3]
    return next(v for k, v in MONTHS.items() if k.startswith(s))


def clean_title(raw: str) -> str:
    t = re.sub(r"\.pdf$", "", raw, flags=re.I)
    t = re.sub(r"^\d+\.?-?", "", t)               # "17.-", "25-"
    t = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", t)     # "FireSafetyPolicy" -> "Fire Safety Policy"
    t = re.sub(r"\bCo-option\b", "Co_option", t, flags=re.I)
    t = re.sub(r"[-]+", " ", t)
    t = re.sub(rf"\b{MON_RE}\b", " ", t, flags=re.I)
    t = re.sub(r"\b(19|20)\d{2}\b|\b\d{6,8}\b|\b\d{1,2}\b", " ", t)
    words = [w for w in t.split() if w.lower() not in NOISE_WORDS]
    t = " ".join(words).strip()
    t = t.replace("Saftey", "Safety").replace("DIgnity", "Dignity").replace("Co_option", "Co-option").replace("_", " ")
    return t[:1].upper() + t[1:] if t else raw


def guess_type(file: str, title: str) -> str:
    f = file.lower()
    if "html/" in f:
        return "web_page"
    if "foi" in f or "eir" in f:
        return "foi_response"
    if any(w in f for w in ("budget", "fees", "asset-register", "reserves", "investment",
                            "financial-regulations", "internal-control")):
        return "financial"
    if any(w in f for w in ("standing-orders", "scheme-of-delegation", "code-of-conduct", "procedure")):
        return "governance"
    return "policy"


def find_date(doc: Doc, head_text: str, info: dict) -> tuple[str | None, str | None]:
    """Most specific evidence first: file name, text header, page metadata, upload folder."""
    name = Path(doc.file).stem
    m = re.search(rf"{MON_RE}[-_ ]?((?:19|20)\d{{2}})", name, re.I)
    if m:
        return f"{m.group(2)}-{_month_num(m.group(1)):02d}", "filename"
    m = re.search(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)", name)  # 11052026 = 11 May 2026
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{m.group(3)}-{m.group(2)}", "filename"
    m = re.search(r"(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)", name)     # 110526 = 11 May 2026
    if m and 1 <= int(m.group(2)) <= 12:
        return f"20{m.group(3)}-{m.group(2)}", "filename"
    for m in re.finditer(r"(?:date|adopted|approved|reviewed|updated)[^\n]{0,25}?\b" + MON_RE +
                         r"\s*((?:19|20)\d{2})", head_text, re.I):
        around = head_text[max(0, m.start() - 25):m.end()].lower()
        if re.search(r"next review|review date|review due|due for review|to be reviewed", around):
            continue  # "Next review date January 2028" is not the document's date
        return f"{m.group(2)}-{_month_num(m.group(1)):02d}", "text"
    if info.get("modified"):
        return info["modified"][:7], "html_modified"
    m = re.search(r"((?:19|20)\d{2})[-_ ]((?:19|20)?\d{2})", name)   # 2022-2023
    if m:
        return m.group(1), "filename"
    m = re.search(r"\b((?:19|20)\d{2})\b", name)
    if m:
        return m.group(1), "filename"
    m = re.match(r"D:(\d{4})(\d{2})", info.get("pdf_mod") or "")
    if m:
        return f"{m.group(1)}-{m.group(2)}", "pdf_metadata"
    m = re.search(r"/uploads/(\d{4})/(\d{2})/", doc.url)
    if m:
        return f"{m.group(1)}-{m.group(2)}", "upload_folder"  # weakest: when the file was uploaded
    return None, None


def find_version(head_text: str) -> str | None:
    m = re.search(r"\bversion(?:\s*(?:no\.?|number))?\s*[:\-]?\s*(\d+(?:\.\d+)?)\b", head_text, re.I)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Dedup and versions
# ---------------------------------------------------------------------------

def shingles(text: str, k: int = 5) -> set:
    w = re.findall(r"\w+", text.lower())
    return {tuple(w[i:i + k]) for i in range(max(0, len(w) - k + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def title_key(title: str) -> set[str]:
    stop = {"policy", "and", "of", "the", "a", "for", "wilton", "town", "council"}
    return {w for w in re.findall(r"[a-z]+", title.lower()) if w not in stop}


def recency_key(d: Doc) -> tuple:
    """(year, month, upload folder). A year-only date borrows its month from the upload folder,
    and the upload folder breaks ties: the later upload of the same policy is the current one."""
    up = re.search(r"/uploads/(\d{4})/(\d{2})/", d.url)
    upload = f"{up.group(1)}-{up.group(2)}" if up else ""
    year, _, month = (d.date or "").partition("-")
    if not month and up and up.group(1) == year:
        month = up.group(2)
    return (year, month, upload)


def dedup(docs: list[Doc]) -> None:
    # 1. exact duplicates by content hash
    seen: dict[str, Doc] = {}
    for d in docs:
        if d.status != "indexed":
            continue
        if d.content_sha256 in seen:
            d.status, d.duplicate_of = "duplicate", seen[d.content_sha256].doc_id
            log.warning("DUPLICATE  %s == %s (same content hash)", d.doc_id, d.duplicate_of)
        else:
            seen[d.content_sha256] = d

    live = [d for d in docs if d.status == "indexed"]
    sh = {d.doc_id: shingles(d.text) for d in live}
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            if a.status != "indexed" or b.status != "indexed":
                continue
            j = jaccard(sh[a.doc_id], sh[b.doc_id])
            tsim = jaccard(title_key(a.title), title_key(b.title))
            newer, older = (a, b) if recency_key(a) >= recency_key(b) else (b, a)
            # 2. near-duplicates: same text with tiny edits -> keep the newer one only
            if j >= NEAR_DUP_JACCARD:
                older.status, older.duplicate_of = "near_duplicate", newer.doc_id
                log.warning("NEAR-DUP   %s ~ %s (jaccard %.2f) -> keep newer %s",
                            older.doc_id, newer.doc_id, j, newer.doc_id)
            # 3. versions: same policy, different text -> keep both, mark the older as superseded
            elif tsim >= VERSION_TITLE_SIM and a.doc_type == b.doc_type and a.format == b.format:
                older.superseded_by = newer.doc_id
                newer.supersedes.append(older.doc_id)
                log.warning("VERSIONS   %s (%s) superseded by %s (%s); title sim %.2f, text jaccard %.2f",
                            older.doc_id, older.date, newer.doc_id, newer.date, tsim, j)


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
CLAUSE_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s")
SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'])")


def split_sections(text: str) -> list[dict]:
    """Sections = text between headings, with the heading path (h1 > h2) kept."""
    sections, cur = [], []
    stack: list[tuple[int, str]] = []   # (level, heading): a new heading pops every level >= its own
    path: list[str] = []
    page = 1
    start_page = 1

    def close():
        body = "\n".join(cur).strip()
        if body:
            sections.append({"path": list(path), "text": body, "page": start_page})

    for line in text.split("\n"):
        if line == "\f":
            page += 1
            continue
        m = HEADING_RE.match(line)
        if m:
            close()
            cur = []
            start_page = page
            level = len(m.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, m.group(2).strip()))
            path = [h for _, h in stack]
            continue
        if not cur:
            start_page = page
        cur.append(line)
    close()
    return sections


def _paragraphs(text: str) -> list[str]:
    paras = [p.strip("\n").rstrip() for p in re.split(r"\n[ \t]*\n", text) if p.strip()]
    out = []
    for p in paras:
        # one list item / clause per line: keep them as separate units so a split never cuts one in half
        lines = p.split("\n")
        if len(lines) > 1 and sum(_is_item(l) for l in lines) >= len(lines) / 2:
            out += lines
        else:
            out.append(" ".join(lines))
    return out


def _split_long(unit: str, max_tokens: int) -> list[str]:
    if n_tokens(unit) <= max_tokens:
        return [unit]
    parts, cur = [], ""
    for s in SENT_SPLIT_RE.split(unit):
        if cur and n_tokens(cur + " " + s) > max_tokens:
            parts.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        parts.append(cur)
    # a single sentence longer than the budget: hard split by tokens
    final = []
    for p in parts:
        ids = ENC.encode(p)
        final += [ENC.decode(ids[i:i + max_tokens]) for i in range(0, len(ids), max_tokens)]
    return final


def _is_item(u: str) -> bool:
    return bool(re.match(rf"^(- |\| |{MARKER}\s)", u.lstrip()))


def group_lists(units: list[str], max_tokens: int) -> list[str]:
    """'X must:' + '- a' + '- b' becomes one unit when it fits, so a list never loses its intro."""
    out: list[str] = []
    i = 0
    while i < len(units):
        u = units[i]
        if u.rstrip().endswith(":") and i + 1 < len(units) and _is_item(units[i + 1]):
            j = i + 1
            while j < len(units) and _is_item(units[j]):
                j += 1
            block = "\n".join(units[i:j])
            if n_tokens(block) <= max_tokens:
                out.append(block)
                i = j
                continue
        out.append(u)
        i += 1
    return out


def chunk_structured(doc: Doc, max_tokens: int = MAX_TOKENS, min_tokens: int = MIN_TOKENS) -> list[dict]:
    """Split on headings; pack whole paragraphs / list items / clauses up to max_tokens.
    Tiny sections are merged into the next one so no chunk is just a heading."""
    sections = split_sections(doc.text)
    merged: list[dict] = []
    carry = None
    for s in sections:
        if carry:
            heading = " > ".join(carry["path"][-1:])
            path = s["path"]
            # siblings ("Aims and Objectives" + "The Local Area"): the label names both sections
            if carry["path"] and len(carry["path"]) == len(path) and carry["path"][:-1] == path[:-1]:
                path = path[:-1] + [f"{carry['path'][-1]} + {path[-1]}"]
            s = {**s, "path": path, "page": carry["page"],
                 "text": (f"{heading}\n\n{carry['text']}\n\n" if heading else carry["text"] + "\n\n") + s["text"]}
            carry = None
        if n_tokens(s["text"]) < min_tokens:
            carry = s
            continue
        merged.append(s)
    if carry:
        if merged:
            merged[-1]["text"] += "\n\n" + carry["text"]
        else:
            merged.append(carry)

    chunks = []
    for s in merged:
        units: list[str] = []
        for p in _paragraphs(s["text"]):
            units += _split_long(p, max_tokens)
        units = group_lists(units, max_tokens)
        packed: list[str] = []
        cur: list[str] = []
        for u in units:
            if cur and n_tokens("\n".join(cur + [u])) > max_tokens:
                packed.append("\n".join(cur))
                cur = []
            cur.append(u)
        if cur:
            packed.append("\n".join(cur))
        # a tiny tail ("- one last list item") goes back into the previous chunk if it nearly fits
        if len(packed) > 1 and n_tokens(packed[-1]) < min_tokens and \
                n_tokens(packed[-2] + "\n" + packed[-1]) <= max_tokens + min_tokens:
            packed[-2:] = [packed[-2] + "\n" + packed[-1]]
        chunks += [(s, t) for t in packed]

    out = []
    for i, (s, text) in enumerate(chunks):
        clauses = sorted(set(CLAUSE_RE.findall("\n" + text.replace("\n", "\n"))) |
                         set(re.findall(r"(?m)^(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s", text)),
                         key=lambda c: [int(x) for x in c.split(".")])
        out.append({
            "section": " > ".join(s["path"]) or None,
            "clauses": clauses,
            "page": s["page"] if doc.format == "pdf" else None,
            "text": text,
        })
    return out


def chunk_fixed(doc: Doc, size: int = FIXED_TOKENS, overlap: int = FIXED_OVERLAP) -> list[dict]:
    ids = ENC.encode(doc.text.replace("\f", ""))
    step = size - overlap
    return [{"section": None, "clauses": [], "page": None, "text": ENC.decode(ids[i:i + size])}
            for i in range(0, max(1, len(ids) - overlap), step)]


def chunk_quality(chunks: list[dict]) -> dict:
    """Cheap structural signals for the README comparison."""
    if not chunks:
        return {}
    toks = [n_tokens(c["text"]) for c in chunks]
    starts_clean = sum(bool(re.match(r"^([A-Z#\-|(\"']|\d)", c["text"].lstrip())) for c in chunks)
    ends_clean = sum(c["text"].rstrip().endswith((".", ":", "|", ")", "?", "!")) or
                     bool(re.search(r"\n- [^\n]+$", c["text"])) for c in chunks)
    return {
        "chunks": len(chunks),
        "avg_tokens": round(sum(toks) / len(toks)),
        "min_tokens": min(toks),
        "max_tokens": max(toks),
        "start_at_boundary_pct": round(100 * starts_clean / len(chunks)),
        "end_at_sentence_pct": round(100 * ends_clean / len(chunks)),
        "with_section_pct": round(100 * sum(bool(c.get("section")) for c in chunks) / len(chunks)),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def process(entry: dict) -> Doc:
    d = Doc(file=entry["file"], url=entry["url"], format=entry["format"], file_sha256=entry["sha256"],
            synthetic=entry.get("synthetic", False))
    path = DATA / entry["file"]
    stats: Counter = Counter()

    if d.format == "pdf":
        pages, info = extract_pdf(path, stats)
        pages = strip_headers_footers(pages, stats)
        merge_title(pages, stats)
        pages = [fix_lists(p, stats) for p in pages]
        raw = "\n\f\n".join("\n".join(p) for p in pages)
        d.pages = info["pages"]
    elif d.format == "html":
        lines, info = extract_html(path, stats)
        raw = "\n".join(fix_lists(lines, stats))
    else:
        raise ValueError(f"unsupported format {d.format}")

    d.text = redact_pii(normalize(raw, stats), stats)
    # keep the page breaks as standalone \f lines so chunks know their page
    d.text = re.sub(r"\n*\f\n*", "\n\f\n", d.text)
    plain = d.text.replace("\f", "")
    d.content_sha256 = content_hash(plain)

    if d.format == "pdf":
        pdf_title = info.get("pdf_title", "")
        from_name = clean_title(Path(d.file).name)
        good = pdf_title and len(pdf_title) > 5 and not re.search(r"\.docx?$|microsoft|untitled", pdf_title, re.I)
        # The metadata title is often a leftover from a template or a working file
        # ("BURNTWOOD TOWN COUNCIL", "EW General handbook SM"): trust it only when it
        # shares at least half of the key words of the file name.
        name_words = title_key(from_name)
        agrees = bool(good) and len(title_key(pdf_title) & name_words) >= max(1, len(name_words) / 2)
        if good and not agrees:
            log.warning("TITLE      metadata title %r does not match the file name, using %r", pdf_title, from_name)
        d.title = pdf_title.strip() if agrees else from_name
    else:
        d.title = re.sub(r"\s*[-–|]\s*Wilton Town Council\s*$", "", info.get("html_title", "")).strip()
    d.doc_type = guess_type(d.file, d.title)
    head = plain[:3000]
    d.date, d.date_source = find_date(d, head, info)
    d.version = find_version(head)

    chars = len(plain)
    if chars < 200:
        d.status = "empty"
    d.stats = {"chars": chars, "tokens": n_tokens(plain), **dict(stats)}
    return d


def test_doc_entries() -> list[dict]:
    """The synthetic test documents, as manifest entries. Committed (we wrote them), unlike the council's files."""
    return [{"file": str(f.relative_to(DATA)), "url": f"test://wilton-rag/{f.name}", "format": "html",
             "sha256": hashlib.sha256(f.read_bytes()).hexdigest(), "synthetic": True}
            for f in sorted(TEST_DOCS.glob("*.html"))]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", metavar="TEXT",
                    help="process only files whose name contains TEXT, print chunks, write nothing")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug log: headings, dropped lines, chunks")
    ap.add_argument("--no-test-docs", action="store_true", help="leave out the synthetic test documents")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")

    if not MANIFEST_IN.exists():
        log.error("no %s - run `python download.py` first", MANIFEST_IN.relative_to(ROOT))
        return 1
    entries = json.loads(MANIFEST_IN.read_text())["documents"]
    if not args.no_test_docs:
        entries += test_doc_entries()
    if args.only:
        entries = [e for e in entries if args.only.lower() in e["file"].lower()]
        log.info("--only %r: %d file(s), dry run (no files written)", args.only, len(entries))
    log.info("ingest %s: %d files from %s", PIPELINE_VERSION, len(entries), MANIFEST_IN.relative_to(ROOT))
    t0 = time.time()

    docs: list[Doc] = []
    for i, e in enumerate(entries, 1):
        t = time.time()
        try:
            d = process(e)
        except Exception as exc:
            log.error("[%2d/%d] FAIL %s: %s", i, len(entries), e["file"], exc)
            continue
        s = d.stats
        extras = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in s.items()
                           if k not in ("chars", "tokens") and v)
        log.info("[%2d/%d] %-4s %-62s %s", i, len(entries), d.format, d.file[-62:],
                 f"{d.pages}p " if d.pages else "")
        log.info("        title=%r type=%s date=%s (%s) version=%s | %d chars, %d tokens | %.1fs",
                 d.title, d.doc_type, d.date, d.date_source, d.version, s["chars"], s["tokens"], time.time() - t)
        if extras:
            log.info("        cleaned: %s", extras)
        if d.status == "empty":
            log.warning("        EMPTY: only %d chars of text - not indexed (needs OCR?)", s["chars"])
        docs.append(d)

    log.info("dedup + version detection over %d documents", len(docs))
    dedup(docs)

    PROCESSED.mkdir(parents=True, exist_ok=True)
    all_chunks, all_fixed = [], []
    for d in docs:
        if d.status != "indexed":
            continue
        meta = {
            "doc_id": d.doc_id, "title": d.title, "source_url": d.url, "file": d.file,
            "format": d.format, "doc_type": d.doc_type, "date": d.date, "version": d.version,
            "doc_sha256": d.content_sha256, "is_current": d.superseded_by is None,
            "superseded_by": d.superseded_by, "synthetic": d.synthetic, "pipeline": PIPELINE_VERSION,
        }
        chunks = chunk_structured(d)
        for n, c in enumerate(chunks):
            c_text = c["text"]
            all_chunks.append({"chunk_id": f"{d.doc_id}#{n:03d}", **meta, "section": c["section"],
                               "clauses": c["clauses"], "page": c["page"],
                               "tokens": n_tokens(c_text), "text": c_text})
            log.debug("    chunk %s#%03d  %3d tok  [%s]", d.doc_id, n, n_tokens(c_text), c["section"])
        for n, c in enumerate(chunk_fixed(d)):
            all_fixed.append({"chunk_id": f"{d.doc_id}#f{n:03d}", **meta, "tokens": n_tokens(c["text"]),
                              "text": c["text"]})
        d.stats["chunks"] = len(chunks)
        n_sections = len({c["section"] for c in chunks})
        d.stats["sections"] = n_sections
        if d.stats["tokens"] > 500 and n_sections < 2:
            log.warning("FLAT DOC  %s: %d tokens but %d section(s) - headings not detected, "
                        "chunks fall back to size-only packing", d.doc_id, d.stats["tokens"], n_sections)
        log.info("chunked  %-55s %3d chunks (fixed baseline: %d)", d.doc_id[:55], len(chunks),
                 sum(1 for f in all_fixed if f["doc_id"] == d.doc_id))

    leaks = [(c["chunk_id"], h) for c in all_chunks for h in pii_leftovers(c["text"])]
    pii_total = sum(v for d in docs for k, v in d.stats.items() if k.startswith("pii_"))
    log.info("personal data removed: %d item(s) in %d document(s)", pii_total,
             sum(any(k.startswith("pii_") and v for k, v in d.stats.items()) for d in docs))
    for cid, h in leaks:
        log.error("PII LEFT  %s: %r", cid, h)

    if args.only:
        for c in all_chunks:
            print(f"\n----- {c['chunk_id']}  {c['tokens']} tok  section={c['section']!r}  page={c['page']}")
            print(c["text"])
        return 0

    with DOCS_OUT.open("w") as f:
        for d in docs:
            f.write(json.dumps({"doc_id": d.doc_id, "title": d.title, "url": d.url, "format": d.format,
                                "doc_type": d.doc_type, "date": d.date, "version": d.version,
                                "status": d.status, "text": d.text}, ensure_ascii=False) + "\n")
    for path, rows in ((CHUNKS_OUT, all_chunks), (CHUNKS_FIXED_OUT, all_fixed)):
        with path.open("w") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    comparison = {"structured": chunk_quality(all_chunks), "fixed": chunk_quality(all_fixed)}
    status = Counter(d.status for d in docs)
    manifest = {
        "pipeline": PIPELINE_VERSION,
        "params": {"max_tokens": MAX_TOKENS, "min_tokens": MIN_TOKENS, "fixed_tokens": FIXED_TOKENS,
                   "fixed_overlap": FIXED_OVERLAP, "near_dup_jaccard": NEAR_DUP_JACCARD,
                   "tokenizer": "cl100k_base"},
        "counts": {"files": len(entries), "processed": len(docs), **status,
                   "chunks": len(all_chunks), "by_format": dict(Counter(d.format for d in docs
                                                                         if d.status == "indexed"))},
        "chunking_comparison": comparison,
        "documents": [{"doc_id": d.doc_id, "file": d.file, "url": d.url, "title": d.title,
                       "doc_type": d.doc_type, "date": d.date, "date_source": d.date_source,
                       "version": d.version, "status": d.status, "duplicate_of": d.duplicate_of,
                       "superseded_by": d.superseded_by, "supersedes": d.supersedes,
                       "synthetic": d.synthetic,
                       "file_sha256": d.file_sha256, "content_sha256": d.content_sha256,
                       "stats": d.stats} for d in docs],
    }
    MANIFEST_OUT.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    log.info("-" * 72)
    log.info("done in %.1fs: %d files -> %s", time.time() - t0, len(entries), dict(status))
    log.info("chunks: %d structured, %d fixed-size baseline", len(all_chunks), len(all_fixed))
    for name, q in comparison.items():
        log.info("  %-10s %s", name, q)
    log.info("written: %s, %s, %s, %s", *(p.relative_to(ROOT) for p in
             (CHUNKS_OUT, CHUNKS_FIXED_OUT, DOCS_OUT, MANIFEST_OUT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
