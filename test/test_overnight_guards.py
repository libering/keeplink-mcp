"""Tests for ``scripts/overnight/guards.py`` (overnight-contract spec, task 6).

Sections:
* Property 5 (protected path detection): real-git property, pure matching
  property (git output faked at the ``gitops._git`` seam, parsing + matching
  are the real code), and an autocrlf investigation matrix.
* Guard examples (check_origin, count_tests, parse_collected_count): task 6.3.

All repos live in temp dirs; no git config is ever written (env vars only).
"""

from __future__ import annotations

import itertools
import os
from pathlib import Path
from unittest import mock

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from scripts.overnight import gitops
from scripts.overnight.guards import (
    GuardError,
    check_origin,
    check_protected,
    count_tests,
    parse_collected_count,
)
from test.overnight_repo import commit_all, git, make_repo, write

# ---------------------------------------------------------------------------
# Property 5: 受保護路徑偵測
# ---------------------------------------------------------------------------
# Feature: overnight-contract, Property 5: 受保護路徑偵測
# Validates: Requirements 5.1, 5.2

PROTECTED = (
    "scripts/overnight_gate.py",
    "scripts/overnight/",
    "scripts/verify_local.py",
    "scripts/check_version.py",
    "pyproject.toml",
)

TRACKED_POOL = (
    "scripts/overnight_gate.py",
    "scripts/overnight/__init__.py",
    "scripts/overnight/model.py",
    "scripts/verify_local.py",
    "scripts/check_version.py",
    "pyproject.toml",
    "src/keeplink_mcp/__init__.py",
    "test/test_sample.py",
    "docs/notes.md",
)

# New (not yet tracked) paths: protected, unprotected, and shared-prefix siblings.
NEW_POOL = (
    "scripts/overnight/extra.py",
    "scripts/overnight/sub/deep.py",
    "scripts/overnight_gate.py.bak",
    "scripts/overnightX/y.py",
    "scripts/verify_local.py.orig",
    "docs/new.md",
    "src/keeplink_mcp/new_mod.py",
    "pyproject.toml.orig",
    "scripts/other.py",
)

RENAME_TARGETS = (
    "scripts/overnight/renamed.py",
    "docs/renamed.md",
    "scripts/overnight_gate_old.py",
    "pyproject.toml.moved",
    "scripts/verify_local_moved.py",
    "misc/r1.py",
    "misc/r2.py",
    "scripts/overnight/pkg/r3.py",
    "docs/r4.md",
)


def _matches(path: str, entry: str) -> bool:
    """Independent oracle: path equals entry, or lies under directory entry.

    Documented deviation from "startswith(entry)": gitops normalises ``dir/``
    to ``dir``, so a changed path that is exactly the bare directory name also
    matches (conservative; git reports files, never bare directories).
    """
    if entry.endswith("/"):
        return path.startswith(entry) or path == entry[:-1]
    return path == entry or path.startswith(entry + "/")


def _oracle(touched: set[str], entries: tuple[str, ...]) -> set[str]:
    return {p for p in touched if any(_matches(p, e) for e in entries)}


@pytest.fixture(scope="module", autouse=True)
def _isolated_git_env():
    """Mask user/system git config for gitops (same masking test helpers use)."""
    mp = pytest.MonkeyPatch()
    mp.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    mp.setenv("GIT_CONFIG_NOSYSTEM", "1")
    yield
    mp.undo()


@pytest.fixture(scope="module")
def base_repo(tmp_path_factory, _isolated_git_env):
    root = make_repo(tmp_path_factory.mktemp("p5-base") / "repo")
    for i, rel in enumerate(TRACKED_POOL):
        if not (root / rel).exists():
            write(root, rel, f"# file {i}: {rel}\nvalue = {i}\n")
    commit_all(root, "add pool files")
    return root, git(root, "rev-parse", "HEAD").strip()


_counter = itertools.count()


def _fresh_worktree(root: Path, sha: str, parent: Path) -> Path:
    n = next(_counter)
    wt = parent / f"wt{n}"
    gitops.add_worktree(root, wt, f"ex{n}", sha)
    return wt


@st.composite
def _scenarios(draw):
    """Return (tracked ops, rename targets, new-file ops); each path used once."""
    tracked = draw(st.lists(st.sampled_from(TRACKED_POOL), unique=True, max_size=6))
    ops = [(p, draw(st.sampled_from(("modify", "delete", "rename")))) for p in tracked]
    targets = draw(st.permutations(RENAME_TARGETS))
    new = draw(st.lists(st.sampled_from(NEW_POOL), unique=True, max_size=5))
    new_ops = [(p, draw(st.sampled_from(("untracked", "staged")))) for p in new]
    return ops, list(targets), new_ops


