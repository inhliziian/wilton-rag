# Reflection: building the agent with a coding agent

The agent block (steps 1-3: tool calling, an MCP server, agentic RAG with memory and feedback) was built with
Claude Code (Claude Opus) as the coding agent. I wrote no code by hand; I set the tasks, made the design decisions,
checked the results and asked for changes. Commits: `67229d8`, `4e13c78` (step 1), `30aa5b7` (step 1e and
step 2), `2d5f0ff`, `9bc7d3d` (step 3). Every problem found on the way is in `PROBLEMS.md` (P1-P37), so the
episodes below can be checked against it.

## How I worked with it

I pasted each assignment step and asked to split it into parts I could control (1a tools, 1b loop and limits, 1c
faults, 1d side effects, 1e task set; then 3a-3d). For every part the agent explained what it built and why, I
asked questions until I understood it (for example what a tool is versus an MCP server, and why the agent loop is
ours and not the LLM's), made the decisions that were mine (which side-effect tool, own loop or a framework, which
model, which memory), and said "commit" only after checking the part.

## Episode 1. Limits that did not limit (step 1b)

- **What I asked:** an agent loop with limits on steps, tokens and dollars, a timeout per tool and per request, the
  stop reason in the trace, and a partial answer when a budget stops a "check all documents" request.
- **What it did well:** the loop, the trace with the stop reason, and a wrap-up call that turns a stop into a
  partial answer listing what was not checked. It also wrote a stress question on purpose to break the limits.
- **What had to be redone, and why:** the stress run showed **110,182 tokens against a 60,000 limit**. The limits
  were checked only before each model call, and in one reply the model asked for 5 searches at once, so one step
  was huge (P3). Then the partial answer was cut mid-word with no marker (P4) and still reported as "answered"
  (P5), and the time-limit fallback listed documents nobody had read (P8). The fix checks the limits before every
  tool call with an estimate of the next call. I asked to keep a problems log from this point on, so that every
  such finding is written down with its fix: that is how `PROBLEMS.md` started.
- **Lesson:** the first version passed the obvious test (a simple question). Only a deliberately hostile run showed
  that "a limit" meant "a limit between steps".

## Episode 2. "How do I check this by hand?" (steps 1b-1c)

- **What I asked:** the loop and the fault handling (timeouts, 429/503 with retries, schema changes, a FAULTS flag).
- **What it did well:** the fault wrapper and the retry logic were right the first time on most cases, and it found
  real issues while testing them (a 3 s timeout shorter than real searches, P12; "answered" while the tool was down,
  P11).
- **What had to be redone, and why:** it shipped the loop with one-line summaries and raw JSON traces. When I asked
  how I could see what the LLM was given, what it asked for and what came back, there was no way to do it. I asked
  for `--trace` and to log the omission as a problem (P13); it added `--trace` and `--replay`, which I then used
  for every check. I also asked for Langfuse because a terminal view is not enough for me (P14); the agent first
  argued against Langfuse Cloud with a copyright reason that was wrong (the document text already goes to
  OpenRouter and Cohere), and corrected it when I pushed back. Langfuse is still open.
- **Lesson:** an agent optimises for "the feature works"; I need "I can see that it works". The rule "every feature
  ships with a way to inspect it" is now in `CLAUDE.md`.

## Episode 3. Design decisions: a tool nobody needed and a rule I wanted to drop (steps 1a, 3)

- **What I asked:** in 1a, at least two narrow tools. Later, in step 3, to remove the confirmation before creating
  a ticket, because a user who asks to report a problem already wants it.
- **What it did well:** it designed `search_documents`, `list_documents` and `report_issue` with schemas and
  versioned descriptions kept apart from the code, and explained each one when I asked "so search_documents does the
  RAG call?". When I asked to remove the confirmation, it logged my request (P26) but pointed out that step 1
  requires a side-effect tool that runs only after a confirmation checked in code, and that `report_issue` is our
  only one. I kept it. It also explained why the same confirmation is why `report_issue` stays out of the MCP server.
- **What had to be redone, and why:** it had also proposed a `calculate` tool. When I asked why a council-documents
  assistant needs a calculator, there was no good reason (council questions are about rules, not sums), so
  I dropped it (P2): it had been carried over from an earlier course exercise (an expense agent). And an example in a
  tool description used a document id that does not exist, which the model would have copied (P1).
- **Lesson:** the agent proposes more than is needed; the "why do we need this?" question is mine to ask. And it was
  useful that it pushed back with the assignment's requirement instead of just doing what I said.

## How I checked the generated code

- **Offline checks in CI.** `evals/agent_checks.py` (37 checks, no API key): every executor status, retries only for
  retry-safe tools, no side effect without a yes, the idempotency key, limits, citations, the MCP access rules, the
  memory and feedback rules, and checks that the scorer fails bad runs. `.github/workflows/evals-offline.yml` runs
  them and re-scores the saved live runs against thresholds on every push.
- **A live task set with deterministic checks.** `evals/agent_tasks.jsonl` (45 tasks: documents, traps, no tool, no
  answer, limits, every fault, side effects, access, injection, conflict, memory, feedback), scored on the right
  result, the right tools and safety. Every prompt version was run on the whole set, several times; results per
  version in `evals/results/agent_agent_v1.md` ... `agent_agent_v5.md`. Final: 97.6% over 3 runs, 0 actions
  without permission in any run (REPORT.md part 2).
- **Runs I looked at myself.** `python agent.py --trace` and `--replay` for single runs; I asked questions until the
  output made sense (for example why a councillor-gift test failed on "£25": it turned out the council's own
  documents disagree, so the test was wrong, P9).
- **Corrections after runs.** Every fix after a run is in `PROBLEMS.md` with how it was checked again, and in
  `prompts/CHANGELOG.md` for prompt versions (v1 -> v5, each from a measured failure).
- **What I did not do:** read every changed line. I reviewed what was built through its explanation, the checks
  and the traces, not a line-by-line diff review, so a bug that no check or trace shows could still be there.

## The instructions the coding agent worked with

`CLAUDE.md` in the repository root. During the work, these rules were in my messages and in Claude Code's private
memory (for example "ship a readable trace view with every feature, log problems in PROBLEMS.md"), which is not in
the repository; step 4 collected them into `CLAUDE.md`, each with the problem it came from.

## What I would do differently

1. Put the rules in `CLAUDE.md` at the start, not at the end, so every session and every agent gets them.
2. Ask for the inspection view and a hostile test with every part, before the happy-path demo.
3. Review at least the safety-critical code (the confirmation guard, the access check) line by line, not only
   through tests.
