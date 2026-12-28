"""Property 11: ``run_audit`` never changes any file (main tree + worktree).

One initialized repo is shared by all examples (module-scoped): ``--init`` runs
pytest collection and costs seconds, so re-initializing per example would make
100 examples impractical. Each example applies a scenario, snapshots, audits,
snapshots again, then reverts the scenario. Audit is read-only, so scenario
leftovers between examples cannot hide a write.

Snapshot = (relative path, size, mtime_ns) of every file under the main tree
and the worktree, excluding only the ``.git`` directory of the main tree:
``git status``/``diff`` may legitimately refresh ``.git/index`` stat data and
lock files without touching any user-visible content. The worktree's own
``.git`` is a pointer *file* and stays in the snapshot.
"""

from __future__ import annotations

import io
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from scripts.overnight.audit_flow import (
    DECISIONS_FILENAME,
    FINAL_REPORT_FILENAME,
    STUCK_REPORT_FILENAME,
    run_audit,
)
from scripts.overnight.flows import run_gate, run_init
from scripts.overnight.model import Exit
from test.overnight_repo import make_repo, write
from test.test_overnight_run import CONTRACT, MARKER_PY

SLUG = "ro-test"
Snapshot = dict[str, tuple[int, int]]


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONUTF8": "1"}


def snapshot(*roots: Path) -> Snapshot:
    snap: Snapshot = {}
    for root in roots:
        for current, dirs, files in os.walk(root):
            if Path(current) == root and root == roots[0]:
                dirs[:] = [d for d in dirs if d != ".git"]
            for name in files:
                path = Path(current) / name
                info = path.stat()
                key = f"{root.name}::{path.relative_to(root).as_posix()}"
                snap[key] = (info.st_size, info.st_mtime_ns)
    return snap


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Path]]:
    base = tmp_path_factory.mktemp("audit-ro")
    repo = make_repo(base / "main")
    allowed = base / "allowed"
    allowed.mkdir()
    worktree = allowed / "wt"
    contract = write(
        repo,
        f".overnight/{SLUG}/contract.md",
        CONTRACT.format(slug=SLUG, worktree=worktree, extra=""),
    )
    init = run_init(
        contract, repo_root=repo, allowed_root=allowed, env=_env(), out=io.StringIO()
    )
    assert init == Exit.OK
    write(worktree, "marker.py", MARKER_PY)
    gate = run_gate(
        contract, repo_root=repo, allowed_root=allowed, env=_env(), out=io.StringIO()
    )
    assert gate == Exit.OK
    state_dir = repo / ".overnight" / SLUG
    yield {
        "repo": repo,
        "allowed": allowed,
        "worktree": worktree,
        "contract": contract,
        "state_dir": state_dir,
        "report": next(state_dir.glob("gate-*.json")),
    }
    shutil.rmtree(base, ignore_errors=True)


def _apply(w: dict[str, Path], flags: dict[str, bool], extra: list[str]) -> list[Path]:
    """Create the scenario's files; return them for cleanup."""
    made: list[Path] = []
    sd = w["state_dir"]
    if flags["second_report"]:
        dup = sd / "gate-20990101T000000000000Z.json"
        shutil.copyfile(w["report"], dup)
        made.append(dup)
    if flags["final"]:
        made.append(write(sd, FINAL_REPORT_FILENAME, "# final\n"))
    if flags["stuck"]:
        made.append(write(sd, STUCK_REPORT_FILENAME, "# stuck\n"))
    if flags["log"]:
        made.append(write(sd, DECISIONS_FILENAME, "not\ta\tvalid\trow\n"))
    for i, name in enumerate(extra):
        root = w["worktree"] if i % 2 == 0 else w["repo"]
        made.append(write(root, f"extra/{name}.txt", name))
    return made


_FLAGS = st.fixed_dictionaries(
    {k: st.booleans() for k in ("second_report", "final", "stuck", "log")}
)
_NAMES = st.lists(st.text("abcdef", min_size=1, max_size=6), max_size=4, unique=True)


# Feature: overnight-contract, Property 11: audit 為唯讀
# Validates: Requirements 12.4
# 100 examples: the shared repo keeps each example to one audit (a few git
# calls plus one pytest --collect-only subprocess), so the full count is feasible.
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(flags=_FLAGS, extra=_NAMES)
def test_property_11_audit_is_read_only(
    world: dict[str, Path], flags: dict[str, bool], extra: list[str]
) -> None:
    made = _apply(world, flags, extra)
    try:
        before = snapshot(world["repo"], world["worktree"])
        code = run_audit(
            world["contract"],
            repo_root=world["repo"],
            allowed_root=world["allowed"],
            env=_env(),
            out=io.StringIO(),
        )
        after = snapshot(world["repo"], world["worktree"])
    finally:
        for path in made:
            path.unlink(missing_ok=True)
        shutil.rmtree(world["worktree"] / "extra", ignore_errors=True)
        shutil.rmtree(world["repo"] / "extra", ignore_errors=True)
    assert code in (Exit.OK, Exit.VIOLATION)  # audit ran, not an early FAILED exit
    assert after == before
