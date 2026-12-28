"""Orchestration of ``--init`` (and later ``--run``) for the overnight gate.

The gate always runs from the main worktree; ``repo_root`` is the main worktree
and the State_File lives in ``<repo_root>/.overnight/<slug>/``, never inside the
Overnight_Worktree. Failures STOP and keep the scene (no automatic rollback).
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from scripts.overnight import gitops, guards
from scripts.overnight.checks import sanitize_env
from scripts.overnight.contract import ContractError, load_contract
from scripts.overnight.model import (
    STATE_FILENAME,
    Contract,
    Exit,
    State,
    StateExistsError,
    write_state,
)

STATE_ROOT = ".overnight"
PARTIAL_INIT_MESSAGE = "worktree 已建立但初始化未完成"


def state_dir_for(repo_root: Path, slug: str) -> Path:
    """``<repo_root>/.overnight/<slug>/`` (slug is already validated)."""
    return Path(repo_root) / STATE_ROOT / slug


def worktree_env(worktree: Path, base_env: Mapping[str, str]) -> dict[str, str]:
    """Child env: no KEEPLINK_*, ``<worktree>/src`` first on PYTHONPATH, no bytecode.

    Putting the worktree first defeats an editable install that points at the
    main worktree, which would otherwise test the wrong code (R4.1).
    """
    src = str(Path(worktree) / "src")
    cleaned = sanitize_env(base_env, extra={})
    existing = cleaned.get("PYTHONPATH", "")
    pythonpath = src + (os.pathsep + existing if existing else "")
    return sanitize_env(cleaned, extra={"PYTHONPATH": pythonpath, "PYTHONDONTWRITEBYTECODE": "1"})


def run_gate(*args: object, **kwargs: object) -> Exit:
    """``--run`` entry point; implemented in ``run_flow`` (lazy import avoids a cycle).

    ``run_flow`` imports ``state_dir_for``/``worktree_env`` from this module, so a
    top-level import here would be circular.
    """
    from scripts.overnight.run_flow import run_gate as _run_gate

    return _run_gate(*args, **kwargs)  # type: ignore[arg-type]


def _say(out: TextIO, message: str) -> None:
    print(message, file=out, flush=True)


def _preflight(contract: Contract, repo_root: Path, allow_dirty: bool, out: TextIO) -> bool:
    """Checks before anything is created; False means refuse (nothing changed)."""
    state_file = state_dir_for(repo_root, contract.slug) / STATE_FILENAME
    if state_file.exists():
        _say(out, f"拒絕初始化:State_File 已存在:{state_file}")
        return False
    if gitops.is_dirty(repo_root) and not allow_dirty:
        _say(
            out,
            "拒絕初始化:主工作樹有未 commit 的改動。worktree 由 HEAD 建立,"
            "這些改動不會帶入 worktree。請先 commit 或暫存,或改用 --allow-dirty。",
        )
        return False
    return True


def _finish_init(
    contract: Contract,
    repo_root: Path,
    head: tuple[str, str, tuple[str, ...]],
    started_at: datetime,
    env: Mapping[str, str],
) -> Path:
    """Steps after the worktree exists: baseline test count, then State_File."""
    base_sha, base_branch, tags = head
    baseline = guards.count_tests(contract.worktree, worktree_env(contract.worktree, env))
    state = State(
        slug=contract.slug,
        base_sha=base_sha,
        base_branch=base_branch,
        started_at=started_at,
        contract_sha256=contract.raw_sha256,
        baseline_test_count=baseline,
        tags_at_init=tags,
    )
    return write_state(state_dir_for(repo_root, contract.slug), state)


def run_init(
    contract_path: Path,
    *,
    repo_root: Path,
    allowed_root: Path,
    allow_dirty: bool = False,
    env: Mapping[str, str] | None = None,
    out: TextIO | None = None,
) -> Exit:
    """``--init``: validate, create the Overnight_Worktree, record the baseline.

    Returns ``Exit.OK`` on success, ``Exit.FAILED`` on any refusal or error.
    Git errors before the worktree exists leave nothing behind; errors after it
    exists are reported with PARTIAL_INIT_MESSAGE and the scene is kept.
    """
    out = out if out is not None else sys.stderr
    env = env if env is not None else os.environ
    repo_root = Path(repo_root)
    try:
        contract = load_contract(Path(contract_path), allowed_root=allowed_root)
        if not _preflight(contract, repo_root, allow_dirty, out):
            return Exit.FAILED
        started_at = datetime.now(timezone.utc)
        head = (
            gitops.head_sha(repo_root),
            gitops.current_branch(repo_root),
            tuple(gitops.list_tags(repo_root)),
        )
        branch = f"overnight/{contract.slug}"
        gitops.add_worktree(repo_root, contract.worktree, branch, head[0])
    except (ContractError, gitops.GitError, OSError) as exc:
        _say(out, f"初始化失敗:{exc}")
        return Exit.FAILED
    try:
        state_file = _finish_init(contract, repo_root, head, started_at, env)
    except (guards.GuardError, gitops.GitError, StateExistsError, OSError) as exc:
        _say(out, f"{PARTIAL_INIT_MESSAGE}:{exc}")
        _say(out, f"現場保留:worktree {contract.worktree},分支 {branch};未自動回滾。")
        return Exit.FAILED
    _say(out, f"初始化完成:worktree {contract.worktree},分支 {branch},State {state_file}")
    return Exit.OK
