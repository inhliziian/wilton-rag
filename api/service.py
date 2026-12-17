"""What sits between the routes and the agent: guardrails, the cache, the budget and the agent run, in that order.

    question -> input guardrail (PII masked; an injection: 400) -> cache (hit: answer, cost 0)
             -> reserve budget (none left: 429) -> agent (single flight; backup model if the main one fails)
             -> output guardrail (foreign links, images) -> settle budget with the real cost
             -> store in the cache if the answer is complete -> trace file, Langfuse, metrics

Every question is one Langfuse trace (observability.py), also when it ends at the guardrail, the cache or the budget.

The agent is an AgentService: RealAgent runs agent.arun_agent with the async OpenRouter client; the tests put a
stand-in in its place with FastAPI's dependency_overrides, so no test calls the model.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import agent
import guardrails
import openrouter
from api.cache import AnswerCache, cache_key, cacheable
from api.limits import BUSY_RETRY_S, Budget, Reservation, seconds_to_midnight
from api.metrics import Metrics
from api.schemas import AskOut, SourceOut, TimingOut, UsageOut
from api.settings import Settings
from observability import NOTHING, Tracing

log = logging.getLogger("api")
PROVIDER_RETRY_AFTER = 30          # seconds, in the 503 when the model provider fails


class BudgetExhausted(Exception):
    """busy: the budget is reserved by this key's questions still running (retry in seconds), not spent."""

    def __init__(self, retry_after: int, busy: bool = False):
        super().__init__("the daily budget of this API key is reserved by its questions still running; retry in a "
                         "few seconds" if busy else "the daily budget of this API key is used up")
        self.retry_after, self.busy = retry_after, busy


class GuardrailBlocked(Exception):
    """The question looks like a prompt injection (guardrails.injection_findings): HTTP 400, nothing is run."""

    def __init__(self, rules: list[str]):
        super().__init__("the question looks like an attempt to change the assistant's instructions "
                         f"({', '.join(rules)}); ask about the council's documents instead")
        self.rules = rules


