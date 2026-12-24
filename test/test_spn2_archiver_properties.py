# Feature: ia-authenticated-save
"""Property-based tests for Archiver path selection and IA key non-disclosure.

- Property 3: the Archiver calls ``save_with_keys`` iff both IA keys are
  non-empty strings; every other combination goes to waybackpy only.
- Property 7: neither IA key appears in any return value, exception string,
  log record, or persisted ``error_message`` (``save_with_keys`` runs for real,
  HTTP is intercepted by respx). All keys here are synthetic, generated values.
"""

from __future__ import annotations

import dataclasses
import logging
from unittest.mock import patch

import httpx
import pytest
import respx
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keeplink_mcp.config import Config
from keeplink_mcp.db.repository import TaskRepository
from keeplink_mcp.worker import spn2_client
from keeplink_mcp.worker.archiver import BackgroundWorker

# Captured at import time: monkeypatch is not undone between hypothesis
# examples, so capturing inside the test would wrap the previous wrapper.
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _fast_client(*args, **kwargs) -> httpx.AsyncClient:
    return _REAL_ASYNC_CLIENT(*args, verify=False, **kwargs)


_URL = "https://example.com/page"
_JOB_ID = "job-1"
_STATUS_URL = spn2_client.SPN2_STATUS_URL.format(job_id=_JOB_ID)
_LOGGER_NAME = "test_spn2_archiver_properties"
_SNAPSHOT = "https://web.archive.org/web/20240101000000/https://example.com/page"

# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

_KEY_VALUE = st.one_of(st.none(), st.just(""), st.text(min_size=1, max_size=20))

# Fixed prefixes + >= 8 alphanumerics avoid collisions with fixed log text.
_ACCESS_KEY = st.from_regex(r"AK[A-Za-z0-9]{8,20}", fullmatch=True)
_SECRET_KEY = st.from_regex(r"SK[A-Za-z0-9]{8,20}", fullmatch=True)

