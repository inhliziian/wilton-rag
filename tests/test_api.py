"""1b-1e: the HTTP API with the agent replaced (dependency_overrides) and Redis in memory (fakeredis)."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from api import limits
from api.cache import cache_key, normalize
from api.jobs import ACTIVE, JobStore
from conftest import ALICE, BOB, CCTV, FakeAgent, make_app, run, started

Q = {"question": "How long are CCTV recordings kept?"}


# ---------------------------------------------------------------- 1b: endpoints and schemas

def test_ask_returns_the_answer_as_json():
    fake = FakeAgent()

    async def main():
        async with started(make_app(fake)) as http:
            return await http.post("/v1/ask", json=Q, headers=ALICE)

    r = run(main())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "answered" and body["cached"] is False and CCTV in body["answer"]
    assert body["sources"][0]["source_id"] == f"{CCTV}#003" and body["usage"]["usd"] == 0.004
    assert r.headers["x-trace-id"] == body["trace_id"] == fake.runs[0]["trace_id"]   # one id: response, log, trace
    assert r.headers["x-ratelimit-limit"] == "30"


@pytest.mark.parametrize("payload, why", [
    ({}, "missing question"),
    ({"question": ""}, "empty"),
    ({"question": "   \n  "}, "only spaces"),
    ({"question": "x" * 501}, "too long"),
    ({"question": 42}, "not a string"),
    ({"question": "ok question?", "model": "openai/gpt-5"}, "unknown field (the client cannot pick a model)"),
    ([1, 2], "not an object"),
])
def test_a_bad_request_is_422_not_500(payload, why):
    with TestClient(make_app()) as c:                 # the plain sync test client works the same way
        r = c.post("/v1/ask", json=payload, headers=ALICE)
    assert r.status_code == 422, (why, r.status_code, r.text)


def test_broken_json_is_422():
    with TestClient(make_app()) as c:
        r = c.post("/v1/ask", content=b'{"question": ', headers={**ALICE, "content-type": "application/json"})
    assert r.status_code == 422


def test_no_or_wrong_key_is_401():
    with TestClient(make_app()) as c:
        assert c.post("/v1/ask", json=Q).status_code == 401
        r = c.post("/v1/ask", json=Q, headers={"X-API-Key": "wrong-key-0123456789"})
        assert r.status_code == 401 and r.json()["error"] == "unauthorized"
        assert c.post("/v1/ask", json=Q, headers=BOB).status_code == 200       # Bearer works too


def events_of(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith(":"))
        if lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_stream_sends_meta_tools_tokens_and_done():
    async def main():
        async with started(make_app(FakeAgent())) as http:
            return await http.post("/v1/ask/stream", json=Q, headers=ALICE)

    r = run(main())
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    ev = events_of(r.text)
    names = [e for e, _ in ev]
    assert names[0] == "meta" and names[1] == "tool" and names[-1] == "done"
    assert names.count("token") >= 3
    tokens = "".join(d["text"] for e, d in ev if e == "token").strip()
    done = ev[-1][1]
    assert tokens == done["answer"] and done["status"] == "answered" and done["trace_id"] == ev[0][1]["trace_id"]


def test_stream_validates_and_limits_like_ask():
    with TestClient(make_app()) as c:
        assert c.post("/v1/ask/stream", json={"question": ""}, headers=ALICE).status_code == 422
        assert c.post("/v1/ask/stream", json=Q).status_code == 401


def test_a_provider_outage_is_503_with_retry_after_not_500():
    """The model failed before anything was found: an honest 503, and nothing is cached."""
    fake = FakeAgent(stop="model_error: ProviderError: HTTP 503", status="partial", answer="I could not finish",
                     tool_calls=[])

    async def main():
        async with started(make_app(fake)) as http:
            a = await http.post("/v1/ask", json=Q, headers=ALICE)
            s = await http.post("/v1/ask/stream", json=Q, headers=ALICE)
            return a, s

    a, s = run(main())
    assert a.status_code == 503 and a.headers["retry-after"] == "30" and a.json()["error"] == "provider_unavailable"
    name, err = events_of(s.text)[-1]
    assert name == "error" and {k: err[k] for k in ("error", "status", "trace_id", "retry_after")} == {
        "error": "provider_unavailable", "status": 503, "trace_id": events_of(s.text)[0][1]["trace_id"],
        "retry_after": 30}
    assert "try again later" in err["detail"]
    assert len(fake.runs) == 2                     # not cached: the second request tried again


def test_an_unexpected_agent_error_is_a_clean_500_and_the_budget_is_settled():
    fake = FakeAgent(error=ValueError("bug"), usd=0.002)
    app = make_app(fake)

    async def main():
        async with started(app) as http:
            r = await http.post("/v1/ask", json=Q, headers=ALICE)
            return r, await app.state.budget.spent("alice")

    with pytest.raises(ValueError):    # the in-process transport re-raises; a server returns the JSON 500
        run(main())
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.post("/v1/ask", json=Q, headers=ALICE)
        assert r.status_code == 500 and r.json()["error"] == "internal_error" and r.json()["trace_id"]
        u = c.get("/v1/usage", headers=ALICE).json()
    assert abs(u["usd_spent"] - 2 * 0.002) < 1e-9        # the real cost was booked, the reservation released


def test_redis_down_is_503_fail_closed():
    app = make_app()

    async def main():
        async with started(app) as http:
            async def broken(*a, **k):
                raise RedisConnectionError("connection refused")
            app.state.redis.pipeline = lambda *a, **k: (_ for _ in ()).throw(RedisConnectionError("refused"))
            app.state.redis.get = broken
            return await http.post("/v1/ask", json=Q, headers=ALICE)

    r = run(main())
    assert r.status_code == 503 and r.json()["error"] == "storage_unavailable"


def test_openapi_documents_the_schemas():
    with TestClient(make_app()) as c:
        spec = c.get("/openapi.json").json()
    assert {"AskIn", "AskOut", "JobIn", "JobOut", "ErrorOut"} <= set(spec["components"]["schemas"])
    assert spec["components"]["schemas"]["AskIn"]["additionalProperties"] is False


# ---------------------------------------------------------------- 1c: cache

def test_the_same_question_is_answered_from_the_cache():
    fake = FakeAgent()

    async def main():
        async with started(make_app(fake)) as http:
            a = await http.post("/v1/ask", json={"question": "How long are CCTV recordings kept?"}, headers=ALICE)
            b = await http.post("/v1/ask", json={"question": "  how long are CCTV   recordings kept  "}, headers=BOB)
            s = await http.post("/v1/ask/stream", json=Q, headers=ALICE)
            return a.json(), b.json(), events_of(s.text)

    a, b, s = run(main())
    assert len(fake.runs) == 1                       # one agent run for three requests
    assert b["cached"] is True and b["answer"] == a["answer"] and b["usage"]["usd"] == 0
    assert b["trace_id"] != a["trace_id"]
    assert s[0][1]["cached"] is True and s[-1][1]["answer"] == a["answer"]


def test_the_cache_key_holds_everything_the_answer_depends_on():
    base = dict(model="m", prompt="agent_v5", tools_version="v1", corpus="c1", mode="read_only")
    k = cache_key("How long are CCTV recordings kept?", **base)
    assert cache_key("how long are cctv recordings kept", **base) == k           # normalised question
    for field, other in [("model", "m2"), ("prompt", "agent_v6"), ("tools_version", "v2"), ("corpus", "c2"),
                         ("mode", "full")]:
        assert cache_key("How long are CCTV recordings kept?", **{**base, field: other}) != k, field
    assert normalize("  Ｗhat\tIS it?!  ") == "what is it"


def test_a_new_prompt_version_does_not_get_old_answers():
    old, new = FakeAgent(prompt="agent_v5", answer="old"), FakeAgent(prompt="agent_v6", answer="new")
    app = make_app(old)

    async def main():
        async with started(app) as http:
            await http.post("/v1/ask", json=Q, headers=ALICE)
            from api.app import get_agent
            app.dependency_overrides[get_agent] = lambda: new
            return (await http.post("/v1/ask", json=Q, headers=ALICE)).json()

    r = run(main())
    assert r["answer"] == "new" and r["cached"] is False


@pytest.mark.parametrize("trace", [
    dict(status="partial", stop="max_steps: 8 model calls"),
    dict(status="partial", stop="answer"),             # a tool failed; answered from the part that worked
    dict(status="unavailable", stop="answer"),
    dict(status="answered", stop="answer: truncated at max_tokens"),
    dict(status="forbidden", stop="answer"),
])
def test_incomplete_answers_and_errors_are_not_cached(trace):
    fake = FakeAgent(**trace)

    async def main():
        async with started(make_app(fake)) as http:
            for _ in range(2):
                await http.post("/v1/ask", json=Q, headers=ALICE)

    run(main())
    assert len(fake.runs) == 2


def test_cached_answers_expire():
    app = make_app(cache_ttl_s=120)

    async def main():
        async with started(app) as http:
            await http.post("/v1/ask", json=Q, headers=ALICE)
            keys = [k async for k in app.state.redis.scan_iter("answer:*")]
            return [await app.state.redis.ttl(k) for k in keys]

    ttls = run(main())
    assert len(ttls) == 1 and 0 < ttls[0] <= 120


def test_a_question_repeated_while_it_runs_is_answered_once():
    """A client repeating the same question in a loop (or 5 at once): one agent run, one payment."""
    fake = FakeAgent(delay=0.2)

    async def main():
        async with started(make_app(fake)) as http:
            return await asyncio.gather(*(http.post("/v1/ask", json=Q, headers=ALICE) for _ in range(5)))

    rs = run(main())
    assert all(r.status_code == 200 for r in rs) and len(fake.runs) == 1
    assert sorted(r.json()["cached"] for r in rs) == [False, True, True, True, True]


# ---------------------------------------------------------------- 1d: rate limit and budget

def test_rate_limit_gives_429_with_retry_after():
    fake = FakeAgent()
    app = make_app(fake, rate_per_minute=3)

    async def main():
        async with started(app) as http:
            rs = [await http.post("/v1/ask", json={"question": f"question number {i}"}, headers=ALICE)
                  for i in range(5)]
            other = await http.post("/v1/ask", json=Q, headers=BOB)          # the limit is per key
            return rs, other

    rs, other = run(main())
    assert [r.status_code for r in rs] == [200, 200, 200, 429, 429]
    r = rs[3]
    assert r.json()["error"] == "rate_limited" and 1 <= int(r.headers["retry-after"]) <= 60
    assert r.headers["x-ratelimit-remaining"] == "0" and rs[2].headers["x-ratelimit-remaining"] == "0"
    assert other.status_code == 200 and len(fake.runs) == 4                   # 429s never reached the agent


def test_rate_counter_is_incremented_and_expired_in_one_transaction():
    import fakeredis

    async def main():
        r = fakeredis.FakeAsyncRedis(decode_responses=True)
        calls = []
        orig = r.pipeline

        def spy(*a, **k):
            calls.append(k.get("transaction", True))
            return orig(*a, **k)
        r.pipeline = spy
        res = await limits.hit_rate(r, "alice", limit=10, now=1_000_000.0)
        ttl = await r.ttl(f"rate:alice:{int(1_000_000 // 60)}")
        return res, ttl, calls

    res, ttl, calls = run(main())
    assert calls == [True] and res.allowed and res.count == 1
    assert 0 < ttl <= 65 and res.retry_after == 1_000_020 - 1_000_000      # to the end of the window


def test_daily_budget_stops_a_key_with_429_until_midnight():
    fake = FakeAgent(usd=0.02)
    app = make_app(fake, daily_usd=0.05, question_usd=0.03)

    async def main():
        async with started(app) as http:
            rs = [await http.post("/v1/ask", json={"question": f"question number {i}"}, headers=ALICE)
                  for i in range(4)]
            usage = (await http.get("/v1/usage", headers=ALICE)).json()
            bob = await http.post("/v1/ask", json={"question": "question number 9"}, headers=BOB)
            return rs, usage, bob

    rs, usage, bob = run(main())
    # 1st: reserve 0.03, spend 0.02; 2nd: reserve 0.03 (0.05 left... 0.03), spend 0.02 -> 0.04 spent;
    # 3rd: only 0.01 left, reserved and run with max_usd 0.01; the fake overspends (0.02) -> 0.06 spent; 4th: 429
    assert [r.status_code for r in rs] == [200, 200, 200, 429]
    assert [x["max_usd"] for x in fake.runs[:3]] == [0.03, 0.03, pytest.approx(0.01)]   # the agent gets what is left
    assert rs[3].json()["error"] == "budget_exhausted" and abs(int(rs[3].headers["retry-after"]) - limits.seconds_to_midnight()) <= 2
    assert usage["usd_spent"] == pytest.approx(0.06) and usage["usd_budget"] == 0.05
    assert bob.status_code == 200                                             # per key


def test_cached_answers_are_free_even_without_budget():
    fake = FakeAgent(usd=0.05)
    app = make_app(fake, daily_usd=0.05, question_usd=0.05)

    async def main():
        async with started(app) as http:
            a = await http.post("/v1/ask", json=Q, headers=ALICE)        # spends the whole day
            b = await http.post("/v1/ask", json=Q, headers=ALICE)        # same question: from the cache
            c = await http.post("/v1/ask", json={"question": "something else?"}, headers=ALICE)
            return a, b, c

    a, b, c = run(main())
    assert (a.status_code, b.status_code, c.status_code) == (200, 200, 429) and b.json()["cached"]


def test_concurrent_requests_cannot_overspend_the_budget():
    """20 different questions at once against a budget for 3: the reservation stops the rest up front."""
    fake = FakeAgent(usd=0.03, delay=0.1)
    app = make_app(fake, daily_usd=0.09, question_usd=0.03, rate_per_minute=100)

    async def main():
        async with started(app) as http:
            rs = await asyncio.gather(*(http.post("/v1/ask", json={"question": f"question {i}"}, headers=ALICE)
                                        for i in range(20)))
            return rs, await app.state.budget.spent("alice")

    rs, spent = run(main())
    codes = [r.status_code for r in rs]
    assert codes.count(200) == 3 and codes.count(429) == 17 and spent == pytest.approx(0.09)


def test_a_429_says_whether_the_budget_is_spent_or_only_reserved():
    """Found live (PROBLEMS.md P39): 3 of 20 concurrent questions were refused while only $0.09 of $0.50 was spent,
    the rest being reserved by the running questions, and the 429 said "retry after midnight"."""
    fake = FakeAgent(usd=0.01, delay=0.2)
    app = make_app(fake, daily_usd=0.06, question_usd=0.03, rate_per_minute=100)

    async def main():
        async with started(app) as http:
            first = asyncio.gather(*(http.post("/v1/ask", json={"question": f"question {i}"}, headers=ALICE)
                                     for i in range(2)))
            await asyncio.sleep(0.05)                      # both are running, $0.06 reserved, $0 spent
            busy = await http.post("/v1/ask", json={"question": "question 3"}, headers=ALICE)
            usage_busy = (await http.get("/v1/usage", headers=ALICE)).json()
            await first                                    # they finish: $0.02 spent, nothing reserved
            usage = (await http.get("/v1/usage", headers=ALICE)).json()
            after = await http.post("/v1/ask", json={"question": "question 3"}, headers=ALICE)
            return busy, usage_busy, usage, after

    busy, usage_busy, usage, after = run(main())
    assert busy.status_code == 429 and busy.json()["error"] == "budget_busy" and busy.headers["retry-after"] == "10"
    assert usage_busy["usd_reserved"] == pytest.approx(0.06) and usage_busy["usd_spent"] == pytest.approx(0)
    assert usage["usd_reserved"] == pytest.approx(0) and usage["usd_spent"] == pytest.approx(0.02)
    assert after.status_code == 200


def test_the_budget_holds_when_reservations_interleave():
    """Real Redis answers over a socket, so concurrent requests interleave between reading the spend and
    reserving: here every GET's answer is delayed after it was read, so all 20 see "nothing spent". The check
    after INCRBYFLOAT must undo the excess."""
    import fakeredis

    class SlowGet(fakeredis.FakeAsyncRedis):
        async def get(self, *a, **k):
            value = await super().get(*a, **k)
            await asyncio.sleep(0.01)          # the reply is on its way while the others read the same value
            return value

    async def main():
        budget = limits.Budget(SlowGet(decode_responses=True), daily_usd=0.09)
        got = await asyncio.gather(*(budget.reserve("alice", 0.03) for _ in range(20)))
        return [g for g in got if g], await budget.spent("alice")

    reserved, spent = run(main())
    assert spent <= 0.09 + 1e-9 and len(reserved) <= 3, (len(reserved), spent)


def test_api_requests_run_concurrently():
    """20 clients at once, each answer taking 0.3 s: served together, not one after another (6 s)."""
    fake = FakeAgent(delay=0.3)

    async def main():
        async with started(make_app(fake, rate_per_minute=100, daily_usd=5.0)) as http:   # 20 reserves fit
            t0 = time.perf_counter()
            rs = await asyncio.gather(*(http.post("/v1/ask", json={"question": f"question {i}"}, headers=ALICE)
                                        for i in range(20)))
            return rs, time.perf_counter() - t0

    rs, seconds = run(main())
    assert all(r.status_code == 200 for r in rs) and seconds < 2.0, seconds


# ---------------------------------------------------------------- 1e: background jobs

def test_a_job_is_accepted_with_202_and_its_status_can_be_read():
    fake = FakeAgent()

    async def main():
        async with started(make_app(fake)) as http:
            a = await http.post("/v1/jobs", json={"questions": ["first question?", "second question?",
                                                                "first question?"]}, headers=ALICE)
            status = await http.get(a.json()["status_url"], headers=ALICE)
            other = await http.get(a.json()["status_url"], headers=BOB)
            return a, status, other

    a, status, other = run(main())
    assert a.status_code == 202 and a.headers["location"] == a.json()["status_url"]
    assert a.json()["status"] == "queued"
    job = status.json()
    assert job["status"] == "done" and job["done"] == job["total"] == 3
    assert [i["result"]["status"] for i in job["items"]] == ["answered"] * 3
    assert job["items"][2]["result"]["cached"] is True and len(fake.runs) == 2      # the repeat came from the cache
    assert other.status_code == 404                                   # another key's job does not exist for it


def test_a_job_counts_one_request_per_question_against_the_rate_limit():
    with TestClient(make_app(rate_per_minute=5)) as c:
        r = c.post("/v1/jobs", json={"questions": [f"question {i}" for i in range(6)]}, headers=ALICE)
    assert r.status_code == 429


@pytest.mark.parametrize("payload", [{"questions": []}, {"questions": ["ok?"] * 21}, {"questions": ["  "]},
                                     {"questions": "one question"}, {"questions": ["ok?"], "priority": 1}])
def test_a_bad_job_is_422(payload):
    with TestClient(make_app()) as c:
        assert c.post("/v1/jobs", json=payload, headers=ALICE).status_code == 422


def test_a_job_keeps_going_after_one_question_fails_and_stops_when_the_budget_ends():
    class Flaky(FakeAgent):
        async def run(self, question, **kw):
            if "bad" in question:
                self.runs.append({"question": question})
                raise RuntimeError("boom")
            return await super().run(question, **kw)

    fake = Flaky(usd=0.03)
    app = make_app(fake, daily_usd=0.07, question_usd=0.03)

    async def main():
        async with started(app) as http:
            a = await http.post("/v1/jobs", json={"questions": ["q one?", "bad one?", "q two?", "q three?",
                                                                "q four?"]}, headers=ALICE)
            return (await http.get(a.json()["status_url"], headers=ALICE)).json()

    job = run(main())
    errors = [(i["error"] or {}).get("error") for i in job["items"]]
    # 0.07 a day: q one 0.03; bad one fails before spending; q two 0.06; q three gets the 0.01 left (and the fake
    # overspends it: 0.09); q four finds nothing left, and the rest is skipped
    assert errors == [None, "internal_error", None, None, "budget_exhausted"]
    assert job["status"] == "failed" and "budget ran out" in job["error"]


def test_jobs_unfinished_at_a_restart_are_marked_interrupted():
    """What the README says happens on a restart, checked: the new process marks the old process's jobs."""
    import fakeredis
    server = fakeredis.FakeServer()

    async def main():
        r = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
        store = JobStore(r, 3600)
        running = await store.create("alice", ["q1?", "q2?"])
        running.update(status="running", done=1)
        await store.save(running)
        finished = await store.create("alice", ["q?"])
        finished.update(status="done", done=1)
        await store.save(finished)
        app = make_app(server=server)                    # the "restarted" API, on the same Redis
        async with started(app) as http:
            health = (await http.get("/health")).json()
            job = (await http.get(f"/v1/jobs/{running['job_id']}", headers=ALICE)).json()
            done = (await http.get(f"/v1/jobs/{finished['job_id']}", headers=ALICE)).json()
            active = await app.state.redis.smembers(ACTIVE)
        return health, job, done, active

    health, job, done, active = run(main())
    assert job["status"] == "interrupted" and "submit it again" in job["error"] and job["done"] == 1
    assert done["status"] == "done" and active == set() and health["interrupted_jobs_at_startup"] == 1


def test_health_needs_no_key_and_reports_the_parts():
    with TestClient(make_app()) as c:
        h = c.get("/health").json()
    assert h["redis"] is True and h["model_client"] is False and h["status"] == "degraded"


def test_the_api_refuses_to_start_without_keys():
    from api.app import create_app
    from api.settings import Settings, parse_keys
    with pytest.raises(RuntimeError, match="API_KEYS is empty"):
        with TestClient(create_app(Settings(warm_up=False), redis_factory=lambda _: None)):
            pass
    with pytest.raises(ValueError, match="shorter"):
        parse_keys("alice:short")
    assert parse_keys(" alice:0123456789abcdef , bob:fedcba9876543210") == {
        "0123456789abcdef": "alice", "fedcba9876543210": "bob"}


def test_the_cache_can_be_switched_off_for_a_benchmark():
    fake = FakeAgent()

    async def main():
        async with started(make_app(fake, cache_enabled=False)) as http:
            return [(await http.post("/v1/ask", json=Q, headers=ALICE)).json()["cached"] for _ in range(2)]

    assert run(main()) == [False, False] and len(fake.runs) == 2
