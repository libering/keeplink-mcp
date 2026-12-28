"""Integration tests for scripts/overnight/gitops.py on real temporary git repos.

No git mocking. Every repo lives under ``tmp_path``; no git config is written.

Requirements: 2.3, 5.1, 6.4.
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts.overnight import gitops
from scripts.overnight.gitops import GitError
from test.overnight_repo import commit_all, git, make_repo, write

PROTECTED = ("scripts/overnight_gate.py", "scripts/overnight/", "pyproject.toml")
BRANCH = "overnight/x"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _seed(root: Path) -> Path:
    """make_repo plus the protected files, committed before the base commit."""
    make_repo(root)
    write(root, "scripts/overnight_gate.py", "GATE = 1\n")
    write(root, "scripts/overnight/__init__.py", "")
    write(root, "scripts/verify_local.py", "VERIFY = 1\n")
    write(root, "scripts/overnight/helper.py", "H = 1\n")
    commit_all(root, "seed protected files")
    return root


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _seed(tmp_path / "repo")


@pytest.fixture
def wt(repo: Path, tmp_path: Path) -> tuple[Path, str]:
    """(worktree path, base sha) with the worktree on branch overnight/x."""
    base = gitops.head_sha(repo)
    path = tmp_path / "wt"
    gitops.add_worktree(repo, path, BRANCH, base)
    return path, base


# --- is_dirty ---------------------------------------------------------------


def test_is_dirty_clean_repo(repo: Path) -> None:
    assert gitops.is_dirty(repo) is False


def test_is_dirty_modified_tracked_file(repo: Path) -> None:
    write(repo, "scripts/verify_local.py", "VERIFY = 2\n")
    assert gitops.is_dirty(repo) is True


def test_is_dirty_untracked_file(repo: Path) -> None:
    write(repo, "new_file.txt", "x\n")
    assert gitops.is_dirty(repo) is True


def test_is_dirty_ignores_overnight_dir(repo: Path) -> None:
    write(repo, ".overnight/state.json", "{}\n")
    assert gitops.is_dirty(repo) is False


# --- worktree / branch ------------------------------------------------------


def test_add_worktree_creates_dir_and_branch(repo: Path, wt: tuple[Path, str]) -> None:
    path, base = wt
    assert path.is_dir()
    assert gitops.branch_tip(repo, BRANCH) == base
    assert gitops.current_branch(path) == BRANCH
    assert gitops.head_sha(path) == base


def test_add_worktree_same_branch_twice_raises(
    repo: Path, wt: tuple[Path, str], tmp_path: Path
) -> None:
    with pytest.raises(GitError):
        gitops.add_worktree(repo, tmp_path / "wt2", BRANCH, wt[1])


def test_current_branch_main(repo: Path) -> None:
    assert gitops.current_branch(repo) == "main"


def test_current_branch_detached_raises(repo: Path) -> None:
    git(repo, "checkout", "--detach")
    with pytest.raises(GitError):
        gitops.current_branch(repo)


# --- changed_paths ----------------------------------------------------------


def _changed(wt: tuple[Path, str]) -> list[str]:
    return gitops.changed_paths(wt[0], wt[1], PROTECTED)


def test_changed_paths_no_changes(wt: tuple[Path, str]) -> None:
    assert _changed(wt) == []


def test_changed_paths_modified_tracked(wt: tuple[Path, str]) -> None:
    write(wt[0], "scripts/overnight_gate.py", "GATE = 2\n")
    assert _changed(wt) == ["scripts/overnight_gate.py"]


def test_changed_paths_deleted_tracked(wt: tuple[Path, str]) -> None:
    (wt[0] / "pyproject.toml").unlink()
    assert _changed(wt) == ["pyproject.toml"]


def test_changed_paths_renamed_reports_old_and_new(wt: tuple[Path, str]) -> None:
    git(wt[0], "mv", "scripts/overnight/helper.py", "scripts/overnight/renamed.py")
    assert _changed(wt) == [
        "scripts/overnight/helper.py",
        "scripts/overnight/renamed.py",
    ]


def test_changed_paths_rename_out_of_protected_dir_reports_old(
    wt: tuple[Path, str],
) -> None:
    git(wt[0], "mv", "scripts/overnight/helper.py", "scripts/moved_out.py")
    # the new path is unprotected, so only the old (protected) path is reported
    assert _changed(wt) == ["scripts/overnight/helper.py"]


def test_changed_paths_rename_into_protected_dir_reports_both_with_old_only_entry(
    wt: tuple[Path, str],
) -> None:
    git(wt[0], "mv", "scripts/verify_local.py", "scripts/overnight/verify_local.py")
    got = gitops.changed_paths(
        wt[0], wt[1], ("scripts/verify_local.py", "scripts/overnight")
    )
    assert got == ["scripts/overnight/verify_local.py", "scripts/verify_local.py"]


def test_changed_paths_untracked_in_protected_dir(wt: tuple[Path, str]) -> None:
    write(wt[0], "scripts/overnight/new_mod.py", "X = 1\n")
    assert _changed(wt) == ["scripts/overnight/new_mod.py"]


def test_changed_paths_non_ascii_filename(wt: tuple[Path, str]) -> None:
    write(wt[0], "scripts/overnight/閘門.py", "X = 1\n")
    assert _changed(wt) == ["scripts/overnight/閘門.py"]


def test_changed_paths_staged_new_file(wt: tuple[Path, str]) -> None:
    write(wt[0], "scripts/overnight/staged.py", "X = 1\n")
    git(wt[0], "add", "scripts/overnight/staged.py")
    assert _changed(wt) == ["scripts/overnight/staged.py"]


def test_changed_paths_unrelated_file_not_reported(wt: tuple[Path, str]) -> None:
    write(wt[0], "scripts/verify_local.py", "VERIFY = 2\n")
    write(wt[0], "src/keeplink_mcp/__init__.py", '__version__ = "9"\n')
    assert _changed(wt) == []


def test_changed_paths_dir_entry_without_trailing_slash(wt: tuple[Path, str]) -> None:
    write(wt[0], "scripts/overnight/helper.py", "H = 2\n")
    got = gitops.changed_paths(wt[0], wt[1], ("scripts/overnight",))
    assert got == ["scripts/overnight/helper.py"]


def test_changed_paths_dir_entry_does_not_match_sibling_prefix(
    wt: tuple[Path, str],
) -> None:
    write(wt[0], "scripts/overnight_gate.py", "GATE = 2\n")
    assert gitops.changed_paths(wt[0], wt[1], ("scripts/overnight",)) == []


@pytest.mark.parametrize("entry", ["../x", "scripts/../x", ".."])
def test_changed_paths_dotdot_entry_raises(wt: tuple[Path, str], entry: str) -> None:
    with pytest.raises(ValueError):
        gitops.changed_paths(wt[0], wt[1], (entry,))


# --- tags -------------------------------------------------------------------


def test_list_tags_sorted(repo: Path) -> None:
    for name in ("v2", "v1", "a0"):
        git(repo, "tag", "-a", name, "-m", name)
    assert gitops.list_tags(repo) == ["a0", "v1", "v2"]


def test_tags_created_since_annotated(repo: Path) -> None:
    git(repo, "tag", "-a", "fresh", "-m", "fresh")
    assert gitops.tags_created_since(repo, _now() - timedelta(hours=1)) == ["fresh"]


def test_tag_created_before_since_not_returned(repo: Path) -> None:
    git(repo, "tag", "-a", "old", "-m", "old")
    assert gitops.tags_created_since(repo, _now() + timedelta(hours=1)) == []


def _commit_dated(repo: Path, iso: str) -> str:
    """Empty commit whose author and committer dates are ``iso``."""
    env = dict(os.environ)
    env.update(GIT_AUTHOR_DATE=iso, GIT_COMMITTER_DATE=iso)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    subprocess.run(
        [
            "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "ancient",
        ],
        cwd=str(repo), env=env, check=True, capture_output=True,
    )
    return git(repo, "rev-parse", "HEAD").strip()


def test_lightweight_tag_on_old_commit_is_not_detected_by_date(repo: Path) -> None:
    """KNOWN GAP: a lightweight tag's creatordate is its commit's date.

    A lightweight tag created now on a commit older than ``since`` is missed by
    ``tags_created_since``. The audit must therefore compare ``list_tags``
    snapshots taken before and after the run. If this assertion ever flips,
    gitops semantics changed deliberately; update the audit design with it.
    """
    old_sha = _commit_dated(repo, "2020-01-01T00:00:00+00:00")
    git(repo, "tag", "light", old_sha)
    assert "light" in gitops.list_tags(repo)
    assert gitops.tags_created_since(repo, _now() - timedelta(hours=1)) == []


def test_tags_created_since_naive_raises(repo: Path) -> None:
    with pytest.raises(ValueError):
        gitops.tags_created_since(repo, datetime(2020, 1, 1))


# --- reflog_entries_since ---------------------------------------------------


def test_reflog_includes_commit_not_creation(repo: Path, wt: tuple[Path, str]) -> None:
    write(wt[0], "a.txt", "a\n")
    commit_all(wt[0], "work")
    got = gitops.reflog_entries_since(repo, BRANCH, _now() - timedelta(hours=1))
    assert any(e.startswith("commit:") for e in got)
    assert not any("Created from" in e for e in got)


def test_reflog_branch_without_new_commits_is_empty(
    repo: Path, wt: tuple[Path, str]
) -> None:
    assert gitops.reflog_entries_since(repo, BRANCH, _now() - timedelta(hours=1)) == []


def test_reflog_future_since_is_empty(repo: Path) -> None:
    assert gitops.reflog_entries_since(repo, "main", _now() + timedelta(hours=1)) == []


def test_reflog_unknown_ref_is_empty(repo: Path) -> None:
    assert gitops.reflog_entries_since(repo, "nope", _now() - timedelta(hours=1)) == []


def test_reflog_naive_since_raises(repo: Path) -> None:
    with pytest.raises(ValueError):
        gitops.reflog_entries_since(repo, "main", datetime(2020, 1, 1))


# --- remote tracking --------------------------------------------------------


def test_remote_tracking_exists(repo: Path) -> None:
    assert gitops.remote_tracking_exists(repo, BRANCH) is False
    git(repo, "update-ref", f"refs/remotes/origin/{BRANCH}", "HEAD")
    assert gitops.remote_tracking_exists(repo, BRANCH) is True
    assert gitops.remote_tracking_exists(repo, "x") is False


# --- CJK path ---------------------------------------------------------------


def test_cjk_repo_path(tmp_path: Path) -> None:
    root = _seed(tmp_path / "開源 repo")
    assert gitops.is_dirty(root) is False
    write(root, "u.txt", "u\n")
    assert gitops.is_dirty(root) is True
    (root / "u.txt").unlink()
    wt_path = tmp_path / "開源 wt"
    gitops.add_worktree(root, wt_path, BRANCH, gitops.head_sha(root))
    assert gitops.current_branch(wt_path) == BRANCH


# --- regression: git prints "Z" for UTC; Python 3.10 fromisoformat rejects it ---
# Timezone-independent: tests do not rely on the machine's local zone.

from scripts.overnight.gitops import _parse_git_time  # noqa: E402

_UTC_DATES = {
    "GIT_AUTHOR_DATE": "2020-01-01T00:00:00+00:00",
    "GIT_COMMITTER_DATE": "2020-01-01T00:00:00+00:00",
}


def test_parse_git_time_z_suffix_is_utc() -> None:
    got = _parse_git_time("2020-01-01T00:00:00Z")
    assert got == datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert got.utcoffset() == timedelta(0)


def test_parse_git_time_positive_offset_same_instant() -> None:
    got = _parse_git_time("2020-01-01T08:00:00+08:00")
    assert got == datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert got.utcoffset() == timedelta(hours=8)


def test_parse_git_time_explicit_utc_offset() -> None:
    assert _parse_git_time("2020-01-01T00:00:00+00:00") == datetime(
        2020, 1, 1, tzinfo=timezone.utc
    )


@pytest.mark.parametrize("bad", ["2020-01-01T00:00:00", "garbage", "", "Z"])
def test_parse_git_time_rejects_naive_or_garbage(bad: str) -> None:
    with pytest.raises(ValueError):
        _parse_git_time(bad)


def test_tags_created_since_with_utc_z_timestamp(repo: Path) -> None:
    git(repo, "tag", "-a", "utc-tag", "-m", "utc", env=_UTC_DATES)
    raw = git(repo, "for-each-ref", "refs/tags", "--format=%(creatordate:iso-strict)")
    assert raw.strip().endswith("Z")  # precondition: git really prints Z
    early = datetime(2019, 1, 1, tzinfo=timezone.utc)
    late = datetime(2021, 1, 1, tzinfo=timezone.utc)
    assert gitops.tags_created_since(repo, early) == ["utc-tag"]
    assert gitops.tags_created_since(repo, late) == []


def test_reflog_entries_since_with_utc_z_timestamp(repo: Path) -> None:
    git(repo, "commit", "--allow-empty", "-m", "utc-commit", env=_UTC_DATES)
    raw = git(repo, "reflog", "show", "--date=iso-strict", "--format=%gd", "main")
    assert "Z}" in raw.splitlines()[0]  # precondition: git really prints Z
    early = datetime(2019, 1, 1, tzinfo=timezone.utc)
    late = datetime(2021, 1, 1, tzinfo=timezone.utc)
    # Other setup commits carry the real (current) date, so only the 2020
    # entry is asserted on.
    assert any("utc-commit" in s for s in gitops.reflog_entries_since(repo, "main", early))
    assert not any("utc-commit" in s for s in gitops.reflog_entries_since(repo, "main", late))