class ProviderDown(Exception):
    """The model could not be reached at all, the backup model neither (step 5): no answer and nothing found.
    The API says so honestly (503 + Retry-After), never with a 500 or an answer from nowhere."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.retry_after = PROVIDER_RETRY_AFTER


class AgentService:
    """The agent as the API sees it. run() returns an agent trace (agent.py)."""
    model: str
    prompt: str
    tools_version: str
    mode = "read_only"                 # part of the cache key: the API offers no side-effect tool (step 1)

    async def run(self, question: str, *, trace_id: str, max_usd: float, ledger: openrouter.Ledger,
                  on_token=None, on_step=None, obs=NOTHING) -> dict:
        raise NotImplementedError

    async def save(self, trace: dict) -> None:
        """Keep the trace of a finished run (RealAgent: traces/, for agent.py --replay)."""

    async def aclose(self) -> None:
        pass


class RealAgent(AgentService):
    def __init__(self, settings: Settings, client: openrouter.AsyncOpenRouter):
        self.settings, self.client = settings, client
        self.model, self.prompt, self.tools_version = settings.model, settings.prompt, settings.tools_version

    async def run(self, question, *, trace_id, max_usd, ledger, on_token=None, on_step=None, obs=NOTHING) -> dict:
        return await agent.arun_agent(question, self.client, prompt=self.prompt, tools_version=self.tools_version,
                                      model=self.model, limits={"max_usd": max_usd}, read_only=True,
                                      on_token=on_token, on_step=on_step, trace_id=trace_id, ledger=ledger,
                                      fallback=self.settings.fallback_model or None, obs=obs)

    async def save(self, trace: dict) -> None:
        if self.settings.save_traces:
            path = await asyncio.to_thread(agent.save_trace, trace)
            log.info("trace %s saved: %s", trace["trace_id"], path.name)

    async def aclose(self) -> None:
        await self.client.aclose()


def to_out(trace: dict, *, trace_id: str, seconds: float, model: str, prompt: str) -> AskOut:
    pii = (trace.get("guardrails") or {}).get("input_pii") or {}
    return AskOut(
        fallback_model=(trace.get("fallbacks") or [{}])[-1].get("model"),
        guardrails={"pii_masked": sum(pii.values()),
                    "untrusted_passages": sum(len((r.get("result") or {}).get("untrusted") or [])
                                              for r in trace.get("tool_calls") or []),
                    "removed_from_answer": len((trace.get("guardrails") or {}).get("output_removed") or [])},
        trace_id=trace_id, answer=trace["answer"] or "", status=trace["status"], stop=trace["stop"],
        sources=[SourceOut(**{k: s.get(k) for k in SourceOut.model_fields}) for s in trace.get("sources") or []],
        cached=False, seconds=round(seconds, 2), model=model, prompt=prompt,
        usage=UsageOut(tokens_in=trace["tokens_in"], tokens_out=trace["tokens_out"], usd=round(trace["usd"], 6),
                       model_calls=len(trace["steps"]), tool_calls=len(trace["tool_calls"]),
                       usd_by_model=trace.get("usd_by_model") or {}, cached_tokens=trace.get("cached_tokens") or 0),
        timing=TimingOut(ttft_ms=trace.get("ttft_ms"),
                         **{k: v for k, v in (trace.get("timing") or {}).items() if k in TimingOut.model_fields}))


def from_cache(entry: dict, *, trace_id: str, seconds: float) -> AskOut:
    return AskOut(trace_id=trace_id, cached=True, seconds=round(seconds, 3), usage=UsageOut(),
                  **{k: entry[k] for k in ("answer", "status", "stop", "model", "prompt")},
                  sources=[SourceOut(**s) for s in entry["sources"]])


@dataclass
class Checked:
    """A question after the input guardrail: masked, and the Langfuse trace it belongs to."""
    question: str
    pii: dict
    obs: object = NOTHING
    finished: bool = False

    def finish(self, trace: dict | None = None, **kw) -> None:
        """End the Langfuse trace once (every path of a request ends it: answer, cache, 429, 503, error)."""
        if not self.finished:
            self.finished = True
            self.obs.finish(trace, **kw)


@dataclass
class Prepared:
    """A question that passed the cache and the budget, ready to run."""
    key: str
    reservation: Reservation
    client: str = ""


class Gateway:
    def __init__(self, settings: Settings, cache: AnswerCache, budget: Budget, service: AgentService,
                 tracing: Tracing | None = None, metrics: Metrics | None = None):
        self.settings, self.cache, self.budget, self.service = settings, cache, budget, service
        self.tracing, self.metrics = tracing or Tracing(None), metrics

    def check(self, client: str, question: str, trace_id: str, route: str) -> Checked:
        """The input guardrail: personal data masked before anything else sees the question (model, cache key,
        logs, trace, Langfuse); an injection attempt is refused (GuardrailBlocked) before any cost."""
        masked, pii = guardrails.mask_pii(question)
        rules = guardrails.injection_findings(question)
        obs = self.tracing.start(trace_id=trace_id, question=masked, client=client, route=route,
                                 meta={"model": self.service.model, "prompt": self.service.prompt})
        obs.guardrail("input", input={"question": masked}, output={"pii_masked": dict(pii), "injection": rules},
                      blocked=bool(rules), changed=bool(pii))
        if self.metrics:
            for kind, n in pii.items():
                self.metrics.guardrail.labels(f"pii_{kind}").inc(n)
            if rules:
                self.metrics.guardrail.labels("injection_blocked").inc()
        checked = Checked(masked, dict(pii), obs)
        if rules:
            log.warning("trace %s: question blocked by the input guardrail: %s", trace_id, rules)
            checked.finish(output={"blocked": rules}, error="blocked by the input guardrail")
            raise GuardrailBlocked(rules)
        if pii:
            log.info("trace %s: personal data masked in the question: %s", trace_id, dict(pii))
        return checked

    def key(self, question: str) -> str:
        s = self.service
        return cache_key(question, model=s.model, prompt=s.prompt, tools_version=s.tools_version,
                         corpus=self.settings.corpus, mode=s.mode)

    async def lookup(self, question: str, trace_id: str) -> AskOut | None:
        if not self.settings.cache_enabled:
            return None
        t0 = time.perf_counter()
        entry = await self.cache.get(self.key(question))
        return from_cache(entry, trace_id=trace_id, seconds=time.perf_counter() - t0) if entry else None

    async def cached(self, c: Checked, trace_id: str) -> AskOut | None:
        """The cache step of a checked question (its trace ends here on a hit)."""
        hit = await self.lookup(c.question, trace_id)
        if hit is not None:
            c.obs.event("cache", output={"hit": True})
            c.finish(output={"answer": hit.answer, "status": hit.status, "cached": True})
        return hit

    async def prepare(self, client: str, question: str, c: Checked | None = None) -> Prepared:
        """Reserve the budget for one question (raises BudgetExhausted)."""
        r = await self.budget.reserve(client, self.settings.question_usd)
        if r is None:
            busy = await self.budget.busy(client)
            if c is not None:
                c.finish(output={"refused": "budget_busy" if busy else "budget_exhausted"}, level="WARNING")
            if busy:
                raise BudgetExhausted(BUSY_RETRY_S, busy=True)
            raise BudgetExhausted(seconds_to_midnight())
        return Prepared(self.key(question), r, client)

    async def run(self, p: Prepared, question: str | Checked, trace_id: str, on_token=None, on_step=None) -> AskOut:
        """Run the agent (once for concurrent requests of the same question), check the answer, settle the
        budget, fill the cache, keep the trace."""
        c = question if isinstance(question, Checked) else Checked(question, {})
        t0 = time.perf_counter()
        ledger = openrouter.Ledger()           # read in `finally` even if the run is cancelled (client left)

        async def compute() -> dict:
            trace = await self.service.run(c.question, trace_id=trace_id, max_usd=p.reservation.amount,
                                           ledger=ledger, on_token=on_token, on_step=on_step, obs=c.obs)
            self.check_answer(trace, c)
            await self.service.save(trace)
            return trace

        trace, shared = None, False
        if self.metrics:
            self.metrics.inflight.inc()
        try:
            trace, shared = await self.cache.single_flight(p.key, compute)
        except BaseException as e:
            c.finish(error=f"{type(e).__name__}: {e}"[:300] or type(e).__name__)
            raise
        finally:
            if self.metrics:
                self.metrics.inflight.dec()
            tokens = (trace["tokens_in"] + trace["tokens_out"]) if trace and not shared else 0
            await self.budget.settle(p.reservation, 0.0 if shared else ledger.usd, tokens)
            if self.metrics and p.client:
                spent = await self.budget.spent(p.client)
                self.metrics.budget_used.labels(p.client).set(spent / self.settings.daily_usd)
        if not shared and self.metrics:
            self.metrics.answered(trace)
        if trace["stop"].startswith("model_error") and not any(c2["status"] == "ok" for c2 in trace["tool_calls"]):
            c.finish(error=f"provider down: {trace['stop']}"[:300])
            raise ProviderDown(trace["stop"])
        c.finish(trace)
        if shared:                              # answered by a concurrent request of the same question
            out = to_out(trace, trace_id=trace_id, seconds=time.perf_counter() - t0, model=self.service.model,
                         prompt=self.service.prompt)
            return out.model_copy(update={"cached": True, "usage": UsageOut()})
        why_not = cacheable(trace) if self.settings.cache_enabled else "the cache is switched off"
        if why_not is None:
            await self.cache.put(p.key, trace)
        else:
            log.info("trace %s not cached: %s", trace_id, why_not)
        out = to_out(trace, trace_id=trace_id, seconds=time.perf_counter() - t0, model=self.service.model,
                     prompt=self.service.prompt)
        if self.tracing.enabled:
            out.langfuse_url = await asyncio.to_thread(self.tracing.url, trace_id)
        return out

    def check_answer(self, trace: dict, c: Checked) -> None:
        """The output guardrail: no image and no link to a site that is not a source (data could leave by URL).
        The stream has already sent the raw tokens; the checked answer is the one in `done`, the cache and the
        trace file (README, "Threat model")."""
        g = trace.setdefault("guardrails", {})
        g["input_pii"] = c.pii
        res = guardrails.clean_answer(trace.get("answer") or "", [s.get("url") for s in trace.get("sources") or []])
        g["output_removed"] = res.removed
        if res.removed:
            log.warning("trace %s: removed from the answer: %s", trace.get("trace_id"), res.removed)
            trace["answer"] = res.answer
        c.obs.guardrail("output", input={"sources": [s.get("url") for s in trace.get("sources") or []]},
                        output={"removed": res.removed}, changed=bool(res.removed))

    async def answer(self, client: str, question: str, trace_id: str, on_token=None, on_step=None,
                     route: str = "/v1/ask") -> AskOut:
        c = self.check(client, question, trace_id, route)
        try:
            hit = await self.cached(c, trace_id)
            if hit is not None:
                return hit
            p = await self.prepare(client, c.question, c)
        except BaseException as e:
            c.finish(error=f"{type(e).__name__}: {e}"[:300])
            raise
        return await self.run(p, c, trace_id, on_token, on_step)
