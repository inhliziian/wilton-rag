"""API settings, from the environment (.env locally, env_file in compose). No secret has a default."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

import agent
import openrouter

ROOT = Path(__file__).resolve().parent.parent
MIN_KEY_LENGTH = 16


def corpus_version() -> str:
    """Changes when the documents change: data/manifest.json records the sha256 of every file used."""
    path = ROOT / "data" / "manifest.json"
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12] if path.exists() else "none"


def parse_keys(raw: str) -> dict[str, str]:
    """API_KEYS="alice:<key>,bob:<key>" -> {key: client name}. Names go into logs and Redis keys; keys never do."""
    keys: dict[str, str] = {}
    for item in filter(None, (x.strip() for x in raw.split(","))):
        name, sep, key = item.partition(":")
        name, key = name.strip(), key.strip()
        if not sep or not name or not name.replace("-", "").replace("_", "").isalnum():
            raise ValueError(f"API_KEYS: expected name:key items, got {item.split(':')[0]!r}...")
        if len(key) < MIN_KEY_LENGTH:
            raise ValueError(f"API_KEYS: the key of {name!r} is shorter than {MIN_KEY_LENGTH} characters")
        keys[key] = name
    return keys


@dataclass(frozen=True)
class Settings:
    api_keys: dict[str, str] = field(default_factory=dict)   # key -> client name
    redis_url: str = "redis://localhost:6379/0"
    rate_per_minute: int = 30          # requests per API key per minute (a batch job counts one per question)
    daily_usd: float = 0.50            # what one API key may spend per UTC day (LLM + rerank + embeddings)
    question_usd: float = agent.LIMITS["max_usd"]   # reserved from the budget before a question runs
    cache_ttl_s: int = 24 * 3600
    cache_enabled: bool = True         # CACHE_ENABLED=0: every question runs the agent (bench.py measures that)
    job_ttl_s: int = 24 * 3600
    max_job_questions: int = 20
    model: str = agent.DEFAULT_LLM
    prompt: str = agent.DEFAULT_PROMPT
    tools_version: str = agent.DEFAULT_TOOLS
    corpus: str = field(default_factory=corpus_version)
    warm_up: bool = True               # load the search index at startup (fails fast if it is missing)
    save_traces: bool = True           # write every run to traces/ (agent.py --replay reads them)
    tool_threads: int = 32             # worker threads for tool calls (search: CPU work + HTTP)
    fallback_model: str = agent.FALLBACK_LLM   # the backup model ("" = no fallback); step 5
    ui_enabled: bool = True            # the test page at /ui (no API key: it runs as client `ui_client`)
    ui_client: str = "ui"
    alert_webhook: str = ""            # ALERT_WEBHOOK_URL: where the alert goes (Slack/Teams/ntfy); "" = log only

    @classmethod
    def from_env(cls) -> "Settings":
        openrouter._load_env()                      # .env, when not running in compose
        e = os.environ.get
        return cls(api_keys=parse_keys(e("API_KEYS", "")),
                   redis_url=e("REDIS_URL", cls.redis_url),
                   rate_per_minute=int(e("RATE_PER_MINUTE", cls.rate_per_minute)),
                   daily_usd=float(e("DAILY_USD", cls.daily_usd)),
                   cache_ttl_s=int(e("CACHE_TTL_S", cls.cache_ttl_s)),
                   cache_enabled=e("CACHE_ENABLED", "1") != "0",
                   job_ttl_s=int(e("JOB_TTL_S", cls.job_ttl_s)),
                   warm_up=e("WARM_UP", "1") != "0",
                   save_traces=e("SAVE_TRACES", "1") != "0",
                   fallback_model=e("FALLBACK_MODEL", cls.fallback_model),
                   ui_enabled=e("UI_ENABLED", "1") != "0",
                   alert_webhook=e("ALERT_WEBHOOK_URL", ""))
