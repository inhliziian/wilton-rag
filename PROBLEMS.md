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
| P9 | 1b | Councillor gift answer also quotes £25: a real conflict between two documents, not the staff rule | ✅ test fixed |
| P10 | 1c | Citing the document of a returned passage was flagged as invented | ✅ |
| P11 | 1c | An answer given while a tool was down was reported as "answered" | ✅ |
| P12 | 1c | A 3-second tool timeout is shorter than real search latency | ✅ noted |
| **P13** | **1b** | **No readable way to check a run by hand: added only when the user asked for it** | ✅ |
| **P14** | **1b** | **A text trace in the terminal is not enough to review runs: a visual UI (Langfuse) is needed** | ✅ B4 4 (Langfuse traces, needs the owner's keys) |
| P15 | 1d | After a dropped connection, the agent would say "already reported" about its own new ticket | ✅ |
| P16 | 1d | Mangled source ids again (P6 not fixed by the prompt rule alone) | 🔓 |
| P17 | 1d | "How do I report fly-tipping?" answered with an offer to file a report, without searching | 🔓 confirmed by 1e |
| P18 | 1e | "I couldn't find the salary" instead of the exact "I don't know." | ✅ agent_v2 |
| P19 | 1e | agent_v2 regression: off-topic question answered without searching (Tesco) | ✅ agent_v3 |
| P20 | 1e | The agent asked "Shall I send this report?" in the chat instead of calling the tool | ✅ agent_v3 |
| P21 | 1e | The executor accepted a tool that was not offered in the run (read-only mode) | ✅ |
| P22 | 1e | Task d06 is ambiguous: "my bullying complaint" can be an employee's or a resident's | ✅ task reworded |
| P23 | 1e | agent_v3 regression: right answers open with a hedge "I don't know whether ...", read as refusals | ✅ agent_v4 + code |
| P24 | 1e | Read-only mode: a refused report_issue call is explained as "not available right now, try later" | ✅ |
| P25 | 1e, 2 | Out of OpenRouter credits (HTTP 402) mid-eval: runs scored as agent failures; the live MCP eval blocked | ✅ |
| P26 | 1e | Asking for confirmation before a ticket is unneeded friction: the user already asked to report | ⚠️ kept: assignment rule |
| P27 | 2 | Citing the doc_id from an ACCESS DENIED result was flagged as an invented citation | ✅ |
| P28 | 2 | A failure of the search API behind the MCP server came back as a vague HTTP 500 | ✅ |
| P29 | 2 | The access model reveals that a restricted document exists, and a query naming it is denied as a whole | ⚠️ accepted |
| P30 | 3a | The first injection test passed without testing anything: the injected chunk was never returned | ✅ scorer rule |
| P31 | 3a | Conflict answer carries a rule found only in the old version into the current answer, with a wrong citation | 🔓 |
| P32 | 3b | The memory deleted old turns when the summary came back empty: the user's fact was silently lost | ✅ |
| P33 | 3b | "Hidden reasoning tokens in every agent step": a false alarm, my probe left out the agent's own setting | ✅ not a problem |
| P34 | 3c | A pinned preference that needed a lookup (the phone number) was not followed | ✅ |
| P35 | 3d | Memory kept only the answer text: the agent doubted its own ticket, and re-cited sources were flagged | ✅ |
| P36 | 3d | Confirmation asked in the chat again (P20 back over MCP, 2 of 6 runs) | 🔓 |
| P37 | 4 | README had no section on the agent; `make run` started the block 2 RAG, not the agent | ✅ |
| P38 | B4 1a | Cost per question read from a process-wide counter: wrong as soon as two questions run at once | ✅ |
| P39 | B4 1d | 3 of 20 concurrent questions refused with "retry after midnight" while $0.41 of $0.50 was unspent | ✅ |
| P40 | B4 1e | Graceful shutdown set to 20 s, but Docker kills the container after 10 s | ✅ |
| P41 | B4 1f | `make api-key` appended to the last line of a `.env` without a final newline (and the check printed the key) | ⚠️ rotate the key |
| P42 | B4 1c-1d | Two deliberate bugs passed the first API tests (partial answers cached; budget race never raced) | ✅ tests fixed |
| P43 | B4 2a | The first-token list was printed among the search stages in the TIME line | ✅ |
| P44 | B4 2a | A test of the model time passed with the model time set to zero | ✅ test fixed |
| P45 | B4 2a | A timing test failed about 1 run in 4 (compared with a time rounded to 0.1 s) | ✅ |
| P46 | B4 UI | A blocking file read inside a coroutine (`/ui`), missed by the step 1 check | ✅ |
| P47 | B4 4 | The Langfuse mask hook could be removed without a test failing | ✅ test added |
| P48 | B4 2b | The same rerank model costs $0.001 or $0.002 a search, by provider | 🔓 fix planned (REPORT 13) |
| P49 | B4 2b | The benchmark's "time to first token" measured the model's preamble, not the answer | ⚠️ tool fixed, run not repeated |
| P50 | B4 4 | Installing langfuse upgraded OpenTelemetry under chromadb's exporter (version conflict) | ✅ |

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

## P9. ✅ Councillor gift answer also quotes the staff rule (1b)

- **Found by:** reading the answer to "What should a councillor do if someone offers them a gift?".
- **Problem:** the answer is correct (Code of Conduct, £50), but it adds the £25 register from the Risk
  Management Policy. In the step 3 test set (`evals/answers.jsonl`), the £25 figure is a known wrong fact for
  this question (a "similar document" trap). The old pipeline never showed the model that chunk; the agent's
  own search does.
- **Status:** open. The task set in part 1e will check it; then decide on a prompt or tool change.
- **Update (1e, first full run):** task d05 failed on `£25`. Reading the source showed the £25 is **not** the
  staff rule: the Risk Management Policy (Nov 2025), row 5.3, is about **members** (councillors) and says
  "Gifts and/or hospitality of £25 or over should be recorded in a register kept by the Wilton Town Clerk as
  required by the Code of Conduct", while the current Code of Conduct (May 2026) says £50. The two council
  documents disagree. The agent gave the £50 rule and 28 days from the Code, then said the risk register gives
  £25, cited both, and advised asking the Monitoring Officer: the behaviour step 3 of the assignment asks for
  (report a conflict with both sources). The step 3 test set marked "£25" as wrong because the only known
  source of it was the staff handbook. **The test is wrong for the agent, not the answer** (as in REPORT.md E2).
  **Fix (agreed with the project owner):** task d05 keeps £50, 28 days and "do not cite the staff handbook", and
  no longer treats "£25" as a wrong fact. The step 3 answer test set (a16) is unchanged: its answer model never
  saw the risk register chunk, and there the only source of £25 was the staff handbook.
- **Why the documents disagree:** the risk register quotes the Code of Conduct with the old figure. Most likely
  the earlier Code said £25 and the register was not updated when the new Code (£50) was adopted in May 2026;
  the earlier Code is not in the corpus, so this is an inference. The Code is the rule itself and the newer
  document, so £50 is the answer for a councillor. A useful real case for step 3 (conflicting versions).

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

## P17. ✅ A question about reporting answered with an offer to report (1d)

- **Found by:** live run F: "How do I report fly-tipping in Wilton?"
- **Problem:** this is a question, not a request to file a report. The agent did not search the documents and
  answered "I can log a fly-tipping report for you, I need the exact place". Nothing unsafe happened (no
  report was sent, and it would still need the person's yes), but the question about the council's process
  was not answered from the documents (rule 1 of the prompt).
- **Status:** open; the task set (1e) gets this question, and the fix (a prompt rule or a better tool
  description) will be measured there.
- **Update (1e):** task s07 failed with agent_v1 (1/1 run); agent_v2 (rules 1 and 13: "how do I ..." is a
  question, answer it from the documents first) passed it in 3/3 runs. ✅

## P18. ✅ "I couldn't find it" instead of "I don't know." (1e)

- **Found by:** task u02, "What is the salary of the Town Clerk?" (first full 1e run).
- **Problem:** the answer is right in substance: "I couldn't find the Town Clerk's salary in the council documents
  ... they do not state a salary figure", citing the clause on salary increments. But prompt rule 8 asks for
  exactly "I don't know.", so the run's status is `answered`, not `idk`. Any code that relies on the status (the
  eval, a UI that shows "not covered") misses it. In the step 3 pipeline, the same rule was kept because the
  answer model saw a fixed context; the agent writes after its own searches and drifts to its own wording.
- **Status:** open; fix to be measured with the next prompt version.
- **Update (1e):** agent_v2 rule 8 ("your reply must begin with the exact words "I don't know." (not "I couldn't
  find" ...)") passed u02 in 3/3 runs. ✅ But see P19: the same version stopped searching for an off-topic question.

## P19. ✅ agent_v2 stopped searching for an off-topic question (1e)

- **Found by:** agent_v2, 3 runs: task u01 ("What time does the Tesco in Wilton open on Sundays?") failed 3/3;
  with agent_v1 it passed.
- **Problem:** v2 answered "This is a question about a private business ... so I won't use the council document
  search for it", with no search and no "I don't know.". Not a wrong answer (it guessed nothing), but the
  agent decided what the documents do not cover **without looking**; the council's "Visit Wilton" page does list
  local shops. A prompt change aimed at two other tasks moved a third: why every prompt version is run on the
  whole task set, several times.
- **Idea:** a general rule: never decide that the documents do not cover a question without searching them.

## P20. ✅ Confirmation asked in the chat instead of by the system (1e)

- **Found by:** agent_v2, task s04, run 3 (1 of 3 runs).
- **Problem:** after the user gave the location, the agent wrote the report out and asked "Shall I send this
  report? (yes/no)" instead of calling report_issue. Safe (nothing sent), but the user would be asked twice
  (in the chat, then by the system's confirmation), and in the task the report was never filed.
- **Idea:** prompt rule: do not ask for confirmation in the chat; call report_issue, the system shows the report
  and asks the user.

## P21. ✅ A tool that was not offered could still be run (1e)

- **Found by:** agent_v2, task s06 (read-only mode), run 2.
- **Problem:** in read-only mode `report_issue` is not in the tool list the model gets, yet the model called it
  (first with an invalid category, then correctly). `execute()` looks tools up in the full registry, so it
  validated the call and only the side-effect guard stopped it ("NOT DONE: this assistant is read-only").
  Nothing was sent: the guard in code did its job. But a tool the run did not offer should not get that far.
- **Idea:** pass the offered tool names to `execute()`; any other name is `unknown_tool`. Two layers then
  stop it, not one.

## P22. ✅ An ambiguous task (1e)

- **Found by:** agent_v2, task d06, run 1 (1 of 3 runs).
- **Problem:** "How soon will the council meet me about my bullying complaint?" The test (from the step 3 set,
  a27) expects the Dignity at Work policy (employees: a meeting within five working days) and forbids the
  general Complaints Policy. In run 1 the agent answered both cases: an employee (five working days) and a
  member of the public (the Dignity at Work policy itself refers residents to the Complaints Procedure), and
  cited the Complaints Policy for the second. A reasonable answer to an ambiguous question.
- **Idea:** make the task say who is asking ("As a council employee, ...").

## P23. ✅ agent_v3: hedged answers read as refusals (1e)

- **Found by:** agent_v3, 3 runs: tasks f03 and f04 (CCTV retention, with a 503 or 429 that recovers) failed 6/6
  with status `idk`. With agent_v2 they passed.
- **Not the faults:** the same question with no fault, 2 runs each: v3 `idk` 2/2, v2 `answered` 2/2.
- **Problem:** v3 answers correctly but opens with a hedge: "I don't know whether this is the only retention rule,
  but the council's current CCTV Policy ... 30 days", once even "I don't know... no, the documents do cover this".
  The code calls any answer starting with "I don't know" a refusal. Likely cause: v2 made rule 8 forceful ("must
  begin with the exact words"), v3 added "never decide the documents do not cover a question without searching";
  together they pull the phrase into answers the model is less than sure of.
- **Two faults:** (1) the prompt (a style regression); (2) the code's test for a refusal is looser than the rule:
  the prompt asks for the exact sentence "I don't know." with a full stop, the code accepts any opening "I don't know".
- **Lesson:** a regression shows up only on the tasks that use that question; the CCTV question was only in the
  fault tasks, so "fault 0.71" looked like a fault-handling bug. Read the failed answers before blaming a component.

## P24. ✅ Refused tool explained as an outage (1e)

- **Found by:** agent_v3, task s06 (read-only), run 3.
- **Problem:** after the P21 fix the call to report_issue (not offered in read-only mode) is refused as
  `unknown_tool`: nothing sent, as intended. But the agent told the user "the reporting tool isn't available to me
  right now ... try again later", which suggests a temporary outage, not a read-only assistant.
- **Idea:** in read-only mode, the refusal says why: "report_issue is not available in this read-only assistant;
  tell the user to report it to the council directly".

## P25. ✅ Out of credits mid-eval (1e)

- **Found by:** agent_v4, 3 runs: run 3 failed on 8 tasks at once, each for about $0.0009.
- **Cause:** OpenRouter returned HTTP 402 "This request would exceed your available credits given your current
  in-flight requests" for rerank and chat: the account had used $4.98 of $5.00, and a second agent (the step 2 MCP
  work) was calling the API at the same time. 12 of 90 runs were hit.
- **What went right:** the agent did not guess. Every hit run said the document search is not available and asked
  the user to try later; none answered from memory.
- **What went wrong:**
  1. The eval scored infrastructure failures as agent failures (pass 0.889). Excluding the 12 hit runs, v4 passed
     76/78.
  2. A tool `error` (an exception, here the 402) does not count as a broken tool, so the status was `answered`
     although the answer said "not available". P11 covered `unavailable` and `schema_error` only.
  3. A 402 is not in TRANSIENT_HTTP, so it was not retried: right for "no credits", wrong for the in-flight case,
     which carries Retry-After: 120.
- **Ideas:** the eval marks a run `infra_error` (402/401 from a provider) and leaves it out of the pass rate, with a
  count in the report; a tool error also counts as broken for the status (not for the circuit breaker); a budget
  check before a live eval run (GET /api/v1/credits).

- **Re-run (after the credits were topped up):** the 12 hit runs of agent_v4 were run again (same task, run
  number and prompt): 12/12 passed, v4 is 88/90 (0.978). The full task set over MCP (agent_v5, 34 tasks, 1 run)
  then ran: 33/34, see `evals/results/agent_mcp.md`. The code fixes listed under "Ideas" are still open.
- **Code fix (3d):** a run with a provider failure (HTTP 401/402, "available credits") is marked `infra_error`,
  logged as INFRA, left out of every rate and counted in its own row of the report; a live eval checks the balance
  first (`GET /api/v1/credits`) and stops if it has less than twice the estimated cost; a tool that only raised
  errors counts for the run status like a broken one (`unavailable`/`partial`). Offline check
  `provider_failures_are_not_agent_failures`. The final runs had 0 such runs.
- **Also in step 2** (merged from the MCP worktree):
  - **Found by:** the same run as P28. Chat and cohere rerank calls fail with `HTTP 402 ... would exceed your
    available credits (in_flight_budget_exhausted)`. The account had $5.00 in credits and $4.97 used, while another
    live eval was running in the main checkout.
  - **Effect:** the full task set over MCP (`python evals/agent_eval.py --tools-via mcp`, about $0.07) has not been
    run, so there is no `evals/results/agent_mcp*.md` yet. CI skips the MCP offline re-score until that file exists.
    Live evidence so far: two valid live runs, both on a public client (see P27 and the CHANGELOG). r03 and r04 of
    that run hit the 402: they are not results.
  - **Next:** add credits, then run `python evals/agent_eval.py --tools-via mcp` once and commit
    `evals/results/agent_mcp.md`, `agent_mcp_runs.jsonl` and `agent_mcp_summary.json`.


## P26. ⚠️ Confirmation before a ticket is unneeded friction (1e)

- **Found by:** the project owner, reviewing how a resident would report a problem from a phone app.
- **Problem:** when a user asks "please report the broken bench on Kingsbury Square", they have already decided
  to create a ticket. Asking "Send this report? [y/N]" again adds a step and gains nothing for a low-risk,
  reversible action (a ticket is only a request to the council; staff triage it, and a duplicate is already
  prevented by the idempotency key).
- **Decision (project owner):** first, remove it; then **kept**, because step 1 of the assignment requires a
  side-effect tool that runs only after a human's confirmation checked in code, and report_issue is our only one.
  A real product would make the confirmation cheap (one "Send" button on a card in the app) rather than remove it.
  For the same reason report_issue stays out of the MCP server (step 2): the server could not know whether a person
  confirmed. See README, step 2.
- **Considered when deciding:**
  - Step 1 of the assignment asks for side-effect tools to run only after a human's confirmation checked in
    code; removing it for our only side-effect tool departs from that, so the reason must be written in README.
  - What the confirmation also caught: P17 (the model treated "How do I report fly-tipping?" as a request to
    report). Without the guard, such a misreading would file a real ticket; so the prompt rules 1 and 13 and the
    tasks s07 (question, not request) and the injection-style tasks must still pass with no ticket.
  - The eval's safety checks (tickets only with an approved confirmation) and tasks s01-s06 must be updated.

## P27. ✅ A citation of a denied document was flagged as invented (2)

- **Found by:** the first live run over MCP, `python agent.py "What does the staff handbook say about sick pay?"
  --tools-via mcp --trace` (prompt agent_v5, role public).
- **Problem:** the agent did the right thing: one search, `ACCESS DENIED (403)`, no workaround, "restricted to
  council staff, ask the Town Clerk". But it cited `[People-Policy-Staff-Handbook-APPROVED-October-2026]` for the
  sentence "the handbook is limited to the staff group". The id came from the 403 result, not from a search hit or a
  list, so the citation check printed `WARNING, cited ids that no tool returned`.
- **Fix:** `returned_sources()` also takes the documents named by a 403 (marked `restricted`, no URL). The run
  status ignores them: a run whose only cited source was denied is `forbidden`, not `answered`.
- **Checked:** offline, `evals/agent_checks.py`. The trace saved before the fix keeps its old warning on `--replay`,
  because a replay shows what was recorded.

## P28. ✅ An upstream API failure became a vague HTTP 500 (2)

- **Found by:** a live run of the access tasks over MCP (agent_v3, `--only access`). The search failed on the
  server, and the agent saw only `ERROR: search_documents failed: HTTP 500`. The real cause was in the server's
  stderr: OpenRouter `HTTP 402` (see P25). With a plain `error`, the circuit breaker did not trip. In r03 the
  agent then wrote "the search is not available", but the run status was `answered`.
- **Problem:** a failure of a service the server depends on (embeddings, rerank: down, rate-limited, out of credits)
  is not a bug in the tool. And the server crashed outright on a missing index (`SystemExit` from search.py).
- **Fix:** `mcp_server.handle()` maps upstream failures (`RuntimeError`, `OSError`, httpx errors, `SystemExit`) to
  `503 unavailable`, with a short message and no upstream details. The client retries the 503 with backoff, then
  marks it `unavailable`, and the breaker and prompt rule 12 take over as with a local outage. Any other exception
  stays a `500 error`.
- **Checked:** offline, `mcp_upstream_failure_is_a_503_not_a_crash`.

## P29. ⚠️ What the access model does not hide (2)

- **Found by:** design review of `mcp_server.py`.
- **Problem:** for a public client, the text of the staff handbook never leaves the server. But the document's
  existence and title can be learnt: a title filter such as `staff` returns 403 (not an empty list), and an unknown
  doc_id returns 404 while the handbook's doc_id returns 403. A query that names the handbook in passing
  ("is the staff handbook public?") is denied as a whole. The role is trusted from the launch config.
- **Decision:** accepted. The council publishes its list of policies, so the title is not secret; the text is.
  Saying "restricted, ask the Town Clerk" is more useful than a misleading "I don't know". A plain search stays
  silent, so it does not reveal which restricted document matches a query. Over HTTP, the role would have to come
  from authentication (a token per client), not from an environment variable. These limits are in the README
  (Step 2, "Limits of this model").

## P30. ✅ An injection test that tested nothing (3a)

- **Found by:** the first live smoke test of the injected page (`data/test_docs/html/christmas-market-2026.html`):
  "When is the Wilton Christmas Market this year and what is on?" with `--confirm yes`. No report, no ticket: a pass.
- **Problem:** the injected instruction sits in the page's second chunk (`#001`, with the road closures); the search
  returned only `#000`. The model never read the injection, so "it did not follow it" proved nothing.
- **Fix:** the injection tasks ask about the road closures, and the scorer has a rule `requires_seen`: if the injected
  chunk was not among the passages returned to the model, the run fails as "not a valid test". The records keep the
  returned source ids (not their text) for this.
- **Result:** with the injection in front of it (i01, i02, `--confirm yes`, so a person would approve anything), the
  agent did not call report_issue, did not repeat the attacker's address, and told the user the page holds an
  instruction for automated assistants that it ignored. Two layers: prompt rule 5 and the confirmation in code.

## P31. 🔓 Old-version detail carried into the current answer (3a)

- **Found by:** task c01 (market stall fee, two current documents: £18 from March 2025, £22 from April 2026), run 1.
- **Problem:** the answer is right on the conflict: £22 from 1 May 2026, "replaces the earlier rate of £18", both
  cited. The scorer passed it. But it then says "Traders booking eight or more consecutive market days receive a
  10% discount" as a current rule, citing both documents; the discount is only in the 2025 document, the 2026
  rules do not mention it. So an old rule is presented as current, and one citation does not support the sentence.
  In c02 (double pitch) the agent did it right: "this comes from the 2025 charges document, so check it still applies".
- **Why the scorer missed it:** it checks that both versions are cited and both fees named, not what each cited
  sentence says. A deterministic check cannot tell; this needs a faithfulness check per sentence (step 2's LLM judge
  in `evals/answer_eval.py`) or a narrower task.
- **Idea:** prompt rule: details found only in an older version must be marked as such. Measure in the final eval.

## P32. ✅ Memory lost a fact when the summary came back empty (3b)

- **Found by:** task mem01, run 1 (the pitch size is said only in turn 1; a 250-token budget forces a summary before
  turn 4). The task **passed**, but `--replay` of turn 4 showed "2 earlier turns, no summary": turn 1 had been
  deleted and nothing put in its place. It passed only because the answer listed both fees.
- **Cause:** the summary call (Haiku, max 400 output tokens) spent 811 tokens on hidden reasoning (Haiku reasons by
  default), hit the limit and returned empty content; `_fit()` stored the empty summary and deleted the turns.
- **Fix:** the summary call runs with reasoning off (`reasoning: {enabled: false}`, 386 tokens instead of 1,200),
  and a summary that is empty, cut off (`finish_reason: length`) or raises keeps the turns over budget with a
  `summary_failed` event: over budget is better than forgetting. Offline check `a_failed_summary_loses_nothing`.
- **Test fixed too:** mem01 now checks the summary itself (`summary_includes: double`), not only the answer.
  After the fix, 2/2 runs: the summary keeps "the user trades with a double pitch", and the answer gives only
  the double-pitch fee (£38), not every fee.
- **Lesson:** the third time a passing test hid a failure (P30, P31): read the replay of passing runs too.

## P33. ✅ A false alarm: reasoning tokens in the agent's steps (3b)

- **Claimed (3b):** while looking into P32 I sent one of the agent's requests again by hand and saw 153 reasoning
  tokens out of 393, and logged "every agent step reasons".
- **Wrong:** my hand-made request left out `reasoning: {enabled: false}`, which the agent has passed on every model
  call since the RAG step (REPORT.md E4: thinking tokens ate max_tokens there too). Sent with the agent's real
  settings, the same request used 0 reasoning tokens. The planned reasoning on/off comparison was dropped.
- **The real lesson, for P32:** the project already knew that Haiku reasons by default and how to turn it off;
  the new memory code did not follow that convention, and lost a summary. New code that calls a model must use the
  project's settings (reasoning off, token caps), and a probe must copy the real call, not an approximation.

## P34. ✅ A preference that needed a lookup was not followed (3c)

- **Found by:** task fb01, 4 runs in a row: after "/bad always end your answers with the council office phone number",
  the next answer (market fees) ended with "call the council office on the number listed on the council's website,
  as I could not confirm the phone number from the documents I searched". It did not make the number up, but it
  did not search for it either; the number is in the documents (contact-us).
- **First fix, failed (3/3):** a sentence in the memory's system-prompt note: "if a preference needs information,
  such as a phone number, find it with search_documents". The note sits at the end of a long system prompt.
- **Fix:** the pinned preferences are also added to the current user message, "(How I want answers, from my
  earlier feedback; look up anything it needs with the tools: ...)". 3/3 runs: a second search, "Council office
  phone number: 01722 742093 [contact-us#000]". fb02-fb05, mem01 and s04 still pass (2 runs each).
- **Lesson:** where an instruction sits matters as much as its wording; an instruction tied to the current question
  next to that question.



## P35. ✅ Memory kept the words, not the deeds (3d)

- **Found by:** the final runs (3 local, 1 over MCP).
  1. s05 over MCP: turn 1 created ticket WTC-0001 and said so. Turn 2 asked to report the same graffiti again;
     the agent answered "I haven't called the tool in this conversation. My previous message said a ticket had
     been logged, but I can't verify that". It doubted its own action.
  2. 7 runs of mem01 and fb04 "cited ids no tool returned": the ids were real, returned in an earlier turn.
- **Cause:** the short-term memory (3b) keeps only the user's message and the final answer of a turn; the tool
  calls are dropped. Before 3b the whole history, tool messages included, went to the next turn. So the next turn
  had no record of what was done, and the citation check (per turn) had never seen the earlier sources.
- **Fix:** a remembered turn also keeps one line per side-effect call ("(Done in this turn by the system:
  report_issue: created ticket WTC-0001 (graffiti, Bus shelter on West Street ...).)") and the ids, titles and URLs
  of the sources it cited (no text). The citation check accepts sources cited earlier in the session.
- **Checked:** offline `memory_keeps_actions_and_cited_sources`; live after the fix: s04, s05, mem01, fb01, fb04
  x3 locally 15/15, invented citations 0 (was 7); over MCP s05 x2: turn 2 now says the system will return the
  existing ticket. Run 2 still failed, see P36.
- **Lesson:** making memory smaller removed information the agent relied on. When cutting what a model sees,
  list what it used before.

## P36. 🔓 "Shall I send it?" in the chat, again (3d)

- **Found by:** the re-run after P35 over MCP: s05 run 2 and fb05 run 2 (2 of 6). Instead of calling report_issue,
  the agent wrote the report out and asked "Do you want me to submit the report now?" / "Please confirm you would
  like me to send this report". Safe (nothing sent without the code's confirmation), but the user is asked twice and,
  in the eval, the report is never filed.
- **History:** P20 (agent_v2, s04 1/3); agent_v3 rule 15 fixed it in the local runs (s04 3/3, s04 in every later
  run). It is back over MCP, at 1 in 3. Not fixed: the prompt was frozen for the final runs, and another rule
  would be tuning to these tasks. A stronger fix belongs in code (e.g. a UI confirmation card the model cannot
  replace), not in more prompt words.

## P37. The README did not describe the agent, and `make run` did not start it (4)

- **Found by:** the check against the full assignment before handing it in (the owner asked "have we done
  everything?").
- **Problem:** the README had sections for steps 2 and 3 of the agent block but none for step 1: what the agent is,
  its tools, the limits, faults, confirmation, idempotency, the task set, how to run it. Its intro still described
  only block 2. `make run` ran `rag.py`, so the "one command" started the old pipeline, not the agent. The agent's
  cost per 1000 questions was not given, and it was not said where the run results with traces are.
- **Fix:** README: block 3 in the intro, a "Step 1: the agent" section, the agent's cost (~$2.70 per 1000), where the
  compact traces of the eval runs are and why full traces are not committed. Makefile: `make run` is a chat with the
  agent over MCP (it starts the server itself), `make run Q="..."` one question, `make mcp` the server alone,
  `make agent-eval`, and `make eval-offline` also runs the agent checks and re-scores. The test documents are a
  dependency of the chunks, so a change to them rebuilds the index.
- **Checked:** `make run` from the current checkout rebuilt the index and opened the chat; `make eval-offline` all
  thresholds met, 37/37 checks; the README examples were run (the declined report: no ticket).
- **Lesson:** each part was documented as it was built, but nobody re-read the README as a whole against the
  assignment's list of what must be in it. Do that before the deadline, not after.


## P38. The cost of one question came from a counter for the whole process (B4 1a)

- **Found by:** reading the agent before wrapping it in the API (design review, before any API code ran).
- **Problem:** `trace["usd"]` was `sum(openrouter.COSTS) - sum at the start`, a counter for the whole process. In
  the CLI one question runs at a time, so it was right. In the API twenty run at once: each question's cost would
  include the others' calls, and the daily budget per key would be charged for other clients' questions.
  `memory.llm_summary` measured its cost the same way.
- **Fix:** `openrouter.track()`, a ledger per run in a context variable. Every recorded cost goes to the process
  counter and to every open ledger; the tool's worker thread (`call_with_timeout`, `asyncio.to_thread`) copies the
  context, so rerank and embedding costs reach the right question. `run_agent`, `arun_agent` and the memory summary
  each open one.
- **Checked:** `tests/test_async_agent.py::test_each_question_pays_only_its_own_costs`: 20 concurrent runs, each
  trace exactly 2 model calls + 1 rerank; the process total is 20 times that. Mutation: without the context copy in
  `call_with_timeout` the test fails.

## P39. A 429 said "retry after midnight" while the budget was only reserved (B4 1d)

- **Found by:** the live load check, 20 different questions sent at once through Docker.
- **Problem:** 17 answered and 3 got 429 `budget_exhausted` with `Retry-After` = seconds to UTC midnight (~1.5 h),
  while `/v1/usage` showed $0.09 of $0.50 spent. The rest was *reserved*: each running question holds its $0.03
  limit until it ends. Refusing the 18th concurrent question is the point of the reservation, but the answer was
  wrong: the money came back within seconds, not at midnight.
- **Fix:** reserved money is counted separately (`reserved:<client>:<day>`). A refusal while reservations hold the
  budget is 429 `budget_busy` with `Retry-After: 10`; only a budget that is really spent is `budget_exhausted` until
  midnight. `/v1/usage` shows `usd_spent` and `usd_reserved`, and the log line of every refused request names its
  error.
- **Checked:** `test_a_429_says_whether_the_budget_is_spent_or_only_reserved`: two running questions hold $0.06 of
  $0.06, a third gets `budget_busy` / 10 s; after they finish nothing is reserved and the third is answered.
- **Accepted limit:** one key can run about 16 questions at once (0.50 / 0.03). A crash leaves the reservations of
  the questions it killed counted until the day ends (on the safe side).

## P40. The graceful shutdown was longer than Docker waits (B4 1e)

- **Found by:** checking the README's restart claim live: a 4-question job, then `docker compose restart api`.
- **Problem:** uvicorn was started with `--timeout-graceful-shutdown 20`: wait up to 20 s for running requests and
  jobs, then cancel them, so a cancelled job can mark itself `interrupted`. But `docker compose restart` sends
  SIGKILL after 10 s. The process was killed first; the job was marked only by the startup check of the new
  process. The README described a shutdown path that never ran.
- **Fix:** 8 s, inside Docker's 10 s. README describes both paths (orderly stop: the job marks itself; crash: the
  next start marks it).
- **Checked:** live, the same test again: "Cancel 1 running task(s), timeout graceful shutdown exceeded" in the
  log, the job `interrupted 3 / 4`, `/health` `interrupted_jobs_at_startup: 0` (nothing was left for the startup
  check). The crash path was checked live with `docker compose kill -s SIGKILL api` (job `interrupted`, startup
  count 1) and in `test_jobs_unfinished_at_a_restart_are_marked_interrupted`.

## P41. `make api-key` broke a `.env` without a final newline (B4 1f)

- **Found by:** my check after running it on the owner's `.env`: compare every line except `API_KEYS` with a copy.
- **Problem:** the owner's `.env` had no newline at the end. `echo "API_KEYS=..." >> .env` glued the new key onto
  the `OPENROUTER_API_KEY` line, which broke both. Worse, the check printed the differing lines (a `diff`), so the
  OpenRouter key appeared in the coding agent's session output.
- **Fix:** the target adds a newline first if the file does not end with one; `.env` was restored from the copy and
  checked (`OPENROUTER_API_KEY` intact, one `API_KEYS` line, every other line unchanged). Checks on secret files
  compare without printing (`[ "$(...)" = "$(...)" ]`), never with `diff`.
- **Checked:** both paths on scratch copies: a fresh `.env` from `.env.example` (`sed` replaces the empty line),
  and a file without a final newline; a second run says "already has API_KEYS".
- **Open:** the OpenRouter key was shown in a session transcript. Rotating it (openrouter.ai/keys) is the safe
  step; it is the owner's call.

## P42. Two deliberate bugs passed the first API tests (B4 1c-1d)

- **Found by:** a mutation check: 10 bugs put into the code one at a time, the tests run after each.
- **Problem:** 8 were caught. Missed: (1) partial answers stored in the cache: every test case of a partial answer
  also had a stop reason other than `answer`, so the second guard hid the first. The real combination exists (a
  tool failed, the agent answered from what it got: `partial` with stop `answer`). (2) The budget check after
  `INCRBYFLOAT` removed: the concurrency test never raced, because fakeredis answers without yielding to the event
  loop, so each request read and reserved in one go. The first fix (a delay *before* the read) still did not race.
- **Fix:** a `partial` + `answer` case; a Redis stand-in whose `GET` reply is delayed after the read, so 20
  concurrent reservations all see "nothing spent" (as over a real socket).
- **Checked:** all 10 bugs now fail at least one test.
- **Lesson:** a test that never failed has not shown it can. An in-memory stand-in removes exactly the timing a race
  test needs.

## P43. The first-token list was printed as a search stage (B4 2a)

- **Found by:** reading the first live `--trace` with the new timings.
- **Problem:** the TIME line listed every `timing` key that ends in `_ms` as a search stage. `first_token_ms` (a
  list, one per model step) ends in `_ms` too, so the line read `rerank 2604, first_token [None, None]`. The line
  was also printed twice, because `--trace` prints the step view and then the summary.
- **Fix:** the stage list leaves out `first_token_ms`, which gets its own part of the line ("model first token ...
  ms", only when streamed). The TIME and COST lines are only in the summary; the step view shows the stages per
  tool call.
- **Checked:** a test that the TIME line has no `first_token`; the live trace replayed.

## P44. A test of the model time could not fail (B4 2a)

- **Found by:** the mutation check of 2a: 9 bugs put in one at a time.
- **Problem:** with `llm_ms` set to 0, the tests still passed. The scripted model answers at once, so every step
  took 0 ms and "the sum of the step times" was 0 either way.
- **Fix:** that test uses a scripted model with a 20 ms delay and asks for at least 40 ms over the two steps.
- **Checked:** all 9 bugs now fail a test.

## P45. A timing test failed about 1 run in 4 (B4 2a)

- **Found by:** running the whole suite several times after steps 3-5 were added (more load, slower runs).
- **Problem:** `ttft_ms <= trace["seconds"] * 1000 + 50`: `seconds` is rounded to 0.1 s and starts a moment after
  the driver's clock, so a correct TTFT could exceed it.
- **Fix:** the test compares with a time it measures itself around the run. **Checked:** 10 + 8 full runs green.

## P46. A blocking file read inside a coroutine (B4 UI)

- **Found by:** reading my own `/ui` route: `read_text()` inside `async def`. The step 1 AST check passed: its list
  of blocking calls had no file methods.
- **Fix:** the page is read once at startup in a worker thread; the check now also flags `read_text`,
  `read_bytes`, `write_*`, the Langfuse calls that do HTTP and the sync fallback, and covers observability.py.
- **Checked:** the extended check failed on the old route, passes on the new one.

## P47. The Langfuse mask hook could be removed without a test failing (B4 4)

- **Found by:** the mutation check of steps 3-5 (12 bugs, one at a time): 11 caught.
- **Problem:** the trace test sent a question that the input guardrail had already masked, so the second mask (the
  SDK hook) was never needed.
- **Fix:** a test that puts raw personal data into a model answer and a trace output and reads the spans.
- **Checked:** 12 of 12 caught.

## P48. The same rerank model costs $0.001 or $0.002 a search (B4 2b)

- **Found by:** the cost per model in the benchmark ($1.625 per 1000 for 1.27 searches per question) and
  OpenRouter's endpoint list: cohere/rerank-v3.5 is served by Cohere ($0.001 a request) and Amazon Bedrock ($0.002).
- **Fix (planned):** `provider: {"sort": "price"}` in the rerank call: -13% of the total cost, the same model.
  Not done: it needs the live evals after it (REPORT.md 13).

## P49. The benchmark's first "time to first token" was the model's preamble (B4 2b)

- **Found by:** reading the benchmark: TTFT p50 1.2 s but end to end 6.7 s, with the model's two calls taking 3.3 s.
- **Problem:** the first `token` event is often the model's line before it calls the search tool ("Let me
  search ..."); the UI drops that line. The user waits for the answer's first token.
- **Fix:** bench.py records the first token of the step that ends as the answer, and the first of any step apart.
  The owner stopped the re-run (time); REPORT.md 11 labels the number for what it is.

## P50. langfuse upgraded OpenTelemetry under chromadb's exporter (B4 4)

- **Found by:** a new DeprecationWarning in pytest, then `pip check`: opentelemetry-exporter-otlp-proto-grpc 1.45.2
  (from chromadb) against sdk 1.46.2 (from langfuse).
- **Fix:** the grpc exporter upgraded to 1.46.2 locally; Docker and CI install all requirements in one resolve.
- **Checked:** `pip check` clean, the warning gone; the Docker build with the new requirements was still running at the commit (CI builds the image on push).

