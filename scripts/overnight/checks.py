"""Environment sanitising and secret masking for the overnight gate.

Standard library only. Command execution and failure signatures are added
by later tasks; keep this module small.

Security: no credential is stored here. Secret values are only ever read from
the caller-supplied environment mapping and are used for masking.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path

from scripts.overnight.model import CheckResult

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


# ---------------------------------------------------------------------------
# Command classification, argv resolution and failure signatures
# ---------------------------------------------------------------------------

_PYTHON_NAMES = frozenset({"python", "python3", "py"})
_TOOL_NAMES = frozenset({"pytest", "ruff"})


def _stem(token: str) -> str:
    """Lower-cased basename without ``.exe``; handles both path separators."""
    name = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _runner(argv: tuple[str, ...]) -> str:
    """Name of the tool being run: ``-m <module>`` for python, else argv[0]."""
    if not argv:
        return ""
    first = _stem(argv[0])
    if first in _PYTHON_NAMES:
        if "-m" in argv[1:-1]:
            return _stem(argv[argv.index("-m") + 1])
        return ""
    return first


def classify(argv: tuple[str, ...]) -> str:
    """Return ``"pytest"``, ``"ruff"`` or ``"generic"`` for a command line."""
    runner = _runner(argv)
    return runner if runner in _TOOL_NAMES else "generic"


def resolve_argv(argv: tuple[str, ...]) -> tuple[str, ...]:
    """Pin the interpreter to ``sys.executable``; never involves a shell.

    A bare ``python``/``python3``/``py`` becomes ``sys.executable`` and a bare
    ``pytest``/``ruff`` becomes ``sys.executable -m <tool>`` so the gate always
    runs the tools of the interpreter that launched it.
    """
    if not argv:
        return argv
    first = argv[0]
    if first.lower() in _PYTHON_NAMES:
        return (sys.executable, *argv[1:])
    if first.lower() in _TOOL_NAMES:
        return (sys.executable, "-m", first.lower(), *argv[1:])
    return argv


def _generic_signature(name: str, exit_code: int, output: str) -> str:
    """``name:exit_code:sha1(last non-empty output line)``."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    last = lines[-1] if lines else ""
    digest = hashlib.sha1(last.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"{name}:{exit_code}:{digest}"


def _pytest_failures(junit_xml: str | None) -> frozenset[str]:
    """``classname::name`` of each failed/errored testcase; empty if unusable.

    ElementTree does not resolve external entities; the XML is also produced
    by our own pytest run.
    """
    if not junit_xml or not junit_xml.strip():
        return frozenset()
    try:
        root = ET.fromstring(junit_xml)
    except ET.ParseError:
        return frozenset()
    failed: set[str] = set()
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            failed.add(f"{case.get('classname', '')}::{case.get('name', '')}")
    return frozenset(failed)


def _ruff_findings(ruff_json: str | None) -> frozenset[str]:
    """``basename:code`` per violation; empty if the JSON is unusable."""
    if not ruff_json or not ruff_json.strip():
        return frozenset()
    try:
        items = json.loads(ruff_json)
    except ValueError:
        return frozenset()
    if not isinstance(items, list):
        return frozenset()
    found: set[str] = set()
    for item in items:
        if isinstance(item, dict) and item.get("code") and item.get("filename"):
            base = str(item["filename"]).replace("\\", "/").rsplit("/", 1)[-1]
            found.add(f"{base}:{item['code']}")
    return frozenset(found)


def signature_for(
    kind: str,
    *,
    exit_code: int,
    output: str,
    junit_xml: str | None,
    ruff_json: str | None,
    name: str = "",
) -> frozenset[str]:
    """Order-independent failure signature; empty set when ``exit_code`` is 0.

    pytest/ruff use their structured reports. If a tool failed but its report
    is missing, unparseable or lists nothing (e.g. collection error), the
    generic signature is returned with a ``degraded:`` prefix so the loss of
    precision stays visible instead of silently looking like a normal failure.
    """
    if exit_code == 0:
        return frozenset()
    if kind == "pytest":
        found = _pytest_failures(junit_xml)
    elif kind == "ruff":
        found = _ruff_findings(ruff_json)
    else:
        return frozenset({_generic_signature(name, exit_code, output)})
    if found:
        return found
    return frozenset({f"degraded:{_generic_signature(name, exit_code, output)}"})


# ---------------------------------------------------------------------------
# Command execution
# ---------------------------------------------------------------------------

TIMEOUT_EXIT_CODE = -9  # synthetic: no real process exits with it on Windows
_TAIL_CHARS = 4000
_REAP_SEC = 5.0


def _has_flag(argv: tuple[str, ...], flag: str) -> bool:
    return any(a == flag or a.startswith(flag + "=") for a in argv)


def _next_junit_path(artifacts_dir: Path) -> Path:
    n = 1
    while (artifacts_dir / f"junit-{n}.xml").exists():
        n += 1
    return artifacts_dir / f"junit-{n}.xml"


def _augment_argv(
    kind: str, argv: tuple[str, ...], artifacts_dir: Path
) -> tuple[tuple[str, ...], Path | None]:
    """Append report/no-cache flags; returns the argv and the JUnit path."""
    extra: list[str] = []
    junit: Path | None = None
    if kind == "pytest":
        junit = _next_junit_path(artifacts_dir)
        extra.append(f"--junitxml={junit}")
        if not any(a == "no:cacheprovider" for a in argv):
            extra += ["-p", "no:cacheprovider"]
    elif kind == "ruff" and "check" in argv:
        if not _has_flag(argv, "--output-format"):
            extra.append("--output-format=json")
        if "--no-cache" not in argv:
            extra.append("--no-cache")
    return (*argv, *extra), junit


def _popen(argv: tuple[str, ...], cwd: Path, env: dict[str, str],
           split_stderr: bool) -> subprocess.Popen[bytes]:
    """Start the child without a shell, in its own killable group/session."""
    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:  # POSIX branch is not exercised by the Windows-only dev box
        kwargs["start_new_session"] = True
    return subprocess.Popen(  # noqa: S603
        list(argv), cwd=cwd, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if split_stderr else subprocess.STDOUT,
        **kwargs,  # type: ignore[arg-type]
    )


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill the child and all descendants (taskkill /T /F, or killpg)."""
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],  # noqa: S607
            capture_output=True, check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    proc.kill()  # no-op if already dead; covers taskkill failure


def _execute(
    argv: tuple[str, ...], cwd: Path, env: dict[str, str],
    timeout_sec: float, split_stderr: bool,
) -> tuple[int, str, str, bool]:
    """Run to completion or timeout -> (exit_code, stdout, stderr, timed_out)."""
    proc = _popen(argv, cwd, env, split_stderr)
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=_REAP_SEC)
        except subprocess.TimeoutExpired:
            out, err = b"", b""
    code = TIMEOUT_EXIT_CODE if timed_out else proc.returncode
    return code, _decode(out), _decode(err), timed_out


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def _read_text(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def _default_name(kind: str, argv: tuple[str, ...]) -> str:
    if kind != "generic":
        return kind
    script = next((a for a in argv[1:] if a.endswith(".py")), argv[0] if argv else "")
    return _stem(script)


def run_check(
    argv: tuple[str, ...],
    *,
    cwd: Path,
    env: dict[str, str],
    artifacts_dir: Path,
    timeout_sec: float,
    name: str | None = None,
    known_secrets: Iterable[str] = (),
) -> CheckResult:
    """Run one Finish_Condition command and summarise it as a CheckResult.

    Never uses a shell (R3.8). On timeout the whole process tree is killed,
    ``exit_code`` is ``TIMEOUT_EXIT_CODE`` (-9) and the signature is
    ``{"timeout:<name>"}``.

    stdout/stderr decision: ruff reports JSON on stdout, so for ruff the two
    streams are kept apart and only stdout is parsed (stderr warnings cannot
    corrupt it). For everything else stderr is merged into stdout so the
    output tail keeps natural ordering. Both are masked in ``output_tail``.
    """
    started_at = datetime.now(timezone.utc)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    resolved = resolve_argv(argv)
    kind = classify(resolved)
    label = name or _default_name(kind, argv)
    full, junit = _augment_argv(kind, resolved, artifacts_dir)
    code, out, err, timed_out = _execute(
        full, cwd, env, timeout_sec, split_stderr=(kind == "ruff"))
    combined = out + err
    if timed_out:
        sig = frozenset({f"timeout:{label}"})
    else:
        sig = signature_for(
            kind, exit_code=code, output=combined, junit_xml=_read_text(junit),
            ruff_json=out if kind == "ruff" else None, name=label)
    tail = mask_secrets(combined[-_TAIL_CHARS:], known_secrets=known_secrets)
    return CheckResult(name=label, argv=tuple(argv), exit_code=code,
                       started_at=started_at, signature=sig, output_tail=tail)
