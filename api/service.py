"""What sits between the routes and the agent: the cache, the budget and the agent run, in that order.

    question -> cache (hit: answer, cost 0) -> reserve budget (none left: 429) -> agent (single flight)
             -> settle budget with the real cost -> store in the cache if the answer is complete

The agent is an AgentService: RealAgent runs agent.arun_agent with the async OpenRouter client; the tests put a
stand-in in its place with FastAPI's dependency_overrides, so no test calls the model.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import agent
import openrouter
from api.cache import AnswerCache, cache_key, cacheable
from api.limits import BUSY_RETRY_S, Budget, Reservation, seconds_to_midnight
from api.schemas import AskOut, SourceOut, UsageOut
from api.settings import Settings

log = logging.getLogger("api")
PROVIDER_RETRY_AFTER = 30          # seconds, in the 503 when the model provider fails


class BudgetExhausted(Exception):
    """busy: the budget is reserved by this key's questions still running (retry in seconds), not spent."""

    def __init__(self, retry_after: int, busy: bool = False):
        super().__init__("the daily budget of this API key is reserved by its questions still running; retry in a "
                         "few seconds" if busy else "the daily budget of this API key is used up")
        self.retry_after, self.busy = retry_after, busy


class ProviderDown(Exception):
    """The model could not be reached at all: no answer and nothing found. (Step 5 adds a fallback here.)"""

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
                  on_token=None, on_step=None) -> dict:
        raise NotImplementedError

    async def aclose(self) -> None:
        pass


class RealAgent(AgentService):
    def __init__(self, settings: Settings, client: openrouter.AsyncOpenRouter):
        self.settings, self.client = settings, client
        self.model, self.prompt, self.tools_version = settings.model, settings.prompt, settings.tools_version

    async def run(self, question, *, trace_id, max_usd, ledger, on_token=None, on_step=None) -> dict:
        trace = await agent.arun_agent(question, self.client, prompt=self.prompt, tools_version=self.tools_version,
                                       model=self.model, limits={"max_usd": max_usd}, read_only=True,
                                       on_token=on_token, on_step=on_step, trace_id=trace_id, ledger=ledger)
        if self.settings.save_traces:
            path = await asyncio.to_thread(agent.save_trace, trace)
            log.info("trace %s saved: %s", trace_id, path.name)
        return trace

    async def aclose(self) -> None:
        await self.client.aclose()


def to_out(trace: dict, *, trace_id: str, seconds: float, model: str, prompt: str) -> AskOut:
    return AskOut(
        trace_id=trace_id, answer=trace["answer"] or "", status=trace["status"], stop=trace["stop"],
        sources=[SourceOut(**{k: s.get(k) for k in SourceOut.model_fields}) for s in trace.get("sources") or []],
        cached=False, seconds=round(seconds, 2), model=model, prompt=prompt,
        usage=UsageOut(tokens_in=trace["tokens_in"], tokens_out=trace["tokens_out"], usd=round(trace["usd"], 6),
                       model_calls=len(trace["steps"]), tool_calls=len(trace["tool_calls"])))


def from_cache(entry: dict, *, trace_id: str, seconds: float) -> AskOut:
    return AskOut(trace_id=trace_id, cached=True, seconds=round(seconds, 3), usage=UsageOut(),
                  **{k: entry[k] for k in ("answer", "status", "stop", "model", "prompt")},
                  sources=[SourceOut(**s) for s in entry["sources"]])


@dataclass
class Prepared:
    """A question that passed the cache and the budget, ready to run."""
    key: str
    reservation: Reservation


class Gateway:
    def __init__(self, settings: Settings, cache: AnswerCache, budget: Budget, service: AgentService):
        self.settings, self.cache, self.budget, self.service = settings, cache, budget, service

    def key(self, question: str) -> str:
        s = self.service
        return cache_key(question, model=s.model, prompt=s.prompt, tools_version=s.tools_version,
                         corpus=self.settings.corpus, mode=s.mode)

    async def lookup(self, question: str, trace_id: str) -> AskOut | None:
        t0 = time.perf_counter()
        entry = await self.cache.get(self.key(question))
        return from_cache(entry, trace_id=trace_id, seconds=time.perf_counter() - t0) if entry else None

    async def prepare(self, client: str, question: str) -> Prepared:
        """Reserve the budget for one question (raises BudgetExhausted)."""
        r = await self.budget.reserve(client, self.settings.question_usd)
        if r is None:
            if await self.budget.busy(client):
                raise BudgetExhausted(BUSY_RETRY_S, busy=True)
            raise BudgetExhausted(seconds_to_midnight())
        return Prepared(self.key(question), r)

    async def run(self, p: Prepared, question: str, trace_id: str, on_token=None, on_step=None) -> AskOut:
        """Run the agent (once for concurrent requests of the same question), settle the budget, fill the cache."""
        t0 = time.perf_counter()
        ledger = openrouter.Ledger()           # read in `finally` even if the run is cancelled (client left)

        async def compute() -> dict:
            return await self.service.run(question, trace_id=trace_id, max_usd=p.reservation.amount, ledger=ledger,
                                          on_token=on_token, on_step=on_step)

        trace, shared = None, False
        try:
            trace, shared = await self.cache.single_flight(p.key, compute)
        finally:
            tokens = (trace["tokens_in"] + trace["tokens_out"]) if trace and not shared else 0
            await self.budget.settle(p.reservation, 0.0 if shared else ledger.usd, tokens)
        if trace["stop"].startswith("model_error") and not any(c["status"] == "ok" for c in trace["tool_calls"]):
            raise ProviderDown(trace["stop"])
        if shared:                              # answered by a concurrent request of the same question
            out = to_out(trace, trace_id=trace_id, seconds=time.perf_counter() - t0, model=self.service.model,
                         prompt=self.service.prompt)
            return out.model_copy(update={"cached": True, "usage": UsageOut()})
        why_not = cacheable(trace)
        if why_not is None:
            await self.cache.put(p.key, trace)
        else:
            log.info("trace %s not cached: %s", trace_id, why_not)
        return to_out(trace, trace_id=trace_id, seconds=time.perf_counter() - t0, model=self.service.model,
                      prompt=self.service.prompt)

    async def answer(self, client: str, question: str, trace_id: str, on_token=None, on_step=None) -> AskOut:
        hit = await self.lookup(question, trace_id)
        if hit is not None:
            return hit
        p = await self.prepare(client, question)
        return await self.run(p, question, trace_id, on_token, on_step)
