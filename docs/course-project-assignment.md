# Course project: the assignment (translated from Ukrainian)

The course project is the same system built since lesson 1: a RAG assistant, an LLM service or an agent for a chosen
task. The four cases were slices of it: models and prompts; data, retrieval and evals; an agent with tools; the
production layer. No separate project from scratch is needed.

**How it differs from the sum of the cases.** The cases checked single techniques: is there hybrid search, does the
step limit work, is PII masked. The course project checks the product as a whole: does the system solve a real
problem, does it work as one piece from request to answer, and can another person understand it, run it and trust
it. So it is graded on other things: the justification, integrity, presentation and how the system behaves in
production.

## Pitch (10.12), optional here

1. **Problem, ~1 min.** Who the user is, what hurts and how they solve it today. One number if possible: how much
   time or money it costs.
2. **Demo, ~2-3 min.** One or two real requests end to end, ideally showing at least one production feature: a
   streamed answer, an "I don't know", a blocked attack, a trace.
3. **Architecture and result, ~1 min.** The layer diagram and one or two numbers from the evals or the benchmark.

Have a fallback (a screen recording or screenshots) in case the internet or the model provider fails at that minute.
After the pitch there are 7 days to fix what came up (a broken scenario, an unclear part of the README, a missing
metric). Submit one repository link by **17.12, 23:59**.

## Grading: 50 points + 1 bonus

| Item | What is checked | Points |
|---|---|---|
| Business problem and justification | Who the user is and what problem the system solves; why an LLM, RAG or agent is needed rather than something simpler; how you will know the system is useful (a metric) | 12 |
| Presentation and README | Another person understands what it is in 10 minutes and runs it with one command; an architecture diagram; the limits of the system described honestly | 10 |
| Production features | API, cache, rate limiting, streaming, background jobs, fallback, Docker and CI work together, not only separately in the cases | 12 |
| Observability, monitoring, security | Traces and metrics, an actionable alert, guardrails, PII masking, limits on the agent's actions | 10 |
| Quality and integrity | Evals on the final version, failure analysis, cost of 1000 requests; the system works as one piece | 6 |
| Bonus: presentation | The pitch fits in 5 minutes, a live demo, the problem is clear | 1 |

## How to justify the problem

This item has the most weight and is most often written in general words. "An AI assistant for lawyers, because AI
is the future" is not a justification. A justification answers three questions:

- **Who hurts and how:** e.g. "a small-business accountant spends several hours every month searching the tax
  authority's explanations for answers to the same questions about rates".
- **Why AI:** why a site search, a FAQ or a table of rules is not enough. If it is enough, that is an honest answer
  too, but then explain what the model adds on top of it.
- **How to measure the benefit:** the share of questions answered correctly with a source, the answer time, the
  cost of a request compared with an hour of a person's work.

## What to submit in the repository

- the system's code from blocks 1-4, started with one command;
- README.md: the problem and the user, an architecture diagram, how to run it, example requests, limitations;
- REPORT.md: evals on the final version, the benchmark and cost, guardrail checks, failure analysis;
- a link to slides or a recording of the pitch (optional; not done for this project).

Where each item is answered: README.md "Problem and user", "Architecture", "Quick start", "The test UI",
"Limitations"; REPORT.md part 3.
