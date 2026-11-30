# Answer eval (38 questions: 28 answerable, 10 unanswerable)

Prompt `answer_v3`, answer model `anthropic/claude-haiku-5.5`, judge `anthropic/claude-sonnet-5.5`.

| Metric | Value | What it means |
|---|---|---|
| deterministic_pass | 0.974 | share of questions passing every code check |
| cites_expected_doc | 1.0 | answerable: cites a correct document |
| key_facts | 1.0 | answerable: contains the key facts (numbers, limits) |
| wrong_facts | 0 | answerable: answers containing a known wrong fact (old version / other document) |
| forbidden_doc_cited | 0 | answerable: answers citing a superseded or wrong-audience document |
| fully_cited | 0.964 | answerable: every sentence has a valid [n] |
| idk_recall | 1.0 | unanswerable: said "I don't know" |
| false_idk | 0.0 | answerable: wrongly said "I don't know" |
| idk_by_gate | 7 | unanswerable: stopped by the retrieval gate (no LLM call) |
| judge_correct | 0.947 | LLM judge: share scored 2 (correct) |
| judge_mean_score | 0.974 | LLM judge: mean score / 2 |
| judge_wrong | 0 | LLM judge: answers scored 0 (wrong) |
| faithfulness | 0.963 | cited sentences supported by their sources |
| unfaithful_answers | 3 | answers with at least one unsupported sentence |

Pass rate by question type: fact 1.0, keyword 1.0, paraphrase 0.833, trap_similar 1.0, trap_version 1.0, unanswerable 1.0

## Threshold check

All thresholds met.

## Per question

| id | type | status | code checks | judge | faithful | failed checks |
|---|---|---|---|---|---|---|
| a01 | fact | answered | pass | 2 | 3/3 |  |
| a02 | fact | answered | pass | 2 | 2/3 |  |
| a03 | fact | answered | pass | 2 | 3/3 |  |
| a04 | trap_version | answered | pass | 2 | 2/2 |  |
| a05 | trap_version | answered | pass | 2 | 3/3 |  |
| a06 | fact | answered | pass | 2 | 3/3 |  |
| a07 | fact | answered | pass | 2 | 2/2 |  |
| a08 | fact | answered | pass | 2 | 2/2 |  |
| a09 | fact | answered | pass | 2 | 2/2 |  |
| a10 | fact | answered | pass | 2 | 2/2 |  |
| a11 | keyword | answered | pass | 2 | 3/3 |  |
| a12 | fact | answered | pass | 2 | 3/3 |  |
| a13 | keyword | answered | pass | 1 | 3/3 |  |
| a14 | paraphrase | answered | pass | 2 | 3/3 |  |
| a15 | paraphrase | answered | FAIL | 2 | 3/3 | fully_cited |
| a16 | trap_similar | answered | pass | 2 | 5/5 |  |
| a17 | trap_version | answered | pass | 2 | 2/2 |  |
| a18 | trap_version | answered | pass | 2 | 3/3 |  |
| a19 | trap_version | answered | pass | 2 | 3/3 |  |
| a20 | trap_version | answered | pass | 2 | 3/3 |  |
| a21 | paraphrase | answered | pass | 2 | 2/2 |  |
| a22 | paraphrase | answered | pass | 2 | 2/2 |  |
| a23 | keyword | answered | pass | 2 | 3/3 |  |
| a24 | paraphrase | answered | pass | 2 | 2/2 |  |
| a25 | trap_similar | answered | pass | 1 | 2/3 |  |
| a26 | trap_similar | answered | pass | 2 | 3/3 |  |
| a27 | trap_similar | answered | pass | 2 | 3/3 |  |
| a28 | paraphrase | answered | pass | 2 | 4/5 |  |
| u01 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u02 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u03 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u04 | unanswerable | idk_llm | pass | 2 | 1/1 |  |
| u05 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u06 | unanswerable | idk_llm | pass | 2 | 1/1 |  |
| u07 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u08 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u09 | unanswerable | idk_llm | pass | 2 | 1/1 |  |
| u10 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |

## Failures in detail

### a02: Does the council keep any petty cash?

Expected: No. The council does not maintain any form of cash float (Financial Regulations 9.1).

Answer (answered): No, the council does not keep any petty cash: it "will not maintain any form of cash float" [1]. The budget also lists a Petty Cash line (4117) with a figure of 0 for the current year [3]. Cash that is received must be banked, and the Statement of Internal Control says that all cash is kept in a locked container and banked as soon as possible [4].

