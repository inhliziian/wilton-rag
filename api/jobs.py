"""Background jobs: a batch of questions, answered one by one after the API has answered 202.

Run with FastAPI's BackgroundTasks, in the API process, on its event loop; the job's state lives in Redis
(job:<id>, JSON, with a TTL), so GET /v1/jobs/{id} works from any request.

What happens on a restart: the job runs inside the API process, so a restart (deploy, crash, OOM) stops it.
Nothing re-runs it. The ids of unfinished jobs are kept in the Redis set jobs:active; at startup the API marks
every job still in it as "interrupted" (answers already given stay in the job; they are also in the answer
cache, so submitting the same questions again costs only the unanswered ones). The client sees "interrupted"
and decides. This holds for one API process (compose runs one); with several, a restarting process cannot tell
a dead process's jobs from a live one's, and a queue with a worker (arq, Celery) would be the next step.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

from api.service import BudgetExhausted, Gateway, GuardrailBlocked, ProviderDown

log = logging.getLogger("api.jobs")
ACTIVE = "jobs:active"
INTERRUPTED = ("the server restarted while this job was running; submit it again (questions already answered "
               "are cached and cost nothing)")


class JobStore:
    def __init__(self, redis, ttl_s: int):
        self.redis, self.ttl_s = redis, ttl_s

    async def create(self, client: str, questions: list[str]) -> dict:
        now = time.time()
        job = {"job_id": uuid.uuid4().hex, "client": client, "status": "queued", "created_at": now,
               "updated_at": now, "total": len(questions), "done": 0, "error": None,
               "items": [{"index": i, "question": q, "result": None, "error": None} for i, q in enumerate(questions)]}
        async with self.redis.pipeline(transaction=True) as p:
            p.set(f"job:{job['job_id']}", json.dumps(job, ensure_ascii=False), ex=self.ttl_s)
            p.sadd(ACTIVE, job["job_id"])
            await p.execute()
        return job

    async def get(self, job_id: str) -> dict | None:
        raw = await self.redis.get(f"job:{job_id}")
        return json.loads(raw) if raw else None

    async def save(self, job: dict) -> None:
        job["updated_at"] = time.time()
        async with self.redis.pipeline(transaction=True) as p:
            p.set(f"job:{job['job_id']}", json.dumps(job, ensure_ascii=False), ex=self.ttl_s)
            if job["status"] in ("done", "failed", "interrupted"):
                p.srem(ACTIVE, job["job_id"])
            await p.execute()

    async def reconcile(self) -> list[str]:
        """At startup: jobs that were queued or running when the process stopped are marked interrupted."""
        marked = []
        for job_id in await self.redis.smembers(ACTIVE):
            job = await self.get(job_id)
            if job is None:                                   # expired
                await self.redis.srem(ACTIVE, job_id)
                continue
            if job["status"] in ("queued", "running"):
                job.update(status="interrupted", error=INTERRUPTED)
                await self.save(job)
                marked.append(job_id)
        if marked:
            log.warning("marked %d unfinished job(s) as interrupted: %s", len(marked), ", ".join(marked))
        return marked


async def run_job(store: JobStore, gateway: Gateway, job_id: str, count=None) -> None:
    """The background task. Never raises: every outcome is written to the job.
    count(outcome, seconds): metrics and the alert, per question (app.count with route "job")."""
    count = count or (lambda outcome, seconds: None)
    job = await store.get(job_id)
    if job is None:
        log.error("job %s vanished before it started", job_id)
        return
    job["status"] = "running"
    await store.save(job)
    try:
        for item in job["items"]:
            trace_id = f"{job_id[:8]}-{item['index']:02d}"
            t0 = time.perf_counter()
            try:
                out = await gateway.answer(job["client"], item["question"], trace_id, route="job")
                item["result"] = out.model_dump()
                count("cached" if out.cached else out.status, time.perf_counter() - t0)
            except GuardrailBlocked as e:
                item["error"] = {"error": "prompt_injection", "detail": str(e), "trace_id": trace_id}
                count("blocked", None)
            except BudgetExhausted as e:
                count("budget_busy" if e.busy else "budget_exhausted", None)
                for rest in job["items"][item["index"]:]:
                    rest["error"] = {"error": "budget_exhausted", "detail": str(e), "trace_id": None}
                job.update(status="failed", error=f"the daily budget ran out after {job['done']} of "
                                                  f"{job['total']} questions")
                break
            except ProviderDown as e:
                item["error"] = {"error": "provider_unavailable", "detail": str(e), "trace_id": trace_id}
                count("provider_down", time.perf_counter() - t0)
            except Exception as e:  # noqa: BLE001 - one broken question must not lose the others
                log.exception("job %s question %d failed", job_id, item["index"])
                item["error"] = {"error": "internal_error", "detail": type(e).__name__, "trace_id": trace_id}
                count("error", time.perf_counter() - t0)
            job["done"] += 1
            await store.save(job)
        if job["status"] == "running":
            job["status"] = "done"
        await store.save(job)
    except asyncio.CancelledError:              # shutdown while running: say so instead of "running" forever
        job.update(status="interrupted", error=INTERRUPTED)
        await asyncio.shield(store.save(job))
        raise
