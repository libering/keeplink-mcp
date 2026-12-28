"""Decision_Log validation for ``--audit`` (standard library only).

``run_audit`` is added by a later task; this part only validates the TSV log.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from scripts.overnight.checks import mask_secrets

HEADER = ("utc_time", "phase", "decision", "reason", "evidence", "outcome")
_EVIDENCE_COL = HEADER.index("evidence")


@dataclass(frozen=True)
class LogReport:
    """Result of validating a Decision_Log.

    ``rows`` counts data rows (header and blank lines excluded).
    ``invalid_evidence_rows`` holds 1-based file line numbers whose evidence
    file is missing, empty or outside ``evidence_root``.
    ``errors`` holds all other problems, one message per problem.
    """

    rows: int
    invalid_evidence_rows: tuple[int, ...]
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.invalid_evidence_rows and not self.errors


def _utc_time_error(value: str) -> str | None:
    """Return an error message unless ``value`` is ISO 8601 with a zero offset."""
    # Python 3.10's fromisoformat rejects a trailing "Z"; normalise it.
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return f"utc_time is not ISO 8601: {value!r}"
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        return f"utc_time must carry a UTC offset: {value!r}"
    return None


def _evidence_ok(value: str, evidence_root: Path) -> bool:
    """True when ``value`` names an existing, non-empty file under the root."""
    if not value.strip():
        return False
    root = evidence_root.resolve()
    candidate = Path(value.strip())
    path = candidate if candidate.is_absolute() else root / candidate
    try:
        resolved = path.resolve()
        resolved.relative_to(root)  # blocks ``..`` and symlink escapes
        return resolved.is_file() and resolved.stat().st_size > 0
    except (ValueError, OSError):
        return False


def _row_errors(fields: list[str], line_no: int) -> list[str]:
    """Column count, time format and credential checks for one row."""
    if len(fields) != len(HEADER):
        return [f"line {line_no}: expected {len(HEADER)} columns, got {len(fields)}"]
    errors: list[str] = []
    time_error = _utc_time_error(fields[0].strip())
    if time_error:
        errors.append(f"line {line_no}: {time_error}")
    # mask_secrets only rewrites text that matches a credential pattern, so a
    # changed result means the field holds one. The value is never echoed.
    if any(mask_secrets(f) != f for f in fields):
        errors.append(f"line {line_no}: credential-like content")
    return errors


def validate_log(path: Path, *, evidence_root: Path) -> LogReport:
    """Check column count, UTC ISO 8601 time, credentials and evidence files."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return LogReport(0, (), (f"cannot read decision log: {exc}",))

    rows = 0
    invalid: list[int] = []
    errors: list[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        fields = line.split("\t")
        if tuple(fields) == HEADER:
            continue
        rows += 1
        errors.extend(_row_errors(fields, line_no))
        if len(fields) == len(HEADER) and not _evidence_ok(
            fields[_EVIDENCE_COL], evidence_root
        ):
            invalid.append(line_no)
    return LogReport(rows, tuple(invalid), tuple(errors))
