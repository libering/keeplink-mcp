"""Environment sanitising and secret masking for the overnight gate.

Standard library only. Command execution and failure signatures are added
by later tasks; keep this module small.

Security: no credential is stored here. Secret values are only ever read from
the caller-supplied environment mapping and are used for masking.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

_PREFIX = "KEEPLINK_"
_MASK = "***"
_SECRET_HINTS = ("KEY", "SECRET", "TOKEN")

# Authorization header: keep the scheme word, mask the credential.
# Handles `Authorization: LOW <access>:<secret>` and `Authorization: Bearer x`.
_AUTH_HEADER = re.compile(
    r"(?i)(authorization\s*[:=]\s*)([A-Za-z]+)(\s+)([^\s,;\"']+)"
)
# Bare `Bearer <token>` / `LOW <access>:<secret>` outside a header line.
# Bearer needs >= 8 token chars and LOW needs a `:` so that ordinary words
# such as "low priority" or "bearer of news" are left alone.
_BARE_BEARER = re.compile(r"(?i)\b(Bearer)(\s+)([A-Za-z0-9._~+/=-]{8,})")
_BARE_LOW = re.compile(r"\b(LOW)(\s+)([^\s:]+:[^\s]+)")

# Token-like runs. '/' is deliberately NOT in the class so file paths split
# into short segments and stay readable; a base64 token containing '/' is
# still masked per segment when a segment is long enough (known secret values
# are replaced exactly beforehand, which covers the real keys).
_TOKEN_RUN = re.compile(r"(?<![A-Za-z0-9+=_-])[A-Za-z0-9+=_-]{32,}(?![A-Za-z0-9+=_-])")
_LOWER_HEX = re.compile(r"[0-9a-f]+")
_GIT_AND_SHA256_LENGTHS = (40, 64)


def sanitize_env(env: Mapping[str, str], *, extra: Mapping[str, str]) -> dict[str, str]:
    """Copy ``env`` without any KEEPLINK_* key, then apply ``extra``.

    Keys are compared upper-cased because Windows environment names are
    case-insensitive. ``extra`` is applied last and is never filtered.
    """
    cleaned = {k: v for k, v in env.items() if not k.upper().startswith(_PREFIX)}
    cleaned.update(extra)
    return cleaned


def secret_values_from_env(env: Mapping[str, str]) -> list[str]:
    """Return non-empty values of KEEPLINK_* variables that look like secrets."""
    values: list[str] = []
    for key, value in env.items():
        upper = key.upper()
        if not value or not upper.startswith(_PREFIX):
            continue
        if any(hint in upper for hint in _SECRET_HINTS):
            values.append(value)
    return values


def _mask_token_run(match: re.Match[str]) -> str:
    """Mask one candidate run unless it is a plain word or a git/sha256 digest.

    Trade-off: only runs of >= 32 chars containing at least one letter AND one
    digit are masked, so long identifiers and words survive. Exactly-40 or
    exactly-64 pure lowercase-hex strings (git SHA-1, sha256 digests that the
    gate prints) are exempt to stay readable. Other hex runs such as a 32-char
    md5 are masked; that false positive is accepted over leaking a token.
    """
    run = match.group(0)
    has_letter = any(c.isalpha() for c in run)
    has_digit = any(c.isdigit() for c in run)
    if not (has_letter and has_digit):
        return run
    if len(run) in _GIT_AND_SHA256_LENGTHS and _LOWER_HEX.fullmatch(run):
        return run
    return _MASK


def mask_secrets(text: str, *, known_secrets: Iterable[str] = ()) -> str:
    """Mask known secret values first, then generic credential patterns."""
    for secret in sorted({s for s in known_secrets if s}, key=len, reverse=True):
        text = text.replace(secret, _MASK)
    text = _AUTH_HEADER.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{_MASK}", text)
    text = _BARE_BEARER.sub(lambda m: f"{m.group(1)}{m.group(2)}{_MASK}", text)
    text = _BARE_LOW.sub(lambda m: f"{m.group(1)}{m.group(2)}{_MASK}", text)
    return _TOKEN_RUN.sub(_mask_token_run, text)
