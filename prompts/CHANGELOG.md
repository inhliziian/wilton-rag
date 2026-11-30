# Prompt changelog

Prompts live in `prompts/<name>.md` (a `## system` and a `## user` section). A prompt file is never edited after
it has been used for results: a change is a new version. `rag.py --prompt <name>` picks one; the default is in
`rag.py` (`DEFAULT_PROMPT`). Answer model for all versions: `anthropic/claude-haiku-5.5`, temperature 0.

## answer_v2 (current default)

Found by running v1 on six test questions (gift trap, assistance dog, mileage, Town Clerk salary, Tesco, 20mph):

| Problem in v1 | Example | Change in v2 |
|---|---|---|
| "I don't know" although the sources answer | Mileage: the policy says "at current HMRC rates"; v1 wanted a number in pounds and replied "I don't know" | Rule 4: a partial answer, or how a value is set, is an answer. "I don't know" only if no source answers at all (rule 5). |
| First sentence without a citation | "Yes, assistance dogs are allowed." followed by cited details | Rule 2: start with a direct one-sentence answer; rule 3: cite every sentence, including the first. |

## answer_v1

First version: answer only from the numbered sources, cite every factual sentence with `[n]`,
reply exactly "I don't know." when the sources lack the answer, short answers, keep numbers as written.
