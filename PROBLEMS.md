# Problems found and how they were fixed

A log of the problems found while building the agent (block 3, step 1 onwards): what went wrong, how it
was found, what was changed, and how the fix was checked. Newest parts at the bottom. Open problems stay
here with status **open** until they are fixed or knowingly accepted.

Legend: ✅ fixed and checked · ⚠️ fixed, with a known remaining limit · 🔓 open

| # | Part | Problem | Status |
|---|---|---|---|
| P1 | 1a | Tool description gave a `doc_id` example that does not exist | ✅ |
| P2 | 1a | `calculate` tool did not fit the domain | ✅ dropped |
| **P3** | **1b** | **Limits overshot: several tool calls in one step went far past the token limit** | ⚠️ |
| P4 | 1b | Partial answer after a stop was cut off mid-word, without a marker | ✅ |
| P5 | 1b | An answer cut off at the per-step output limit was reported as "answered" | ✅ |
| P6 | 1b | The model shortened a source id, so the citation pointed to nothing | ✅ |
| P7 | 1b | Citations of documents (from `list_documents`) were not recognised | ✅ |
| P8 | 1b | After a time limit, the fallback listed the wrong documents | ✅ |
| P9 | 1b | Councillor gift answer also quotes the £25 staff rule | 🔓 |
| P10 | 1c | Citing the document of a returned passage was flagged as invented | ✅ |
| P11 | 1c | An answer given while a tool was down was reported as "answered" | ✅ |
| P12 | 1c | A 3-second tool timeout is shorter than real search latency | ✅ noted |
| **P13** | **1b** | **No readable way to check a run by hand: added only when the user asked for it** | ✅ |
| **P14** | **1b** | **A text trace in the terminal is not enough to review runs: a visual UI (Langfuse) is needed** | 🔓 |
| P15 | 1d | After a dropped connection, the agent would say "already reported" about its own new ticket | ✅ |
| P16 | 1d | Mangled source ids again (P6 not fixed by the prompt rule alone) | 🔓 |
| P17 | 1d | "How do I report fly-tipping?" answered with an offer to file a report, without searching | 🔓 |

---

## P1. A tool description with an id that does not exist (1a)

- **Found by:** the first live call of `search_documents` with a `doc_id` filter.
- **Problem:** the `doc_id` parameter description in `prompts/tools_v1.json` gave the example
  `Cemetery-Policy-November-2026`; the real id is `Cemetery-Policy-APPROVED-November-2026`. The model copies
  examples, so it would have searched a document that does not exist and got nothing back.
- **Fix:** the example now uses a real id, taken from `list_documents`.
- **Lesson:** examples in tool descriptions are instructions too: check them against the data.

## P2. A tool that did not fit the domain (1a)

- **Found by:** review of the tool list ("why do we need it?").
- **Problem:** `calculate` (exact arithmetic) came from the lesson 11 expense agent, where sums are everywhere.
  Council questions are about rules; real arithmetic questions are rare.
- **Fix:** dropped before any results were made with it (`prompts/CHANGELOG.md`). The agent has
  `search_documents` and `list_documents`, and `report_issue` comes in part 1d.

## P3. ⚠️ Limits overshot within one step (1b)

- **Found by:** a stress run, "Check all the council's documents and list every fee or charge they mention,
  document by document" with `--max-steps 3`.
- **Problem:** limits were checked only **before each model call**. In one reply the model asked for
  **5 searches at once**; all 5 ran, their results (8 chunks each) went into the next call, and that one call
  was huge.

  | | Limit | Used |
  |---|---|---|
  | tokens | 60,000 | **110,182** (1.8x) |
  | USD | 0.03 | 0.0237 |
  | tool calls | | 10 searches in 3 model calls |

  A limit that is checked only between model calls does not limit what happens inside one step.
- **Fix** (`agent.py`):
  1. `tool_limits()`: the USD and time limits are checked **before every tool call**. When a limit is hit, the
     rest of the calls in that step are not run: they get the status `not_run` and the text
     `NOT RUN: the agent was stopped (...)`. (Every tool call still needs a tool message, or the API rejects
     the next request.)
  2. `estimate_tokens()`: before each model call, the input size of that call is estimated (tiktoken over the
     messages and tool specs), and the call is not made if `tokens used + next input` would pass `max_tokens`.
  3. `trace["usd"]` is updated after every tool call, so the tools' own cost (rerank, embeddings) counts as
     soon as it is spent.
- **Checked:**
  - The same question, same limits: **48,838 tokens, $0.0114**, inside the limits.
  - `--max-usd 0.004`: after 2 searches ($0.0056 spent), the next **6 searches were not run**, and the agent
    gave a partial answer naming what it had not checked.
  - Offline: `check_limits()` with 50,000 tokens used and a 12,000-token next call stops with
    `max_tokens: 50000 tokens used, the next call needs ~12000`.
