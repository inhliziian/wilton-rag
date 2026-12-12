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
