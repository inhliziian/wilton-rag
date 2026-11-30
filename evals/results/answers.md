# Answer eval (38 questions: 28 answerable, 10 unanswerable)

Prompt `answer_v3`, answer model `anthropic/claude-haiku-5.5`, judge `anthropic/claude-sonnet-5.5`.

| Metric | Value | What it means |
|---|---|---|
| deterministic_pass | 0.947 | share of questions passing every code check |
| cites_expected_doc | 1.0 | answerable: cites a correct document |
| key_facts | 1.0 | answerable: contains the key facts (numbers, limits) |
| wrong_facts | 0 | answerable: answers containing a known wrong fact (old version / other document) |
| forbidden_doc_cited | 0 | answerable: answers citing a superseded or wrong-audience document |
| fully_cited | 0.929 | answerable: every sentence has a valid [n] |
| idk_recall | 1.0 | unanswerable: said "I don't know" |
| false_idk | 0.0 | answerable: wrongly said "I don't know" |
| idk_by_gate | 7 | unanswerable: stopped by the retrieval gate (no LLM call) |
| judge_correct | 0.974 | LLM judge: share scored 2 (correct) |
| judge_mean_score | 0.987 | LLM judge: mean score / 2 |
| judge_wrong | 0 | LLM judge: answers scored 0 (wrong) |
| faithfulness | 0.952 | cited sentences supported by their sources |
| unfaithful_answers | 4 | answers with at least one unsupported sentence |

Pass rate by question type: fact 1.0, keyword 0.667, paraphrase 0.833, trap_similar 1.0, trap_version 1.0, unanswerable 1.0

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
| a06 | fact | answered | pass | 2 | 2/2 |  |
| a07 | fact | answered | pass | 2 | 2/2 |  |
| a08 | fact | answered | pass | 2 | 2/2 |  |
| a09 | fact | answered | pass | 2 | 2/2 |  |
| a10 | fact | answered | pass | 2 | 2/2 |  |
| a11 | keyword | answered | pass | 2 | 3/3 |  |
| a12 | fact | answered | pass | 2 | 4/4 |  |
| a13 | keyword | answered | FAIL | 1 | 4/4 | fully_cited |
| a14 | paraphrase | answered | pass | 2 | 3/3 |  |
| a15 | paraphrase | answered | FAIL | 2 | 3/3 | fully_cited |
| a16 | trap_similar | answered | pass | 2 | 4/4 |  |
| a17 | trap_version | answered | pass | 2 | 2/2 |  |
| a18 | trap_version | answered | pass | 2 | 4/4 |  |
| a19 | trap_version | answered | pass | 2 | 3/3 |  |
| a20 | trap_version | answered | pass | 2 | 2/2 |  |
| a21 | paraphrase | answered | pass | 2 | 1/2 |  |
| a22 | paraphrase | answered | pass | 2 | 3/3 |  |
| a23 | keyword | answered | pass | 2 | 3/3 |  |
| a24 | paraphrase | answered | pass | 2 | 2/2 |  |
| a25 | trap_similar | answered | pass | 2 | 3/3 |  |
| a26 | trap_similar | answered | pass | 2 | 3/3 |  |
| a27 | trap_similar | answered | pass | 2 | 3/3 |  |
| a28 | paraphrase | answered | pass | 2 | 5/6 |  |
| u01 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u02 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u03 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u04 | unanswerable | idk_llm | pass | 2 | 1/2 |  |
| u05 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u06 | unanswerable | idk_llm | pass | 2 | 1/1 |  |
| u07 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u08 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |
| u09 | unanswerable | idk_llm | pass | 2 | 0/0 |  |
| u10 | unanswerable | idk_retrieval | pass | 2 | 0/0 |  |

## Failures in detail

### a02: Does the council keep any petty cash?

Expected: No. The council does not maintain any form of cash float (Financial Regulations 9.1).

Answer (answered): No, the council does not keep any petty cash: it "will not maintain any form of cash float" [1]. The risk register also notes that "No cash is kept in the Office" and that 100% of transactions are online [5]. The council's annual budget does list a "4117 Petty Cash" line, but it shows 0 for the year [3].

Judge: 2, The system answer says no petty cash or cash float is kept, matching the reference, and the extra details do not contradict it.
Unsupported: "The council's annual budget does list a "4117 Petty Cash" line, but it shows 0 for the year [3].": The budget line 4117 Petty Cash shows 0 in several columns but 500 in the final column, so "0 for the year" is misleading or incomplete.

### a13: Does the council use glyphosate weedkiller?

