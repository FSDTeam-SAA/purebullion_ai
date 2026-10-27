"""Per-tier assistant message limits (fixed window, Redis). Limits come from Settings only."""

import time
from dataclasses import dataclass, field
from typing import Protocol

from redis.asyncio import Redis

from pb_ai.config import Settings
from pb_ai.core.auth import Caller
from pb_ai.core.errors import DataUnavailableError, ForbiddenError, RateLimitedError
from pb_ai.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    count: int
    retry_after_s: int


class RateLimiter(Protocol):
    async def hit(self, key: str, limit: int, window_s: int) -> RateDecision: ...


def _window(window_s: int, now: float) -> tuple[int, int]:
    index = int(now // window_s)
    return index, int((index + 1) * window_s - now) + 1


class RedisRateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def hit(self, key: str, limit: int, window_s: int) -> RateDecision:
        index, retry_after = _window(window_s, time.time())
        redis_key = f"pb_ai:rl:{key}:{index}"
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(redis_key)
            pipe.expire(redis_key, window_s + 60)
            count, _ = await pipe.execute()
        return RateDecision(int(count) <= limit, int(count), retry_after)


@dataclass
class InMemoryRateLimiter:
    counts: dict[str, int] = field(default_factory=dict)

    async def hit(self, key: str, limit: int, window_s: int) -> RateDecision:
        index, retry_after = _window(window_s, time.time())
        bucket = f"{key}:{index}"
        self.counts[bucket] = self.counts.get(bucket, 0) + 1
        count = self.counts[bucket]
        return RateDecision(count <= limit, count, retry_after)


async def enforce_chat_limit(limiter: RateLimiter, settings: Settings, caller: Caller) -> None:
    limit = settings.tier_limit(caller.tier)
    if limit is None or limit <= 0:
        raise ForbiddenError("Your plan does not include the Research Assistant")
    try:
        decision = await limiter.hit(f"chat:{caller.user_id}", limit, settings.rate_limit_window_s)
    except Exception as exc:
        # Fail closed: without a working counter we can't enforce caps or LLM budget.
        log.error("rate_limiter_unavailable", error=type(exc).__name__)
        raise DataUnavailableError("The assistant is temporarily unavailable") from exc
    if not decision.allowed:
        raise RateLimitedError("Message limit reached for your plan", decision.retry_after_s)
