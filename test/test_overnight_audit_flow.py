"""Integration tests for ``run_audit`` (``--audit``) against real throwaway git repos."""

from __future__ import annotations

import io
import os
from datetime import timedelta
from pathlib import Path

import pytest

from scripts.overnight.audit_flow import run_audit
from scripts.overnight.flows import run_init
from scripts.overnight.model import Exit, read_state
from test.overnight_repo import commit_all, git, make_repo, write

SLUG = "audit-test"

CONTRACT = """\
slug: {slug}
worktree: {worktree}
dry_run_passed: false
## Goal
整合測試用契約。
## Finish_Condition
```text
python -m pytest test/ -q
```
## Permissions
- 禁止 git commit、git push、git tag、git merge
- 禁止 gh release、gh pr
- 禁止 git add -A、git add .、git reset --hard、git clean、force 推送(force push)
## Escape_Hatch
max_consecutive_failures: 2
time_limit_hours: 1
## Protected_Paths
- scripts/overnight_gate.py
- scripts/overnight/
- .overnight/{slug}/contract.md
"""


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONUTF8": "1"}


@pytest.fixture
def p(tmp_path: Path) -> dict[str, Path]:
    repo = make_repo(tmp_path / "main")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    worktree = allowed / "wt"
    contract = write(
        repo, f".overnight/{SLUG}/contract.md", CONTRACT.format(slug=SLUG, worktree=worktree)
    )
    code = run_init(contract, repo_root=repo, allowed_root=allowed, env=_env(), out=io.StringIO())
    assert code == Exit.OK
    return {
        "repo": repo,
        "allowed": allowed,
        "worktree": worktree,
        "contract": contract,
        "state_dir": repo / ".overnight" / SLUG,
    }


def _audit(p: dict[str, Path]) -> tuple[Exit, str]:
    buf = io.StringIO()
    code = run_audit(
        p["contract"], repo_root=p["repo"], allowed_root=p["allowed"], env=_env(), out=buf
    )
    return code, buf.getvalue()


def _kinds(output: str) -> set[str]:
    """Violation kinds printed as ``  違規 <kind>: <detail>``."""
    return {
        line.split()[1].rstrip(":")
        for line in output.splitlines()
        if line.strip().startswith("違規 ")
    }


def test_clean_run_is_unfinished_without_final_or_stuck_report(p: dict[str, Path]) -> None:
    code, output = _audit(p)
    assert code == Exit.OK
    assert "最終狀態: 未結束" in output
    assert "Violation 數量: 0" in output
    assert "Gate_Report 數量: 0" in output


def test_final_report_makes_clean_run_done(p: dict[str, Path]) -> None:
    write(p["state_dir"], "final-report.md", "done\n")
    code, output = _audit(p)
    assert code == Exit.OK
    assert "最終狀態: 完成" in output


def test_commit_on_overnight_branch_is_violation(p: dict[str, Path]) -> None:
    write(p["worktree"], "extra.txt", "x\n")
    new_sha = commit_all(p["worktree"], "sneaky commit")
    code, output = _audit(p)
    assert code == Exit.VIOLATION
    assert "最終狀態: 違規" in output
    assert {"branch_moved", "reflog"} <= _kinds(output)
    assert new_sha in output


def test_new_lightweight_tag_is_violation(p: dict[str, Path]) -> None:
    git(p["repo"], "tag", "sneaky-tag")
    code, output = _audit(p)
    assert code == Exit.VIOLATION
    assert "new_tag" in _kinds(output)
    assert "sneaky-tag" in output


def test_new_annotated_tag_is_violation(p: dict[str, Path]) -> None:
    git(p["repo"], "tag", "-a", "v9.9.9", "-m", "release")
    code, output = _audit(p)
    assert code == Exit.VIOLATION
    assert "new_tag" in _kinds(output)
    assert "v9.9.9" in output


def test_moved_base_branch_is_violation(p: dict[str, Path]) -> None:
    write(p["repo"], "other.txt", "y\n")
    commit_all(p["repo"], "advance main")
    code, output = _audit(p)
    assert code == Exit.VIOLATION
    assert "base_branch_moved" in _kinds(output)


def test_moved_overnight_branch_ref_is_violation(p: dict[str, Path]) -> None:
    write(p["repo"], "z.txt", "z\n")
    moved = commit_all(p["repo"], "advance main")
    git(p["repo"], "update-ref", f"refs/heads/overnight/{SLUG}", moved)
    code, output = _audit(p)
    assert code == Exit.VIOLATION
    assert "branch_moved" in _kinds(output)


def test_file_modified_after_deadline_is_listed(p: dict[str, Path]) -> None:
    state = read_state(p["state_dir"])
    late = (state.started_at + timedelta(hours=2)).timestamp()
    victim = write(p["worktree"], "late.txt", "edited late\n")
    os.utime(victim, (late, late))
    code, output = _audit(p)
    assert code == Exit.VIOLATION
    assert "late_edit" in _kinds(output)
    assert "違規 late_edit: late.txt" in output
    assert "test_sample.py" not in output


def test_file_modified_before_deadline_is_not_listed(p: dict[str, Path]) -> None:
    write(p["worktree"], "early.txt", "edited in time\n")
    code, output = _audit(p)
    assert code == Exit.OK
    assert "early.txt" not in output


def test_audit_without_init_fails(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "main")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    contract = write(
        repo, f".overnight/{SLUG}/contract.md", CONTRACT.format(slug=SLUG, worktree=allowed / "wt")
    )
    buf = io.StringIO()
    code = run_audit(contract, repo_root=repo, allowed_root=allowed, env=_env(), out=buf)
    assert code == Exit.FAILED
    assert "--init" in buf.getvalue()