Expected: No. The Pesticide Policy aims to prohibit the purchase, storage and use of products such as Roundup, a glyphosate-based herbicide, on council land.

Answer (answered): The sources do not confirm whether the council currently uses glyphosate weedkiller, but its policy aims to prohibit it. Roundup, described as a glyphosate-based herbicide, is among the products the council aims to prohibit on or in parks, allotments, graveyards, cemeteries, lawns and flowerbeds it owns or manages [1]. This aim also applies to contractors working for the council [1]. Any current stocks of such products were to be checked within 30 days of adoption and non-conforming stocks disposed of within 60 days [2]. The council also aims to reduce pesticide and herbicide use on its land in line with this policy [3].

Failed checks: fully_cited
Judge: 1, It correctly states the policy aims to prohibit Roundup/glyphosate, but it hedges and does not give the clear 'No' that the reference gives.

### a15: Will the council fund a big building project for my community group?

Expected: Probably not: capital projects costing more than £5,000 are excluded unless most of the cost is already secured (Community Grants Policy 3f).

Answer (answered): The sources do not say that the council will fund a big building project, but they do set limits on capital projects. The council will not normally award grants for capital projects costing more than £5000 unless most of the cost is already secured [1]. Wiltshire's area boards offer capital grants for community groups, with up to £5k available [2]. Funders also distinguish capital grants, which cover items such as buildings and ground works, from revenue grants [6].

Failed checks: fully_cited
Judge: 2, The system answer states the key rule: no grants for capital projects over £5000 unless most of the cost is already secured, which matches the reference's 'probably not'.

### a21: How fast should council staff reply to my email?

Expected: Within three working days (IT and Email Policy).

Answer (answered): Staff should generally respond to emails within three working days, unless an "out of office" message has been set [1]. This is stated as good practice for users of council email, so it is a guideline rather than a fixed requirement [1].

Judge: 2, The system answer states the three working day response time, matching the reference; the extra caveats do not contradict it.
Unsupported: "This is stated as good practice for users of council email, so it is a guideline rather than a fixed requirement [1].": The source says "should be responded to", but the good-practice phrasing applies to reading and deleting emails. It does not call the three-day response a mere guideline.

### a28: What should be in place before someone works on their own for the council?

Expected: A risk assessment; lone workers must not face more risk than other staff, and if the work can't be done safely alone, other arrangements must be made (Lone Worker Policy, 6.1).

Answer (answered): A risk assessment should be carried out before lone working, and it should cover the factors listed in the policy [3]. Risk assessments must be carried out in all areas where working alone poses an actual or potential risk to staff [3]. They should be recorded, shared with relevant others, and carried out by competent people [3]. Staff must also receive the training needed to allow them to work alone, with training based on the needs identified through local risk assessment [3][4]. Employees should be given the information, instruction, training and supervision needed to recognise the hazards and risks of working alone [5]. Before working alone, someone should be aware of the employee's presence, and where arranged beforehand, regular contact should be kept with someone else [5].

Judge: 2, The system answer correctly identifies a risk assessment as the key requirement and adds consistent details without contradicting the reference.
Unsupported: "A risk assessment should be carried out before lone working, and it should cover the factors listed in the policy [3].": Source 3 says assessments are required where working alone poses risk and lists factors, but does not say it must be done before lone working in general; this is a mild extrapolation.

### u04: What is the salary of the Town Clerk?

Expected: I don't know. Not stated; the documents only say salary rates are agreed by the Council.

Answer (idk_llm): I don't know. The sources cover the Town Clerk's delegated powers, responsibilities for financial and insurance matters, social media moderation, and health and safety duties, but they do not state the Town Clerk's salary [1][3][6]. They only say that recommendations on salary increments are made to the Council for approval, in line with the terms of the contract [1].

Judge: 2, The system says it does not know the salary, matching the reference, and its added detail about Council approval of salary matters is consistent with it.
Unsupported: "The sources cover the Town Clerk's delegated powers, responsibilities for financial and insurance matters, social media moderation, and health and safety duties, but they do not state the Town Clerk's salary [1][3][6].": Cited sources [1][3][6] don't cover social media moderation (source 5) or insurance (source 4) in detail; the citation misattributes.

API cost of this run: total $0.3825 (qwen/qwen3-embedding-8b: 38 call(s) $0.0000; cohere/rerank-v3.5: 38 call(s) $0.0610; anthropic/claude-haiku-5.5: 31 call(s) $0.0123; anthropic/claude-sonnet-5.5: 68 call(s) $0.3093)
