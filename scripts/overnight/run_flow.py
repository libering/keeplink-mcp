"""``--run`` orchestration: one gate pass over the Finish_Condition commands.

Order (design.md): contract+hash -> env -> origin -> protected paths + test
count -> deadline -> commands -> report -> empty-file check -> stuck -> exit.
Exit priority is decided by ``verdict.decide_exit`` (VIOLATION > TIMEOUT > STUCK
> FAILED > OK). Violations and timeouts skip every command.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from scripts.overnight import gitops, guards, verdict
from scripts.overnight.checks import run_check, secret_values_from_env
from scripts.overnight.contract import ContractError, load_contract
from scripts.overnight.flows import state_dir_for, worktree_env
from scripts.overnight.model import (
    STATE_FILENAME,
    CheckResult,
    Contract,
    Exit,
    GateReport,
    State,
    Violation,
    read_state,
)
from scripts.overnight.report_io import load_reports, write_report

# Upper bound for a single Finish_Condition command; a hang must not eat the night.
COMMAND_TIMEOUT_SEC = 3600.0
ARTIFACTS_DIRNAME = "artifacts"


@dataclass(frozen=True)
class _Preflight:
    violations: tuple[Violation, ...]
    deadline_exceeded: bool
    failed_checks: tuple[CheckResult, ...]  # guard errors; commands must not run

    @property
    def blocked(self) -> bool:
        return bool(self.violations or self.deadline_exceeded or self.failed_checks)


def _say(out: TextIO, message: str) -> None:
    print(message, file=out, flush=True)


def _guard_failure(name: str, detail: str, now: datetime) -> CheckResult:
    """A gate-internal check failure, recorded like a command failure (no fallback)."""
    return CheckResult(
        name=name,
        argv=(),
        exit_code=1,
        started_at=now,
        signature=frozenset({f"guard:{name}"}),
        output_tail=detail[-2000:],
    )


def _guarded_checks(
    contract: Contract, state: State, env: dict[str, str], now: datetime
) -> tuple[list[Violation], list[CheckResult]]:
    """Origin, protected paths and test count; guard errors become failed checks."""
    violations: list[Violation] = []
    failed: list[CheckResult] = []
    origin_error = guards.check_origin(contract.worktree, env)
    if origin_error is not None:
        failed.append(_guard_failure("origin", origin_error, now))
    try:
        violations += guards.check_protected(
            contract.worktree, state.base_sha, contract.protected_paths
        )
        if origin_error is None:  # collecting would import the wrong tree
            count = guards.count_tests(contract.worktree, env)
            violations += verdict.check_test_count(count, state.baseline_test_count)
    except (guards.GuardError, gitops.GitError) as exc:
        failed.append(_guard_failure("guards", str(exc), now))
    return violations, failed


def _preflight(
    contract: Contract, state: State, env: dict[str, str], now: datetime
) -> _Preflight:
    violations = verdict.check_contract_hash(contract.raw_sha256, state)
    more, failed = _guarded_checks(contract, state, env, now)
    deadline = verdict.is_deadline_exceeded(state, contract.time_limit_hours, now)
    return _Preflight(tuple(violations + more), deadline, tuple(failed))


def _run_commands(
    contract: Contract, env: dict[str, str], artifacts: Path, secrets: list[str]
) -> list[CheckResult]:
    """Run every command in order; a failure never stops the later ones."""
    return [
        run_check(
            argv,
            cwd=contract.worktree,
            env=env,
            artifacts_dir=artifacts,
            timeout_sec=COMMAND_TIMEOUT_SEC,
            known_secrets=secrets,
        )
        for argv in contract.commands
    ]


def _build_report(
    contract: Contract,
    history: list[GateReport],
    pre: _Preflight,
    checks: list[CheckResult],
    now: datetime,
) -> GateReport:
    draft = GateReport(
        slug=contract.slug,
        created_at=now,
        checks=tuple(checks),
        violations=pre.violations,
        deadline_exceeded=pre.deadline_exceeded,
        exit_code=Exit.OK,
    )
    run = verdict.consecutive_same_problem([*history, draft])
    exit_code = verdict.decide_exit(
        violations=pre.violations,
        deadline_exceeded=pre.deadline_exceeded,
        stuck=run >= contract.max_consecutive_failures,
        any_failed=any(c.exit_code != 0 for c in checks),
    )
    return GateReport(
        slug=draft.slug,
        created_at=now,
        checks=draft.checks,
        violations=draft.violations,
        deadline_exceeded=draft.deadline_exceeded,
        exit_code=exit_code,
    )


def _summarise(out: TextIO, report: GateReport, path: Path) -> None:
    _say(out, f"Gate_Report: {path} (exit {int(report.exit_code)} {report.exit_code.name})")
    for violation in report.violations:
        _say(out, f"  違規 {violation.kind}: {violation.detail}")
    if report.deadline_exceeded:
        _say(out, "  已逾時,未執行任何命令")
    for check in report.checks:
        status = "ok" if check.exit_code == 0 else f"FAIL({check.exit_code})"
        _say(out, f"  {check.name}: {status}")


def _load_inputs(
    contract_path: Path, repo_root: Path, allowed_root: Path
) -> tuple[Contract, State, Path]:
    contract = load_contract(Path(contract_path), allowed_root=allowed_root)
    state_dir = state_dir_for(repo_root, contract.slug)
    if not (state_dir / STATE_FILENAME).is_file():
        raise ContractError(f"找不到 State_File,請先執行 --init:{state_dir / STATE_FILENAME}")
    return contract, read_state(state_dir), state_dir


def run_gate(
    contract_path: Path,
    *,
    repo_root: Path,
    allowed_root: Path,
    env: Mapping[str, str] | None = None,
    out: TextIO | None = None,
    now: datetime | None = None,
) -> Exit:
    """``--run``: one gate pass. Returns the exit code to hand to the shell."""
    out = out if out is not None else sys.stderr
    base_env = env if env is not None else os.environ
    try:
        contract, state, state_dir = _load_inputs(contract_path, Path(repo_root), allowed_root)
        now = now if now is not None else datetime.now(timezone.utc)
        child_env = worktree_env(contract.worktree, base_env)
        pre = _preflight(contract, state, child_env, now)
        checks: list[CheckResult] = list(pre.failed_checks)
        if not pre.blocked:
            checks = _run_commands(
                contract, child_env, state_dir / ARTIFACTS_DIRNAME,
                secret_values_from_env(base_env),
            )  # fmt: skip
        report = _build_report(contract, load_reports(state_dir), pre, checks, now)
        path = write_report(state_dir, report)
    except (ContractError, gitops.GitError, OSError, ValueError, KeyError) as exc:
        _say(out, f"--run 失敗:{exc}")
        return Exit.FAILED
    _summarise(out, report, path)
    if path.stat().st_size == 0:  # R3.5: an empty report is no evidence at all
        _say(out, f"Gate_Report 大小為 0,視為失敗:{path}")
        return Exit.FAILED
    return report.exit_code
