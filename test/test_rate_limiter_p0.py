# Feature: rate-limiter-p0
"""Regression tests for the P0 rate-limiter and error-classifier defects.

Each test reproduces a defect found in the R3 audit:

1. A lone waiter never woke up: the refill event was only set by another
   caller's acquire(), so with worker_concurrency=1 an empty bucket always
   timed out even after a token had been earned.
2. Refill rate was 1 token per interval instead of max_tokens per interval,
   so the documented "7 req / 60s" (ADR-006) was really 1 req / 60s.
3. A local rate-limit deferral consumed the task's retry budget.
4. BlockedSiteError / NoCDXRecordFound inherited "retryable" from WaybackError.
"""

from __future__ import annotations

import dataclasses
import logging
import time

import pytest
import waybackpy.exceptions as wb_exc
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy.orm import sessionmaker

from keeplink_mcp.config import Config
from keeplink_mcp.db.models import TaskStatus
from keeplink_mcp.db.repository import TaskRepository
from keeplink_mcp.worker.archiver import BackgroundWorker
from keeplink_mcp.worker.error_classifier import ErrorCategory, classify_error
from keeplink_mcp.worker.rate_limiter import RateLimitConfig, TokenBucketLimiter

# ---------------------------------------------------------------------------
# Defect 1: a lone waiter must wake up once a token is earned
# ---------------------------------------------------------------------------


async def test_lone_waiter_gets_token_once_refilled() -> None:
    limiter = TokenBucketLimiter(
        RateLimitConfig(max_tokens=1, interval_sec=0.2, wait_timeout_sec=1.0)
    )
    assert await limiter.acquire() is True

    start = time.monotonic()
    acquired = await limiter.acquire(timeout=1.0)
    elapsed = time.monotonic() - start

    assert acquired is True
    # Earned after ~0.2s; must not sit out the whole 1.0s timeout.
    assert 0.1 <= elapsed < 0.6, f"waited {elapsed:.3f}s"


async def test_waiter_still_times_out_when_refill_is_too_slow() -> None:
    limiter = TokenBucketLimiter(
        RateLimitConfig(max_tokens=1, interval_sec=10.0, wait_timeout_sec=0.2)
    )
    assert await limiter.acquire() is True

    start = time.monotonic()
    acquired = await limiter.acquire(timeout=0.2)
    elapsed = time.monotonic() - start

    assert acquired is False
    assert elapsed >= 0.15, f"returned after {elapsed:.3f}s"


# ---------------------------------------------------------------------------
# Defect 2: max_tokens are earned per interval (ADR-006 "7 req / 60s")
# ---------------------------------------------------------------------------


async def test_default_config_regains_full_bucket_after_one_interval() -> None:
    limiter = TokenBucketLimiter(RateLimitConfig(max_tokens=7, interval_sec=60.0))
    for _ in range(7):
        assert await limiter.acquire(timeout=0.01) is True
    # Simulate one idle interval without sleeping for a minute.
    limiter._last_refill_time -= 60.0
    limiter._refill_tokens()
    assert limiter.available_tokens == 7


# Feature: rate-limiter-p0, Property 1: refill is max_tokens per interval, capped
@settings(max_examples=100, deadline=None)
@given(
    max_tokens=st.integers(min_value=1, max_value=50),
    interval=st.floats(min_value=0.5, max_value=3600.0),
    used=st.integers(min_value=0, max_value=50),
    fraction=st.floats(min_value=0.0, max_value=3.0),
)
def test_property_refill_rate(max_tokens, interval, used, fraction) -> None:
    """For any config and idle time, refill equals elapsed * max_tokens / interval."""
    limiter = TokenBucketLimiter(RateLimitConfig(max_tokens=max_tokens, interval_sec=interval))
    used = min(used, max_tokens)
    limiter._tokens = float(max_tokens - used)
    limiter._last_refill_time -= fraction * interval

    limiter._refill_tokens()

    expected = min(float(max_tokens), (max_tokens - used) + fraction * max_tokens)
    assert limiter._tokens == pytest.approx(expected, rel=1e-6, abs=1e-3)
    assert limiter._tokens <= max_tokens


# ---------------------------------------------------------------------------
# Defect 3: a rate-limit deferral must not consume the retry budget
# ---------------------------------------------------------------------------


async def test_rate_limit_deferral_keeps_retry_count(
    session_factory: sessionmaker,
) -> None:
    config = dataclasses.replace(
        Config(),
        rate_limit_tokens=1,
        rate_limit_interval_sec=3600.0,
        rate_limit_wait_timeout_sec=0.05,
        ia_access_key=None,
        ia_secret_key=None,
    )
    worker = BackgroundWorker(config, session_factory, logging.getLogger("p0"))
    worker._limiter._tokens = 0.0  # bucket already empty

    async with session_factory() as session:
        task = await TaskRepository(session).create_task("https://example.com/p0")

    await worker._process_task(task)

    async with session_factory() as session:
        stored = await TaskRepository(session).get_task(task.task_id)
    assert stored.status == TaskStatus.PENDING
    assert stored.retry_count == 0
    assert stored.next_retry_at is not None


async def test_defer_task_does_not_increment_retry_count(
    session_factory: sessionmaker,
) -> None:
    from datetime import datetime, timezone

    async with session_factory() as session:
        repo = TaskRepository(session)
        task = await repo.create_task("https://example.com/defer")
        await repo.mark_processing(task.task_id)
        await repo.defer_task(task.task_id, "rate limited", datetime.now(timezone.utc))
        stored = await repo.get_task(task.task_id)
    assert stored.status == TaskStatus.PENDING
    assert stored.retry_count == 0
    assert stored.error_message == "rate limited"


# ---------------------------------------------------------------------------
# Defect 4: permanent waybackpy errors must not be retried
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (wb_exc.BlockedSiteError("blocked"), ErrorCategory.NON_RETRYABLE),
        (wb_exc.NoCDXRecordFound("none"), ErrorCategory.NON_RETRYABLE),
        (wb_exc.TooManyRequestsError("429"), ErrorCategory.RETRYABLE),
        (wb_exc.MaximumSaveRetriesExceeded("tries"), ErrorCategory.RETRYABLE),
        (wb_exc.WaybackError("509"), ErrorCategory.RETRYABLE),
    ],
)
def test_waybackpy_error_classification(exc, expected) -> None:
    assert classify_error(exception=exc) == expected
