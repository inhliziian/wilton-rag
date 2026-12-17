"""The alert (block 4, step 4): questions are failing.

    condition   in the last 5 minutes at least 5 questions, and 25% or more of them ended without an answer
                because something broke: provider_down (the model and the backup failed), error (a bug: HTTP 500),
                storage_unavailable (Redis), unavailable (the search failed). A refusal by a limit, a guardrail or
                "I don't know" is not a failure: those are the system working.
    who         the on-call developer: ALERT_WEBHOOK_URL (a Slack / Teams / ntfy incoming webhook) gets a JSON
                message; it is also a WARNING log line {"event": "alert", ...} in any case.
    what to do  the runbook in README ("Alert: questions failing"): open /ui/stats and the newest traces, find which
                outcome dominates, then the provider status page / Redis / the logs of the trace ids.

Firing and resolving are each sent once (not every request), so the person gets two messages per incident.
The same rule for a Prometheus + Alertmanager setup is in ops/alerts.yml.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import dataclass

import httpx

from api.metrics import ERROR_OUTCOMES

log = logging.getLogger("alerts")
QUESTION_ROUTES = ("/v1/ask", "/v1/ask/stream", "/ui/ask/stream", "job")


@dataclass
class Rule:
    name: str = "questions_failing"
    window_s: float = 300
    min_questions: int = 5
    threshold: float = 0.25


class AlertMonitor:
    def __init__(self, rule: Rule | None = None, webhook: str | None = None, http: httpx.AsyncClient | None = None,
                 clock=time.monotonic):
        self.rule, self.webhook, self.http, self.clock = rule or Rule(), webhook, http, clock
        self.events: deque = deque()                      # (time, outcome, seconds)
        self.firing = False
        self.sent: list[dict] = []                        # every notification (tests, /ui/stats)
        self._tasks: set = set()

    def record(self, outcome: str, seconds: float | None = None) -> None:
        now = self.clock()
        self.events.append((now, outcome, seconds))
        self._trim(now)
        self.evaluate()

    def _trim(self, now: float) -> None:
        while self.events and self.events[0][0] < now - self.rule.window_s:
            self.events.popleft()

    def stats(self) -> dict:
        self._trim(self.clock())
        n = len(self.events)
        failed = sum(1 for _, o, _ in self.events if o in ERROR_OUTCOMES)
        answers = [o for _, o, _ in self.events if o in ("answered", "idk", "partial", "cached")]
        times = sorted(s for _, o, s in self.events if s is not None and o in ("answered", "idk", "partial"))
        outcomes: dict[str, int] = {}
        for _, o, _ in self.events:
            outcomes[o] = outcomes.get(o, 0) + 1
        pick = lambda q: round(times[min(len(times) - 1, int(q * len(times)))], 2) if times else None  # noqa: E731
        return {"window_s": self.rule.window_s, "questions": n, "failed": failed,
                "failed_share": round(failed / n, 3) if n else 0.0,
                "idk_share": round(answers.count("idk") / len(answers), 3) if answers else 0.0,
                "p50_s": pick(0.5), "p95_s": pick(0.95), "outcomes": outcomes,
                "alert": {"name": self.rule.name, "firing": self.firing, "threshold": self.rule.threshold,
                          "min_questions": self.rule.min_questions}}

    def evaluate(self) -> None:
        s = self.stats()
        bad = s["questions"] >= self.rule.min_questions and s["failed_share"] >= self.rule.threshold
        if bad != self.firing:
            self.firing = bad
            self._notify("firing" if bad else "resolved", s)

    def _notify(self, state: str, s: dict) -> None:
        msg = {"event": "alert", "alert": self.rule.name, "state": state,
               "summary": (f"{s['failed']} of {s['questions']} questions failed in the last "
                           f"{int(self.rule.window_s / 60)} min ({s['failed_share']:.0%}, threshold "
                           f"{self.rule.threshold:.0%})" if state == "firing" else "questions are answered again"),
               "outcomes": s["outcomes"], "runbook": "README.md#alert-questions-failing"}
        self.sent.append(msg)
        log.warning(json.dumps(msg))
        if self.webhook and self.http is not None:
            try:
                task = asyncio.get_running_loop().create_task(self._post(msg))
            except RuntimeError:                       # no event loop (a sync caller): the log line is the alert
                return
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _post(self, msg: dict) -> None:
        try:
            r = await self.http.post(self.webhook, json={"text": f"[{msg['state'].upper()}] {msg['alert']}: "
                                                         f"{msg['summary']}", **msg}, timeout=5)
            if r.status_code >= 300:
                log.error("alert webhook answered HTTP %d", r.status_code)
        except Exception as e:  # noqa: BLE001 - the log line above is the fallback
            log.error("alert webhook failed: %s: %s", type(e).__name__, e)
