"""Gate_Report (de)serialisation and on-disk history for ``--run``."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from scripts.overnight.model import CheckResult, Exit, GateReport, Violation

REPORT_PREFIX = "gate-"
REPORT_SUFFIX = ".json"
# Microseconds keep two runs in the same second from overwriting each other.
_STAMP_FORMAT = "%Y%m%dT%H%M%S%fZ"


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("report timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


def _parse_iso(text: str) -> datetime:
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp lacks UTC offset: {text!r}")
    return parsed.astimezone(timezone.utc)


def _check_to_dict(check: CheckResult) -> dict[str, object]:
    return {
        "name": check.name,
        "argv": list(check.argv),
        "exit_code": check.exit_code,
        "started_at": _iso(check.started_at),
        "signature": sorted(check.signature),
        "output_tail": check.output_tail,
    }


def _check_from_dict(data: dict[str, object]) -> CheckResult:
    return CheckResult(
        name=str(data["name"]),
        argv=tuple(data["argv"]),  # type: ignore[arg-type]
        exit_code=int(data["exit_code"]),  # type: ignore[call-overload]
        started_at=_parse_iso(str(data["started_at"])),
        signature=frozenset(data["signature"]),  # type: ignore[arg-type]
        output_tail=str(data["output_tail"]),
    )


def report_to_dict(report: GateReport) -> dict[str, object]:
    return {
        "slug": report.slug,
        "created_at": _iso(report.created_at),
        "exit_code": int(report.exit_code),
        "deadline_exceeded": report.deadline_exceeded,
        "violations": [{"kind": v.kind, "detail": v.detail} for v in report.violations],
        "checks": [_check_to_dict(c) for c in report.checks],
    }


def report_from_dict(data: dict[str, object]) -> GateReport:
    return GateReport(
        slug=str(data["slug"]),
        created_at=_parse_iso(str(data["created_at"])),
        checks=tuple(_check_from_dict(c) for c in data["checks"]),  # type: ignore[attr-defined]
        violations=tuple(
            Violation(kind=v["kind"], detail=v["detail"])
            for v in data["violations"]  # type: ignore[attr-defined]
        ),
        deadline_exceeded=bool(data["deadline_exceeded"]),
        exit_code=Exit(int(data["exit_code"])),  # type: ignore[call-overload]
    )


def report_path(state_dir: Path, created_at: datetime) -> Path:
    stamp = created_at.astimezone(timezone.utc).strftime(_STAMP_FORMAT)
    return Path(state_dir) / f"{REPORT_PREFIX}{stamp}{REPORT_SUFFIX}"


def write_report(state_dir: Path, report: GateReport) -> Path:
    """Exclusive-create ``gate-<UTC>.json``; an existing file is never overwritten."""
    target = report_path(state_dir, report.created_at)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report_to_dict(report), ensure_ascii=False, indent=2) + "\n"
    with target.open("x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return target


def load_reports(state_dir: Path) -> list[GateReport]:
    """All Gate_Reports, oldest first (the timestamp in the name sorts lexically)."""
    files = sorted(Path(state_dir).glob(f"{REPORT_PREFIX}*{REPORT_SUFFIX}"))
    return [
        report_from_dict(json.loads(f.read_text(encoding="utf-8"))) for f in files
    ]
