# Report: Wilton Town Council RAG

Question answering over 77 public documents of Wilton Town Council (49 PDF, 28 HTML), with hybrid search,
reranking, cited answers and "I don't know". Numbers below are from `evals/results/` (one run each).

## Summary

| | |
|---|---|
| Corpus | 77 documents -> 874 structure-aware chunks (median ~180 tokens) |
| Retrieval (28 questions) | structured chunks + BM25/vector hybrid + rerank: recall@1 **0.82**, recall@5 **1.00**, MRR **0.89** |
| Answers (38 questions: 28 answerable, 10 unanswerable) | code checks passed **95%**, calibrated judge "correct" **97%**, judge "wrong" **0** |
| "I don't know" | 10/10 unanswerable questions (7 stopped by the retrieval gate, 3 by the LLM); 0/28 false "I don't know" |
| Traps | 6/6 old-version traps and 4/4 similar-document traps passed; no superseded or wrong-audience document cited |
| Faithfulness | **95%** of cited sentences supported by the cited source; 4 answers with an unsupported sentence |
| Judge calibration | 89% exact agreement with a person on 18 answers, Cohen's kappa **0.80**; all 6 deliberately flawed answers scored as the person did |
| Cost | **~$2 per 1000 questions** (rerank ~$1.60, answer ~$0.40, embeddings ~$0.01); evaluating 1000 answers with the judge adds ~$8; one full 38-question eval run ~$0.39 |

## 1. Retrieval

`evals/retrieval.jsonl`, 28 questions. A hit = a chunk from the expected document containing the evidence phrase.

| Setup | recall@1 | recall@5 | recall@10 | MRR@10 | old version ranked first |
|---|---|---|---|---|---|
| fixed-size / vector | 0.61 | 0.86 | 0.96 | 0.74 | 0 |
| fixed-size / hybrid + rerank | 0.79 | 1.00 | 1.00 | 0.87 | 0 |
| structured / BM25 only | 0.43 | 0.68 | 0.82 | 0.57 | 0 |
| structured / vector only | 0.71 | 0.86 | 0.96 | 0.78 | 0 |
| structured / hybrid (RRF) | 0.46 | 0.89 | 0.93 | 0.64 | 0 |
| **structured / hybrid + rerank** | **0.82** | **1.00** | **1.00** | **0.89** | 0 |
| same, without the version filter | 0.79 | 0.96 | 1.00 | 0.87 | 1 |

- The reranker gives the largest gain (recall@1 0.46 -> 0.82).
- BM25 and vector search fail on different questions (paraphrases vs exact terms), so the hybrid has the best
  candidate list.
- Without the `is_current` filter, a superseded Highways policy with identical text ranks first (r18).
- Structured vs fixed-size chunks differ little in recall here (0.82 vs 0.79 at rank 1); structured chunks are
  half the size and carry section and page for citations.

## 2. Answers

`evals/answers.jsonl`, 38 questions, prompt `answer_v3`, answer model `anthropic/claude-haiku-5.5`,
judge `anthropic/claude-sonnet-5.5`. Full per-question table: `evals/results/answers.md`.

| Metric | answer v2, judge v1 | answer v3, judge v1 | **answer v3, judge v2 (current)** |
|---|---|---|---|
| deterministic checks passed (all) | 1.000 | 0.974 | 0.947 |
| cites an expected document | 1.000 | 1.000 | 1.000 |
| contains the key facts | 1.000 | 1.000 | 1.000 |
| contains a known wrong fact (old version / other document) | 0 | 0 | 0 |
| every sentence cited | 1.000 | 0.964 | 0.929 |
| unanswerable -> "I don't know" | 1.000 | 1.000 | 1.000 |
| answerable -> wrongly "I don't know" | 0.000 | 0.000 | 0.000 |
| judge: correct (2) | 0.921 | 0.947 | 0.974 |
| judge: wrong (0) | 0 | 0 | 0 |
| faithfulness (supported cited sentences) | 0.951 | 0.963 | 0.952 |

Each column is a separate run, so the answers themselves differ a little between columns. Judge v2 scores
differ from v1 by design (it no longer takes points off for details the question did not ask for).
Pass rate by type (current): fact 1.0, keyword 0.67, paraphrase 0.83, trap_similar 1.0, trap_version 1.0,
unanswerable 1.0. Both code-check failures are the same pattern, see E3.

**How it is scored**
- *Deterministic* (`deterministic()` in `evals/answer_eval.py`): cited document is one of `expected_docs`;
  no `forbidden_docs` (superseded version, wrong audience); every `must_include` fact group present;
  no `must_not_include` fact (e.g. "50 years" from the 2022 cemetery policy, "£25" from the staff rules);
  every sentence has a valid `[n]`; "I don't know" exactly when expected.
- *LLM judge* (`prompts/judge_correctness_v2.md`, calibrated, see section 3): 2 correct / 1 partly correct /
  0 wrong against the reference answer, judged on what the question asks.
