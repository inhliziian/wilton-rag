# One-command run. Every target uses the project's virtual environment (.venv), created on first use.
#   make run                  set up, download + ingest the documents, build the index, then chat with the agent
#                             (any number of questions; /good, /bad, /memory, /forget, exit). Its search and list
#                             tools run on the MCP server, which the agent starts itself (stdio)
#   make run Q="..."          the same, one question, then exit
#   make mcp                  only the MCP server (stdio), for another client: Claude Code, Claude Desktop, Inspector
#   make checks               the agent's offline checks (no key, no cost)
#   make agent-eval           live: the agent task set, local + over MCP (API calls, about $0.25)
#   make ask Q="..."          the block 2 RAG pipeline (rag.py), with the context the LLM saw
#   make eval                 live evals of the RAG pipeline: retrieval + answers (about $0.55)
#   make eval-offline         re-score the saved answers and agent runs + the offline checks; no key, no documents
#   make calibrate            compare the LLM judge with the human scores
#   make corpus               download and ingest again from scratch
#
# The document texts are not in the repository (the council's site is "All rights reserved"). The first
# `make run` downloads them from the council website (~18 MB) and ingests them (~2 min); later runs reuse them.
# Embeddings come from the committed cache, so no embedding calls are made unless a document changed.

PY      := .venv/bin/python
Q       ?=
RAG_Q   := $(if $(Q),$(Q),What should a councillor do if someone offers them a gift?)

.PHONY: run mcp checks agent-eval ask index chunks eval eval-offline calibrate corpus setup clean

run: index
	@if [ -n "$(Q)" ]; then $(PY) agent.py "$(Q)" --tools-via mcp; \
	else $(PY) agent.py --chat --tools-via mcp; fi

mcp: index
	$(PY) mcp_server.py

checks: setup
	$(PY) evals/agent_checks.py

agent-eval: index
	$(PY) evals/agent_eval.py --check
	$(PY) evals/agent_eval.py --tools-via mcp --check

ask: index
	$(PY) rag.py "$(RAG_Q)" --show-context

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

data/chunks.jsonl: data/raw/.downloaded ingest.py data/pii.json $(wildcard data/test_docs/html/*.html) | setup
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
	$(PY) evals/agent_checks.py
	$(PY) evals/agent_eval.py --offline --check
	$(PY) evals/agent_eval.py --offline --tools-via mcp --check

calibrate: setup
	$(PY) evals/calibrate.py

corpus: setup
	rm -f data/raw/.downloaded
	$(MAKE) data/chunks.jsonl

clean:
	rm -rf data/index/chroma
