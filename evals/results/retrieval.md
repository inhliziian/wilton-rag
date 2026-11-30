# Retrieval eval (28 questions, `evals/retrieval.jsonl`)

A hit = a chunk from the expected document that contains the evidence phrase.

| Setup | recall@1 | recall@5 | recall@10 | MRR@10 | superseded version ranked first |
|---|---|---|---|---|---|
| fixed / vector | 0.61 | 0.86 | 0.96 | 0.74 | 0 |
| fixed / hybrid + rerank | 0.79 | 1.00 | 1.00 | 0.87 | 0 |
| structured / bm25 | 0.43 | 0.68 | 0.82 | 0.57 | 0 |
| structured / vector | 0.71 | 0.86 | 0.96 | 0.78 | 0 |
| structured / hybrid | 0.46 | 0.89 | 0.93 | 0.64 | 0 |
| structured / hybrid + rerank | 0.82 | 1.00 | 1.00 | 0.89 | 0 |
| structured / hybrid + rerank, no version filter | 0.79 | 0.96 | 1.00 | 0.87 | 1 |

Rank of the first correct chunk per question (`-` = not in the top 10):

| Question | type | fixed / vector | fixed / hybrid + rerank | structured / bm25 | structured / vector | structured / hybrid | structured / hybrid + rerank | structured / hybrid + rerank, no version filter |
|---|---|---|---|---|---|---|---|---|
| r01 | fact | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r02 | fact | 1 | 1 | 1 | 8 | 2 | 1 | 1 |
| r03 | fact | 9 | 1 | 3 | 1 | 2 | 1 | 1 |
| r04 | trap_version | 1 | 1 | 2 | 1 | 1 | 1 | 1 |
| r05 | trap_version | 2 | 1 | 2 | 1 | 1 | 1 | 1 |
| r06 | fact | 1 | 2 | 2 | 1 | 2 | 2 | 2 |
| r07 | fact | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r08 | fact | 1 | 1 | 9 | 1 | 5 | 1 | 1 |
| r09 | fact | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r10 | fact | 1 | 1 | 2 | 1 | 2 | 1 | 1 |
| r11 | keyword | 1 | 2 | 1 | 2 | 1 | 2 | 2 |
| r12 | fact | 2 | 1 | 2 | 1 | 2 | 1 | 1 |
| r13 | keyword | 2 | 1 | 1 | 1 | 1 | 1 | 1 |
| r14 | paraphrase | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r15 | paraphrase | 1 | 2 | - | 1 | 5 | 1 | 1 |
| r16 | trap_similar | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r17 | trap_version | 1 | 1 | - | 1 | - | 1 | 1 |
| r18 | trap_version | 3 | 2 | 7 | 1 | 3 | 1 | 2 |
| r19 | trap_version | 3 | 5 | - | 4 | 7 | 4 | 9 |
| r20 | trap_version | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r21 | paraphrase | 7 | 1 | - | - | 5 | 1 | 1 |
| r22 | paraphrase | - | 4 | 8 | 7 | 2 | 3 | 3 |
| r23 | keyword | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r24 | paraphrase | 2 | 1 | 2 | 2 | 2 | 1 | 1 |
| r25 | trap_similar | 2 | 1 | 1 | 1 | 1 | 1 | 1 |
| r26 | trap_similar | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| r27 | trap_similar | 1 | 1 | 8 | 4 | 4 | 1 | 1 |
| r28 | paraphrase | 6 | 1 | - | 7 | - | 3 | 3 |

API cost of this run: total $0.1430 (qwen/qwen3-embedding-8b: 168 call(s) $0.0000; cohere/rerank-v3.5: 84 call(s) $0.1430)
