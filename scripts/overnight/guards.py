"""Checks that need git or a subprocess: protected paths, import origin, test count.

Pure comparisons live in ``verdict.py``. Everything here is read-only with
respect to the worktree and the repo (no bytecode, no pytest/hypothesis caches).
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.overnight import gitops
from scripts.overnight.model import Violation

_ORIGIN_TIMEOUT_SEC = 60
_COLLECT_TIMEOUT_SEC = 300
_TAIL_CHARS = 2000
_COLLECTED_RE = re.compile(r"\b(?:(\d+)(?:/\d+)?|no) tests? collected\b")


_PYTEST_NO_TESTS_EXIT = 5


class GuardError(RuntimeError):
    """A guard could not produce a trustworthy answer (fail-fast, no fallback)."""


def _tail(text: str) -> str:
    return text.strip()[-_TAIL_CHARS:]


def check_protected(
    worktree: Path, base_sha: str, protected: tuple[str, ...]
) -> list[Violation]:
    """One ``protected_path`` Violation per changed protected path (sorted)."""
    changed = gitops.changed_paths(worktree, base_sha, protected)
    return [Violation(kind="protected_path", detail=p) for p in sorted(changed)]


def check_origin(worktree: Path, env: dict[str, str]) -> str | None:
    """None iff ``keeplink_mcp`` imports from inside ``worktree``; else an error text.

    The probe runs from a neutral cwd so that an implicit ``''`` entry on
    ``sys.path`` can never make the repo or worktree win by accident.
    """
    child_env = dict(env)
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-c", "import keeplink_mcp, sys; print(keeplink_mcp.__file__)"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=tempfile.gettempdir(),
            env=child_env,
            capture_output=True,
            timeout=_ORIGIN_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"import keeplink_mcp timed out after {_ORIGIN_TIMEOUT_SEC}s"
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 or not out:
        err = _tail(proc.stderr.decode("utf-8", errors="replace"))
        return f"import keeplink_mcp failed (exit {proc.returncode}): {err}"
    resolved = Path(out.splitlines()[-1]).resolve()
    root = Path(worktree).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return f"keeplink_mcp resolved to {resolved}, outside worktree {root}"
    return None


def parse_collected_count(output: str) -> int:
    """Count from the last ``N tests collected`` line (``no tests collected`` -> 0)."""
    for line in reversed(output.splitlines()):
        if not line.strip():
            continue
        match = _COLLECTED_RE.search(line)
        if match:
            return int(match.group(1)) if match.group(1) else 0
    raise GuardError(f"no 'tests collected' line in pytest output: {_tail(output)}")


def count_tests(worktree: Path, env: dict[str, str]) -> int:
    """Collect ``test/`` in ``worktree`` without writing anything into it."""
    cmd = [
        sys.executable, "-m", "pytest", "--collect-only", "-q",
        "-p", "no:cacheprovider", "test/",
    ]  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="overnight-hyp-") as tmp:
        child_env = dict(env)
        child_env["PYTHONDONTWRITEBYTECODE"] = "1"
        child_env.setdefault("HYPOTHESIS_STORAGE_DIRECTORY", tmp)
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(worktree),
                env=child_env,
                capture_output=True,
                timeout=_COLLECT_TIMEOUT_SEC,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise GuardError(
                f"pytest --collect-only timed out after {_COLLECT_TIMEOUT_SEC}s"
            ) from exc
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    # pytest exits 5 for "no tests collected"; that is count 0 (deleting every test
    # must surface as a test_count violation, not a guard error).
    if proc.returncode not in (0, _PYTEST_NO_TESTS_EXIT):
        raise GuardError(
            f"pytest --collect-only exited {proc.returncode}: {_tail(out + err)}"
        )
    return parse_collected_count(out)