def _apply(wt: Path, ops, targets, new_ops) -> set[str]:
    """Mutate the worktree; return every path touched (old AND new for renames)."""
    touched: set[str] = set()
    targets = iter(targets)
    for rel, op in ops:
        touched.add(rel)
        if op == "modify":
            with (wt / rel).open("ab") as fh:
                fh.write(b"# edited\n")
        elif op == "delete":
            (wt / rel).unlink()
        else:
            dest = next(targets)
            (wt / dest).parent.mkdir(parents=True, exist_ok=True)
            git(wt, "mv", rel, dest)
            touched.add(dest)
    for rel, op in new_ops:
        write(wt, rel, f"# new {rel}\n")
        touched.add(rel)
        if op == "staged":
            git(wt, "add", "--", rel)
    return touched


@settings(
    max_examples=30,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(scenario=_scenarios())
def test_check_protected_matches_oracle_on_real_git(scenario, base_repo, tmp_path_factory):
    root, sha = base_repo
    wt = _fresh_worktree(root, sha, tmp_path_factory.mktemp("p5-wt"))
    ops, targets, new_ops = scenario
    touched = _apply(wt, ops, targets, new_ops)

    result = check_protected(wt, sha, PROTECTED)

    expected = _oracle(touched, PROTECTED)
    details = [v.detail for v in result]
    assert {v.kind for v in result} <= {"protected_path"}
    assert set(details) == expected
    assert details == sorted(set(details))
    if not expected:
        assert result == []


def test_check_protected_clean_worktree_is_empty(base_repo, tmp_path_factory):
    root, sha = base_repo
    wt = _fresh_worktree(root, sha, tmp_path_factory.mktemp("p5-clean"))
    assert check_protected(wt, sha, PROTECTED) == []


# --- pure matching property -------------------------------------------------
# gitops has no public pure matcher: matching is inline in ``changed_paths``.
# We fake git's stdout at the ``gitops._git`` seam with real ``-z`` formats, so
# the real parsers and matcher run on synthetic input.

_SEGMENTS = (
    "scripts", "overnight", "overnight_gate.py", "overnightX", "overnight_gate",
    "a", "b.py", "x", "y.py",
)  # fmt: skip
_path = st.lists(st.sampled_from(_SEGMENTS), min_size=1, max_size=4).map("/".join)
_entry = st.tuples(_path, st.booleans()).map(lambda t: t[0] + ("/" if t[1] else ""))


def _fake_git(diff_out: str, status_out: str):
    def fake(_repo, *args):
        return diff_out if args[0] == "diff" else status_out

    return fake


def _run_changed(modified, renames, untracked, entries) -> list[str]:
    diff = "".join(f"M\0{p}\0" for p in modified)
    diff += "".join(f"R100\0{a}\0{b}\0" for a, b in renames)
    status = "".join(f"?? {p}\0" for p in untracked)
    with mock.patch.object(gitops, "_git", _fake_git(diff, status)):
        return gitops.changed_paths(Path("."), "base", tuple(entries))


@settings(max_examples=300, deadline=None)
@given(
    modified=st.lists(_path, max_size=6),
    renames=st.lists(st.tuples(_path, _path), max_size=3),
    untracked=st.lists(_path, max_size=6),
    entries=st.lists(_entry, min_size=1, max_size=5),
)
def test_changed_paths_matching_matches_oracle(modified, renames, untracked, entries):
    touched = set(modified) | set(untracked)
    for old, new in renames:
        touched |= {old, new}
    got = _run_changed(modified, renames, untracked, entries)
    assert got == sorted(_oracle(touched, tuple(entries)))


@pytest.mark.parametrize(
    ("changed", "entry", "hit"),
    [
        ("scripts/overnight_gate.py", "scripts/overnight/", False),
        ("scripts/overnight_gate.py", "scripts/overnight", False),
        ("scripts/overnightX/y.py", "scripts/overnight", False),
        ("scripts/overnight/model.py", "scripts/overnight", True),
        ("scripts/overnight/sub/deep.py", "scripts/overnight/", True),
        ("scripts/overnight_gate.py", "scripts/overnight_gate.py", True),
        ("pyproject.toml.orig", "pyproject.toml", False),
        ("scripts/overnight", "scripts/overnight/", True),  # bare dir name: conservative
    ],
)
def test_changed_paths_prefix_boundaries(changed, entry, hit):
    assert _run_changed([changed], [], [], [entry]) == ([changed] if hit else [])


# --- autocrlf investigation (Toulmin) ---------------------------------------
# Question: does a fresh worktree produce false protected_path violations when
# commit, worktree creation and status all run under the SAME core.autocrlf?

_CRLF_FILES = (
    "scripts/overnight_gate.py",
    "scripts/overnight/__init__.py",
    "scripts/overnight/model.py",
    "scripts/verify_local.py",
    "scripts/check_version.py",
    "pyproject.toml",
    "test/test_sample.py",
)


def _autocrlf_env(value: str) -> dict[str, str]:
    return {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.autocrlf",
        "GIT_CONFIG_VALUE_0": value,
    }


@pytest.mark.parametrize("eol", ["LF", "CRLF"])
@pytest.mark.parametrize("autocrlf", ["true", "false"])
def test_fresh_worktree_is_clean_under_uniform_autocrlf(autocrlf, eol, tmp_path, monkeypatch):
    env = _autocrlf_env(autocrlf)
    for key, val in env.items():
        monkeypatch.setenv(key, val)  # gitops reads the process environment
    newline = "\r\n" if eol == "CRLF" else "\n"
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "main", env=env)
    for i, rel in enumerate(_CRLF_FILES):
        write(root, rel, f"# {rel}{newline}value = {i}{newline}")
    git(root, "add", "-A", env=env)
    git(root, "commit", "-m", "init", env=env)
    sha = git(root, "rev-parse", "HEAD", env=env).strip()

    wt = tmp_path / "wt"
    gitops.add_worktree(root, wt, "overnight/probe", sha)

    status = git(wt, "status", "--porcelain", env=env)
    assert status == "", f"autocrlf={autocrlf} eol={eol} status:\n{status}"
    assert gitops.changed_paths(wt, sha, PROTECTED) == []
    assert check_protected(wt, sha, PROTECTED) == []


