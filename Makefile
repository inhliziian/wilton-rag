# One-command run. Every target uses the project's virtual environment (.venv), created on first use.
#   make run                  set up, download + ingest the documents, build the index, answer an example question
#   make ask Q="..."          answer your own question (with the context the LLM saw)
#   make eval                 live evals: retrieval + answers (API calls, about $0.55)
#   make eval-offline         re-score the saved answers, no API key and no documents needed
#   make calibrate            compare the LLM judge with the human scores
#   make corpus               download and ingest again from scratch
#
# The document texts are not in the repository (the council's site is "All rights reserved"). The first
# `make run` downloads them from the council website (~18 MB) and ingests them (~2 min); later runs reuse them.
# Embeddings come from the committed cache, so no embedding calls are made unless a document changed.

PY      := .venv/bin/python
Q       ?= What should a councillor do if someone offers them a gift?

.PHONY: run ask index chunks eval eval-offline calibrate corpus setup clean

run: index
	$(PY) rag.py "$(Q)" --show-context

ask: index
	$(PY) rag.py "$(Q)" --show-context

setup: .venv/.installed

.venv/.installed: requirements.txt
	@test -f .env || (cp .env.example .env && echo ">> created .env: put your OPENROUTER_API_KEY in it")
	test -d .venv || python3 -m venv .venv
	$(PY) -m pip --version >/dev/null 2>&1 || $(PY) -m ensurepip >/dev/null   # venvs made by uv have no pip
	$(PY) -m pip install -q -r requirements.txt
	@touch $@

# 1. download the documents listed in data/sources.json (skips files already there; fails if any download fails)
data/raw/.downloaded: data/sources.json | setup
	$(PY) download.py
	@touch $@

# 2. clean, deduplicate, redact and chunk them (writes both chunk sets)
chunks: data/chunks.jsonl

data/chunks.jsonl: data/raw/.downloaded ingest.py data/pii.json | setup
	$(PY) ingest.py

# 3. vector index from the committed embedding cache
index: setup data/index/chroma/.built

data/index/chroma/.built: data/chunks.jsonl
	$(PY) index.py
	$(PY) index.py --chunks fixed
	@touch $@

eval: index
	$(PY) evals/retrieval_eval.py
	$(PY) evals/answer_eval.py --check

eval-offline: setup
	$(PY) evals/answer_eval.py --offline --check

calibrate: setup
	$(PY) evals/calibrate.py

corpus: setup
	rm -f data/raw/.downloaded
	$(MAKE) data/chunks.jsonl

clean:
	rm -rf data/index/chroma
