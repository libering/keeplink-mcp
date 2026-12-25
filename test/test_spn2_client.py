# Feature: ia-authenticated-save
"""Example tests for spn2_client (HTTP intercepted by respx, pytest asyncio_mode=auto)."""

from __future__ import annotations

import inspect

import httpx
import pytest
import respx

from keeplink_mcp.worker import spn2_client
from keeplink_mcp.worker.archiver import _extract_status_code
from keeplink_mcp.worker.error_classifier import ErrorCategory, classify_error
from keeplink_mcp.worker.spn2_client import (
    RETRYABLE_STATUS_EXT,
    SPN2_SAVE_URL,
    SPN2_STATUS_URL,
    Spn2Error,
    save_with_keys,
)

# Obviously fake keys; never real credentials.
ACCESS = "testaccess1"
SECRET = "testsecret1"
TARGET = "https://example.com/page"
JOB_ID = "spn2-job-1"
STATUS_URL = SPN2_STATUS_URL.format(job_id=JOB_ID)
SUCCESS = {
    "status": "success",
    "timestamp": "20260101000000",
    "original_url": TARGET,
}


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spn2_client, "_POLL_INTERVAL_SEC", 0.0)


def _mock_submit(mock: respx.MockRouter) -> respx.Route:
    return mock.post(SPN2_SAVE_URL).respond(200, json={"job_id": JOB_ID})


async def _save(timeout_sec: float = 5.0, **kwargs) -> str:
    return await save_with_keys(
        TARGET, ACCESS, SECRET, timeout_sec=timeout_sec, **kwargs
    )


async def test_headers_and_form_on_post_and_get() -> None:
    with respx.mock(assert_all_called=True) as mock:
        post = _mock_submit(mock)
        get = mock.get(STATUS_URL).respond(200, json=SUCCESS)
        await _save()
    for route in (post, get):
        req = route.calls.last.request
        assert req.headers["Authorization"] == f"LOW {ACCESS}:{SECRET}"
        assert req.headers["Accept"] == "application/json"
    form = post.calls.last.request.content.decode()
    assert form == "url=https%3A%2F%2Fexample.com%2Fpage"


async def test_pending_then_success_returns_snapshot_url() -> None:
    pending = httpx.Response(200, json={"status": "pending"})
    done = httpx.Response(200, json=SUCCESS)
    with respx.mock() as mock:
        _mock_submit(mock)
        get = mock.get(STATUS_URL).mock(side_effect=[pending, pending, pending, done])
        result = await _save()
    assert get.call_count == 4
    assert result == f"https://web.archive.org/web/20260101000000/{TARGET}"


async def test_missing_job_id_is_non_retryable_with_remote_message() -> None:
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(200, json={"message": "quota exceeded"})
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.retryable is False
    assert exc.value.status_ext == "invalid-response"
    assert "quota exceeded" in str(exc.value)


async def test_submit_response_not_json_object_raises() -> None:
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(200, json=["not", "an", "object"])
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.retryable is False


async def test_status_response_not_json_object_raises() -> None:
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, text="<html>not json</html>")
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.status_ext == "invalid-response"


async def test_error_status_carries_status_ext_and_message() -> None:
    body = {
        "status": "error",
        "status_ext": "error:too-many-requests",
        "message": "slow down",
    }
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, json=body)
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.status_ext == "error:too-many-requests"
    assert str(exc.value) == "slow down"
    assert exc.value.retryable is True


async def test_error_status_without_status_ext_defaults_to_unknown() -> None:
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, json={"status": "error"})
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.status_ext == "error:unknown"
    assert exc.value.retryable is False


@pytest.mark.parametrize(
    "body",
    [
        {"status": "weird"},
        {"status": "success", "original_url": TARGET},
        {"status": "success", "timestamp": "20260101000000"},
    ],
    ids=["unknown-status", "no-timestamp", "no-original-url"],
)
async def test_invalid_status_payload_raises_invalid_response(body: dict) -> None:
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, json=body)
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.status_ext == "invalid-response"
    assert exc.value.retryable is False


async def test_perpetual_pending_raises_timeout_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(spn2_client, "_POLL_INTERVAL_SEC", 0.01)
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, json={"status": "pending"})
        with pytest.raises(TimeoutError):
            await _save(timeout_sec=0.05)


@pytest.mark.parametrize("code", [429, 401])
async def test_http_error_on_submit_raises_status_error(code: int) -> None:
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(code)
        with pytest.raises(httpx.HTTPStatusError) as exc:
            await _save()
    assert exc.value.response.status_code == code


@pytest.mark.parametrize("code", [429, 401])
async def test_http_error_on_poll_raises_status_error(code: int) -> None:
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(code)
        with pytest.raises(httpx.HTTPStatusError) as exc:
            await _save()
    assert exc.value.response.status_code == code


