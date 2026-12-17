"""What the API accepts and returns. Every input model forbids unknown fields; a bad request is a 422."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Status = Literal["answered", "idk", "partial", "unavailable", "forbidden"]
JobState = Literal["queued", "running", "done", "failed", "interrupted"]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _question(v: str) -> str:
    v = " ".join(v.split())
    if len(v) < 3:
        raise ValueError("the question is empty or too short")
    return v


class AskIn(In):
    question: str = Field(min_length=3, max_length=500, description="A question about Wilton Town Council.")

    _clean = field_validator("question")(_question)


class SourceOut(BaseModel):
    source_id: str
    title: str
    section: str | None = None
    page: int | None = None
    date: str | None = None
    url: str | None = None


class UsageOut(BaseModel):
    """What this request cost. A cached answer costs nothing (all zeros)."""
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0
    cached_tokens: int = Field(0, description="Input tokens read from the model's prompt cache (cheaper)")
    usd_by_model: dict[str, float] = Field(default_factory=dict,
                                           description="The LLM, the query embedding and the reranker apart")


class TimingOut(BaseModel):
    """Where the time went, in ms (block 4, step 2). Zeros for a cached answer."""
    ttft_ms: int | None = Field(None, description="To the first token sent (the stream only)")
    llm_ms: int = 0
    tools_ms: int = 0
    embed_ms: int = 0
    bm25_ms: int = 0
    vector_ms: int = 0
    rerank_ms: int = 0


class GuardrailsOut(BaseModel):
    """What the guardrails did to this request (block 4, step 3)."""
    pii_masked: int = Field(0, description="Personal data items masked in the question before the model saw it")
    untrusted_passages: int = Field(0, description="Passages the search returned that looked like an injection")
    removed_from_answer: int = Field(0, description="Images or links to other sites removed from the answer")


class AskOut(BaseModel):
    trace_id: str = Field(description="Find this request in the logs and in traces/.")
    answer: str
    status: Status = Field(description="answered | idk (the documents do not say) | partial (a limit stopped it) | "
                                       "unavailable (a service was down) | forbidden")
    stop: str = Field(description="Why the agent stopped: answer, or the limit / error.")
    sources: list[SourceOut]
    cached: bool
    usage: UsageOut
    timing: TimingOut = Field(default_factory=TimingOut)
    guardrails: GuardrailsOut = Field(default_factory=GuardrailsOut)
    fallback_model: str | None = Field(None, description="Set when the main model failed and this backup answered")
    langfuse_url: str | None = Field(None, description="This question's trace in Langfuse (when tracing is on)")
    seconds: float
    model: str
    prompt: str


class ErrorOut(BaseModel):
    error: str
    detail: str | None = None
    trace_id: str | None = None


class JobIn(In):
    questions: list[str] = Field(min_length=1, max_length=20, description="Answered one by one, in the background.")

    @field_validator("questions")
    @classmethod
    def _each(cls, v: list[str]) -> list[str]:
        out = []
        for q in v:
            if len(q) > 500:
                raise ValueError("a question is longer than 500 characters")
            out.append(_question(q))
        return out


class JobAccepted(BaseModel):
    job_id: str
    status: JobState
    status_url: str


class JobItem(BaseModel):
    index: int
    question: str
    result: AskOut | None = None
    error: ErrorOut | None = None


class JobOut(BaseModel):
    job_id: str
    status: JobState
    created_at: float
    updated_at: float
    total: int
    done: int
    items: list[JobItem]
    error: str | None = None


class UsageToday(BaseModel):
    client: str
    day: str
    usd_spent: float
    usd_reserved: float = Field(description="Held by this key's questions still running")
    usd_budget: float
    requests_this_minute: int
    requests_per_minute: int
