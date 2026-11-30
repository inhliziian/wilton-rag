# One-command run. Every target uses the project's virtual environment (.venv), created on first use.
#   make run                  set up, build the index, answer an example question
#   make ask Q="..."          answer your own question (with the context the LLM saw)
#   make eval                 live evals: retrieval + answers (API calls, about $0.55)
#   make eval-offline         re-score the saved answers, no API key needed
#   make calibrate            compare the LLM judge with the human scores
#   make corpus               re-download and re-ingest the documents (not needed: chunks are committed)

PY      := .venv/bin/python
Q       ?= What should a councillor do if someone offers them a gift?

.PHONY: run ask index eval eval-offline calibrate corpus setup clean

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

index: setup data/index/chroma/.built

data/index/chroma/.built: data/chunks.jsonl data/chunks_fixed.jsonl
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
	$(PY) download.py
	$(PY) ingest.py

clean:
	rm -rf data/index/chroma
