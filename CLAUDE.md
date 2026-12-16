# Instructions for coding agents (Claude Code) in wilton-rag

A RAG and tool-calling agent over the public documents of Wilton Town Council, built step by step for a course.
README.md describes the system, REPORT.md the measured results, PROBLEMS.md every problem found and how it was
fixed. Read the part of README.md you are changing before changing it.

These rules were collected from the work on the agent block (steps 1-4); each one comes from a mistake that
happened (the PROBLEMS.md number is given). Until step 4 they lived in Claude Code's private memory and in the
owner's messages; this file puts them in the repository.

## How to work with the owner

- **Step by step.** The owner splits a task into parts (1a, 1b, ...) and checks each one. Do one part, show what
  was done and how it was checked, and ask before the next. Ask when a decision is the owner's (a design choice,
  a requirement that conflicts with a request); do not ask about things the code or the docs answer.
- **Commit only when asked**, on the working branch, with a message that says what changed and what was measured.
  Never push unless asked.
- **English** in code, docs and replies (the assignments are pasted in Ukrainian; they are only the task).
- **Say when you were wrong.** A wrong claim (P14: a copyright argument against Langfuse; P33: a "problem" that a
  careless probe made up) is corrected in PROBLEMS.md, not left standing.

## Never commit

- **Document text.** The council's website is "All rights reserved": no chunk, passage or answer text in tracked
  files except the saved eval answers already committed. `traces/`, `outbox/`, `feedback/`, `data/raw/`,
  `data/processed/`, `data/chunks*.jsonl` and the Chroma index are gitignored; keep them so.
  `financial-regulations-chunks.json` at the root contains document text: it is gitignored, never add it.
- Secrets (`.env`). Use `git add -A . ':!financial-regulations-chunks.json'` or name the files. Never print `.env`
  or a diff of it, even to check an edit: compare without output (P41: a `diff` put the OpenRouter key in a session).

## Code conventions

- **Prompts and tool descriptions are versioned** (`prompts/agent_vN.md`, `prompts/tools_vN.json`). Never edit a
  version that results were made with: copy it to the next number, change only what the evidence asks for, and add
  a CHANGELOG entry (the problem, the task, the change). Text that code adds to a prompt (memory.py, feedback.py)
  is listed in the CHANGELOG too.
- **Every model call** sets `reasoning: {"enabled": false}` and a `max_tokens`, and checks `finish_reason`.
  Haiku reasons by default; hidden reasoning ate the token limit twice (REPORT.md E4, P32).
- **Nothing fails silently.** A tool error, a schema change, a failed summary or a provider failure becomes a status
  or an event in the trace (P11, P25, P32). When in doubt, keep data (over budget) rather than drop it.
- **Safety lives in code, not only in the prompt:** confirmation before a side effect, tools offered per mode,
  preferences from feedback checked by a regex, access groups on the MCP server (P21, P26, fb05).
- Pydantic schemas for tool input and output; `extra="forbid"` on input.

## Every feature ships with a way to inspect it

- A readable view of a run: `python agent.py --trace "..."` and `--replay traces/<file>.json` show what the model
  got, what it asked for, what came back, why it stopped, and what the memory held. Extend them with each feature,
  without being asked (P13: the loop and faults were first shipped with raw JSON only).
- A command the owner can run by hand, given in the summary of the part.

## Checking your own work

- `python evals/agent_checks.py`: offline checks, no API key, no cost. Add a check for every new rule in code,
  including a check that the scorer fails a bad run. Run before saying a part is done.
- `python evals/agent_eval.py [--only ids] [--repeat N] [--tools-via mcp]`: the live task set
  (`evals/agent_tasks.jsonl`, deterministic checks, about $0.003 a task). Prompt changes are measured on the
  **whole** set, several runs (a change aimed at two tasks broke a third twice: P19, P23). Save the results of a
  version as `evals/results/agent_agent_vN.*` before the next.
- `python evals/agent_eval.py --offline --check`: what CI runs on every push (`.github/workflows/evals-offline.yml`).
- `python -m pytest` (`make test`): the API and the async agent (block 4), offline: the model is replaced through
  `dependency_overrides` or a scripted client, Redis is fakeredis, and a fixture fails any network connection. Add a
  test with every API rule, and check that it can fail (P42: two tests could not).
- **Read the replay of passing runs too.** Three tests passed while the behaviour was wrong (P30: the injection was
  never read; P31: an old rule presented as current; P32: a memory that had lost the fact). An injection test must
  check the model actually saw the injection (`requires_seen`).
- **When a test fails, read the source before blaming the agent.** Twice the test was wrong (P9: a real conflict in
  the council's documents; REPORT.md E2). Change a test only with the reason written in the task's `why` and in
  PROBLEMS.md.
- **A probe must copy the real call.** P33 was a "problem" made by a hand-written request without the agent's
  settings.
- Before a live run, check the OpenRouter balance (`agent_eval.py` does it): running out mid-eval scored 12 runs as
  agent failures (P25).

## Logging problems

Every problem found during the work goes into PROBLEMS.md: the next number, the part (1a ... 3d), a row in the
table with a status (✅ fixed, 🔓 open, ⚠️ accepted), and a section: found by, problem, fix, how it was checked.
Problems found by the owner are logged the same way, with what the owner asked for.

## Parallel agents

A second agent works in its own git worktree (`.claude/worktrees/`, gitignored), starting from the current state,
and never commits. Merging is done by the main agent: prompt versions and PROBLEMS.md numbers are renumbered so
that both histories stay true (step 2: its agent_v4 became agent_v5, its P23-P26 became P27-P29), and its checks
are re-run in the main checkout before the merge is reported.