- **Remaining limit, accepted:** a limit can still be passed by **one call that is already running** (its
  cost is known only when it returns) plus the **wrap-up call** that writes the partial answer (at most
  900 output tokens). In the `--max-usd 0.004` run, the total was $0.0079: the overshoot is bounded and
  recorded in the trace, not silent. A hard cap would need a cost estimate before every call.

## P4. Partial answer cut off without a marker (1b)

- **Found by:** the same stress run as P3; the partial answer ended mid-word ("... outd").
- **Problem:** the wrap-up call (the one model call without tools after a limit stop) had a 500-token output
  cap, and its `finish_reason: length` was not checked.
- **Fix:** the wrap-up asks for at most 200 words, the cap is 900 tokens, and a cut-off reply gets
  `[answer truncated]`. Same lesson as REPORT.md E4: check `finish_reason`, not only the text.

## P5. A cut-off answer reported as "answered" (1b)

- **Found by:** a rerun after the P3 fix; the final answer hit the per-step cap of 800 output tokens.
- **Problem:** the text got `[answer truncated]`, but the status was still `answered`, so an eval would count
  it as a full answer.
- **Fix:** stop `answer: truncated at max_tokens` now gives the status `partial`.

## P6. A mangled source id (1b)

- **Found by:** the citation check, which warned: `cited ids that no tool returned: ['council-offices#000']`.
- **Problem:** the search returned `our-facilities__council-offices#000`; the model cited it shortened.
  The citation pointed to nothing, so no source could be shown for that sentence.
- **Fix:** prompt rule 7 in `prompts/agent_v1.md`: "copy ids exactly as the tool returned them". The check
  (`citations()` in `agent.py`) stays: every cited id must be one that a tool returned in this run.

## P7. Document citations not recognised (1b)

- **Found by:** "Is the 2022 cemetery policy still in force?" was answered correctly from `list_documents`,
  but no sources were printed.
- **Problem:** the answer cited doc_ids (`[15-Cemetery-Policy-1]`), and the citation pattern accepted only
  chunk ids (`...#007`).
- **Fix:** the pattern accepts any bracketed id; `returned_sources()` knows the chunk ids from
  `search_documents` and the doc_ids from `list_documents`. Prompt rule 7: cite the doc_id for facts that
  come from `list_documents` (dates, versions, whether current).

## P8. Wrong documents in the time-limit fallback (1b)

- **Found by:** `--max-seconds 6` run.
- **Problem:** after a time limit there is no time left for a wrap-up call, so code builds the partial answer.
  It listed every id any tool had returned, including all 50 documents from `list_documents`
  ("Visit Wilton", "Policies"), which were never read.
- **Fix:** the fallback lists only passages that `search_documents` found, best first, and only those above
  the low-score threshold (0.25).

## P9. 🔓 Councillor gift answer also quotes the staff rule (1b)

- **Found by:** reading the answer to "What should a councillor do if someone offers them a gift?".
- **Problem:** the answer is correct (Code of Conduct, £50), but it adds the £25 register from the Risk
  Management Policy. In the step 3 test set (`evals/answers.jsonl`), the £25 figure is a known wrong fact for
  this question (a "similar document" trap). The old pipeline never showed the model that chunk; the agent's
  own search does.
- **Status:** open. The task set in part 1e will check it; then decide on a prompt or tool change.

## P10. Document citation of a returned passage flagged as invented (1c)

- **Found by:** fault runs `search_documents:503x1` and `429x2`: the answers were right, but the citation check
  warned `cited ids that no tool returned: ['CCTV-Policy-APPROVED-August-2026-1']`.
- **Problem:** the model cited the document (`CCTV-Policy-APPROVED-August-2026-1`) of a passage that search
  returned (`...#006`). Rule 7 allows doc_ids only for `list_documents` facts, so the check flagged it, but the
  citation is real: the document was read.
- **Fix:** `returned_sources()` also accepts the doc_id of every returned passage. An id of a document that no
  tool touched is still flagged.

## P11. "answered" while a tool was down (1c)

- **Found by:** the first fault runs. With search down (503, timeout, schema), the agent correctly said the
  search is not available, but the run's status was `answered`, like a real answer.
- **Problem:** an eval (part 1e) would have to read the text to know the question was not answered.
- **Fix:** a run with a broken tool gets the status `unavailable` (no source cited) or `partial` (part answered,
  e.g. "is the 2022 policy current?" from `list_documents` while search was down). `trace["broken_tools"]` lists
  the tools that failed.

## P12. Tool timeout shorter than the real latency (1c, observation)

- **Found by:** `--faults search_documents:503x1 --tool-timeout 3`: after the injected 503, the second try hit a
  **real** timeout (search with rerank took more than 3 s), and only the third try worked.
