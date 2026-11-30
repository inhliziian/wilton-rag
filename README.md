# Wilton Town Council RAG

A retrieval-augmented question answering system over the public documents of
[Wilton Town Council](https://www.wiltontowncouncil.gov.uk/) (Wiltshire, UK): policies,
financial regulations, standing orders, FOI responses and the council's web pages.
Answers must cite the document and section they come from, and say "I don't know"
when the documents do not cover the question.

Status: **step 1 (corpus, ingestion, chunking) done.** Index, RAG and evals are next.

```
documents (PDF / HTML) -> cleaning -> chunks + metadata -> vector DB (hybrid + rerank) -> answer with sources -> evals in CI
           download.py      ingest.py ------------------>   (step 2)                      (step 3)            (step 4)
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Python 3.10+
pip install -r requirements.txt
python download.py        # fetch the corpus into data/raw/ (about 18 MB, ~2 min)
python ingest.py          # clean, deduplicate, chunk -> data/chunks.jsonl
python ingest.py -v       # same, with every heading, dropped line and chunk in the log
python ingest.py --only Biodiversity   # one document, prints its chunks, writes nothing
```

## Corpus

| | |
|---|---|
| Source | wiltontowncouncil.gov.uk, public documents only |
| Documents | 77 indexed: 49 PDF, 28 HTML pages |
| Excluded | 15, each with a reason in `data/sources.json` (blank forms, link-only pages, pages that list councillors or staff) |
| Raw files | not in git; `download.py` fetches them and records URL, size, sha256 and time in `data/manifest.json` |

## Ingestion (`ingest.py`)

Per document: **extract -> strip headers/footers -> fix lists -> normalize -> remove personal data -> metadata -> dedup -> chunk**.
Every file is logged with its title, type, date, version, size and what was cleaned.

**Extraction**
- PDF (PyMuPDF): headings from font size and bold, plus short plain label lines
  ("Background", "The Local Area") that Word documents use as headings. A run of such lines
  with no text between them is an address or a form, not headings, and is demoted.
  Tables become `| a | b |` rows (cell by cell, so words keep their spaces); tables of contents are dropped.
  Page breaks are kept, so every chunk knows its page.
- HTML (BeautifulSoup): only `<main>`; the hero banner, breadcrumb, navigation, forms, scripts
  and cookie text are dropped. `<h1-6>` become `#` headings, `<li>` become `- ` items.

**Cleaning**
- Headers and footers: lines that repeat at the top or bottom of at least 40% of pages, and bare page numbers.
- Lists: a marker alone on its line (`•`, `1.1`, `a)`) is joined to its text; all bullet styles become `- `,
  Word's second-level `o` becomes a nested `  - `; clause numbers (`18.2.`) are kept because they are cited.
- Normalization: NFKC, invisible characters, hyphenated line breaks, wrapped lines, whitespace.

**Deduplication and versions**
- Exact duplicates: sha256 of the normalized text.
- Near-duplicates: word 5-shingle Jaccard >= 0.9; only the newer copy is indexed.
- Versions of the same policy (similar title, different text): both are indexed, the older one gets
  `is_current: false` and `superseded_by`. Found: two Cemetery Policies (2022 vs Nov 2026) and two
  Highways Request Policies (both 2026; the later upload wins). Retrieval can filter on `is_current`.

### Personal data

The corpus is public, but it still names living people. `redact_pii()` runs before hashing and
chunking, so nothing personal reaches the index:

| What | How |
|---|---|
| Councillor names ("Project Leads: Cllr A & Cllr B") | line removed; any other `Cllr <Name>` -> "a councillor" |
| Staff name after a role ("Clerk, Jane Doe") | -> "Clerk" |
| Personal mobile numbers (`07...`) | -> `[phone removed]` |
| Personal email domains (gmail, hotmail, ...) | -> `[email removed]` |
| Names found by a manual audit | listed with a reason in `data/pii.json` -> `[name removed]` |

Kept on purpose: organisational contacts (`clerk@wiltontowncouncil.gov.uk`, the office phone and
postcode, helplines), company names, and historical figures on the heritage pages.
After chunking, every chunk is scanned again and any match is logged as `PII LEFT` (0 in the current run).
This is a pattern-plus-audit approach, not a named-entity model: a new document can bring a new name,
which then goes into `data/pii.json`.

## Chunking strategy

**Structure-aware chunking: split at headings, then pack whole paragraphs, list items and clauses
up to 450 tokens.**

1. Split the document into sections at headings; each section keeps its heading path,
   e.g. `Financial Regulations > 18. Preferred suppliers register`.
2. A section under 60 tokens is merged into the next one (the label names both: `Aims and Objectives + The Local Area`).
3. Inside a section, pack whole units up to 450 tokens. A unit is never cut unless it alone is
   longer than 450 tokens; then it is split at sentence ends.
4. A list stays with the sentence that introduces it ("The Council is responsible for the following land:").
5. A tail under 60 tokens goes back into the previous chunk. No overlap: chunks end at real boundaries.

**Why this fits these documents**
- Council policies are numbered sections and clauses (`9. Petty Cash` -> `9.1 ...`). A section is the natural
  answer unit: "what is the petty cash rule?" maps to one section.
- Citations: each chunk carries `section`, `clauses` and `page`, so an answer can cite
  "Financial Regulations §18.2, p.15".
- Lists are a large part of the text ("Employees must: - ... - ..."); a fixed-size cut often separates the
  items from the sentence that gives them meaning.
- 450 tokens fits a typical section with its list (median chunk ~180 tokens) and leaves room for 5-8 chunks
  in the answer context.

**Comparison with fixed-size chunks** (450 tokens, 50 overlap, same cleaned text, all 77 documents):

| | Structured | Fixed-size |
|---|---|---|
| Chunks | 874 | 513 |
| Average tokens | 213 | 420 |
| Starts at a clean boundary | **96%** | 33% |
| Ends at the end of a sentence | **88%** | 35% |
| Has section metadata | **98%** | 0% |

Example, `Biodiversity-Policy.pdf`: fixed-size gives 2 chunks, the first ending mid-sentence
("...in accordance with its"); structured gives 4 chunks, one per section, and the
"What the Town Council will do" list stays whole. Both chunk sets are written
(`data/chunks.jsonl`, `data/chunks_fixed.jsonl`); step 2 compares them on retrieval (recall@k / MRR).

**Known limits**
- Four documents have no detectable headings (`FLAT DOC` in the log). Two of them are one list or one table,
  and two HTML pages are lists of place cards; size-only packing is acceptable there.
- Heading detection is heuristic; a few chunks carry a slightly wrong `section`.
- Footnote markers stay glued to words (`earth1`).

### Chunk format (`data/chunks.jsonl`)

```json
{"chunk_id": "Financial-Regulations-APPROVED-August-2026-1#023", "doc_id": "...", "title": "Financial Regulations",
 "source_url": "https://...pdf", "format": "pdf", "doc_type": "financial", "date": "2026-08", "version": "1.3",
 "doc_sha256": "...", "is_current": true, "superseded_by": null, "section": "18. Preferred suppliers register",
 "clauses": ["18.1", "18.2"], "page": 15, "tokens": 403, "text": "18.1. The Council may establish ..."}
```

`doc_type` is one of `policy`, `financial`, `governance`, `foi_response`, `web_page`.
`date` comes from the file name, the document header, the page metadata or the upload folder (in that order),
and `data/ingest_manifest.json` records which one was used.

## Files

| Path | What |
|---|---|
| `download.py` | downloads the corpus listed in `data/sources.json`, writes `data/manifest.json` |
| `ingest.py` | the ingestion pipeline described above |
| `data/sources.json` | every source URL, and the reason when one is excluded |
| `data/pii.json` | names removed by the personal-data audit, with reasons |
| `data/chunks.jsonl` | structure-aware chunks (what gets indexed) |
| `data/chunks_fixed.jsonl` | fixed-size baseline, for comparison only |
| `data/processed/docs.jsonl` | cleaned full documents |
| `data/ingest_manifest.json` | per-document status, dates, versions, duplicates, cleaning stats |