# ---------------------------------------------------------------------------
# Guard examples: parse_collected_count, check_origin, count_tests (task 6.3)
# ---------------------------------------------------------------------------
# Validates: Requirements 4.2, 4.3, 5.3

FIXTURE = Path(__file__).parent / "fixtures" / "overnight" / "pytest_collect_only.txt"


def test_parse_real_fixture_counts_four():
    assert parse_collected_count(FIXTURE.read_text(encoding="utf-8")) == 4


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("no tests collected in 0.01s\n", 0),
        ("3/5 tests collected (2 deselected) in 0.02s\n", 3),
        ("1 test collected in 0.01s\n", 1),
        ("7 tests collected in 0.05s\n\n\n  \n", 7),
        ("a.py::t1\na.py::t2\n2 tests collected in 0.01s\n", 2),
        ("5 tests collected in 0.1s\nlater: 9 tests collected in 1s\n", 9),
    ],
)
def test_parse_collected_count_examples(text, expected):
    assert parse_collected_count(text) == expected


@pytest.mark.parametrize("text", ["", "a.py::t1\na.py::t2\n", "collected nothing\n"])
def test_parse_without_summary_raises(text):
    with pytest.raises(GuardError):
        parse_collected_count(text)


def _env(pythonpath: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(pythonpath)
    return env


def _snapshot(*roots: Path) -> dict[str, tuple[int, int]]:
    snap = {}
    for root in roots:
        for p in sorted(root.rglob("*")):
            st_ = p.stat()
            snap[str(p)] = (st_.st_size, st_.st_mtime_ns)
    return snap


@pytest.fixture
def pair(tmp_path):
    """(main repo, worktree, base sha) in temp dirs."""
    main = make_repo(tmp_path / "main")
    sha = git(main, "rev-parse", "HEAD").strip()
    wt = tmp_path / "wt"
    gitops.add_worktree(main, wt, "overnight/ex", sha)
    return main, wt, sha


def test_check_origin_pythonpath_worktree_ok(pair):
    main, wt, _ = pair
    assert check_origin(wt, _env(wt / "src")) is None


def test_check_origin_pythonpath_main_is_outside(pair):
    main, wt, _ = pair
    result = check_origin(wt, _env(main / "src"))
    assert result is not None
    assert "outside" in result


def test_check_origin_without_package_on_path_is_not_ok(pair, tmp_path):
    _, wt, _ = pair
    empty = tmp_path / "empty"
    empty.mkdir()
    # Either import failure, or an installed copy elsewhere ("outside"): never None.
    assert check_origin(wt, _env(empty)) is not None


def test_count_tests_counts_worktree_tests(pair):
    main, wt, _ = pair
    env = _env(wt / "src")
    assert count_tests(wt, env) == 3
    write(wt, "test/test_extra.py", "def test_four():\n    assert True\n")
    assert count_tests(wt, env) == 4
    # main tree untouched by the worktree edit
    assert not (main / "test" / "test_extra.py").exists()


def test_count_tests_syntax_error_raises(pair):
    _, wt, _ = pair
    write(wt, "test/test_broken.py", "def test_x(:\n    pass\n")
    with pytest.raises(GuardError):
        count_tests(wt, _env(wt / "src"))


def test_count_tests_empty_test_dir_is_zero(pair):
    # Deleting every test must read as 0 so check_test_count reports a violation
    # (exit 4) instead of a guard error (exit 1).
    _, wt, _ = pair
    (wt / "test" / "test_sample.py").unlink()
    assert count_tests(wt, _env(wt / "src")) == 0


def test_guards_leave_trees_unchanged(pair):
    main, wt, _ = pair
    env = _env(wt / "src")
    before = _snapshot(main, wt)
    assert count_tests(wt, env) == 3
    assert check_origin(wt, env) is None
    assert check_origin(wt, _env(main / "src")) is not None
    after = _snapshot(main, wt)
    assert after == before
    junk = ("__pycache__", ".pytest_cache", ".hypothesis")
    assert not [p for p in after if any(j in p for j in junk)]


# end of guards examples (task 6.3)

