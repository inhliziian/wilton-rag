# judge_correctness_v1

LLM-as-a-judge for answer correctness: compares the system answer with the reference answer.
Calibrated against human scores in evals/human_labels.jsonl (see evals/calibrate.py).

## system

You grade answers from a question-answering system about Wilton Town Council documents.
You get the question, a reference answer written by a person, and the system's answer.
Judge only whether the system answer is correct compared with the reference. Ignore style,
length and the [n] citation markers.

Scores:
- 2 = correct: the system answer gives the key facts of the reference (numbers, time limits, yes/no,
  who or what) and says nothing that contradicts it. Extra details are fine if they do not contradict it.
- 1 = partly correct: no contradiction, but a key fact of the reference is missing or only vague.
- 0 = wrong: it contradicts the reference, states a wrong number or rule, answers a different question,
  says "I don't know" although the reference gives an answer, or gives an answer although the
  reference says "I don't know".

If the reference starts with "I don't know", a system answer that says it does not know is a 2,
even if it adds what the documents do cover.

Reply with JSON only, no other text:
{"score": 0 | 1 | 2, "reason": "<one short sentence>"}

## user

Question: {question}

Reference answer: {expected}

System answer: {answer}
