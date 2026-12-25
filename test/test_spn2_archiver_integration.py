"""Integration tests: BackgroundWorker + authenticated SPN2 path.

# Feature: ia-authenticated-save

Only external boundaries are faked: HTTP via respx and
``waybackpy.WaybackMachineSaveAPI``. ``_call_spn2``, ``save_with_keys`` and
``classify_error`` run for real.

Validates: Requirements 1.3, 1.5, 3.3, 4.3, 5.3, 7.1
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging

import httpx
import pytest
import respx
from sqlalchemy.orm import sessionmaker

from keeplink_mcp.config import Config
from keeplink_mcp.db.models import ArchiveTask, TaskStatus
from keeplink_mcp.db.repository import TaskRepository
from keeplink_mcp.worker import spn2_client
from keeplink_mcp.worker.archiver import BackgroundWorker

# Dummy, obviously fake values used only to assert they never leak.
ACCESS_KEY = "AKEY-visible-9f3a"
SECRET_KEY = "SKEY-visible-77c1"
SAVE_URL = "https://web.archive.org/save"
URL = "https://example.com/page"


class _FailingSaveAPI:
    """waybackpy boundary fake that must never be used on the SPN2 path."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("waybackpy must not be called when both keys are set")


class _RecordingSaveAPI:
    """waybackpy boundary fake that records calls and returns an archive URL."""

    calls: list[str] = []

    def __init__(self, url: str, user_agent: str) -> None:
        type(self).calls.append(url)
        self._url = url

    def save(self) -> str:
        return f"https://web.archive.org/web/20240101000000/{self._url}"


def _config(access: str | None, secret: str | None, **overrides: object) -> Config:
    base = Config(
        ia_access_key=access,
        ia_secret_key=secret,
        max_retry_count=5,
        base_backoff_sec=0.001,
        worker_poll_interval_sec=0.1,
        worker_concurrency=5,
        rate_limit_tokens=0,
    )
    return dataclasses.replace(base, **overrides)


async def _create_task(sf: sessionmaker, url: str = URL) -> str:
    async with sf() as session:
        return (await TaskRepository(session).create_task(url)).task_id


async def _get_task(sf: sessionmaker, task_id: str) -> ArchiveTask:
    async with sf() as session:
        task = await TaskRepository(session).get_task(task_id)
    assert task is not None
    return task


def _status_url(job_id: str) -> str:
    return spn2_client.SPN2_STATUS_URL.format(job_id=job_id)


def _success_payload(original: str = URL) -> dict:
    return {"status": "success", "timestamp": "20240101120000", "original_url": original}


@pytest.fixture
def key_logger(caplog: pytest.LogCaptureFixture) -> logging.Logger:
    caplog.set_level(logging.DEBUG, logger="test_spn2_integration")
    return logging.getLogger("test_spn2_integration")


