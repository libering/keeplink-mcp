"""Guard: src/ must not use Python 3.11+ stdlib APIs (project supports >=3.10).

Why this exists: the local .venv runs a newer Python than the 3.10 CI job, and ruff's
``target-version`` does not flag 3.11+ stdlib APIs. ``asyncio.timeout`` slipped in once and
needed commit 4890279 to fix; this test fails locally instead of in CI.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
SCANNED_ROOTS = (SRC, SCRIPTS)

# 3.11+ names, keyed by module. "*" under a module means the whole module is 3.11+.
NEW_IN_311_PLUS: dict[str, set[str]] = {
    "asyncio": {"timeout", "timeout_at", "TaskGroup", "Runner", "Barrier"},
    "typing": {"Self", "LiteralString", "Never", "assert_never", "reveal_type", "Required",
               "NotRequired", "Unpack", "TypeVarTuple"},
    "enum": {"StrEnum", "ReprEnum", "verify", "member", "nonmember"},
    "datetime": {"UTC"},
    "tomllib": {"*"},
}
NEW_BUILTINS = {"ExceptionGroup", "BaseExceptionGroup"}


def find_py311_usages(source: str) -> list[str]:
    """Return human-readable findings for 3.11+ API usage in ``source``."""
    findings: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            findings += [f"line {node.lineno}: import {a.name}"
                         for a in node.names if "*" in NEW_IN_311_PLUS.get(a.name, set())]
        elif isinstance(node, ast.ImportFrom) and node.module:
            banned = NEW_IN_311_PLUS.get(node.module, set())
            if "*" in banned:
                findings.append(f"line {node.lineno}: from {node.module} import ...")
            findings += [f"line {node.lineno}: from {node.module} import {a.name}"
                         for a in node.names if a.name in banned]
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.attr in NEW_IN_311_PLUS.get(node.value.id, set()):
                findings.append(f"line {node.lineno}: {node.value.id}.{node.attr}")
        elif isinstance(node, ast.Name) and node.id in NEW_BUILTINS:
            findings.append(f"line {node.lineno}: {node.id}")
    return findings


def test_detector_catches_the_real_past_mistake() -> None:
    """Snippet taken from health.py before fix 4890279 (asyncio.timeout broke 3.10)."""
    past_bug = (
        "import asyncio\n"
        "async def f():\n"
        "    async with asyncio.timeout(5.0):\n"
        "        pass\n"
    )
    assert find_py311_usages(past_bug) == ["line 3: asyncio.timeout"]


def test_detector_catches_import_forms() -> None:
    assert find_py311_usages("from asyncio import TaskGroup") != []
    assert find_py311_usages("import tomllib") != []
    assert find_py311_usages("from datetime import UTC") != []
    assert find_py311_usages("raise ExceptionGroup('x', [])") != []


def test_detector_allows_py310_equivalents() -> None:
    ok = "import asyncio\nfrom datetime import timezone\nawait asyncio.wait_for(f(), 5)\n"
    assert find_py311_usages(ok) == []


def test_src_has_no_py311_only_apis() -> None:
    offenders = {}
    for root in SCANNED_ROOTS:
        for path in sorted(root.rglob("*.py")):
            found = find_py311_usages(path.read_text(encoding="utf-8"))
            if found:
                offenders[str(path.relative_to(ROOT))] = found
    assert offenders == {}, (
        f"3.11+ APIs in src/ or scripts/ (project supports 3.10): {offenders}"
    )
