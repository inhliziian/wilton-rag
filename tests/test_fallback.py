"""Block 4, step 5: when the main model times out or answers 429/5xx, the backup model answers; when both fail, the
API says "try later" (503), never 500. Checked with a scripted provider and with the FAULTS flag of block 3."""

from __future__ import annotations

import httpx
import pytest

import agent
import openrouter
from conftest import ALICE, ScriptedClient, make_app, real_agent, run, started
from test_api import events_of

MAIN, BACKUP = agent.DEFAULT_LLM, agent.FALLBACK_LLM
Q = {"question": "How long are CCTV recordings kept?"}


@pytest.mark.parametrize("error", [openrouter.ProviderError("HTTP 503", 503), openrouter.ProviderError("HTTP 429", 429),
                                   openrouter.ProviderError("error in stream", None), httpx.ReadTimeout("slow"),
                                   httpx.ConnectError("refused")])
def test_the_backup_model_answers_when_the_main_one_fails(fake_index, error):
    client = ScriptedClient(fail=error, fail_models={MAIN})
    trace = run(agent.arun_agent(Q["question"], client, read_only=True))
    assert trace["status"] == "answered" and trace["stop"] == "answer"
    assert [s["model"] for s in trace["steps"]] == [BACKUP, BACKUP]
    assert len(trace["fallbacks"]) == 2 and MAIN in trace["fallbacks"][0]["why"]
    assert trace["usd_llm"] == pytest.approx(2 * ScriptedClient.MODEL_USD)      # the backup's cost is counted
    assert "FALLBACK: step 1 answered by" in agent.render(trace)


def test_an_error_the_backup_would_repeat_is_not_retried(fake_index):
    """A 400 (a bad request) is not an outage: the same request would fail on the backup too."""
    client = ScriptedClient(fail=openrouter.ProviderError("HTTP 400 bad", 400), fail_models={MAIN})
    trace = run(agent.arun_agent(Q["question"], client, read_only=True))
    assert trace["stop"].startswith("model_error") and trace["fallbacks"] == []
    assert [c["model"] for c in client.calls] == [MAIN]


def test_no_fallback_when_switched_off(fake_index):
    client = ScriptedClient(fail=openrouter.ProviderError("HTTP 503", 503), fail_models={MAIN})
    trace = run(agent.arun_agent(Q["question"], client, read_only=True, fallback=None))
    assert trace["stop"].startswith("model_error") and trace["fallbacks"] == []


def test_the_sync_driver_falls_back_too(fake_index, monkeypatch):
    client = ScriptedClient()

    def chat(messages, model, **kw):
        if model == MAIN:
            raise openrouter.ProviderError("HTTP 502", 502)
        return client.reply(messages, {"model": model, **kw})
    monkeypatch.setattr(openrouter, "chat_message", chat)
    trace = agent.run_agent(Q["question"], read_only=True)
    assert trace["status"] == "answered" and {s["model"] for s in trace["steps"]} == {BACKUP}


def test_the_main_model_gets_a_shorter_timeout_so_the_backup_has_time(fake_index):
    timeouts = []

    class Timed(ScriptedClient):
        async def chat_message(self, messages, model, timeout=None, retries=4, **kwargs):
            timeouts.append(timeout)
            return await super().chat_message(messages, model, timeout, retries, **kwargs)
    run(agent.arun_agent(Q["question"], Timed(), read_only=True))
    assert len(timeouts) == 2 and all(0 < t <= agent.PRIMARY_TIMEOUT for t in timeouts)
    assert agent.LIMITS["max_seconds"] > agent.PRIMARY_TIMEOUT          # so time is left for the backup


def test_the_fault_flag_plays_the_outage(fake_index):
    """FAULTS=model_down (faults.py): no call reaches the main model, the backup answers."""
    client = ScriptedClient()
    trace = run(agent.arun_agent(Q["question"], client, read_only=True, faults="model_down"))
    assert trace["status"] == "answered" and [c["model"] for c in client.calls] == [BACKUP, BACKUP]
    assert trace["faults"] == "model_down"


def test_the_api_reports_the_backup_and_streams_a_fallback_event(fake_index):
    client = ScriptedClient(fail=openrouter.ProviderError("HTTP 503", 503), fail_models={MAIN})

    async def main():
        async with started(make_app(real_agent(client), daily_usd=5.0)) as http:
            return await http.post("/v1/ask/stream", json=Q, headers=ALICE)

    events = events_of(run(main()).text)
    names = [e for e, _ in events]
    assert "fallback" in names and names[-1] == "done"
    assert dict(events)["done"]["fallback_model"] == BACKUP and dict(events)["done"]["status"] == "answered"


@pytest.mark.parametrize("path", ["/v1/ask", "/v1/ask/stream", "/ui/ask/stream"])
def test_when_both_models_are_down_the_api_says_try_later_not_500(fake_index, path):
    client = ScriptedClient(fail=openrouter.ProviderError("HTTP 503", 503))      # every model fails

    async def main():
        async with started(make_app(real_agent(client), daily_usd=5.0)) as http:
            return await http.post(path, json=Q, headers=ALICE)

    r = run(main())
    if path == "/v1/ask":
        assert r.status_code == 503 and r.json()["error"] == "provider_unavailable" and r.headers["retry-after"]
    else:
        assert r.status_code == 200 and events_of(r.text)[-1][1]["status"] == 503     # the stream had begun
    assert {c["model"] for c in client.calls} == {MAIN, BACKUP}


def test_models_down_fault_reaches_the_503(fake_index, monkeypatch):
    monkeypatch.setenv("FAULTS", "models_down")
    client = ScriptedClient()

    async def main():
        async with started(make_app(real_agent(client), daily_usd=5.0)) as http:
            return await http.post("/v1/ask", json=Q, headers=ALICE)

    r = run(main())
    assert r.status_code == 503 and client.calls == []          # nothing was sent to either model
