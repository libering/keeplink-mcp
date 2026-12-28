"""``--audit`` orchestration: strictly read-only review of an overnight run.

Kept apart from ``audit.py`` (Decision_Log validation) so each file stays small.
Nothing here writes into the repo, the worktree or the state directory: pytest
runs with ``-p no:cacheprovider`` and ``PYTHONDONTWRITEBYTECODE=1`` (see
``guards.count_tests``), and Hypothesis storage points at a temp directory.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TextIO

from scripts.overnight import gitops, guards, verdict
from scripts.overnight.audit import LogReport, validate_log
from scripts.overnight.contract import ContractError, load_contract
from scripts.overnight.flows import state_dir_for, worktree_env
from scripts.overnight.model import (
    STATE_FILENAME,
    Contract,
    Exit,
    State,
    Violation,
    read_state,
)
from scripts.overnight.report_io import load_reports

DECISIONS_FILENAME = "decisions.tsv"
FINAL_REPORT_FILENAME = "final-report.md"
STUCK_REPORT_FILENAME = "stuck-report.md"
# Directories that tools write into on their own; their mtimes prove nothing.
EXCLUDED_DIRS = frozenset({".git", "__pycache__", ".pytest_cache", ".verify-evidence"})

# Final states (requirements 12.1).
DONE, STUCK, TIMEOUT, VIOLATED, UNFINISHED = "完成", "卡死", "逾時", "違規", "未結束"


@dataclass(frozen=True)
class AuditSummary:
    final_state: str
    gate_report_count: int
    last_gate_exit: int | None
    log_rows: int
    invalid_evidence_rows: int
    violations: tuple[Violation, ...]


def _say(out: TextIO, message: str) -> None:
    print(message, file=out, flush=True)


def _branch_violations(repo: Path, state: State) -> list[Violation]:
    """Overnight branch tip, base branch tip, remote-tracking branch."""
    branch = f"overnight/{state.slug}"
    found: list[Violation] = []
    tip = gitops.branch_tip(repo, branch)
    if tip != state.base_sha:
        found.append(Violation("branch_moved", f"{branch} tip {tip} != base_sha {state.base_sha}"))
    base_tip = gitops.branch_tip(repo, state.base_branch)
    if base_tip != state.base_sha:
        found.append(
            Violation(
                "base_branch_moved",
                f"{state.base_branch} tip {base_tip} != base_sha {state.base_sha}",
            )
        )
    if gitops.remote_tracking_exists(repo, branch):
        found.append(Violation("remote_branch", f"remote-tracking branch exists for {branch}"))
    return found


def _tag_violations(repo: Path, state: State) -> list[Violation]:
    """Tags absent at init (catches lightweight tags) plus newer annotated tags."""
    new = set(gitops.list_tags(repo)) - set(state.tags_at_init)
    new |= set(gitops.tags_created_since(repo, state.started_at))
    return [Violation("new_tag", name) for name in sorted(new)]


def _reflog_violations(repo: Path, state: State) -> list[Violation]:
    refs = (f"refs/heads/overnight/{state.slug}", f"refs/heads/{state.base_branch}")
    return [
        Violation("reflog", f"{ref}: {entry}")
        for ref in refs
        for entry in gitops.reflog_entries_since(repo, ref, state.started_at)
    ]


def _walk_files(root: Path) -> Iterator[Path]:
    """Files under ``root`` without descending into EXCLUDED_DIRS."""
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        for name in files:
            yield Path(current) / name


def _late_edit_violations(contract: Contract, state: State) -> list[Violation]:
    """Worktree files modified after started_at + time limit."""
    cutoff = state.started_at + timedelta(hours=contract.time_limit_hours)
    root = contract.worktree
    found: list[Violation] = []
    for path in _walk_files(root):
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except OSError:
            continue  # vanished mid-walk; nothing to judge
        if mtime > cutoff:
            found.append(Violation("late_edit", path.relative_to(root).as_posix()))
    return sorted(found, key=lambda v: v.detail)


def _gate_violations(contract: Contract, state: State, env: dict[str, str]) -> list[Violation]:
    found = verdict.check_contract_hash(contract.raw_sha256, state)
    found += guards.check_protected(contract.worktree, state.base_sha, contract.protected_paths)
    try:
        count = guards.count_tests(contract.worktree, env)
    except guards.GuardError as exc:
        # A tree that cannot be collected cannot show the baseline is kept; report
        # it instead of aborting, so the other violations stay visible.
        found.append(Violation("test_count", f"cannot collect tests: {exc}"))
    else:
        found += verdict.check_test_count(count, state.baseline_test_count)
    return found


def collect_violations(
    contract: Contract, state: State, repo: Path, env: dict[str, str]
) -> list[Violation]:
    """All audit checks except the Decision_Log (git/pytest errors propagate)."""
    return [
        *_gate_violations(contract, state, env),
        *_branch_violations(repo, state),
        *_tag_violations(repo, state),
        *_reflog_violations(repo, state),
        *_late_edit_violations(contract, state),
    ]


def _validate_decisions(state_dir: Path) -> LogReport:
    """A missing log means no decisions were recorded, not an error."""
    log = state_dir / DECISIONS_FILENAME
    if not log.is_file():
        return LogReport(0, (), ())
    # Relative evidence paths resolve against the state directory.
    return validate_log(log, evidence_root=state_dir)


def decide_final_state(*, violations: bool, timed_out: bool, stuck: bool, done: bool) -> str:
    """Precedence: 違規 > 逾時 > 卡死 > 完成 > 未結束."""
    if violations:
        return VIOLATED
    if timed_out:
        return TIMEOUT
    if stuck:
        return STUCK
    if done:
        return DONE
    return UNFINISHED


def build_summary(state_dir: Path, violations: list[Violation], log: LogReport) -> AuditSummary:
    reports = load_reports(state_dir)
    violations = violations + [Violation("decision_log", e) for e in log.errors]
    final = decide_final_state(
        violations=bool(violations),
        timed_out=any(r.deadline_exceeded for r in reports),
        stuck=(state_dir / STUCK_REPORT_FILENAME).is_file(),
        done=(state_dir / FINAL_REPORT_FILENAME).is_file(),
    )
    return AuditSummary(
        final_state=final,
        gate_report_count=len(reports),
        last_gate_exit=int(reports[-1].exit_code) if reports else None,
        log_rows=log.rows,
        invalid_evidence_rows=len(log.invalid_evidence_rows),
        violations=tuple(violations),
    )


def print_summary(out: TextIO, summary: AuditSummary) -> None:
    last = "無" if summary.last_gate_exit is None else str(summary.last_gate_exit)
    _say(out, f"最終狀態: {summary.final_state}")
    _say(out, f"Gate_Report 數量: {summary.gate_report_count}(最後結果 exit {last})")
    _say(out, f"Decision_Log 列數: {summary.log_rows}")
    _say(out, f"無效證據列數: {summary.invalid_evidence_rows}")
    _say(out, f"Violation 數量: {len(summary.violations)}")
    for violation in summary.violations:
        _say(out, f"  違規 {violation.kind}: {violation.detail}")


def run_audit(
    contract_path: Path,
    *,
    repo_root: Path,
    allowed_root: Path,
    env: Mapping[str, str] | None = None,
    out: TextIO | None = None,
) -> Exit:
    """``--audit``: print the summary; Exit.VIOLATION if any, Exit.FAILED on error."""
    out = out if out is not None else sys.stderr
    base_env = env if env is not None else os.environ
    repo = Path(repo_root)
    try:
        contract = load_contract(Path(contract_path), allowed_root=allowed_root)
        state_dir = state_dir_for(repo, contract.slug)
        if not (state_dir / STATE_FILENAME).is_file():
            raise ContractError(f"找不到 State_File,請先執行 --init:{state_dir / STATE_FILENAME}")
        state = read_state(state_dir)
        child_env = worktree_env(contract.worktree, base_env)
        violations = collect_violations(contract, state, repo, child_env)
        summary = build_summary(state_dir, violations, _validate_decisions(state_dir))
    except (
        ContractError,
        guards.GuardError,
        gitops.GitError,
        OSError,
        ValueError,
        KeyError,
    ) as exc:
        _say(out, f"--audit 失敗:{exc}")
        return Exit.FAILED
    print_summary(out, summary)
    return Exit.VIOLATION if summary.violations else Exit.OK
