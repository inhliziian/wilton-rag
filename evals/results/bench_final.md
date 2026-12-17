# Benchmark: final version (block 4)

2026-12-17 21:35 UTC · 40 requests (20 questions x 2 runs, sequential) · model anthropic/claude-haiku-5.5 · prompt agent_v5 · cache off · local API in-process (fakeredis)

Errors: 0 · status: {'answered': 40} · fallbacks: 0

Latency of the warm requests, seconds (p99 of ~40 samples is close to the maximum):

| | p50 | p90 | p99 | mean |
|---|---|---|---|---|
| time to first token of any step (client)* | 1.22 | 7.93 | 18.25 | 3.63 |
| end to end (client) | 6.72 | 17.84 | 20.32 | 9.09 |
| model calls (sum) | 3.29 | 4.35 | 5.17 | 3.50 |
| tool calls (sum) | 2.90 | 14.10 | 16.37 | 5.57 |
| - query embedding | 1.97 | 12.47 | 15.29 | 4.48 |
| - BM25 | 0.01 | 0.02 | 0.02 | 0.01 |
| - vector search | 0.13 | 0.25 | 0.61 | 0.14 |
| - rerank | 0.74 | 1.45 | 3.02 | 0.92 |

Cold first request: first token 22.62 s, end to end 23.49 s (embedding 18.90 s, vector 0.24 s, rerank 0.78 s, model 3.51 s).

Cost: $0.00282 per question, **$2.82 per 1000 questions**; 10259 input / 339 output tokens, 2.0 model calls and 1.27 searches per question.

| per 1000 questions | USD |
|---|---|
| anthropic/claude-haiku-5.5 | 1.196 |
| cohere/rerank-v3.5 | 1.625 |
| qwen/qwen3-embedding-8b | 0.000 |

\* This run measured the first `token` event of any model step. The model often writes a short line ("Let me search ...") before it calls the search tool, so this is the time to that line, not to the first word of the answer. bench.py now reports both (time to the first answer token and to any token); this run was not repeated to save time and money. The time to the first answer token is close to end to end minus the last model call: about 5-6 s at the median.