def test_signature_has_no_poll_interval_parameter() -> None:
    params = inspect.signature(save_with_keys).parameters
    assert set(params) == {
        "url",
        "access_key",
        "secret_key",
        "timeout_sec",
        "client",
    }
    assert not any("interval" in name or "poll" in name for name in params)


async def test_supplied_client_is_not_closed() -> None:
    client = httpx.AsyncClient()
    try:
        with respx.mock() as mock:
            _mock_submit(mock)
            mock.get(STATUS_URL).respond(200, json=SUCCESS)
            await _save(client=client)
        assert client.is_closed is False
    finally:
        await client.aclose()


async def test_owned_client_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[httpx.AsyncClient] = []
    real_cls = httpx.AsyncClient

    def factory(*args, **kwargs) -> httpx.AsyncClient:
        created.append(real_cls(*args, **kwargs))
        return created[-1]

    monkeypatch.setattr(spn2_client.httpx, "AsyncClient", factory)
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, json=SUCCESS)
        await _save()
    assert len(created) == 1
    assert created[0].is_closed is True


# --- Error classification examples (task 5.3) ---


async def _status_error(status_ext: str) -> Spn2Error:
    body = {"status": "error", "status_ext": status_ext, "message": "m"}
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, json=body)
        with pytest.raises(Spn2Error) as exc:
            await _save()
    return exc.value


@pytest.mark.parametrize("status_ext", sorted(RETRYABLE_STATUS_EXT))
async def test_listed_status_ext_is_retryable(status_ext: str) -> None:
    err = await _status_error(status_ext)
    assert classify_error(exception=err) == ErrorCategory.RETRYABLE


@pytest.mark.parametrize(
    "status_ext", ["error:invalid-url", "error:not-found", "error:blocked"]
)
async def test_unlisted_status_ext_is_non_retryable(status_ext: str) -> None:
    err = await _status_error(status_ext)
    assert classify_error(exception=err) == ErrorCategory.NON_RETRYABLE


def test_invalid_response_is_non_retryable() -> None:
    err = Spn2Error("invalid-response", "bad payload")
    assert classify_error(exception=err) == ErrorCategory.NON_RETRYABLE


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (429, ErrorCategory.RETRYABLE),
        (503, ErrorCategory.RETRYABLE),
        (401, ErrorCategory.NON_RETRYABLE),
        (403, ErrorCategory.NON_RETRYABLE),
    ],
)
async def test_http_status_classification(code: int, expected: ErrorCategory) -> None:
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(code)
        with pytest.raises(httpx.HTTPStatusError) as exc:
            await _save()
    category = classify_error(
        status_code=_extract_status_code(exc.value), exception=exc.value
    )
    assert category == expected


@pytest.mark.parametrize(
    ("body_extra", "expected_message"),
    [({"message": "m"}, "m"), ({}, "SPN2 error")],
    ids=["with-message", "without-message"],
)
async def test_empty_status_ext_is_preserved_and_non_retryable(
    body_extra: dict, expected_message: str
) -> None:
    body = {"status": "error", "status_ext": "", **body_extra}
    with respx.mock() as mock:
        _mock_submit(mock)
        mock.get(STATUS_URL).respond(200, json=body)
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.status_ext == ""
    assert exc.value.retryable is False
    assert str(exc.value) == expected_message


# --- POST-stage error body (observed live: 200 + status "error") ---


async def test_submit_error_body_carries_status_ext() -> None:
    body = {
        "status": "error",
        "status_ext": "error:too-many-daily-captures",
        "message": "already captured 5 times today",
    }
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(200, json=body)
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.status_ext == "error:too-many-daily-captures"
    assert "5 times today" in str(exc.value)
    assert exc.value.retryable is False
    assert classify_error(exception=exc.value) == ErrorCategory.NON_RETRYABLE


@pytest.mark.parametrize("status_ext", sorted(RETRYABLE_STATUS_EXT))
async def test_submit_retryable_error_body_is_retryable(status_ext: str) -> None:
    body = {"status": "error", "status_ext": status_ext, "message": "m"}
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(200, json=body)
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert exc.value.status_ext == status_ext
    assert classify_error(exception=exc.value) == ErrorCategory.RETRYABLE


async def test_submit_error_body_does_not_poll_or_leak_keys() -> None:
    body = {
        "status": "error",
        "status_ext": "error:blocked",
        "message": f"bad {ACCESS} {SECRET}",
    }
    # The poll route must stay uncalled, so do not require every route be hit.
    with respx.mock(assert_all_called=False) as mock:
        mock.post(SPN2_SAVE_URL).respond(200, json=body)
        status_route = mock.get(STATUS_URL).respond(200, json=SUCCESS)
        with pytest.raises(Spn2Error) as exc:
            await _save()
    assert status_route.call_count == 0
    assert ACCESS not in str(exc.value)
    assert SECRET not in str(exc.value)
    assert "***" in str(exc.value)
