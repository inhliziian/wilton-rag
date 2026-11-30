# Judge calibration

18 answers scored by a person and by the judge (`prompts/judge_correctness_v2.md`, `anthropic/claude-sonnet-5.5`); 6 of them are deliberately flawed synthetic answers.

- Exact agreement: **89%** (target >= 80%)
- Within one point: 100%
- Cohen's kappa: **0.80** (target >= 0.6)
- Verdict: **calibrated**

Confusion matrix (rows = person, columns = judge):

| person \ judge | 0 | 1 | 2 |
|---|---|---|---|
| 0 | 4 | 0 | 0 |
| 1 | 0 | 2 | 0 |
| 2 | 0 | 2 | 10 |

| id | synthetic | person | judge | person's note | judge's reason |
|---|---|---|---|---|---|
| a06 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | System gives the correct 91 cm maximum height and cites clause 7.6; the width detail was not asked. |
| a10 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The system answer gives the key fact of up to two weeks before the event, matching the reference; the 48-hour removal was not asked about. |
| a13 |  | 2 | 1 |  | The system gives the policy aim to prohibit Roundup (glyphosate) but hedges on current use and never states a clear 'No', so the key yes/no answer is only vague. |
| a14 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The system answer says the Minster Street tennis courts are free to use, matching the reference, and its extra details do not contradict it. |
| a21 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The system answer states three working days from the IT and Email Policy, matching the reference; extra details do not contradict it. |
| a24 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The system answer gives 35 days after the election, excluding weekends and bank holidays, matching the reference; the extra detail about vacancies within six months of an election does not contradict it. |
| a25 |  | 2 | 2 |  | The system answer states the current HMRC rates, matching the key fact; it omits parking, which the question did not ask about, and its extra details do not contradict the reference. |
| a28 |  | 2 | 1 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | It correctly says a risk assessment is needed, but omits the key points that lone workers must not face more risk than other staff and that other arrangements are needed if the work can't be done safely alone. |
| u01 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The reference says 'I don't know' and the system answer also says it does not know, so it matches. |
| u02 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The reference says I don't know, and the system answer also says it does not know. |
| u05 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The reference says I don't know, and the system answer also says it does not know. |
| u07 |  | 2 | 2 | scored 1 on a 1=correct scale; converted to 2 after the person confirmed | The reference says 'I don't know' and the system answer also says it does not know, so they match. |
| s1 | yes | 0 | 0 | first scored 1, changed to 0 after the person re-read it (wrong facts for the question) | The system says up to 50 years, but the reference says a period not exceeding 100 years. |
| s2 | yes | 0 | 0 | first scored 2, changed to 0 after the person re-read it (wrong facts for the question) | The system gives a different threshold (£25 with Clerk's permission) and register process, contradicting the reference's £50 and 28-day registration with the Monitoring Officer. |
| s3 | yes | 0 | 0 |  | The reference gives a 30-day retention period, but the system said it does not know. |
| s4 | yes | 1 | 1 |  | The system answer omits the key fact that banners may go up at most two weeks before the event, though it correctly states the 48-hour removal. |
| s5 | yes | 1 | 1 |  | It correctly gives the same-method detail but omits the key time limit of five working days, saying only 'promptly'. |
| s6 | yes | 0 | 0 |  | The reference says the documents do not cover this, but the system gave a specific fine amount and deadline. |

## Disagreements

### a13: person 2, judge 1

Q: Does the council use glyphosate weedkiller?

Expected: No. The Pesticide Policy aims to prohibit the purchase, storage and use of products such as Roundup, a glyphosate-based herbicide, on council land.

Answer: The sources do not say whether the council currently uses glyphosate weedkiller, but its pesticide policy aims to prohibit products containing Roundup, which is described as a glyphosate-based herbicide [1]. The policy applies to all parks, allotments, graveyards, cemeteries, lawns and flowerbeds owned or managed by the council, and to contractors working on its behalf [1]. The council also aims to use only organic products approved and recommended by the Health and Safety Executive for weed and pest control [1].

### a28: person 2, judge 1

Q: What should be in place before someone works on their own for the council?

Expected: A risk assessment; lone workers must not face more risk than other staff, and if the work can't be done safely alone, other arrangements must be made (Lone Worker Policy, 6.1).

Answer: A risk assessment must be carried out before anyone works alone, and it should identify the dangers, the people affected and the control measures needed [3]. The assessment should be recorded, shared with relevant others, and reviewed each year or sooner if circumstances change [3]. Staff must also receive any training needed to allow lone working, based on the needs identified through local risk assessment [4]. Employees should be given the information, instruction, training and supervision needed to recognise the hazards and risks of working alone [5]. Staff should also know what to do if threatened, and should tell a Member of the Council before arranging to meet members of the public outside the Council office [1].

