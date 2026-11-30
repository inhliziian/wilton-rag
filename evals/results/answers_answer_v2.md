# Answer eval (38 questions: 28 answerable, 10 unanswerable)

Prompt `answer_v2`, answer model `anthropic/claude-haiku-5.5`, judge `anthropic/claude-sonnet-5.5`.

| Metric | Value | What it means |
|---|---|---|
| deterministic_pass | 1.0 | share of questions passing every code check |
| cites_expected_doc | 1.0 | answerable: cites a correct document |
| key_facts | 1.0 | answerable: contains the key facts (numbers, limits) |
| wrong_facts | 0 | answerable: answers containing a known wrong fact (old version / other document) |
| forbidden_doc_cited | 0 | answerable: answers citing a superseded or wrong-audience document |
| fully_cited | 1.0 | answerable: every sentence has a valid [n] |
| idk_recall | 1.0 | unanswerable: said "I don't know" |
| false_idk | 0.0 | answerable: wrongly said "I don't know" |
| idk_by_gate | 7 | unanswerable: stopped by the retrieval gate (no LLM call) |
| judge_correct | 0.921 | LLM judge: share scored 2 (correct) |
| judge_mean_score | 0.961 | LLM judge: mean score / 2 |
| judge_wrong | 0 | LLM judge: answers scored 0 (wrong) |
| faithfulness | 0.951 | cited sentences supported by their sources |
| unfaithful_answers | 4 | answers with at least one unsupported sentence |

Pass rate by question type: fact 1.0, keyword 1.0, paraphrase 1.0, trap_similar 1.0, trap_version 1.0, unanswerable 1.0

## Threshold check

All thresholds met.

## Per question

| id | type | status | code checks | judge | faithful | failed checks |
|---|---|---|---|---|---|---|
| a01 | fact | answered | pass | 2 | 3/3 |  |
| a02 | fact | answered | pass | 2 | 2/3 |  |
| a03 | fact | answered | pass | 2 | 4/4 |  |
| a04 | trap_version | answered | pass | 2 | 2/2 |  |
| a05 | trap_version | answered | pass | 1 | 2/3 |  |
| a06 | fact | answered | pass | 2 | 2/2 |  |
| a07 | fact | answered | pass | 2 | 2/2 |  |
| a08 | fact | answered | pass | 2 | 2/2 |  |
| a09 | fact | answered | pass | 2 | 3/3 |  |
| a10 | fact | answered | pass | 2 | 2/2 |  |
| a11 | keyword | answered | pass | 2 | 2/2 |  |
| a12 | fact | answered | pass | 1 | 3/3 |  |
| a13 | keyword | answered | pass | 2 | 3/3 |  |
| a14 | paraphrase | answered | pass | 2 | 3/3 |  |
| a15 | paraphrase | answered | pass | 2 | 4/4 |  |
| a16 | trap_similar | answered | pass | 2 | 4/4 |  |
| a17 | trap_version | answered | pass | 2 | 2/2 |  |
| a18 | trap_version | answered | pass | 2 | 4/4 |  |
| a19 | trap_version | answered | pass | 2 | 3/3 |  |
| a20 | trap_version | answered | pass | 2 | 3/3 |  |
| a21 | paraphrase | answered | pass | 2 | 2/2 |  |
| a22 | paraphrase | answered | pass | 2 | 3/3 |  |
| a23 | keyword | answered | pass | 2 | 3/3 |  |
| a24 | paraphrase | answered | pass | 2 | 2/2 |  |
| a25 | trap_similar | answered | pass | 1 | 3/3 |  |
| a26 | trap_similar | answered | pass | 2 | 3/3 |  |
| a27 | trap_similar | answered | pass | 2 | 2/2 |  |
| a28 | paraphrase | answered | pass | 2 | 3/4 |  |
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

Answer (answered): No, the council does not keep any petty cash: it "will not maintain any form of cash float" [1]. The Risk Register also records that "No cash is kept in the Office" and that 100% of transactions are online [5]. The budget does list a "4117 Petty Cash" line, but it is set at 0 for the current year [3].

Judge: 2, The system answer says no petty cash is kept, matching the reference, and the extra details do not contradict it.
Unsupported: "The budget does list a "4117 Petty Cash" line, but it is set at 0 for the current year [3].": The budget shows a 4117 Petty Cash line, but the last column shows 500, not 0. Several columns are 0, and 'current year' is not clear from the source.

