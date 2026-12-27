"""Throwaway git repo helpers for overnight-contract integration tests.

Plain functions (no fixtures) so tests can pass in ``tmp_path``. Git identity
is passed per command via ``-c``; no git config is ever written, and the
user's global/system config is masked so it cannot leak into tests.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_IDENTITY_ARGS = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "init.defaultBranch=main",
)

_SAMPLE_TESTS = """\
def test_one():
    assert 1 + 1 == 2


def test_two():
    assert "a".upper() == "A"


def test_three():
    assert [1, 2, 3][-1] == 3
"""

_FILES = {
    "src/keeplink_mcp/__init__.py": '__version__ = "0.0.0"\n',
    "test/test_sample.py": _SAMPLE_TESTS,
    "scripts/placeholder.py": '"""Placeholder so scripts/ exists in the repo."""\n',
    "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["test"]\n',
    ".gitignore": ".overnight/\n",
}


def _git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    if extra:
        env.update(extra)
    return env


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    """Run git in ``repo`` (no shell); return stdout, raise on non-zero.

    ``env`` optionally adds/overrides environment variables (e.g. dates).
    """
    cmd = ["git", *_IDENTITY_ARGS, *args]
    proc = subprocess.run(
        cmd,
        cwd=str(repo),
        env=_git_env(env),
        capture_output=True,
        check=False,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"git {' '.join(args)} failed ({proc.returncode}): {err}")
    return out


def write(repo: Path, rel: str, text: str) -> Path:
    """Write ``text`` (UTF-8, LF) to ``repo/rel``, creating parent dirs."""
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def commit_all(repo: Path, message: str) -> str:
    """Stage everything in the throwaway repo, commit, return new HEAD sha."""
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def make_repo(root: Path) -> Path:
    """Create a real git repo at ``root`` with one initial commit on ``main``."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    for rel, text in _FILES.items():
        write(root, rel, text)
    commit_all(root, "initial commit")
    return root