- *Faithfulness* (`prompts/judge_faithfulness_v1.md`): every cited sentence is checked against the sources
  the answer model actually saw. It needs no reference answer.
- *CI thresholds* (`evals/thresholds.json`, set before the first run): deterministic >= 0.8, idk recall >= 0.8,
  false idk <= 0.1, wrong facts = 0, judge correct >= 0.8, faithfulness >= 0.9.

## 3. Judge calibration

A person scored answers by hand without seeing the judge's scores; `evals/calibrate.py` then has the judge
score **the same answer texts** and compares (`evals/results/calibration.md`, labels in `evals/human_labels.jsonl`).

**Round 1, judge v1, 12 real answers:** 83% exact agreement, but **Cohen's kappa 0.00**. The person scored all
12 answers 2 (correct): with one score only, chance explains all agreement, so kappa can't show anything
(the kappa paradox). Two findings:
1. *The calibration set was too easy.* The system gave no wrong answers in the sample, so nothing tested
   whether the judge recognises bad answers. Fix: **6 deliberately flawed synthetic answers** were added, marked
   `"synthetic": true` and scored by the person without being told the flaw: an old-version number (50 instead
   of 100 years), the staff gift rules given to a councillor, a wrong "I don't know", a missing time limit,
   a vague "promptly", and an invented litter fine for an unanswerable question.
2. *The judge was too strict on details the question did not ask for* (a25: "What **rate** is paid for mileage?",
   right rate, parking not mentioned: person 2, judge 1). Fix: `judge_correctness_v2` judges against what the
   question asks (`prompts/CHANGELOG.md`).

**Round 2, judge v2, 18 answers (12 real + 6 synthetic):**

| person \ judge | 0 | 1 | 2 |
|---|---|---|---|
| 0 | **4** | 0 | 0 |
| 1 | 0 | **2** | 0 |
| 2 | 0 | 2 | **10** |

Exact agreement **89%** (target >= 80%), within one point 100%, **Cohen's kappa 0.80** (target >= 0.6):
**calibrated**. All 6 flawed answers got the person's score. The 2 disagreements (a13 hedged yes/no, a28 main
point but not every point of the reference) show the judge is still slightly *stricter* than the person,
which errs on the safe side for a quality gate. The judge was not tuned further on the same 18 answers.

Note on the person's scores: in round 1 the person first used a 1 = correct scale; after confirming, the scores
were converted to the 2/1/0 scale. In round 2, s1 and s2 were first scored 1 and 2 and changed to 0 after
re-reading (both state wrong facts for the question). Both changes are recorded in `human_note`.

## 4. Error analysis

### E1. A misread budget table (faithfulness caught what the other checks missed)
*a02 "Does the council keep any petty cash?"* The answer is correct ("no cash float", Financial Regulations 9.1)
and passed the code checks and the correctness judge. But it adds: "The budget lists a Petty Cash line (4117)
with a figure of 0 for the current year [3]". The budget chunk is
`| 4117 Petty Cash 0 0 | 0 0 0 0 0 0 | | | 500 0 0 |`: the table extraction keeps the cells but not the column
headers, so nobody can tell which number is the current year. The faithfulness judge flagged the sentence.
*Cause:* tables lose their headers when a row is chunked away from the header row.
*Fix:* write each table row as `column: value` pairs (header repeated per row) during ingestion.
*Lesson:* correctness against a reference does not see extra wrong claims; the faithfulness check does.

### E2. The test set was wrong, not the system
*a12 "How large should the council's general reserves be?"* The judge scored v2's answer 1 (partly correct)
because it said "three to six months". My reference said "three to twelve months". The policy says both:
the council's own level is 3-6 months of predicted expenditure, and 3-12 months is the national JPAG
guidance it quotes. The system was right and the reference incomplete. *Fix:* the reference was corrected
(note in `evals/answers.jsonl`). *Lesson:* a judge is only as good as the reference; failures must be read,
not just counted, and the test set needs human review (all questions carry `reviewed: false` until a person checks them).

### E3. Too literal: "I can't say 12" (prompt v2 -> v3)
*a05 "From what age can children visit the cemetery without an adult?"* v2 answered "Children under 12 must be
accompanied ..., so the sources do not set an age from which children can visit unaccompanied". The rule
"do not guess" made the model refuse a one-step conclusion. *Fix:* rule 8 in `prompts/answer_v3.md`
(state the direct consequence of a rule, nothing further). v3: "Children aged 12 and over may visit ... [1]".
The same eval found overstatements ("must be checked" where the source says "consider"), fixed by rule 9.
*Remaining pattern:* in the current run both code-check failures (a13, a15) open with an uncited hedge sentence,
"The sources do not say X, but ...". It is a framing sentence, not a fact, but rule 3 asks for a citation on every
sentence; a v4 could allow one uncited framing sentence or ask to cite it. Left as is, to avoid tuning the
prompt to the same 38 questions again.

