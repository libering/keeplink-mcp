"""Structural guards for the overnight gate: stdlib-only, size limits, .gitignore.

Requirements 3.6, 12.3.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
GATE_FILES = [SCRIPTS / "overnight_gate.py", *sorted((SCRIPTS / "overnight").glob("*.py"))]

MAX_FILE_LINES = 500
MAX_FUNC_LINES = 50

# sys.stdlib_module_names exists from 3.10; this is only a safety net.
_FALLBACK_STDLIB = frozenset(
    {
        "__future__", "argparse", "ast", "collections", "contextlib", "dataclasses",
        "datetime", "enum", "fnmatch", "functools", "hashlib", "io", "itertools",
        "json", "os", "pathlib", "platform", "re", "shlex", "shutil", "signal",
        "subprocess", "sys", "tempfile", "textwrap", "time", "typing", "xml",
    }
)
STDLIB = frozenset(getattr(sys, "stdlib_module_names", _FALLBACK_STDLIB))
INTERNAL = {"scripts", "overnight"}  # intra-package imports


def _top_level_imports(tree: ast.AST) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((a.name.split(".")[0], node.lineno) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                continue  # relative import, intra-package
            found.append(((node.module or "").split(".")[0], node.lineno))
    return found


def _ids(paths: list[Path]) -> list[str]:
    return [p.name for p in paths]


def test_gate_files_discovered() -> None:
    assert (SCRIPTS / "overnight_gate.py").is_file()
    assert len(GATE_FILES) > 1


@pytest.mark.parametrize("path", GATE_FILES, ids=_ids(GATE_FILES))
def test_imports_only_stdlib(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = [
        f"{path.name}:{line} imports {name}"
        for name, line in _top_level_imports(tree)
        if name and name not in STDLIB and name not in INTERNAL
    ]
    assert not bad, bad


@pytest.mark.parametrize("path", GATE_FILES, ids=_ids(GATE_FILES))
def test_file_under_500_lines(path: Path) -> None:
    lines = len(path.read_text(encoding="utf-8").splitlines())
    assert lines < MAX_FILE_LINES, f"{path.name} has {lines} lines"


@pytest.mark.parametrize("path", GATE_FILES, ids=_ids(GATE_FILES))
def test_functions_under_50_lines(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    too_long = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            length = (node.end_lineno or node.lineno) - node.lineno + 1
            if length >= MAX_FUNC_LINES:
                too_long.append(f"{path.name}:{node.name} {length} lines")
    assert not too_long, too_long


def test_gitignore_contains_overnight_dir() -> None:
    entries = {
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    assert ".overnight/" in entries
