"""Token bucket rate limiter for SPN2 API call throttling.

Validates: Requirements 1.1, 1.2, 1.4, 1.5
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimitConfig:
    """Configuration for the token bucket rate limiter.

    Attributes:
        max_tokens: Maximum tokens (burst capacity). 0 or negative = disabled.
        interval_sec: Token replenishment interval in seconds.
        wait_timeout_sec: Max wait time before declaring rate-limited.

    Validated by Property 1: Token bucket enforces rate ceiling
    """

    max_tokens: int
    interval_sec: float
    wait_timeout_sec: float = 30.0

    @property
    def is_disabled(self) -> bool:
        """Return True if rate limiting is disabled (max_tokens <= 0)."""
        return self.max_tokens <= 0


class TokenBucketLimiter:
    """Async token bucket that controls outbound SPN2 call rate.

    The bucket starts full with max_tokens tokens. Each acquire() consumes
    one token. Tokens are earned continuously at max_tokens per interval_sec
    (default 7 per 60 s, ADR-006).

    When the bucket is empty, callers sleep until the next token is earned
    or the specified timeout elapses.

    Usage:
        config = RateLimitConfig(max_tokens=15, interval_sec=60.0)
        limiter = TokenBucketLimiter(config)
        acquired = await limiter.acquire(timeout=30.0)
        if not acquired:
            # Handle rate-limited case (timeout exceeded)
            pass

    Concurrency Safety:
        Uses asyncio.Lock to protect token state across concurrent callers.
        Waiters compute their own sleep from the refill rate and re-check
        under the lock, so they do not depend on another caller to wake them.

    Validated by Property 1: Token bucket enforces rate ceiling
    """

    def __init__(self, config: RateLimitConfig) -> None:
        """Initialize the token bucket with the given configuration.

        Args:
            config: Rate limit configuration specifying token capacity,
                replenishment interval, and default timeout.
        """
        self._config = config
        self._tokens: float = float(config.max_tokens)
        self._lock = asyncio.Lock()
        self._last_refill_time: float = time.monotonic()

    @property
    def available_tokens(self) -> int:
        """Return the current number of available tokens (for health stats).

        This is a snapshot and may be stale by the time it's used.
        Returns 0 if rate limiting is disabled (to avoid misleading stats).
        """
        if self._config.is_disabled:
            return 0
        return int(self._tokens)

    async def acquire(self, timeout: float | None = None) -> bool:
        """Attempt to acquire a token.

        When rate limiting is disabled (max_tokens <= 0), returns True immediately.

        When tokens are available, consumes one token and returns True immediately.

        When no tokens are available, sleeps until the next token is earned and
        retries, until either a token is acquired (returns True) or the timeout
        elapses (returns False).

        Args:
            timeout: Maximum time to wait for a token. If None, uses the
                configured wait_timeout_sec.

        Returns:
            True if a token was acquired, False if timeout exceeded.

        Validated by Property 1: Token bucket enforces rate ceiling
        """
        # Disabled path: bypass all rate limit logic (Requirement 1.6)
        if self._config.is_disabled:
            return True

        effective_timeout = timeout if timeout is not None else self._config.wait_timeout_sec
        deadline = time.monotonic() + effective_timeout

        while True:
            async with self._lock:
                self._refill_tokens()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                wait_sec = self.seconds_until_next_token()

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            # Sleep on our own clock instead of waiting for another caller to
            # wake us: with a single worker there is no other caller, which is
            # why the previous event-based wait always ran out its timeout.
            await asyncio.sleep(min(wait_sec, remaining))

    def seconds_until_next_token(self) -> float:
        """Return how long until one whole token is available (0 if one already is).

        Uses the current token level without mutating state; callers that need
        an exact figure should hold the lock and refill first.
        """
        missing = max(0.0, 1.0 - self._tokens)
        return missing / self._refill_rate_per_sec

    @property
    def _refill_rate_per_sec(self) -> float:
        """Tokens earned per second: max_tokens per interval_sec (ADR-006)."""
        return self._config.max_tokens / self._config.interval_sec

    def _refill_tokens(self) -> None:
        """Refill tokens based on elapsed time since last refill.

        This method must be called while holding self._lock.
        The bucket earns max_tokens per interval_sec (e.g. 7 per 60 s), earned
        continuously, and never exceeds max_tokens.
        """
        now = time.monotonic()
        elapsed = now - self._last_refill_time

        if elapsed <= 0:
            return

        tokens_to_add = elapsed * self._refill_rate_per_sec
        self._tokens = min(float(self._config.max_tokens), self._tokens + tokens_to_add)
        self._last_refill_time = now
