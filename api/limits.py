"""Per-API-key limits in Redis: requests per minute, and USD per UTC day.

Rate limit: a fixed one-minute window. INCRBY and EXPIRE go in one MULTI/EXEC transaction, so a counter never
lives without its expiry (a crash between the two commands would otherwise leave a key that blocks the client
forever). Over the limit: 429 with Retry-After = seconds to the end of the window. Rejected requests count too,
so a client that keeps hammering stays blocked until the window ends.

Budget: before a question runs, its maximum cost (the agent's max_usd, or what is left of the day if that is
less) is reserved with INCRBYFLOAT; after the run the reservation is replaced by the real cost. So twenty
questions arriving at once cannot each see "budget left" and together overspend it: at most the last reserve
(one question's limit) can go over, when the agent's final call crosses its limit. Out of budget: 429 with
Retry-After = seconds to UTC midnight, or a few seconds when the budget is only reserved by questions still
running (it frees up when they finish). The day's tokens are counted next to it (for the metrics in step 4).
A crash leaves the reservations of the questions it killed counted until the day ends (on the safe side).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

WINDOW_S = 60
MIN_RESERVE_USD = 0.002       # below this a question cannot even make one model call + one search
BUSY_RETRY_S = 10             # Retry-After when the budget is reserved by running questions, not spent


@dataclass
class RateResult:
    allowed: bool
    count: int
    limit: int
    retry_after: int


async def hit_rate(redis, client: str, limit: int, weight: int = 1, now: float | None = None) -> RateResult:
    now = time.time() if now is None else now
    window = int(now // WINDOW_S)
    key = f"rate:{client}:{window}"
    async with redis.pipeline(transaction=True) as p:      # MULTI ... EXEC
        p.incrby(key, weight)
        p.expire(key, WINDOW_S + 5)
        count, _ = await p.execute()
    retry_after = max(1, math.ceil((window + 1) * WINDOW_S - now))
    return RateResult(count <= limit, count, limit, retry_after)


async def rate_count(redis, client: str, now: float | None = None) -> int:
    now = time.time() if now is None else now
    return int(await redis.get(f"rate:{client}:{int(now // WINDOW_S)}") or 0)


def utc_day(now: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).strftime("%Y-%m-%d")


def seconds_to_midnight(now: float | None = None) -> int:
    t = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    midnight = (t + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, math.ceil((midnight - t).total_seconds()))


class Budget:
    """budget:<client>:<day> = spent + reserved (what a new question is checked against);
    reserved:<client>:<day> = reserved by questions still running (so a 429 can say whether waiting a few seconds
    or until midnight helps)."""

    def __init__(self, redis, daily_usd: float):
        self.redis, self.daily_usd = redis, daily_usd

    @staticmethod
    def key(client: str, now: float | None = None) -> str:
        return f"budget:{client}:{utc_day(now)}"

    @staticmethod
    def reserved_key(client: str, now: float | None = None) -> str:
        return f"reserved:{client}:{utc_day(now)}"

    async def committed(self, client: str, now: float | None = None) -> float:
        """Spent + reserved today."""
        return float(await self.redis.get(self.key(client, now)) or 0)

    async def reserved(self, client: str, now: float | None = None) -> float:
        return max(float(await self.redis.get(self.reserved_key(client, now)) or 0), 0.0)

    async def spent(self, client: str, now: float | None = None) -> float:
        """Really spent today (finished questions)."""
        return await self.committed(client, now) - await self.reserved(client, now)

    async def reserve(self, client: str, want: float, now: float | None = None) -> "Reservation | None":
        """Reserve up to `want` USD; None if nothing is left (spent, or reserved by running questions)."""
        key, rkey = self.key(client, now), self.reserved_key(client, now)
        left = self.daily_usd - await self.committed(client, now)
        amount = min(want, left)
        if amount < MIN_RESERVE_USD:
            return None
        async with self.redis.pipeline(transaction=True) as p:
            p.incrbyfloat(key, amount)
            p.expire(key, 2 * 24 * 3600)
            p.incrbyfloat(rkey, amount)
            p.expire(rkey, 2 * 24 * 3600)
            total, *_ = await p.execute()
        if float(total) > self.daily_usd + 1e-9:           # another request reserved in between: give it back
            async with self.redis.pipeline(transaction=True) as p:
                p.incrbyfloat(key, -amount)
                p.incrbyfloat(rkey, -amount)
                await p.execute()
            return None
        return Reservation(client, key, amount, utc_day(now))

    async def busy(self, client: str, now: float | None = None) -> bool:
        """True when what blocks a new question is money reserved by running ones (it frees up in seconds)."""
        return self.daily_usd - await self.spent(client, now) >= MIN_RESERVE_USD

    async def settle(self, r: "Reservation", actual: float, tokens: int = 0) -> None:
        """Replace the reservation by the real cost, on the day it was made (a question may run past midnight)."""
        async with self.redis.pipeline(transaction=True) as p:
            p.incrbyfloat(r.key, actual - r.amount)
            p.incrbyfloat(f"reserved:{r.client}:{r.day}", -r.amount)
            if tokens:
                tkey = f"tokens:{r.client}:{r.day}"
                p.incrby(tkey, tokens)
                p.expire(tkey, 2 * 24 * 3600)
            await p.execute()


@dataclass
class Reservation:
    client: str
    key: str
    amount: float
    day: str
