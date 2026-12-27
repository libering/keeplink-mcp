"""Tests for scripts.overnight.contract.

Sections: (1) shared strategies + render_contract, (2) Property 1 round trip.
Later tasks (2.3-2.5) append their tests below the marked line at the end.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from scripts.overnight.contract import (
    FORBIDDEN_ITEMS,
    load_contract,
    parse_contract,
    validate_contract,
)

# ===========================================================================
# Section 1: shared strategies and renderer
# ===========================================================================

# (rendered contract line, expected argv). Expected argv is written by hand,
# NOT derived from the parser, so the round trip is not a tautology.
COMMAND_POOL: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("python -m pytest test/ -q", ("python", "-m", "pytest", "test/", "-q")),
    (
        "python -m ruff check src/ test/ scripts/",
        ("python", "-m", "ruff", "check", "src/", "test/", "scripts/"),
    ),
    ("python scripts/check_version.py --json", ("python", "scripts/check_version.py", "--json")),
    ("python scripts/verify_local.py", ("python", "scripts/verify_local.py")),
    (
        'python "C:\\Program Files\\tool dir\\run.py" --fast',
        ("python", "C:\\Program Files\\tool dir\\run.py", "--fast"),
    ),
    (
        'python scripts/tool.py --name "hello world" -v',
        ("python", "scripts/tool.py", "--name", "hello world", "-v"),
    ),
    (
        "python tools\\win_script.py --out build\\out.txt",
        ("python", "tools\\win_script.py", "--out", "build\\out.txt"),
    ),
)

EXTRA_PROTECTED_POOL = (
    "scripts/overnight_gate.py",
    "scripts/overnight/",
    "scripts/verify_local.py",
    "scripts/check_version.py",
    "pyproject.toml",
    "docs/special file.md",
)

_SLUG_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789-"
_GOAL_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 夜間重構"
_NAME_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789-_"


@dataclass(frozen=True)
class ContractData:
    """Generator output: the ground truth a rendered contract must round-trip to."""

    slug: str
    worktree: Path
    dry_run_passed: bool
    goal: str
    command_lines: tuple[str, ...]
    argvs: tuple[tuple[str, ...], ...]
    permissions: tuple[str, ...]
    protected_paths: tuple[str, ...]
    max_consecutive_failures: int
    time_limit_hours: float


def valid_slugs() -> st.SearchStrategy[str]:
    return st.text(alphabet=_SLUG_CHARS, min_size=1, max_size=20).filter(
        lambda s: not s.startswith("-")
    )


def _permissions() -> st.SearchStrategy[tuple[str, ...]]:
    # One bullet per forbidden item, so every item string is present.
    return st.just(tuple(f"禁止 {item}" for item in FORBIDDEN_ITEMS))


@st.composite
def _escape_hatch(draw: st.DrawFn) -> tuple[bool, int, float]:
    dry_run_passed = draw(st.booleans())
    max_hours = 12.0 if dry_run_passed else 1.0
    hours = draw(
        st.floats(min_value=0.0, max_value=max_hours, exclude_min=True, allow_nan=False)
    )
    return dry_run_passed, draw(st.integers(min_value=1, max_value=5)), hours


@st.composite
def valid_contract_data(draw: st.DrawFn, allowed_root: Path) -> ContractData:
    slug = draw(valid_slugs())
    name = draw(st.text(alphabet=_NAME_ALPHABET, min_size=1, max_size=20))
    commands = draw(st.lists(st.sampled_from(COMMAND_POOL), min_size=1, max_size=4))
    extras = draw(st.lists(st.sampled_from(EXTRA_PROTECTED_POOL), max_size=3, unique=True))
    dry_run_passed, max_failures, hours = draw(_escape_hatch())
    return ContractData(
        slug=slug,
        worktree=allowed_root / name,
        dry_run_passed=dry_run_passed,
        goal=draw(st.text(alphabet=_GOAL_ALPHABET, min_size=1, max_size=40).filter(str.strip)),
        command_lines=tuple(c[0] for c in commands),
        argvs=tuple(c[1] for c in commands),
        permissions=draw(_permissions()),
        protected_paths=(*extras, f".overnight/{slug}/contract.md"),
        max_consecutive_failures=max_failures,
        time_limit_hours=hours,
    )


def render_contract(data: ContractData) -> str:
    """Render data as contract Markdown in the exact format design.md defines."""
    lines = [
        f"slug: {data.slug}",
        f"worktree: {data.worktree}",
        f"dry_run_passed: {str(data.dry_run_passed).lower()}",
        "",
        "## Goal",
        data.goal.strip(),
        "",
        "## Finish_Condition",
        "```text",
        *data.command_lines,
        "```",
        "",
        "## Permissions",
        *(f"- {item}" for item in data.permissions),
        "",
        "## Escape_Hatch",
        f"max_consecutive_failures: {data.max_consecutive_failures}",
        f"time_limit_hours: {data.time_limit_hours!r}",
        "",
        "## Protected_Paths",
        *(f"- {p}" for p in data.protected_paths),
        "",
    ]
    return "\n".join(lines)


@pytest.fixture(scope="module")
def allowed_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # Module-scoped: Hypothesis reuses it across all examples.
    return tmp_path_factory.mktemp("allowed_root").resolve()


# ===========================================================================
# Section 2: Property 1
# ===========================================================================


# Feature: overnight-contract, Property 1: 契約往返一致
# Validates: Requirements 1.1, 1.7
@settings(max_examples=100, deadline=None)
@given(data=st.data())
def test_property_1_contract_round_trip(allowed_root: Path, data: st.DataObject) -> None:
    spec = data.draw(valid_contract_data(allowed_root))
    text = render_contract(spec)
    contract_file = allowed_root / "contract-under-test.md"
    contract_file.write_bytes(text.encode("utf-8"))

    assert validate_contract(parse_contract(text), allowed_root=allowed_root) == []

    loaded = load_contract(contract_file, allowed_root=allowed_root)
    assert loaded.slug == spec.slug
    assert loaded.worktree == spec.worktree.resolve()
    assert loaded.commands == spec.argvs
    assert loaded.protected_paths == spec.protected_paths
    assert loaded.max_consecutive_failures == spec.max_consecutive_failures
    assert loaded.time_limit_hours == spec.time_limit_hours
    assert loaded.dry_run_passed == spec.dry_run_passed


# ===========================================================================
# Section 3: Property 2 (worktree must stay inside allowed_root)
# ===========================================================================

# Normal names get a "d" prefix so Windows reserved names (con, nul, aux) never occur.
_WT_SEGMENT = st.one_of(
    st.text(alphabet=_NAME_ALPHABET, min_size=1, max_size=8).map(lambda s: "d" + s),
    st.sampled_from(["..", ".", ".."]),
)
_WT_SEPARATOR = st.sampled_from(["/", "\\", "//", "\\\\", "/\\", "\\/"])


@st.composite
def worktree_tails(draw: st.DrawFn) -> str:
    """Relative tail built from names, `.`, `..` and mixed/repeated separators."""
    segments = draw(st.lists(_WT_SEGMENT, min_size=1, max_size=6))
    tail = segments[0]
    for seg in segments[1:]:
        tail += draw(_WT_SEPARATOR) + seg
    return tail + draw(st.sampled_from(["", "/", "\\"]))


def _oracle_inside(root: Path, tail: str) -> bool:
    """Independent of contract.py: stdlib normpath + realpath + commonpath only."""
    root_real = os.path.realpath(str(root))
    cand = os.path.realpath(os.path.normpath(os.path.join(str(root), tail)))
    try:
        return os.path.commonpath([root_real, cand]) == root_real
    except ValueError:  # different drives
        return False


def _worktree_errors(spec: ContractData, root: Path, worktree: str) -> list[str]:
    shaped = replace(spec, worktree=worktree)  # type: ignore[arg-type]
    parsed = parse_contract(render_contract(shaped))
    return [e for e in validate_contract(parsed, allowed_root=root) if "worktree" in e]


# Feature: overnight-contract, Property 2: worktree 路徑必須在允許根目錄內
# Validates: Requirements 1.5
@settings(max_examples=200, deadline=None)
@given(data=st.data())
def test_property_2_worktree_inside_allowed_root(allowed_root: Path, data: st.DataObject) -> None:
    spec = data.draw(valid_contract_data(allowed_root))
    tail = data.draw(worktree_tails())
    worktree = str(allowed_root) + os.sep + tail

    errors = _worktree_errors(spec, allowed_root, worktree)

    assert (errors == []) == _oracle_inside(allowed_root, tail), (worktree, errors)


def test_property_2_symlink_escape_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    try:
        os.symlink(outside, root / "link", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symlinks on this platform/account: {exc!r}")
    command_line, argv = COMMAND_POOL[0]
    spec = ContractData(
        slug="symlink-case",
        worktree=root / "link" / "wt",
        dry_run_passed=True,
        goal="symlink escape",
        command_lines=(command_line,),
        argvs=(argv,),
        permissions=tuple(f"禁止 {item}" for item in FORBIDDEN_ITEMS),
        protected_paths=(".overnight/symlink-case/contract.md",),
        max_consecutive_failures=2,
        time_limit_hours=1.0,
    )

    assert _worktree_errors(spec, root.resolve(), str(spec.worktree))
    inside = replace(spec, worktree=root / "real" / "wt")
    assert _worktree_errors(inside, root.resolve(), str(inside.worktree)) == []


# ===========================================================================
# Section 4+: tasks 2.4 - 2.5 append below this line
# ===========================================================================

# ===========================================================================
# Section 5: task 2.5 parametrized examples (R1.3, 1.4, 1.6, 6.3, 10.2, 10.3)
# ===========================================================================


def _base_data(root: Path, **changes: object) -> ContractData:
    """A valid ContractData; each test then applies ONE targeted change."""
    command_line, argv = COMMAND_POOL[0]
    base = ContractData(
        slug="example-slug",
        worktree=root / "wt",
        dry_run_passed=True,
        goal="example goal",
        command_lines=(command_line,),
        argvs=(argv,),
        permissions=tuple(f"禁止 {item}" for item in FORBIDDEN_ITEMS),
        protected_paths=(".overnight/example-slug/contract.md",),
        max_consecutive_failures=2,
        time_limit_hours=1.0,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _errors_for_text(text: str, root: Path) -> list[str]:
    return validate_contract(parse_contract(text), allowed_root=root)


def _errors_for(root: Path, **changes: object) -> list[str]:
    return _errors_for_text(render_contract(_base_data(root, **changes)), root)


def test_base_contract_is_valid(allowed_root: Path) -> None:
    assert _errors_for(allowed_root) == []


@pytest.mark.parametrize("slug", ["a", "a-1", "0", "abc-def-9"])
def test_slug_accepts_allowed_chars(allowed_root: Path, slug: str) -> None:
    paths = (f".overnight/{slug}/contract.md",)
    assert _errors_for(allowed_root, slug=slug, protected_paths=paths) == []


@pytest.mark.parametrize(
    "slug", ["A", "a b", "a/b", "a\\b", "..", ".", "", "a_b", "ab.", "開源"]
)
def test_slug_rejects_bad_chars(allowed_root: Path, slug: str) -> None:
    errors = _errors_for(allowed_root, slug=slug)
    assert len(errors) == 1, errors
    assert errors[0].startswith("slug must fully match [a-z0-9-]+")


@pytest.mark.parametrize(
    ("dry_run_passed", "hours"),
    [(False, 1.0), (False, 0.5), (True, 6.0), (True, 12.0), (True, 1.5)],
)
def test_time_limit_accepts(allowed_root: Path, dry_run_passed: bool, hours: float) -> None:
    assert _errors_for(allowed_root, dry_run_passed=dry_run_passed, time_limit_hours=hours) == []


@pytest.mark.parametrize("hours", [1.5, 6.0])
def test_time_limit_rejects_above_dry_run_cap(allowed_root: Path, hours: float) -> None:
    errors = _errors_for(allowed_root, dry_run_passed=False, time_limit_hours=hours)
    assert len(errors) == 1, errors
    assert errors[0].startswith("time_limit_hours must be <= 1 while dry_run_passed is false")


@pytest.mark.parametrize("dry_run_passed", [False, True])
@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (0.0, "time_limit_hours must be > 0"),
        (-1.0, "time_limit_hours must be > 0"),
        (float("nan"), "time_limit_hours must be finite"),
        (float("inf"), "time_limit_hours must be finite"),
    ],
)
def test_time_limit_rejects_invalid_values(
    allowed_root: Path, dry_run_passed: bool, hours: float, expected: str
) -> None:
    errors = _errors_for(allowed_root, dry_run_passed=dry_run_passed, time_limit_hours=hours)
    assert len(errors) == 1, errors
    assert errors[0].startswith(expected)


@pytest.mark.parametrize("item", FORBIDDEN_ITEMS)
def test_permissions_missing_item_is_named(allowed_root: Path, item: str) -> None:
    kept = tuple(f"禁止 {i}" for i in FORBIDDEN_ITEMS if i != item)
    errors = _errors_for(allowed_root, permissions=kept)
    assert errors == [f"Permissions must mention forbidden item: {item}"]


def test_permissions_match_is_case_sensitive(allowed_root: Path) -> None:
    swapped = tuple(
        "禁止 git add -a" if i == "git add -A" else f"禁止 {i}" for i in FORBIDDEN_ITEMS
    )
    errors = _errors_for(allowed_root, permissions=swapped)
    assert errors == ["Permissions must mention forbidden item: git add -A"]


@pytest.mark.parametrize("key", ["max_consecutive_failures", "time_limit_hours"])
def test_escape_hatch_missing_key_is_named(allowed_root: Path, key: str) -> None:
    text = render_contract(_base_data(allowed_root))
    kept = [ln for ln in text.splitlines() if not ln.startswith(f"{key}:")]
    assert len(kept) == len(text.splitlines()) - 1
    assert _errors_for_text("\n".join(kept), allowed_root) == [f"Escape_Hatch is missing {key}"]


def test_empty_finish_condition_is_rejected(allowed_root: Path) -> None:
    errors = _errors_for(allowed_root, command_lines=(), argvs=())
    assert errors == ["Finish_Condition has no commands"]


# ===========================================================================
# Section 6: task 2.3 Property 12 (removing any required element is named)
# ===========================================================================

SECTION_NAMES = ("Goal", "Finish_Condition", "Permissions", "Escape_Hatch", "Protected_Paths")
TOP_FIELD_NAMES = ("slug", "worktree", "dry_run_passed")
HATCH_FIELD_NAMES = ("max_consecutive_failures", "time_limit_hours")
CLEAR_COMMANDS = "Finish_Condition commands"
REMOVABLE_ELEMENTS = (
    *SECTION_NAMES,
    *TOP_FIELD_NAMES,
    *HATCH_FIELD_NAMES,
    CLEAR_COMMANDS,
)
# Name each removal must make validate_contract mention.
_EXPECTED_NAME = {CLEAR_COMMANDS: "Finish_Condition"}


def _remove_section(text: str, name: str) -> str:
    """Drop `## name` and its body, up to the next `## ` heading or EOF."""
    out: list[str] = []
    skipping = False
    for line in text.splitlines():
        if line.startswith("## "):
            skipping = line == f"## {name}"
        if not skipping:
            out.append(line)
    return "\n".join(out) + "\n"


def _remove_key_line(text: str, key: str) -> str:
    """Drop the single `key: value` line."""
    lines = text.splitlines()
    kept = [ln for ln in lines if not ln.startswith(f"{key}:")]
    assert len(kept) == len(lines) - 1, key
    return "\n".join(kept) + "\n"


def _clear_commands(text: str) -> str:
    """Empty the Finish_Condition fence but keep the heading and fence lines."""
    out: list[str] = []
    in_block = in_fence = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_block = line == "## Finish_Condition"
        if in_block and line.startswith("```"):
            in_fence = not in_fence
        elif not (in_block and in_fence):
            out.append(line)
            continue
        if line.startswith("```"):
            out.append(line)
    return "\n".join(out) + "\n"


def remove_element(text: str, element: str) -> str:
    """Remove one required element from rendered contract Markdown."""
    if element in SECTION_NAMES:
        return _remove_section(text, element)
    if element == CLEAR_COMMANDS:
        return _clear_commands(text)
    return _remove_key_line(text, element)


def _assert_removal_named(text: str, element: str, root: Path) -> None:
    broken = remove_element(text, element)
    assert broken != text, element
    errors = validate_contract(parse_contract(broken), allowed_root=root)
    assert errors, f"removing {element} produced no errors"
    name = _EXPECTED_NAME.get(element, element)
    assert any(name in e for e in errors), (element, errors)


# Feature: overnight-contract, Property 12: 移除任一必要元素必被點名
# Validates: Requirements 1.1, 1.2, 1.3, 1.4
@settings(max_examples=200, deadline=None)
@given(data=st.data())
def test_property_12_removed_element_is_named(allowed_root: Path, data: st.DataObject) -> None:
    spec = data.draw(valid_contract_data(allowed_root))
    element = data.draw(st.sampled_from(REMOVABLE_ELEMENTS))
    text = render_contract(spec)

    # Base must be valid, so a failure below cannot come from the generator.
    assert validate_contract(parse_contract(text), allowed_root=allowed_root) == []
    _assert_removal_named(text, element, allowed_root)


@pytest.mark.parametrize("element", REMOVABLE_ELEMENTS)
def test_property_12_every_element_exercised(allowed_root: Path, element: str) -> None:
    text = render_contract(_base_data(allowed_root))
    assert _errors_for_text(text, allowed_root) == []
    _assert_removal_named(text, element, allowed_root)
