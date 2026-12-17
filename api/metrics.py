"""Metrics on the four golden signals (block 4, step 4), Prometheus format at GET /metrics.

    latency      wilton_request_seconds{route}, wilton_ttft_seconds, wilton_stage_seconds{stage}
    traffic      wilton_requests_total{route, outcome}, wilton_usd_total{model}, wilton_tokens_total{kind}
    errors       outcome = provider_down | error | storage_unavailable | unavailable (a tool was down) | blocked
                 (a guardrail), wilton_provider_events_total{kind} (429, 5xx, a fallback to the backup model),
                 wilton_guardrail_events_total{kind}; the share of "I don't know" is outcome = idk over all answers
    saturation   wilton_inflight_questions, wilton_budget_used_ratio{client}, wilton_jobs_active,
                 outcome = rate_limited | budget_exhausted | budget_busy

One registry per app (tests create many apps). One process (compose runs one uvicorn worker), so in-process
counters are the whole picture; with several workers this would need prometheus_client's multiprocess mode.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

SECONDS = (0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 21, 34, 55, 90)
STATUS_OUTCOMES = ("answered", "idk", "partial", "unavailable", "forbidden")
ERROR_OUTCOMES = {"provider_down", "error", "storage_unavailable", "unavailable"}


class Metrics:
    def __init__(self) -> None:
        r = self.registry = CollectorRegistry()
        self.requests = Counter("wilton_requests_total", "Questions and other API requests by outcome",
                                ["route", "outcome"], registry=r)
        self.latency = Histogram("wilton_request_seconds", "Whole request, to the last byte of the response",
                                 ["route"], buckets=SECONDS, registry=r)
        self.ttft = Histogram("wilton_ttft_seconds", "Stream: time to the first answer token (agent start to token)",
                              buckets=SECONDS, registry=r)
        self.stage = Histogram("wilton_stage_seconds", "Time per stage of a question (llm, tools, embed, bm25, "
                               "vector, rerank), summed over the question", ["stage"], buckets=SECONDS, registry=r)
        self.provider = Counter("wilton_provider_events_total", "Model / search provider: 429, 5xx, fallbacks",
                                ["kind"], registry=r)
        self.guardrail = Counter("wilton_guardrail_events_total", "PII masked, injection blocked or flagged, "
                                 "links removed from answers", ["kind"], registry=r)
        self.usd = Counter("wilton_usd_total", "Money spent, by model", ["model"], registry=r)
        self.tokens = Counter("wilton_tokens_total", "LLM tokens", ["kind"], registry=r)
        self.inflight = Gauge("wilton_inflight_questions", "Questions the agent is working on now", registry=r)
        self.budget_used = Gauge("wilton_budget_used_ratio", "Today's spending / daily budget, per API key",
                                 ["client"], registry=r)
        self.jobs_active = Gauge("wilton_jobs_active", "Background jobs not finished", registry=r)

    def provider_event(self, kind: str) -> None:            # openrouter.PROVIDER_LISTENERS
        self.provider.labels(kind).inc()

    def answered(self, trace: dict) -> None:
        """What one finished agent run adds: stage times, money, tokens, fallbacks, guardrail events."""
        t = trace.get("timing") or {}
        for k, v in t.items():
            if k.endswith("_ms") and isinstance(v, (int, float)):
                self.stage.labels(k[:-3]).observe(v / 1000)
        if trace.get("ttft_ms") is not None:
            self.ttft.observe(trace["ttft_ms"] / 1000)
        for model, usd in (trace.get("usd_by_model") or {}).items():
            self.usd.labels(model).inc(usd)
        self.tokens.labels("input").inc(trace.get("tokens_in") or 0)
        self.tokens.labels("output").inc(trace.get("tokens_out") or 0)
        for _ in trace.get("fallbacks") or []:
            self.provider.labels("fallback").inc()
        for rec in trace.get("tool_calls") or []:
            if (rec.get("result") or {}).get("untrusted"):
                self.guardrail.labels("injection_in_document").inc(len(rec["result"]["untrusted"]))
        for item in (trace.get("guardrails") or {}).get("output_removed") or []:
            self.guardrail.labels(f"answer_{item['kind']}_removed").inc()

    def text(self) -> bytes:
        return generate_latest(self.registry)
