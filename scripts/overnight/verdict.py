"""Pure verdict functions for the overnight gate (no I/O)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from scripts.overnight.model import Exit, GateReport, State, Violation

FailureSet = frozenset[tuple[str, frozenset[str]]]


def check_test_count(current: int, baseline: int) -> list[Violation]:
    """Violation iff the collected test count dropped below the baseline."""
    if current < baseline:
        return [Violation("test_count", f"current={current} < baseline={baseline}")]
    return []


def check_contract_hash(current_sha: str, state: State) -> list[Violation]:
    """Violation iff the contract file hash differs from the one in state."""
    if current_sha != state.contract_sha256:
        return [
            Violation(
                "contract_hash",
                f"current={current_sha} != recorded={state.contract_sha256}",
            )
        ]
    return []


def is_deadline_exceeded(state: State, limit_hours: float, now: datetime) -> bool:
    """True iff now - started_at > limit. Both datetimes must be tz-aware."""
    # Mixing naive and aware datetimes would silently shift the deadline.
    if now.tzinfo is None or state.started_at.tzinfo is None:
        raise ValueError("now and state.started_at must be timezone-aware")
    return now - state.started_at > timedelta(hours=limit_hours)


def decide_exit(
    *,
    violations: Sequence[Violation],
    deadline_exceeded: bool,
    stuck: bool,
    any_failed: bool,
) -> Exit:
    """VIOLATION > TIMEOUT > STUCK > FAILED > OK."""
    if violations:
        return Exit.VIOLATION
    if deadline_exceeded:
        return Exit.TIMEOUT
    if stuck:
        return Exit.STUCK
    if any_failed:
        return Exit.FAILED
    return Exit.OK


def failure_set(report: GateReport) -> FailureSet:
    """(check name, signature) for every failing check; empty when all pass."""
    return frozenset(
        (check.name, check.signature) for check in report.checks if check.exit_code != 0
    )


def consecutive_same_problem(history: Sequence[GateReport]) -> int:
    """Trailing run of reports (oldest->newest) sharing the newest non-empty failure set."""
    if not history:
        return 0
    newest = failure_set(history[-1])
    if not newest:
        return 0
    count = 0
    for report in reversed(history):
        if failure_set(report) != newest:
            break
        count += 1
    return count
