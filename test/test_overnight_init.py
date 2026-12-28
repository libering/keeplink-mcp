"""Integration tests for ``run_init`` against real throwaway git repos."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from scripts.overnight.flows import run_init
from scripts.overnight.model import STATE_FILENAME, Exit, read_state, sha256_of
from test.overnight_repo import git, make_repo, write

SLUG = "init-test"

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


@pytest.fixture
def env_paths(tmp_path: Path) -> dict[str, Path]:
    """Main repo, allowed root (holds the worktree), and the contract file."""
    repo = make_repo(tmp_path / "main")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    worktree = allowed / "wt"
    contract = write(
        repo,
        f".overnight/{SLUG}/contract.md",
        CONTRACT.format(slug=SLUG, worktree=worktree),
    )
    return {"repo": repo, "allowed": allowed, "worktree": worktree, "contract": contract}


def _init(p: dict[str, Path], *, allow_dirty: bool = False) -> tuple[Exit, str]:
    buf = io.StringIO()
    code = run_init(
        p["contract"],
        repo_root=p["repo"],
        allowed_root=p["allowed"],
        allow_dirty=allow_dirty,
        out=buf,
    )
    return code, buf.getvalue()


def _state_file(p: dict[str, Path]) -> Path:
    return p["repo"] / ".overnight" / SLUG / STATE_FILENAME


def test_success_creates_worktree_branch_and_state(env_paths: dict[str, Path]) -> None:
    p = env_paths
    head = git(p["repo"], "rev-parse", "HEAD").strip()
    git(p["repo"], "tag", "pre-existing")

    code, _ = _init(p)

    assert code == Exit.OK
    assert (p["worktree"] / "src" / "keeplink_mcp" / "__init__.py").is_file()
    assert git(p["worktree"], "rev-parse", "--abbrev-ref", "HEAD").strip() == f"overnight/{SLUG}"
    state = read_state(_state_file(p).parent)
    assert state.slug == SLUG
    assert state.base_sha == head
    assert state.base_branch == "main"
    assert state.baseline_test_count == 3
    assert state.contract_sha256 == sha256_of(p["contract"])
    assert state.tags_at_init == ("pre-existing",)
    assert _state_file(p).stat().st_size > 0


def test_state_lives_in_main_worktree_not_overnight_worktree(
    env_paths: dict[str, Path],
) -> None:
    p = env_paths
    assert _init(p)[0] == Exit.OK
    assert _state_file(p).is_file()
    assert not (p["worktree"] / ".overnight").exists()


def test_dirty_main_worktree_is_refused(env_paths: dict[str, Path]) -> None:
    p = env_paths
    write(p["repo"], "scripts/placeholder.py", "# dirty\n")

    code, output = _init(p)

    assert code == Exit.FAILED
    assert "--allow-dirty" in output
    assert not p["worktree"].exists()
    assert not _state_file(p).exists()


def test_allow_dirty_proceeds_without_carrying_changes(env_paths: dict[str, Path]) -> None:
    p = env_paths
    write(p["repo"], "scripts/placeholder.py", "# dirty\n")

    code, _ = _init(p, allow_dirty=True)

    assert code == Exit.OK
    assert _state_file(p).is_file()
    copied = (p["worktree"] / "scripts" / "placeholder.py").read_text(encoding="utf-8")
    assert "# dirty" not in copied


def test_second_init_is_refused_and_keeps_state(env_paths: dict[str, Path]) -> None:
    p = env_paths
    assert _init(p)[0] == Exit.OK
    before = _state_file(p).read_bytes()

    code, output = _init(p)

    assert code == Exit.FAILED
    assert "State_File" in output
    assert _state_file(p).read_bytes() == before


def test_invalid_contract_is_refused_without_side_effects(env_paths: dict[str, Path]) -> None:
    p = env_paths
    write(p["repo"], f".overnight/{SLUG}/contract.md", "slug: Bad Slug\n")

    code, _ = _init(p)

    assert code == Exit.FAILED
    assert not p["worktree"].exists()
    assert not _state_file(p).exists()
