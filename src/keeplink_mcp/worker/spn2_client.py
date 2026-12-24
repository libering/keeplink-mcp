"""SPN2 authenticated save client (POST /save + status polling)."""

from __future__ import annotations

import asyncio

import httpx

SPN2_SAVE_URL = "https://web.archive.org/save"
SPN2_STATUS_URL = "https://web.archive.org/save/status/{job_id}"
SNAPSHOT_URL_TEMPLATE = "https://web.archive.org/web/{timestamp}/{original_url}"

# Module-level constants, not user-configurable. Tests shorten via monkeypatch.
_POLL_INTERVAL_SEC: float = 3.0
# Per-request HTTP timeout, independent of the overall ``timeout_sec`` budget.
_REQUEST_TIMEOUT_SEC: float = 30.0

# Minimal retryable list; any other status_ext fails fast.
RETRYABLE_STATUS_EXT: frozenset[str] = frozenset(
    {
        "error:too-many-requests",
        "error:cannot-fetch",
        "error:gateway-timeout",
        "error:service-unavailable",
        "error:read-timeout",
        "error:browsing-timeout",
        "error:internal-server-error",
        "error:proxy-error",
    }
)


class Spn2Error(Exception):
    """SPN2-level error (HTTP-level errors use httpx.HTTPStatusError instead).

    Attributes:
        status_ext: status_ext reported by SPN2; "invalid-response" when the
            error is not an SPN2 status error.
    """

    def __init__(self, status_ext: str, message: str) -> None:
        super().__init__(message)
        self.status_ext = status_ext

    @property
    def retryable(self) -> bool:
        """Whether status_ext belongs to RETRYABLE_STATUS_EXT."""
        return self.status_ext in RETRYABLE_STATUS_EXT


async def save_with_keys(
    url: str,
    access_key: str,
    secret_key: str,
    *,
    timeout_sec: float,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Submit a save request and poll until done; return the Snapshot_URL.

    If ``client`` is None, an ``httpx.AsyncClient`` is created and closed here;
    a caller-supplied client is left for the caller to close.

    Raises:
        httpx.HTTPStatusError: Any request returned a non-2xx response.
        Spn2Error: Missing job_id, unknown status, or status == "error".
        TimeoutError: Still pending after ``timeout_sec`` of cumulative polling.
    """
    headers = _auth_headers(access_key, secret_key)
    secrets = (access_key, secret_key)
    owned = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SEC)
    try:
        job_id = await _submit(client, url, headers, secrets)
        payload = await _poll(client, job_id, headers, timeout_sec, secrets)
        return _build_snapshot_url(payload)
    finally:
        if owned:
            await client.aclose()


def _auth_headers(access_key: str, secret_key: str) -> dict[str, str]:
    """Return {"Accept": "application/json", "Authorization": "LOW a:s"}."""
    return {
        "Accept": "application/json",
        "Authorization": f"LOW {access_key}:{secret_key}",
    }


def _redact(text: str, *secrets: str) -> str:
    """Replace every secret occurring in ``text`` with '***'."""
    for secret in secrets:
        # An empty secret would match between every character.
        if secret:
            text = text.replace(secret, "***")
    return text


def _invalid(message: str, secrets: tuple[str, ...]) -> Spn2Error:
    """Build a redacted, non-retryable ``invalid-response`` error."""
    return Spn2Error("invalid-response", _redact(message, *secrets))


def _raise_if_status_error(payload: dict, secrets: tuple[str, ...]) -> None:
    """Raise ``Spn2Error`` when an SPN2 JSON body reports ``status == "error"``.

    SPN2 can answer HTTP 200 with an error body at submit time too (observed:
    ``error:too-many-daily-captures``), so both the POST and the status poll use
    this one check.
    """
    if payload.get("status") != "error":
        return
    raw_ext = payload.get("status_ext")
    # Only a missing/None field falls back; "" is preserved (non-retryable).
    ext = "error:unknown" if raw_ext is None else str(raw_ext)
    message = str(payload.get("message") or ext or "SPN2 error")
    raise Spn2Error(ext, _redact(message, *secrets))


async def _submit(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    secrets: tuple[str, ...],
) -> str:
    """POST /save and return job_id; raise Spn2Error on an error body or no job_id."""
    response = await client.post(SPN2_SAVE_URL, data={"url": url}, headers=headers)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise _invalid("SPN2 response is not a JSON object", secrets)
    _raise_if_status_error(payload, secrets)
    job_id = payload.get("job_id")
    if not job_id or not isinstance(job_id, str):
        raise _invalid(
            f"SPN2 response missing job_id: {payload.get('message')}", secrets
        )
    return job_id


async def _poll(
    client: httpx.AsyncClient,
    job_id: str,
    headers: dict[str, str],
    timeout_sec: float,
    secrets: tuple[str, ...],
) -> dict:
    """Poll until success; raise Spn2Error on error, TimeoutError on timeout."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_sec
    status_url = SPN2_STATUS_URL.format(job_id=job_id)
    while True:
        response = await client.get(status_url, headers=headers)
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise _invalid("SPN2 status response is not a JSON object", secrets)
        _raise_if_status_error(payload, secrets)
        status = payload.get("status")
        if status == "success":
            if not payload.get("timestamp") or not payload.get("original_url"):
                raise _invalid("SPN2 success missing timestamp/original_url", secrets)
            return payload
        if status != "pending":
            raise _invalid(f"SPN2 unknown status: {status!r}", secrets)
        if loop.time() >= deadline:
            raise TimeoutError(f"SPN2 job {job_id} still pending after {timeout_sec}s")
        await asyncio.sleep(_POLL_INTERVAL_SEC)


def _build_snapshot_url(status_payload: dict) -> str:
    """Build the Snapshot_URL from ``timestamp`` and ``original_url``."""
    return SNAPSHOT_URL_TEMPLATE.format(
        timestamp=status_payload["timestamp"],
        original_url=status_payload["original_url"],
    )
