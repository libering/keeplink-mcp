"""Tests for run_check (task 4.6): real subprocesses, no mocks."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.overnight.checks import TIMEOUT_EXIT_CODE, run_check  # noqa: E402


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("KEEPLINK_")}
    env.update(extra)
    return env


def _run(tmp_path: Path, argv: tuple[str, ...], *, timeout: float = 60.0, **kw):
    env = kw.pop("env", None) or _env()
    return run_check(argv, cwd=tmp_path, env=env,
                     artifacts_dir=tmp_path / "art", timeout_sec=timeout, **kw)


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(  # noqa: S603
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],  # noqa: S607
            capture_output=True, text=True, check=False).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_shell_metacharacters_are_literal(tmp_path: Path) -> None:
    arg = 'a;b&&c|d $HOME %PATH% "q"'
    res = _run(tmp_path, ("python", "-c", "import sys; print(sys.argv[1:])", arg))
    assert res.exit_code == 0
    assert "a;b&&c|d $HOME %PATH%" in res.output_tail
    assert res.signature == frozenset()


def test_exit_code_propagates(tmp_path: Path) -> None:
    bad = _run(tmp_path, ("python", "-c", "import sys; sys.exit(3)"))
    assert bad.exit_code == 3
    assert bad.signature and all(isinstance(s, str) and s for s in bad.signature)
    ok = _run(tmp_path, ("python", "-c", "pass"))
    assert ok.exit_code == 0 and ok.signature == frozenset()


def test_timeout_kills_tree(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid.txt"
    code = ("import os,time,pathlib;"
            f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
            "time.sleep(30)")
    start = time.monotonic()
    res = _run(tmp_path, ("python", "-c", code), timeout=1.0, name="sleeper")
    assert time.monotonic() - start < 10
    assert res.exit_code == TIMEOUT_EXIT_CODE == -9
    assert res.signature == frozenset({"timeout:sleeper"})
    if pid_file.exists():  # written once the child got going
        time.sleep(0.5)
        assert not _pid_alive(int(pid_file.read_text()))


def test_known_secret_is_masked(tmp_path: Path) -> None:
    secret = "fake-secret-value-123"
    res = _run(tmp_path, ("python", "-c", f"print({secret!r})"), known_secrets=[secret])
    assert secret not in res.output_tail
    assert "***" in res.output_tail


def test_pytest_failure_signature_and_junit(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "test_x.py").write_text("def test_fail():\n    assert 1 == 2\n", encoding="utf-8")
    res = run_check(("python", "-m", "pytest", "-q"), cwd=proj, env=_env(),
                    artifacts_dir=tmp_path / "art", timeout_sec=120)
    assert res.exit_code == 1
    assert res.name == "pytest"
    assert res.signature == frozenset({"test_x::test_fail"})
    xmls = list((tmp_path / "art").glob("junit-*.xml"))
    assert xmls and xmls[0].stat().st_size > 0


def test_ruff_unused_import_signature(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "mod.py").write_text("import os\n", encoding="utf-8")
    res = run_check(("ruff", "check", "mod.py"), cwd=proj, env=_env(),
                    artifacts_dir=tmp_path / "art", timeout_sec=120)
    assert res.exit_code == 1
    assert "mod.py:F401" in res.signature


def test_env_is_respected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KEEPLINK_PARENT_ONLY", "leak")
    code = ("import os;print('A=' + os.environ.get('MY_VAR','none'));"
            "print('B=' + os.environ.get('KEEPLINK_PARENT_ONLY','none'))")
    res = _run(tmp_path, ("python", "-c", code), env=_env(MY_VAR="hello"))
    assert "A=hello" in res.output_tail
    assert "B=none" in res.output_tail