Judge: 2, The system answer says no and quotes the no-cash-float rule, matching the reference; the extra details do not contradict it.
Unsupported: "The budget also lists a Petty Cash line (4117) with a figure of 0 for the current year [3].": The 4117 line has several columns, and the last shows 500 (apparently the next year's budget). Saying it is 0 "for the current year" is not clearly supported.

### a13: Does the council use glyphosate weedkiller?

Expected: No. The Pesticide Policy aims to prohibit the purchase, storage and use of products such as Roundup, a glyphosate-based herbicide, on council land.

Answer (answered): The sources do not say whether the council currently uses glyphosate weedkiller, but its pesticide policy aims to prohibit products containing Roundup, which is described as a glyphosate-based herbicide [1]. The policy applies to all parks, allotments, graveyards, cemeteries, lawns and flowerbeds owned or managed by the council, and to contractors working on its behalf [1]. The council also aims to use only organic products approved and recommended by the Health and Safety Executive for weed and pest control [1].

Judge: 1, It correctly reports the policy aim to prohibit Roundup/glyphosate, but it hedges and does not give the reference's clear 'No' on current use.

### a15: Will the council fund a big building project for my community group?

Expected: Probably not: capital projects costing more than £5,000 are excluded unless most of the cost is already secured (Community Grants Policy 3f).

Answer (answered): The sources do not give a full answer, but they indicate the council will not normally fund large capital building projects. The council will not normally award grants for capital projects costing more than £5000 unless most of the cost is already secured [1]. Other exclusions also apply, such as projects taking place outside Wilton and projects due to start more than 6 months after the grant is awarded [1]. Your group must also meet the eligibility rules, including being based in the parish of Wilton with a bank account with at least two unrelated signatories, an independent management group based in Wilton, and a constitution [4].

Failed checks: fully_cited
Judge: 2, The system answer matches the reference: capital projects over £5,000 are not normally funded unless most of the cost is already secured; the extra details do not contradict it.

### a25: What rate does the council pay for mileage when I travel on council business?

Expected: Current HMRC rates, plus parking (Expenses Policy).

Answer (answered): The council reimburses mileage at current HMRC rates [1][2]. This applies to councillors, including the Mayor, for travel on Council business outside the Town boundary [1], and to the Clerk and staff for journeys on Council business [2]. The sources do not state a specific pence-per-mile figure, and journeys must be approved in advance by the Council [1].

Judge: 1, It correctly says current HMRC rates, but it omits the parking reimbursement from the reference and adds unverified conditions.
Unsupported: "This applies to councillors, including the Mayor, for travel on Council business outside the Town boundary [1], and to the Clerk and staff for journeys on Council business [2].": Source 2 mentions only the Clerk for travel expenses, not staff generally. Staff are named only in the general intro, not in the mileage provision.

### a28: What should be in place before someone works on their own for the council?

Expected: A risk assessment; lone workers must not face more risk than other staff, and if the work can't be done safely alone, other arrangements must be made (Lone Worker Policy, 6.1).

Answer (answered): A risk assessment must be carried out before anyone works alone, and it should identify the dangers, the people affected and the control measures needed [3]. The assessment should be recorded, shared with relevant others, and reviewed each year or sooner if circumstances change [3]. Staff must also receive any training needed to allow lone working, based on the needs identified through local risk assessment [4]. Employees should be given the information, instruction, training and supervision needed to recognise the hazards and risks of working alone [5]. Staff should also know what to do if threatened, and should tell a Member of the Council before arranging to meet members of the public outside the Council office [1].

Judge: 2, The system answer correctly identifies a risk assessment as the prerequisite and adds consistent details; it omits the 'no more risk / other arrangements' point, but this does not contradict the reference and the key fact is present.
Unsupported: "A risk assessment must be carried out before anyone works alone, and it should identify the dangers, the people affected and the control measures needed [3].": Source 3 requires risk assessments in all areas where working alone poses an actual or potential risk. It does not say one must be done before anyone works alone.

API cost of this run: total $0.3924 (qwen/qwen3-embedding-8b: 38 call(s) $0.0000; cohere/rerank-v3.5: 38 call(s) $0.0680; anthropic/claude-haiku-5.5: 31 call(s) $0.0122; anthropic/claude-sonnet-5.5: 69 call(s) $0.3123)
