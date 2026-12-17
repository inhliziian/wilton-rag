"""The HTTP API over the block 3 agent.

    uvicorn api.app:create_app --factory --port 8000        (make api; docker compose up)

    POST /v1/ask            {"question": "..."} -> the answer as JSON
    POST /v1/ask/stream     the same, as Server-Sent Events: meta, tool, token ..., done (or error)
    POST /v1/jobs           {"questions": [...]} -> 202 {job_id}; answered in the background
    GET  /v1/jobs/{id}      the job's state and the answers so far
    GET  /v1/usage          this key's spending today and requests this minute
    GET  /health            Redis, the model client, the index (no key needed)
    GET  /metrics           Prometheus metrics: the four golden signals (api/metrics.py; no key, keep it internal)
    GET  /ui                a one-page chat to try the assistant (no key: it runs as client "ui"; UI_ENABLED=0 hides
                            it), with POST /ui/ask/stream and GET /ui/stats (the last 5 minutes and the alert)

Every /v1 route needs an API key (X-API-Key: <key> or Authorization: Bearer <key>), then passes the rate limit
(429 + Retry-After) and the daily budget (429 + Retry-After). Every response has X-Trace-Id; the same id is in the
log line of the request and in the name of its trace file (traces/, agent.py --replay).
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from pathlib import Path

import httpx
import redis.asyncio as aioredis
from fastapi import BackgroundTasks, Depends, FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST
from redis.exceptions import RedisError
from starlette.exceptions import HTTPException

import openrouter
import tools
from api.alerts import QUESTION_ROUTES, AlertMonitor, Rule
from api.cache import AnswerCache
from api.jobs import ACTIVE, JobStore, run_job
from api.limits import MIN_RESERVE_USD, Budget, hit_rate, rate_count, seconds_to_midnight, utc_day
from api.metrics import Metrics
from api.schemas import AskIn, AskOut, ErrorOut, JobAccepted, JobIn, JobOut, UsageToday
from api.service import AgentService, BudgetExhausted, Gateway, GuardrailBlocked, ProviderDown, RealAgent
from api.settings import Settings
from observability import Tracing

UI_PAGE = Path(__file__).parent / "static" / "index.html"

log = logging.getLogger("api")
HEARTBEAT_S = 15            # an SSE comment this often keeps proxies from closing a quiet stream

ERRORS = {401: {"model": ErrorOut, "description": "No or unknown API key"},
          400: {"model": ErrorOut, "description": "The question was refused by the input guardrail (an injection)"},
          429: {"model": ErrorOut, "description": "Rate limit or daily budget; see Retry-After"},
          503: {"model": ErrorOut, "description": "Model provider or Redis unavailable; see Retry-After"}}


class ApiError(HTTPException):
    def __init__(self, status: int, error: str, detail: str | None = None, retry_after: int | None = None,
                 headers: dict | None = None):
        h = dict(headers or {})
        if retry_after is not None:
            h["Retry-After"] = str(retry_after)
        super().__init__(status, detail, h or None)
        self.error = error


# ---------------------------------------------------------------- lifespan and dependencies

def default_redis(s: Settings):
    return aioredis.from_url(s.redis_url, decode_responses=True)


def default_agent(s: Settings) -> AgentService | None:
    try:
        return RealAgent(s, openrouter.AsyncOpenRouter())    # the one async client of this process
    except SystemExit as e:                                  # no OPENROUTER_API_KEY: /health says so, /v1 -> 503
        log.error("model client not created: %s", e)
        return None


def default_tracing(s: Settings) -> Tracing:
    return Tracing.from_env()


def create_app(settings: Settings | None = None, redis_factory=default_redis, agent_factory=default_agent,
               tracing_factory=default_tracing, alert_rule: Rule | None = None,
               alert_http: httpx.AsyncClient | None = None) -> FastAPI:
    if not logging.getLogger().handlers:      # under uvicorn only its own loggers have handlers
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = app.state.settings = settings or Settings.from_env()
        if not s.api_keys:
            raise RuntimeError("API_KEYS is empty: no client could use the API. Put `API_KEYS=<name>:<key>` in .env "
                               "(make setup creates one; see .env.example)")
        # tool calls run in worker threads (asyncio.to_thread): enough of them for 20+ concurrent questions
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(s.tool_threads, "tool"))
        app.state.redis = redis_factory(s)
        app.state.cache = AnswerCache(app.state.redis, s.cache_ttl_s)
        app.state.budget = Budget(app.state.redis, s.daily_usd)
        app.state.jobs = JobStore(app.state.redis, s.job_ttl_s)
        app.state.interrupted = await app.state.jobs.reconcile()
        app.state.agent = agent_factory(s)
        app.state.metrics = Metrics()
        openrouter.PROVIDER_LISTENERS.append(app.state.metrics.provider_event)
        app.state.tracing = tracing_factory(s)
        own_http = alert_http is None and bool(s.alert_webhook)
        app.state.alerts = AlertMonitor(alert_rule, webhook=s.alert_webhook or None,
                                        http=httpx.AsyncClient() if own_http else alert_http)
        app.state.ui_page = await asyncio.to_thread(UI_PAGE.read_text, encoding="utf-8") if s.ui_enabled else ""
        app.state.index_ready = False
        if s.warm_up:
            try:
                await asyncio.to_thread(tools.warm_up)
                app.state.index_ready = True
            except SystemExit as e:          # search.py exits when the index is missing: refuse to start
                raise RuntimeError(f"search index not ready: {e} (make index, or let the container build it)")
        log.info("API ready: %d key(s), model %s, prompt %s, corpus %s, %d per minute, $%.2f per key per day",
                 len(s.api_keys), s.model, s.prompt, s.corpus, s.rate_per_minute, s.daily_usd)
        yield
        openrouter.PROVIDER_LISTENERS.remove(app.state.metrics.provider_event)
        if app.state.agent is not None:
            await app.state.agent.aclose()
        await asyncio.to_thread(app.state.tracing.shutdown)        # sends the last Langfuse spans
        if own_http:
            await app.state.alerts.http.aclose()
        await app.state.redis.aclose()

    app = FastAPI(title="Wilton Town Council assistant", version="1.0", lifespan=lifespan,
                  description="Answers about Wilton Town Council's public documents, with citations.")
    _routes(app)
    app.add_middleware(TraceIdMiddleware)
    return app


class TraceIdMiddleware:
    """A trace id for every request (request.state.trace_id, the X-Trace-Id header) and one JSON log line when the
    response has ended: for a stream that is after its last event, so `ms` is the whole request.
    Plain ASGI, not BaseHTTPMiddleware, which gets in the way of streaming and of noticing a client that left."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope.setdefault("state", {})
        state["trace_id"] = trace_id = uuid.uuid4().hex[:16]
        t0, status = time.perf_counter(), {"code": None}

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-trace-id", trace_id.encode()))
                rate = state.get("rate")
                if rate is not None and not any(k.lower() == b"x-ratelimit-limit" for k, _ in headers):
                    headers.append((b"x-ratelimit-limit", str(rate.limit).encode()))
                    headers.append((b"x-ratelimit-remaining", str(max(rate.limit - rate.count, 0)).encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            ms = round((time.perf_counter() - t0) * 1000)
            outcome = outcome_of(state, status["code"])
            log.info(json.dumps({"event": "request", "trace_id": trace_id, "client": state.get("client"),
                                 "method": scope["method"], "path": scope["path"], "status": status["code"],
                                 "outcome": outcome, "error": state.get("error"), "ms": ms}))
            app_state = getattr(scope.get("app"), "state", None)
            if app_state is not None and hasattr(app_state, "metrics"):
                count(app_state, route_of(scope["path"]), outcome, ms / 1000)


ERROR_OUTCOME = {"provider_unavailable": "provider_down", "internal_error": "error", "prompt_injection": "blocked",
                 "unauthorized": "unauthorized", "validation_error": "invalid"}


def outcome_of(state: dict, code: int | None) -> str:
    """One word for how a request ended: an answer's status, cached, or the error (metrics, alert, log)."""
    if state.get("outcome"):
        return state["outcome"]
    if state.get("error"):
        return ERROR_OUTCOME.get(state["error"], state["error"])
    if code == 422:
        return "invalid"
    return "ok" if code and code < 400 else str(code)


def route_of(path: str) -> str:
    if path.startswith("/v1/jobs/"):
        return "/v1/jobs/{id}"
    return path if path in ("/v1/ask", "/v1/ask/stream", "/ui/ask/stream", "/v1/jobs", "/v1/usage", "/health",
                            "/metrics", "/ui", "/ui/stats") else "other"


def count(app_state, route: str, outcome: str, seconds: float | None) -> None:
    """Metrics for every request; the alert's window for questions only."""
    app_state.metrics.requests.labels(route, outcome).inc()
    if seconds is not None and route != "job":
        app_state.metrics.latency.labels(route).observe(seconds)
    if route in QUESTION_ROUTES and outcome not in ("invalid", "unauthorized"):
        app_state.alerts.record(outcome, seconds)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_agent(request: Request) -> AgentService:
    """The agent. Tests replace it: app.dependency_overrides[get_agent] = lambda: FakeAgent()."""
    agent = request.app.state.agent
    if agent is None:
        raise ApiError(503, "model_not_configured", "OPENROUTER_API_KEY is not set on the server")
    return agent


def get_gateway(request: Request, service: AgentService = Depends(get_agent)) -> Gateway:
    st = request.app.state
    return Gateway(st.settings, st.cache, st.budget, service, st.tracing, st.metrics)


def client_name(request: Request, settings: Settings = Depends(get_settings)) -> str:
    """The client behind the API key. Unknown or missing key: 401."""
    key = request.headers.get("x-api-key") or ""
    auth = request.headers.get("authorization") or ""
    if not key and auth.lower().startswith("bearer "):
        key = auth[7:].strip()
    if key:
        for known, name in settings.api_keys.items():
            if hmac.compare_digest(key.encode(), known.encode()):
                request.state.client = name
                return name
    raise ApiError(401, "unauthorized", "send a valid API key in X-API-Key (or Authorization: Bearer)",
                   headers={"WWW-Authenticate": "Bearer"})


async def check_rate(request: Request, client: str, weight: int = 1) -> None:
    s: Settings = request.app.state.settings
    r = await hit_rate(request.app.state.redis, client, s.rate_per_minute, weight)
    request.state.rate = r
    if not r.allowed:
        raise ApiError(429, "rate_limited", f"{r.limit} requests per minute for this key; this would be number "
                                            f"{r.count}", retry_after=r.retry_after,
                       headers={"X-RateLimit-Limit": str(r.limit), "X-RateLimit-Remaining": "0"})


async def rate_limited(request: Request, client: str = Depends(client_name)) -> str:
    await check_rate(request, client)
    return client


def ui_on(request: Request) -> None:
    if not request.app.state.settings.ui_enabled:
        raise ApiError(404, "not_found", "the UI is switched off (UI_ENABLED=0)")


async def ui_client(request: Request, _: None = Depends(ui_on)) -> str:
    """The UI needs no key: its requests run as one client, with that client's rate limit and daily budget."""
    client = request.state.client = request.app.state.settings.ui_client
    await check_rate(request, client)
    return client


# ---------------------------------------------------------------- routes

def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _routes(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, e: HTTPException):
        request.state.error = getattr(e, "error", None) or str(e.status_code)
        body = ErrorOut(error=getattr(e, "error", None) or ("not_found" if e.status_code == 404 else "error"),
                        detail=e.detail if isinstance(e.detail, str) else None,
                        trace_id=getattr(request.state, "trace_id", None))
        return JSONResponse(body.model_dump(), e.status_code, headers=e.headers)

    @app.exception_handler(BudgetExhausted)
    async def budget_error(request: Request, e: BudgetExhausted):
        request.state.error = "budget_busy" if e.busy else "budget_exhausted"
        body = ErrorOut(error=request.state.error, detail=str(e), trace_id=request.state.trace_id)
        return JSONResponse(body.model_dump(), 429, headers={"Retry-After": str(e.retry_after)})

    @app.exception_handler(GuardrailBlocked)
    async def blocked_error(request: Request, e: GuardrailBlocked):
        request.state.error = "prompt_injection"
        body = ErrorOut(error="prompt_injection", detail=str(e), trace_id=request.state.trace_id)
        return JSONResponse(body.model_dump(), 400)

    @app.exception_handler(ProviderDown)
    async def provider_error(request: Request, e: ProviderDown):
        request.state.error = "provider_unavailable"
        body = ErrorOut(error="provider_unavailable", detail="the language model is not reachable; try again later",
                        trace_id=request.state.trace_id)
        log.warning("trace %s: provider down: %s", request.state.trace_id, e)
        return JSONResponse(body.model_dump(), 503, headers={"Retry-After": str(e.retry_after)})

    @app.exception_handler(RedisError)
    async def redis_error(request: Request, e: RedisError):
        # Fail closed: without Redis the rate limit and the budget cannot be checked, so nothing is answered.
        log.error("trace %s: redis: %s: %s", request.state.trace_id, type(e).__name__, e)
        request.state.error = "storage_unavailable"
        body = ErrorOut(error="storage_unavailable", detail="try again later", trace_id=request.state.trace_id)
        return JSONResponse(body.model_dump(), 503, headers={"Retry-After": "5"})

    @app.exception_handler(Exception)
    async def internal_error(request: Request, e: Exception):
        log.exception("trace %s: unhandled error", getattr(request.state, "trace_id", None))
        request.state.error = "internal_error"
        body = ErrorOut(error="internal_error", trace_id=getattr(request.state, "trace_id", None))
        return JSONResponse(body.model_dump(), 500)

    @app.get("/health")
    async def health(request: Request):
        st = request.app.state
        try:
            redis_ok = bool(await st.redis.ping())
        except RedisError as e:
            redis_ok = False
            log.error("health: redis: %s", e)
        out = {"status": "ok" if redis_ok and st.agent is not None else "degraded", "redis": redis_ok,
               "model_client": st.agent is not None, "index": st.index_ready,
               "interrupted_jobs_at_startup": len(st.interrupted)}
        return JSONResponse(out, 200 if redis_ok else 503)

    @app.post("/v1/ask", response_model=AskOut, responses=ERRORS)
    async def ask(body: AskIn, request: Request, client: str = Depends(rate_limited),
                  gw: Gateway = Depends(get_gateway)) -> AskOut:
        out = await gw.answer(client, body.question, request.state.trace_id)
        request.state.outcome = "cached" if out.cached else out.status
        return out

    @app.post("/v1/ask/stream", responses={**ERRORS, 200: {"content": {"text/event-stream": {}},
                                                           "description": "meta, tool, token ..., done | error"}})
    async def ask_stream(body: AskIn, request: Request, client: str = Depends(rate_limited),
                         gw: Gateway = Depends(get_gateway)):
        return await stream_answer(request, gw, client, body.question, "/v1/ask/stream")

    @app.post("/v1/jobs", status_code=202, response_model=JobAccepted, responses=ERRORS)
    async def create_job(body: JobIn, request: Request, response: Response, background: BackgroundTasks,
                         client: str = Depends(client_name), gw: Gateway = Depends(get_gateway)) -> JobAccepted:
        st = request.app.state
        await check_rate(request, client, weight=len(body.questions))     # a batch costs one per question
        if await st.budget.spent(client) >= st.settings.daily_usd - MIN_RESERVE_USD:
            raise BudgetExhausted(seconds_to_midnight())
        job = await st.jobs.create(client, body.questions)
        background.add_task(run_job, st.jobs, gw, job["job_id"],
                            lambda outcome, seconds: count(st, "job", outcome, seconds))
        url = f"/v1/jobs/{job['job_id']}"
        response.headers["Location"] = url
        return JobAccepted(job_id=job["job_id"], status=job["status"], status_url=url)

    @app.get("/v1/jobs/{job_id}", response_model=JobOut, responses=ERRORS)
    async def get_job(job_id: str, request: Request, client: str = Depends(client_name)) -> JobOut:
        job = await request.app.state.jobs.get(job_id) if job_id.isalnum() and len(job_id) <= 64 else None
        if job is None or job["client"] != client:      # another key's job is "not found", not "forbidden"
            raise ApiError(404, "not_found", "no such job for this API key")
        return JobOut(**{k: v for k, v in job.items() if k != "client"})

    @app.get("/v1/usage", response_model=UsageToday, responses=ERRORS)
    async def usage(request: Request, client: str = Depends(client_name)) -> UsageToday:
        st = request.app.state
        return UsageToday(client=client, day=utc_day(), usd_spent=round(await st.budget.spent(client), 6),
                          usd_reserved=round(await st.budget.reserved(client), 6), usd_budget=st.settings.daily_usd,
                          requests_this_minute=await rate_count(st.redis, client),
                          requests_per_minute=st.settings.rate_per_minute)

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request):
        st = request.app.state
        try:
            st.metrics.jobs_active.set(await st.redis.scard(ACTIVE))
        except RedisError as e:
            log.error("metrics: redis: %s", e)
        return Response(st.metrics.text(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/ui", include_in_schema=False, dependencies=[Depends(ui_on)])
    async def ui_page(request: Request):
        return HTMLResponse(request.app.state.ui_page)          # read once at startup (no file I/O on the loop)

    @app.post("/ui/ask/stream", include_in_schema=False)
    async def ui_ask(body: AskIn, request: Request, client: str = Depends(ui_client),
                     gw: Gateway = Depends(get_gateway)):
        return await stream_answer(request, gw, client, body.question, "/ui/ask/stream")

    @app.get("/ui/stats", include_in_schema=False, dependencies=[Depends(ui_on)])
    async def ui_stats(request: Request):
        st = request.app.state
        client = st.settings.ui_client
        return {**st.alerts.stats(), "langfuse": st.tracing.enabled, "model": st.settings.model,
                "fallback_model": st.settings.fallback_model or None,
                "budget": {"client": client, "usd_spent": round(await st.budget.spent(client), 4),
                           "usd_budget": st.settings.daily_usd}}


async def stream_answer(request: Request, gw: Gateway, client: str, question: str, route: str):
    """POST /v1/ask/stream and /ui/ask/stream: the answer as Server-Sent Events (meta, tool, token ..., done | error).
    The guardrail, the cache and the budget are checked before the stream starts, so a 400 or 429 is a real one."""
    trace_id = request.state.trace_id
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    c = gw.check(client, question, trace_id, route)
    try:
        hit = await gw.cached(c, trace_id)
        if hit is None:
            prepared = await gw.prepare(client, c.question, c)
    except BaseException as e:
        c.finish(error=f"{type(e).__name__}: {e}"[:300])
        raise
    if hit is not None:
        request.state.outcome = "cached"

        async def cached():
            yield sse("meta", {"trace_id": trace_id, "cached": True, "pii_masked": sum(c.pii.values())})
            yield sse("token", {"step": None, "text": hit.answer})
            yield sse("done", hit.model_dump())
        return StreamingResponse(cached(), media_type="text/event-stream", headers=headers)

    async def events():
        queue: asyncio.Queue = asyncio.Queue()
        end = object()

        def on_token(step, text):
            queue.put_nowait(("token", {"step": step, "text": text}))

        def on_step(step, trace):
            for rec in trace["tool_calls"]:
                if rec.get("step") == step["step"]:
                    queue.put_nowait(("tool", {"step": step["step"], "name": rec["name"], "args": rec.get("args"),
                                               "status": rec["status"], "ms": rec.get("ms")}))
            if step.get("fallback_from"):
                queue.put_nowait(("fallback", {"step": step["step"], "model": step["model"]}))

        task = asyncio.create_task(gw.run(prepared, c, trace_id, on_token, on_step))
        task.add_done_callback(lambda _: queue.put_nowait(end))
        try:
            yield sse("meta", {"trace_id": trace_id, "cached": False, "pii_masked": sum(c.pii.values())})
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), HEARTBEAT_S)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if item is end:
                    break
                yield sse(*item)
            try:
                out = task.result()
                request.state.outcome = out.status
                yield sse("done", out.model_dump())
            except ProviderDown as e:
                request.state.outcome = "provider_down"
                log.warning("trace %s: provider down: %s", trace_id, e)
                yield sse("error", {"error": "provider_unavailable", "status": 503, "trace_id": trace_id,
                                    "retry_after": e.retry_after,
                                    "detail": "the language model and its backup are not reachable; try again later"})
            except Exception:  # noqa: BLE001 - the 200 is already sent: the error goes in the stream
                request.state.outcome = "error"
                log.exception("trace %s: stream failed", trace_id)
                yield sse("error", {"error": "internal_error", "status": 500, "trace_id": trace_id})
        finally:
            if not task.done():          # the client went away: stop the agent (the budget is settled)
                request.state.outcome = "client_left"
                log.info("trace %s: client left the stream, run cancelled", trace_id)
                task.cancel()

    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