### a05: From what age can children visit the cemetery without an adult?

Expected: Children under 12 must be accompanied by a responsible adult, so from age 12 (Cemetery Policy 2026, 2.2).

Answer (answered): Children under 12 years old must be accompanied and supervised by a responsible adult, so the sources do not set an age from which children can visit unaccompanied [1]. Children aged 12 and over are not covered by this rule, but the sources do not state an age at which they may visit alone [1]. The cemetery is open daily from dawn until dusk [1].

Judge: 1, It correctly states that children under 12 need a responsible adult, but it denies that the sources set an unaccompanied age, so it never gives the reference's conclusion of age 12.
Unsupported: "Children under 12 years old must be accompanied and supervised by a responsible adult, so the sources do not set an age from which children can visit unaccompanied [1].": Source sets under-12 supervision rule, which implies 12+ may visit unaccompanied; claim that no age is set is a contradictory inference.

### a12: How large should the council's general reserves be?

Expected: Between three and twelve months of Net Revenue Expenditure, following JPAG guidance; set with the annual budget (General Reserves Policy 2).

Answer (answered): The council's general reserves are currently set at equal to between three and six months of predicted expenditure [2]. This level is reviewed annually during the budgetary review and agreed by the Town Council, with the minimum recommended by the Responsible Financial Officer [2]. The JPAG guidance cited in the policy advises between three and twelve months of Net Revenue Expenditure, and that any authority with an NRE above £200,000 should plan on three months' equivalent [1].

Judge: 1, It states the JPAG range of three to twelve months NRE, but also says reserves are set at three to six months, which the reference does not support, so the answer is only partly correct.

### a25: What rate does the council pay for mileage when I travel on council business?

Expected: Current HMRC rates, plus parking (Expenses Policy).

Answer (answered): The council reimburses mileage at current HMRC rates [1][2]. For councillors, this covers travel on Council business outside the Town boundary, and the journey must be an allowable one made with prior approval of the Council [1]. The Clerk's mileage is also at current HMRC rates [2].

Judge: 1, The system correctly says mileage is paid at current HMRC rates, but it omits the parking element the reference mentions.

### a28: What should be in place before someone works on their own for the council?

Expected: A risk assessment; lone workers must not face more risk than other staff, and if the work can't be done safely alone, other arrangements must be made (Lone Worker Policy, 6.1).

Answer (answered): Before working alone, a risk assessment must be carried out for the work and the staff member must be checked for suitability and trained as needed [3]. The risk assessment should identify all potential dangers and control measures, be carried out by competent people, and be recorded and shared with relevant others [3]. Staff must also have received any training needed to allow them to work alone [3][4]. Where possible and arranged beforehand, they should keep in regular contact with someone else, such as a designated buddy, and make sure someone knows of their presence [5].

Judge: 2, The system answer identifies the risk assessment as the key requirement and adds details that do not contradict the reference, though it omits the 'no more risk than other staff' and 'make other arrangements' points.
Unsupported: "Before working alone, a risk assessment must be carried out for the work and the staff member must be checked for suitability and trained as needed [3].": Source 3 says risk assessments are required where working alone poses a risk, and lists suitability and training as factors to consider. It does not say the staff member must be checked for suitability before working alone. The wording "before working alone" and "must be checked" overstates it.

### u04: What is the salary of the Town Clerk?

Expected: I don't know. Not stated; the documents only say salary rates are agreed by the Council.

Answer (idk_llm): I don't know. The sources cover the Town Clerk's delegated powers, financial authority, and health and safety responsibilities, but they do not state the Town Clerk's salary [1][3][6]. The only pay-related wording is that salary increments are recommended for Council approval "in line with the terms of the contract" [1].

Judge: 2, The system says it does not know and that the salary is not stated, matching the reference; the extra detail about pay wording does not contradict it.
Unsupported: "The only pay-related wording is that salary increments are recommended for Council approval "in line with the terms of the contract" [1].": Source 1 also mentions implementing national pay awards under the Green Book and Local Agreement, so it is not the only pay-related wording. Also, the increments clause concerns staff generally, not specifically the Clerk.

API cost of this run: total $0.3771 (qwen/qwen3-embedding-8b: 38 call(s) $0.0000; cohere/rerank-v3.5: 38 call(s) $0.0610; anthropic/claude-haiku-5.5: 31 call(s) $0.0119; anthropic/claude-sonnet-5.5: 68 call(s) $0.3042)
