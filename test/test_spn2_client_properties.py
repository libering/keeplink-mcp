# Feature: ia-authenticated-save
"""Property-based tests for spn2_client (HTTP intercepted by respx).

Each hypothesis example builds its own ``respx.mock()`` context, so no
function-scoped fixture is involved (avoids the hypothesis health check).

Why a shared client: constructing ``httpx.AsyncClient`` loads the SSL/CA
context (~1 s per instance on this Windows setup), so letting
``save_with_keys`` build its own client per example makes 100 examples take
minutes. The tests pass one module-scoped client via the public ``client=``
parameter instead; respx patches the transport at class level, so it still
intercepts every request. The owned-client path is covered by the example
tests in test_spn2_client.py.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from hypothesis import given, settings
from hypothesis import strategies as st

from keeplink_mcp.worker.archiver import _extract_status_code
from keeplink_mcp.worker.error_classifier import ErrorCategory, classify_error
from keeplink_mcp.worker.spn2_client import (
    RETRYABLE_STATUS_EXT,
    SNAPSHOT_URL_TEMPLATE,
    SPN2_SAVE_URL,
    SPN2_STATUS_URL,
    Spn2Error,
    save_with_keys,
)

JOB_ID = "spn2-job-prop"
STATUS_URL = SPN2_STATUS_URL.format(job_id=JOB_ID)
TARGET = "https://example.com/page"

# Shared hypothesis settings for every property in this module (task 5.3 reuses
# it). deadline=None: per-example timing includes event-loop/respx overhead.
_PROPERTY_SETTINGS = settings(max_examples=100, deadline=None)


@pytest.fixture(scope="module")
def client() -> Iterator[httpx.AsyncClient]:
    """One AsyncClient per module; it never opens real connections under respx."""
    shared = httpx.AsyncClient()
    yield shared
    asyncio.run(shared.aclose())


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

# Keys are generated header-safe ASCII alphanumerics (non-empty), never real.
_KEY = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
    min_size=1,
    max_size=40,
)

_VALID_URL = st.builds(
    lambda scheme, host, path, query: f"{scheme}://{host}{path}{query}",
    scheme=st.sampled_from(["http", "https"]),
    host=st.from_regex(r"[a-z][a-z0-9]{0,10}\.[a-z]{2,6}", fullmatch=True),
    path=st.from_regex(r"(/[a-zA-Z0-9\-_.~]{1,10}){0,3}", fullmatch=True),
    query=st.one_of(
        st.just(""),
        st.from_regex(r"\?[a-z]{1,5}=[a-zA-Z0-9&=%]{0,10}", fullmatch=True),
    ),
)

# Arbitrary non-empty JSON-safe text (no surrogates / control chars).
_JSON_TEXT = st.text(
    alphabet=st.characters(
        min_codepoint=0x21, max_codepoint=0x2FFF, blacklist_categories=("Cs", "Cc")
    ),
    min_size=1,
    max_size=40,
)

_KNOWN_STATUSES = frozenset({"pending", "success", "error"})
_UNKNOWN_STATUS = st.text(max_size=20).filter(lambda s: s not in _KNOWN_STATUSES)


# ---------------------------------------------------------------------------
# Property 1: 請求標頭與表單內容
# ---------------------------------------------------------------------------


# Feature: ia-authenticated-save, Property 1: 請求標頭與表單內容 — for any
# header-safe keys and valid URL, both the POST and the status GET carry
# ``Authorization: LOW <access>:<secret>`` and ``Accept: application/json``,
# and the POST form ``url`` equals the input.
@_PROPERTY_SETTINGS
@given(access=_KEY, secret=_KEY, url=_VALID_URL)
async def test_property_request_headers_and_form(
    access: str, secret: str, url: str, client: httpx.AsyncClient
) -> None:
    """**Validates: Requirements 2.1, 2.2, 2.3, 7.1**"""
    success = {"status": "success", "timestamp": "20260101000000", "original_url": url}
    with respx.mock() as mock:
        post = mock.post(SPN2_SAVE_URL).respond(200, json={"job_id": JOB_ID})
        get = mock.get(STATUS_URL).respond(200, json=success)
        await save_with_keys(url, access, secret, timeout_sec=5.0, client=client)

    for route in (post, get):
        assert route.call_count == 1
        headers = route.calls.last.request.headers
        assert headers["Authorization"] == f"LOW {access}:{secret}"
        assert headers["Accept"] == "application/json"

    form = parse_qs(post.calls.last.request.content.decode(), keep_blank_values=True)
    assert form == {"url": [url]}


# ---------------------------------------------------------------------------
# Property 2: 快照網址組成
# ---------------------------------------------------------------------------


# Feature: ia-authenticated-save, Property 2: 快照網址組成 — for any timestamp
# and original_url, a success status yields exactly
# ``https://web.archive.org/web/<timestamp>/<original_url>``.
@_PROPERTY_SETTINGS
@given(timestamp=_JSON_TEXT, original_url=_JSON_TEXT)
async def test_property_snapshot_url_composition(
    timestamp: str, original_url: str, client: httpx.AsyncClient
) -> None:
    """**Validates: Requirements 2.5**"""
    success = {
        "status": "success",
        "timestamp": timestamp,
        "original_url": original_url,
    }
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(200, json={"job_id": JOB_ID})
        mock.get(STATUS_URL).respond(200, json=success)
        result = await save_with_keys(
            TARGET, "ak", "sk", timeout_sec=5.0, client=client
        )

    assert result == f"https://web.archive.org/web/{timestamp}/{original_url}"
    assert result == SNAPSHOT_URL_TEMPLATE.format(
        timestamp=timestamp, original_url=original_url
    )


# ---------------------------------------------------------------------------
# Property 5: 未知狀態快速失敗
# ---------------------------------------------------------------------------


# Feature: ia-authenticated-save, Property 5: 未知狀態快速失敗 — for any status
# string other than pending/success/error, save_with_keys raises Spn2Error and
# classify_error marks it NON_RETRYABLE.
@_PROPERTY_SETTINGS
@given(status=_UNKNOWN_STATUS)
async def test_property_unknown_status_fails_fast(
    status: str, client: httpx.AsyncClient
) -> None:
    """**Validates: Requirements 4.9**"""
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(200, json={"job_id": JOB_ID})
        get = mock.get(STATUS_URL).respond(200, json={"status": status})
        with pytest.raises(Spn2Error) as exc:
            await save_with_keys(TARGET, "ak", "sk", timeout_sec=5.0, client=client)
        # Fail fast: no further polling after the unknown status.
        assert get.call_count == 1

    assert classify_error(exception=exc.value) == ErrorCategory.NON_RETRYABLE


# ---------------------------------------------------------------------------
# Property 4: status_ext 可重試性
# ---------------------------------------------------------------------------

# Any string, including the empty string: the 8 listed values are mixed in so
# the RETRYABLE side is exercised on most runs.
_STATUS_EXT = st.one_of(
    st.sampled_from(sorted(RETRYABLE_STATUS_EXT)),
    st.text(
        alphabet=st.characters(blacklist_categories=("Cs", "Cc")), max_size=40
    ),
)


# Feature: ia-authenticated-save, Property 4: status_ext 可重試性 — for any
# status_ext string, the Spn2Error from a status==error response carries it
# unchanged, and classify_error is RETRYABLE iff it is in RETRYABLE_STATUS_EXT.
@_PROPERTY_SETTINGS
@given(status_ext=_STATUS_EXT, at_submit=st.booleans())
async def test_property_status_ext_retryability(
    status_ext: str, at_submit: bool, client: httpx.AsyncClient
) -> None:
    """**Validates: Requirements 4.5, 4.6, 4.7, 4.10**"""
    body = {"status": "error", "status_ext": status_ext, "message": "m"}
    with respx.mock() as mock:
        # The error body can arrive on the POST itself or on the status poll.
        if at_submit:
            mock.post(SPN2_SAVE_URL).respond(200, json=body)
        else:
            mock.post(SPN2_SAVE_URL).respond(200, json={"job_id": JOB_ID})
            mock.get(STATUS_URL).respond(200, json=body)
        with pytest.raises(Spn2Error) as exc:
            await save_with_keys(TARGET, "ak", "sk", timeout_sec=5.0, client=client)

    assert exc.value.status_ext == status_ext
    expected = (
        ErrorCategory.RETRYABLE
        if status_ext in RETRYABLE_STATUS_EXT
        else ErrorCategory.NON_RETRYABLE
    )
    assert classify_error(exception=exc.value) == expected


# ---------------------------------------------------------------------------
# Property 6: HTTP 錯誤分類
# ---------------------------------------------------------------------------

_RETRYABLE_HTTP = frozenset({429, 500, 502, 503, 504})


# Feature: ia-authenticated-save, Property 6: HTTP 錯誤分類 — for any HTTP
# status 400..599 returned by the POST, save_with_keys raises HTTPStatusError
# and classify_error is RETRYABLE iff the code is in {429,500,502,503,504}.
@_PROPERTY_SETTINGS
@given(code=st.integers(min_value=400, max_value=599))
async def test_property_http_error_classification(
    code: int, client: httpx.AsyncClient
) -> None:
    """**Validates: Requirements 4.1, 4.2, 4.3, 4.8**"""
    with respx.mock() as mock:
        mock.post(SPN2_SAVE_URL).respond(code)
        with pytest.raises(httpx.HTTPStatusError) as exc:
            await save_with_keys(TARGET, "ak", "sk", timeout_sec=5.0, client=client)

    category = classify_error(
        status_code=_extract_status_code(exc.value), exception=exc.value
    )
    expected = (
        ErrorCategory.RETRYABLE
        if code in _RETRYABLE_HTTP
        else ErrorCategory.NON_RETRYABLE
    )
    assert category == expected
