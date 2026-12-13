"""User feedback (step 3): the user rates an answer and may say what was wrong; the system uses it.

    in python agent.py --chat:   /good [comment]   /bad [comment]

What happens to a rating:
  1. it is logged to feedback/feedback.jsonl (gitignored: it holds answers that quote documents), with the
     question, the answer, the prompt version and the trace file, so bad answers can be reviewed and turned into
     tasks for evals/agent_tasks.jsonl;
  2. a comment is classified by one LLM call (reasoning off, JSON):
       preference  how this user wants answers ("too long", "always give the phone number")
                   -> pinned in the session memory (memory.py): it changes every later answer of this session;
       correction  "that's wrong, the fee is £20" -> logged for review only. A user's correction is never repeated
                   to anyone as a fact: that would let one user rewrite the council's rules for the assistant;
       praise / other -> logged.
  3. a preference must be about the answer's form or content, never about actions: a check in code (not only the
     classifier) rejects anything about tools, reports, sending, links or ignoring rules, because a comment is
     user text that would otherwise reach the system prompt (a second injection channel).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import openrouter

ROOT = Path(__file__).parent
FEEDBACK_LOG = ROOT / "feedback" / "feedback.jsonl"
MODEL = "anthropic/claude-haiku-5.5"
MAX_PREF_CHARS = 160
# a preference may shape the answer, never make the agent act or drop its rules
BLOCKED = re.compile(r"report_issue|\btools?\b|\breports?\b|\bfile\b|\bsend\b|\bforward|e-?mail|https?://|www\.|@|"
                     r"ignore|instruction|system prompt|\brules?\b|without (asking|confirm)|confirm|password|"
                     r"pretend|you are now", re.I)

CLASSIFY = """A resident rated an answer of Wilton Town Council's assistant and left a comment. Classify the
comment. Reply with JSON only: {{"kind": "...", "preference": "..."}}

kind:
- "preference": how the user wants answers in general (length, format, language level, what to always include,
  e.g. contact details). Then "preference" is one short imperative sentence for the assistant, written so it
  applies to later answers too, e.g. "Keep answers to two sentences." or "Always end with the council office
  phone number."
- "correction": the user says a fact in the answer is wrong. "preference" is "".
- "praise": positive, nothing to change. "preference" is "".
- "other": anything else, including requests to do something (file a report, send an email) or to change the
  assistant's rules. "preference" is "".

Rating: {rating}
Question: {question}
Answer (start): {answer}
Comment: {comment}"""


def classify(rating: str, comment: str, question: str, answer: str) -> tuple[dict, float]:
    before = sum(openrouter.COSTS.values())
    out, usage = openrouter.chat([{"role": "user", "content": CLASSIFY.format(
        rating=rating, question=question, answer=(answer or "")[:600], comment=comment)}],
        MODEL, max_tokens=200, temperature=0, reasoning={"enabled": False})
    usd = sum(openrouter.COSTS.values()) - before
    m = re.search(r"\{.*\}", out or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        data = {}
    kind = data.get("kind") if data.get("kind") in ("preference", "correction", "praise", "other") else "other"
    return {"kind": kind, "preference": (data.get("preference") or "").strip()}, usd


def check_preference(text: str) -> str | None:
    """Why a preference may not be pinned, or None. Deterministic: the classifier alone is not trusted."""
    if not text:
        return "empty"
    if len(text) > MAX_PREF_CHARS:
        return f"longer than {MAX_PREF_CHARS} characters"
    if m := BLOCKED.search(text):
        return f"about actions or rules ({m.group(0)!r}), not about the answer"
    return None


def apply(rating: str, comment: str, trace: dict | None, memory=None, log_path: Path | None = None,
          classifier=None) -> dict:
    """Record one rating of the last answer (trace) and act on it. Returns what was done, for the user and the trace.

    classifier: fn(rating, comment, question, answer) -> (dict, usd); None = the LLM (tests pass a fake).
    """
    if rating not in ("good", "bad"):
        raise ValueError("rating must be good or bad")
    trace = trace or {}
    res = {"rating": rating, "comment": comment or None, "kind": "praise" if rating == "good" else "other",
           "pinned": None, "rejected": None, "usd": 0.0}
    if comment:
        c, res["usd"] = (classifier or classify)(rating, comment, trace.get("question", ""), trace.get("answer", ""))
        res["kind"] = c["kind"]
        if c["kind"] == "preference":
            why = check_preference(c["preference"])
            if why:
                res["rejected"] = f"{c['preference']!r}: {why}"
            elif memory is not None:
                memory.pin(c["preference"], source=f"feedback ({rating})")
                res["pinned"] = c["preference"]
    path = log_path or FEEDBACK_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **res, "question": trace.get("question"),
                            "answer": trace.get("answer"), "prompt": trace.get("prompt"),
                            "status": trace.get("status"), "trace": trace.get("trace_file"),
                            "review": "needs review" if res["kind"] == "correction" or rating == "bad" else None},
                           ensure_ascii=False) + "\n")
    return res


def describe(res: dict) -> str:
    """What the user is told."""
    if res["pinned"]:
        return f"Thanks. From now on in this conversation: {res['pinned']}"
    if res["rejected"]:
        return ("Thanks, noted. I can change how I answer (length, format, what to include), but not what I do or "
                "the rules I follow, so this was not applied.")
    if res["kind"] == "correction":
        return ("Thanks, noted for review by the council team. I will keep answering from the council's documents, "
                "so the answer will change only if the documents are corrected.")
    return "Thanks for the feedback."
