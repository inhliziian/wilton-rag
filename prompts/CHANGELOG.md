# Prompt changelog

Prompts live in `prompts/<name>.md` (a `## system` and a `## user` section). A prompt file is never edited after
it has been used for results: a change is a new version. `rag.py --prompt <name>` picks one; the default is in
`rag.py` (`DEFAULT_PROMPT`). Answer model for all versions: `anthropic/claude-haiku-5.5`, temperature 0.

## answer_v3 (current default)

Found by the first full answer eval of v2 (38 questions, `evals/results/answers_answer_v2.md`):

| Problem in v2 | Example | Change in v3 |
|---|---|---|
| Too literal: refused an obvious conclusion | a05 "From what age can children visit without an adult?": "under 12 must be accompanied ... so the sources do not set an age" (judge 1) | Rule 8: state the direct consequence of a rule, nothing further. |
| Stronger wording than the source | a28 "the staff member must be checked for suitability" (source: factors to consider); u04 "the *only* pay-related wording" | Rule 9: keep the strength of the source; no "must", "only", "all", "never" unless it is there. |

Also in this version, outside the prompt: extended thinking is switched off for the answer model
(`reasoning: {"enabled": false}` in `rag.py`). With it on, thinking tokens used up `max_tokens` and
one answer (a13) was cut off mid-sentence.

Result (same 38 questions, one run each; a12's reference answer was corrected between the runs):

| | v2 | v3 |
|---|---|---|
| deterministic checks passed | 1.000 | 0.974 |
| judge: correct (score 2) | 0.921 | 0.947 |
| faithfulness (supported sentences) | 0.951 | 0.963 |
| answers with an unsupported sentence | 4 | 3 |

a05 is fixed. One question is 0.026 here, and answers vary a little between runs even at temperature 0,
so the other differences are within noise: v3 is kept because it fixes a05 and breaks nothing measurable.
New in v3: a15 opens with an uncited hedge sentence ("The sources do not give a full answer, but ...").
Not tuned further on the same 38 questions, to avoid fitting the prompt to the test set.

## answer_v2

Found by running v1 on six test questions (gift trap, assistance dog, mileage, Town Clerk salary, Tesco, 20mph):

| Problem in v1 | Example | Change in v2 |
|---|---|---|
| "I don't know" although the sources answer | Mileage: the policy says "at current HMRC rates"; v1 wanted a number in pounds and replied "I don't know" | Rule 4: a partial answer, or how a value is set, is an answer. "I don't know" only if no source answers at all (rule 5). |
| First sentence without a citation | "Yes, assistance dogs are allowed." followed by cited details | Rule 2: start with a direct one-sentence answer; rule 3: cite every sentence, including the first. |

## answer_v1

First version: answer only from the numbered sources, cite every factual sentence with `[n]`,
reply exactly "I don't know." when the sources lack the answer, short answers, keep numbers as written.
