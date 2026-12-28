"""Data types, exit codes and State_File I/O for the overnight gate."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import IntEnum
from pathlib import Path

STATE_FILENAME = "state.json"
_CHUNK = 1024 * 1024


class Exit(IntEnum):
    OK = 0  # 全部通過
    FAILED = 1  # 檢查失敗或契約無效
    STUCK = 2  # 卡死
    TIMEOUT = 3  # 逾時
    VIOLATION = 4  # 違規


class StateExistsError(FileExistsError):
    """state.json already exists; init must never overwrite it."""


@dataclass(frozen=True)
class Contract:
    slug: str
    worktree: Path
    dry_run_passed: bool
    goal: str
    commands: tuple[tuple[str, ...], ...]  # shlex-split argv
    permissions: tuple[str, ...]
    protected_paths: tuple[str, ...]
    max_consecutive_failures: int
    time_limit_hours: float
    raw_sha256: str


@dataclass(frozen=True)
class State:
    slug: str
    base_sha: str
    base_branch: str
    started_at: datetime  # UTC, tz-aware
    contract_sha256: str
    baseline_test_count: int
    # Sorted tag snapshot at init; --audit diffs against it. Absent in old state.json.
    tags_at_init: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckResult:
    name: str  # e.g. "pytest", "ruff"
    argv: tuple[str, ...]
    exit_code: int
    started_at: datetime
    signature: frozenset[str]  # Failure_Signature; empty on success
    output_tail: str  # masked tail of output


@dataclass(frozen=True)
class Violation:
    # protected_path | test_count | contract_hash | branch_moved | new_tag
    # | reflog | late_edit | base_branch_moved
    kind: str
    detail: str


@dataclass(frozen=True)
class GateReport:
    slug: str
    created_at: datetime
    checks: tuple[CheckResult, ...]
    violations: tuple[Violation, ...]
    deadline_exceeded: bool
    exit_code: Exit


def sha256_of(path: Path) -> str:
    """Hex SHA-256 of a file, streamed so large files stay cheap."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _to_utc_iso(value: datetime) -> str:
    # A naive datetime would be silently misread as local time; reject it.
    if value.tzinfo is None:
        raise ValueError("started_at must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


def _from_iso_utc(text: str) -> datetime:
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"state.json timestamp lacks UTC offset: {text!r}")
    return parsed.astimezone(timezone.utc)


def write_state(state_dir: Path, state: State) -> Path:
    """Write state.json with exclusive-create; raise StateExistsError if present."""
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    target = state_dir / STATE_FILENAME
    payload = {
        "slug": state.slug,
        "base_sha": state.base_sha,
        "base_branch": state.base_branch,
        "started_at": _to_utc_iso(state.started_at),
        "contract_sha256": state.contract_sha256,
        "baseline_test_count": state.baseline_test_count,
        "tags_at_init": list(state.tags_at_init),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        with target.open("x", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    except FileExistsError as exc:
        raise StateExistsError(f"state file already exists: {target}") from exc
    return target


def read_state(state_dir: Path) -> State:
    """Read state.json; started_at is returned tz-aware in UTC."""
    target = Path(state_dir) / STATE_FILENAME
    data = json.loads(target.read_text(encoding="utf-8"))
    return State(
        slug=data["slug"],
        base_sha=data["base_sha"],
        base_branch=data["base_branch"],
        started_at=_from_iso_utc(data["started_at"]),
        contract_sha256=data["contract_sha256"],
        baseline_test_count=int(data["baseline_test_count"]),
        tags_at_init=tuple(data.get("tags_at_init", ())),
    )