### E4. An answer cut off mid-sentence by hidden thinking tokens
*a13 "Does the council use glyphosate weedkiller?"* In the first test the answer ended "...covers all parks,
allotments, graveyards,". The API reported `finish_reason: length` with 600 of 600 tokens used as
*reasoning* tokens: Claude Haiku 5.5 thinks by default and the thinking counts against `max_tokens`.
*Fix:* thinking off for the answer model (`reasoning: {"enabled": false}`), and `rag.py` now marks a cut-off
answer as `[answer truncated]`, which fails the citation check instead of passing silently.
*Lesson:* check `finish_reason`, not only the text.

### E5. Retrieval finds the rule only at rank 3-4; the 6-chunk context saves the answer
*a19/r19 "Do I need a councillor's support to ask for a 20mph zone?"* and *a22/r22 (FOI deadline)*. The right
chunk is ranked 4th and 3rd: in r19 a "Current Projects: 20mph Zones" web page is more similar to the question
than the policy clause; in r22 the 20-working-day FOI rule appears only inside the CCTV policy. Both answers are
correct because the context holds 6 chunks. With a top-1 or top-3 context, r19 would fail.
*Lesson:* the context size is a recall safety margin; a relative score cut-off would make the context smaller,
but must be measured on these questions first.

## 5. Conclusions

1. **Structure-aware chunking is worth it mainly for citations, not recall.** Against fixed-size chunks it gave
   slightly better ranking (MRR 0.89 vs 0.87), half the tokens per chunk, and a section and page for almost every
   chunk (98% vs 0%), which is what makes "document + section" citations possible.
2. **The reranker is the most valuable single component** (recall@1 0.46 -> 0.82), and also ~80% of the cost.
   Hybrid search alone gives the best candidate list (recall@5 0.89), but not a good first place.
3. **Metadata filters matter for versioned documents.** Without the `is_current` filter an outdated policy with
   identical text ranked first; with it, 6/6 old-version traps were answered from the current version.
4. **"I don't know" works best in two layers:** a retrieval-score gate stops most off-topic questions without an
   LLM call (7/10), the prompt rule catches near-topic ones (3/10); 0 false refusals on 28 answerable questions.
5. **Each evaluation layer found something the others missed:** code checks found uncited sentences, the
   correctness judge found incomplete answers, the faithfulness check found an invented table value (E1), and the
   human calibration found that the judge was too strict and that the calibration set itself was too easy.
6. **Reading failures matters more than the averages:** two of the five error analyses were not system errors
   (a wrong reference answer, E2; hidden thinking tokens cutting answers, E4).
7. **Next steps:** keep table headers per row during ingestion (E1), a larger test set from real resident
   questions with a hold-out part, a second human reviewer, and a relative rerank cut-off measured on E5's cases.

## 6. Limits

- **Small test sets.** 28 retrieval and 38 answer questions: one question moves a rate by 2.6-3.6 points.
  v2 vs v3 differences are within this noise.
- **Run-to-run variance.** Answers differ slightly between runs even at temperature 0 (a16 had an uncited
  sentence in one run and not in the next). CI thresholds leave room for this.
- **Questions written by the developers**, not collected from residents. They cover the policies well but are
  probably easier than real questions.
- **Test set review.** Evidence phrases are machine-checked against the corpus (`validate()` in
  `evals/retrieval_eval.py`), reference answers were written from the source passages, failures were read by hand
  (one wrong reference, a12, was found and fixed), and the project owner read and approved all 38 questions and
  expected answers (`"review"` field in each row). One reviewer only.
- **Same model family.** The judge (Claude Sonnet) grades answers from Claude Haiku; a judge may favour its own
  family's style. The human calibration (kappa 0.80) is the check on this, but on 18 answers only.
- **Small calibration set**, one person, and 6 of the 18 answers synthetic; the faithfulness judge was checked
  by reading its verdicts, not by a separate calibration.
- **The retrieval gate threshold (0.25)** was chosen on 5 of the 10 unanswerable test questions, so its
  measured idk recall is optimistic.
- **Corpus snapshot and drift.** The document texts are not in the repository (the council's website is "All rights
  reserved"); `make run` and CI download them. All results here were made from the files recorded in
  `data/manifest.json` (sha256 per file, downloaded 2026-11-22). A fresh download on 2026-11-30 found all 49 PDFs
  byte-identical; 25 of 28 HTML pages differed only in the site template (identical chunks), and 3 pages had new
  content (Current Projects 11 -> 24 chunks, Cemetery page 8 -> 9, Contact Us). Every test question was still valid on
  the new corpus. `download.py` lists files that differ from the manifest, so drift is visible, not silent.
- Known ingestion limits: 4 documents without headings, footnote markers glued to words, table headers lost (E1).