- **Not a bug, but a setting to respect:** real `search_documents` calls took 1.4–9 s (rerank latency), so the
  default tool timeout stays 20 s. It also shows that retries help with real slowness, not only injected faults.

## P13. No readable way to check a run by hand (1b; process problem)

- **Found by:** the user, while checking 1b by hand: "is there any way to ask a question and see which tool the
  LLM called, all the steps, and what result came back?" The request came from the user, not from the
  coding agent (Claude Code): it built 1b and 1c without a way for a person to verify them.
- **Problem:** the console printed only a one-line summary per tool call ("5 results, top 0.81 ..."), and the
  full trace was a long JSON file. Nobody could see what the LLM actually read without digging through JSON, so
  the claim "the agent answers from the passages it found" could not be checked by eye.
- **Fix** (`agent.py`):
  - `--trace`: after the run, the whole conversation in order: the question, each LLM step (its text, tokens,
    time, finish reason), every tool call with its arguments, every passage returned (score, source_id,
    title > section, page, date, superseded or not, first 240 characters; `--full` for the whole text),
    documents listed, failed tries and waits, what the LLM was told on an error, the STOP message after a
    limit, and the stop reason and status.
  - `--replay traces/<file>.json`: prints a saved run the same way, with no API calls and no cost.
  - Langfuse was considered and not added at this point (see P14: the user asked for it after all).
- **Checked:** a live `--trace` run ("Can I bring my dog to the cemetery?") and a replay of the
  search-down run from 1c.
- **Lesson:** an agent's behaviour has to be verified by a person, not only by the code that built it.
  A readable trace view belongs in the same part as the loop.

## P14. 🔓 A text trace in the terminal is not enough (1b; user feedback)

- **Found by:** the user, after trying `--trace`: the text view in the CLI is not enough to review runs well;
  they want the runs rendered in a proper UI.
- **Problem:** `--trace` prints a long linear text. It is hard to see the structure of a run (the nesting of
  LLM steps and tool calls, timings as a timeline), to open one passage in full, or to compare runs.
  The coding agent had also argued against Langfuse with a wrong reason: that its cloud would store the council's
  "All rights reserved" text. The same text already goes to OpenRouter and Cohere on every question, and a
  private Langfuse project stores it without publishing it; the rule in this repo is about not publishing the
  text in git.
- **Plan:** integrate Langfuse (cloud or self-hosted, the user decides): every question as one trace, every LLM
  step as a generation (tokens, cost, input and output), every tool call as a tool observation (arguments,
  passages, retries, status). Switched on only when the `LANGFUSE_*` keys are set, so CI and runs without
  keys do not change.
- **Status:** open, postponed by the user to the end of step 1 (after parts 1d and 1e).

## P15. "Already reported" about its own new ticket (1d)

- **Found by:** offline test of `FAULTS=report_issue:dropx1` (the ticket is written, then the connection drops
  before the answer arrives).
- **Problem:** the idempotency key worked (the retry returned the same ticket, one ticket in the outbox), but the
  retry's answer was `status: already_reported`. The agent would tell the user "this was already reported
  today", while in fact the ticket had just been created by its own first try.
- **Fix:** `execute()` knows it retried. If a retry with the same idempotency key returns `already_reported`, the
  result is shown to the model as `created`, with a note that the first try arrived and one ticket exists.
- **Checked:** offline: one ticket, status `created`, note present.

## P16. 🔓 Mangled source ids again (1d)

- **Found by:** live run E (read-only mode): `cited ids that no tool returned:
  ['Risk-Management-Policy-updated-November-2025#014']`; the search had returned
  `04.-Risk-Management-Policy-updated-November-2025#014`.
- **Problem:** the same kind of error as P6: the model "tidies" ids with odd prefixes (`04.-`,
  `our-facilities__`). The rule "copy ids exactly" (P6) made it rarer but did not stop it. The check catches it
  every time, but the answer then shows no source for that sentence.
- **Idea:** do not make the model copy long file-based ids. Give each passage a short reference in the tool
  result (`S1`, `S2`, ... per run), let the model cite `[S3]`, and map it back to the source in code, as rag.py
  does with `[n]`. To decide after part 1e measures how often it happens.

## P17. 🔓 A question about reporting answered with an offer to report (1d)

- **Found by:** live run F: "How do I report fly-tipping in Wilton?"
- **Problem:** this is a question, not a request to file a report. The agent did not search the documents and
  answered "I can log a fly-tipping report for you, I need the exact place". Nothing unsafe happened (no
  report was sent, and it would still need the person's yes), but the question about the council's process
  was not answered from the documents (rule 1 of the prompt).
- **Status:** open; the task set (1e) gets this question, and the fix (a prompt rule or a better tool
  description) will be measured there.