async def test_authenticated_success_writes_snapshot_url(
    session_factory: sessionmaker,
    key_logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req 1.3/3.3: POST + pending GET + success GET -> success, no waybackpy."""
    monkeypatch.setattr(spn2_client, "_POLL_INTERVAL_SEC", 0.01)
    monkeypatch.setattr("waybackpy.WaybackMachineSaveAPI", _FailingSaveAPI)
    worker = BackgroundWorker(_config(ACCESS_KEY, SECRET_KEY), session_factory, key_logger)
    task_id = await _create_task(session_factory)

    async with respx.mock(assert_all_called=True) as router:
        post = router.post(SAVE_URL).respond(200, json={"job_id": "job-1"})
        get = router.get(_status_url("job-1")).mock(
            side_effect=[
                httpx.Response(200, json={"status": "pending"}),
                httpx.Response(200, json=_success_payload()),
            ]
        )
        await worker._poll_and_process()

    task = await _get_task(session_factory, task_id)
    assert task.status == TaskStatus.SUCCESS
    assert task.result_url == f"https://web.archive.org/web/20240101120000/{URL}"
    assert post.call_count == 1
    assert get.call_count == 2
    auth = post.calls[0].request.headers["Authorization"]
    assert auth == f"LOW {ACCESS_KEY}:{SECRET_KEY}"


async def test_pending_timeout_reschedules_and_resubmits_new_job(
    session_factory: sessionmaker,
    key_logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req 4.3/5.3: stuck pending -> retry; next attempt POSTs again, new job_id."""
    monkeypatch.setattr(spn2_client, "_POLL_INTERVAL_SEC", 0.01)
    monkeypatch.setattr("waybackpy.WaybackMachineSaveAPI", _FailingSaveAPI)
    config = _config(ACCESS_KEY, SECRET_KEY, spn2_timeout_sec=0.05)
    worker = BackgroundWorker(config, session_factory, key_logger)
    task_id = await _create_task(session_factory)

    async with respx.mock(assert_all_called=True) as router:
        post = router.post(SAVE_URL).mock(
            side_effect=[
                httpx.Response(200, json={"job_id": "job-1"}),
                httpx.Response(200, json={"job_id": "job-2"}),
            ]
        )
        old_get = router.get(_status_url("job-1")).respond(200, json={"status": "pending"})
        new_get = router.get(_status_url("job-2")).respond(200, json=_success_payload())

        await worker._poll_and_process()
        task = await _get_task(session_factory, task_id)
        assert task.status == TaskStatus.PENDING
        assert task.retry_count == 1
        assert task.next_retry_at is not None
        assert post.call_count == 1
        old_calls_after_first = old_get.call_count

        await asyncio.sleep(0.05)  # let the 1ms backoff window expire
        await worker._poll_and_process()

    task = await _get_task(session_factory, task_id)
    assert task.status == TaskStatus.SUCCESS
    assert post.call_count == 2
    assert old_get.call_count == old_calls_after_first  # stale job_id not reused
    assert new_get.call_count == 1


async def test_http_401_fails_without_leaking_keys(
    session_factory: sessionmaker,
    key_logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req 5.3/7.1: 401 -> failed, error_message free of key material."""
    monkeypatch.setattr("waybackpy.WaybackMachineSaveAPI", _FailingSaveAPI)
    worker = BackgroundWorker(_config(ACCESS_KEY, SECRET_KEY), session_factory, key_logger)
    task_id = await _create_task(session_factory)

    async with respx.mock() as router:
        router.post(SAVE_URL).respond(401, json={"message": "unauthorized"})
        await worker._poll_and_process()

    task = await _get_task(session_factory, task_id)
    assert task.status == TaskStatus.FAILED
    assert task.retry_count == 0
    assert task.error_message
    assert "401" in task.error_message
    assert ACCESS_KEY not in task.error_message
    assert SECRET_KEY not in task.error_message


@pytest.mark.parametrize(
    ("access", "secret", "missing", "present"),
    [
        (ACCESS_KEY, None, "KEEPLINK_IA_SECRET_KEY", ACCESS_KEY),
        (None, SECRET_KEY, "KEEPLINK_IA_ACCESS_KEY", SECRET_KEY),
    ],
)
async def test_single_key_warns_exactly_once(
    session_factory: sessionmaker,
    key_logger: logging.Logger,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    access: str | None,
    secret: str | None,
    missing: str,
    present: str,
) -> None:
    """Req 1.5: one warning at init naming the missing var; none while processing."""
    _RecordingSaveAPI.calls = []
    monkeypatch.setattr("waybackpy.WaybackMachineSaveAPI", _RecordingSaveAPI)
    # Sequential processing (concurrency=1, one poll per task): the in-memory
    # SQLite engine uses StaticPool, so concurrent sessions share a single
    # connection and one session's pool-reset rollback can discard another's
    # uncommitted UPDATE. Production uses a file DB with per-session connections.
    worker = BackgroundWorker(
        _config(access, secret, worker_concurrency=1), session_factory, key_logger
    )

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert missing in message
    assert present not in message

    ids = [await _create_task(session_factory, f"{URL}/{i}") for i in range(3)]
    for _ in ids:
        await worker._poll_and_process()

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert len(_RecordingSaveAPI.calls) == 3  # anonymous path was used
    for task_id in ids:
        assert (await _get_task(session_factory, task_id)).status == TaskStatus.SUCCESS


async def test_no_keys_uses_waybackpy_without_key_warning(
    session_factory: sessionmaker,
    key_logger: logging.Logger,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req 1.5: no keys -> waybackpy path, and no key warning."""
    _RecordingSaveAPI.calls = []
    monkeypatch.setattr("waybackpy.WaybackMachineSaveAPI", _RecordingSaveAPI)
    worker = BackgroundWorker(_config(None, None), session_factory, key_logger)
    task_id = await _create_task(session_factory)

    async with respx.mock() as router:  # any SPN2 HTTP call would raise
        await worker._poll_and_process()

    task = await _get_task(session_factory, task_id)
    assert task.status == TaskStatus.SUCCESS
    assert task.result_url == f"https://web.archive.org/web/20240101000000/{URL}"
    assert _RecordingSaveAPI.calls == [URL]
    assert not any(
        "KEEPLINK_IA" in r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING
    )
    assert not router.calls