_SCENARIOS = st.sampled_from(
    ["success", "http_401", "http_429", "http_500", "no_job_id", "status_error"]
)
# Scenarios where the remote ``message`` (containing both keys) reaches an error.
_ECHO_SCENARIOS = {"no_job_id", "status_error"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _FakeSaveAPI:
    """Stand-in for waybackpy.WaybackMachineSaveAPI recording construction."""

    constructed = 0

    def __init__(self, url: str, user_agent: str) -> None:
        type(self).constructed += 1

    def save(self) -> str:
        return _SNAPSHOT


def _make_worker(session_factory, access: str | None, secret: str | None) -> BackgroundWorker:
    config = dataclasses.replace(
        Config(), ia_access_key=access, ia_secret_key=secret, spn2_timeout_sec=5.0
    )
    return BackgroundWorker(config, session_factory, logging.getLogger(_LOGGER_NAME))


def _mock_scenario(router: respx.MockRouter, scenario: str, message: str) -> None:
    """Register the HTTP behaviour for one scenario on the respx router."""
    save = router.post(spn2_client.SPN2_SAVE_URL)
    status = router.get(_STATUS_URL)
    if scenario.startswith("http_"):
        save.respond(int(scenario.split("_")[1]), json={"message": message})
    elif scenario == "no_job_id":
        save.respond(200, json={"message": message})
    else:
        save.respond(200, json={"job_id": _JOB_ID})
    if scenario == "success":
        status.side_effect = [
            httpx.Response(200, json={"status": "pending"}),
            httpx.Response(
                200,
                json={
                    "status": "success",
                    "timestamp": "20240101000000",
                    "original_url": _URL,
                },
            ),
        ]
    elif scenario == "status_error":
        status.respond(
            200,
            json={
                "status": "error",
                "status_ext": "error:cannot-fetch",
                "message": message,
            },
        )


async def _collect_outputs(worker, session_factory, task_id: str) -> tuple[list[str], str]:
    """Run _call_spn2 (+ _handle_error on failure); return outputs and exc text."""
    outputs: list[str] = []
    exc_text = ""
    try:
        outputs.append(await worker._call_spn2(_URL))
    except Exception as exc:  # noqa: BLE001 - collecting every failure mode
        exc_text = str(exc)
        outputs.append(exc_text)
        async with session_factory() as session:
            task = await TaskRepository(session).get_task(task_id)
        await worker._handle_error(task, exc)
        async with session_factory() as session:
            stored = await TaskRepository(session).get_task(task_id)
        outputs.append(stored.error_message or "")
    return outputs, exc_text


# ---------------------------------------------------------------------------
# Property 3: path selection
# ---------------------------------------------------------------------------


# Feature: ia-authenticated-save, Property 3: 路徑選擇
@settings(max_examples=100, deadline=None)
@given(access=_KEY_VALUE, secret=_KEY_VALUE)
async def test_property_path_selection(access, secret):
    """**Validates: Requirements 1.1, 1.2, 1.4, 7.3**"""
    calls: list[tuple] = []

    async def fake_save_with_keys(url, access_key, secret_key, *, timeout_sec, client=None):
        calls.append((url, access_key, secret_key, timeout_sec))
        return _SNAPSHOT

    _FakeSaveAPI.constructed = 0
    worker = _make_worker(None, access, secret)
    with (
        patch("keeplink_mcp.worker.archiver.waybackpy.WaybackMachineSaveAPI", _FakeSaveAPI),
        patch("keeplink_mcp.worker.archiver.save_with_keys", fake_save_with_keys),
    ):
        result = await worker._call_spn2(_URL)

    assert result == _SNAPSHOT
    if access and secret:
        assert calls == [(_URL, access, secret, 5.0)]
        assert _FakeSaveAPI.constructed == 0
    else:
        assert calls == []
        assert _FakeSaveAPI.constructed == 1


# ---------------------------------------------------------------------------
# Property 7: keys never leak
# ---------------------------------------------------------------------------

_FIXTURE_SETTINGS = settings(
    max_examples=100,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
    deadline=None,
)


# Feature: ia-authenticated-save, Property 7: 金鑰不外洩
@_FIXTURE_SETTINGS
@given(access=_ACCESS_KEY, secret=_SECRET_KEY, scenario=_SCENARIOS)
async def test_property_keys_never_leak(
    access, secret, scenario, session_factory, caplog, monkeypatch
):
    """**Validates: Requirements 5.1, 5.2, 5.3, 5.4, 7.2**"""
    monkeypatch.setattr(spn2_client, "_POLL_INTERVAL_SEC", 0.0)
    # save_with_keys builds its own AsyncClient per call (client=None), and
    # loading the SSL/CA bundle costs ~1s each here, i.e. minutes for 100
    # examples. respx intercepts every request so no TLS happens; verify=False
    # only skips that CA load and does not change the code under test. The
    # client is still created and closed by the real save_with_keys.
    monkeypatch.setattr(spn2_client.httpx, "AsyncClient", _fast_client)
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    async with session_factory() as session:
        task = await TaskRepository(session).create_task(_URL)

    message = f"remote rejected {access} and {secret}"
    worker = _make_worker(session_factory, access, secret)
    with respx.mock(assert_all_called=False) as router:
        _mock_scenario(router, scenario, message)
        outputs, exc_text = await _collect_outputs(worker, session_factory, task.task_id)

    outputs += [r.getMessage() for r in caplog.records]
    for text in outputs:
        assert access not in text, f"access_key leaked in {text!r}"
        assert secret not in text, f"secret_key leaked in {text!r}"
    if scenario == "success":
        assert outputs[0].startswith("https://web.archive.org/web/")
    if scenario in _ECHO_SCENARIOS:
        assert "***" in exc_text


# Feature: ia-authenticated-save, Property 7: 金鑰不外洩 (single-key warning)
@_FIXTURE_SETTINGS
@given(
    only_access=st.booleans(),
    key=st.from_regex(r"[A-Za-z]{2}[A-Za-z0-9]{8,20}", fullmatch=True),
)
def test_property_single_key_warning_names_only_missing_env(only_access, key, caplog):
    """**Validates: Requirements 5.3**"""
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    access, secret = (key, None) if only_access else (None, key)
    _make_worker(None, access, secret)

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    missing = "KEEPLINK_IA_SECRET_KEY" if only_access else "KEEPLINK_IA_ACCESS_KEY"
    assert missing in warnings[0]
    assert key not in warnings[0]


@pytest.mark.parametrize("access,secret", [(None, None), ("", ""), ("a" * 9, "b" * 9)])
def test_no_warning_when_both_missing_or_both_set(access, secret, caplog):
    """No warning unless exactly one key is set (Requirements 1.4)."""
    caplog.set_level(logging.DEBUG)
    _make_worker(None, access, secret)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
