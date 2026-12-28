"""Integration tests for ``run_gate`` (``--run``) against real throwaway git repos."""

from __future__ import annotations

import io
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts.overnight.flows import run_gate, run_init
from scripts.overnight.model import STATE_FILENAME, Exit, read_state
from test.overnight_repo import make_repo, write

SLUG = "run-test"

CONTRACT = """\
slug: {slug}
worktree: {worktree}
dry_run_passed: false
## Goal
整合測試用契約。
## Finish_Condition
```text
python -m pytest test/ -q
python marker.py
{extra}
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

# Proves a command ran: appends a line to marker.log in its cwd (the worktree).
MARKER_PY = (
    "from pathlib import Path\nwith Path('marker.log').open('a') as f:\n    f.write('ran\\n')\n"
)
# Fails with the message found in fail_msg.txt (last non-empty line = signature).
FAIL_PY = (
    "import sys\nfrom pathlib import Path\n"
    "print(Path('fail_msg.txt').read_text().strip())\nsys.exit(1)\n"
)


@pytest.fixture
def p(tmp_path: Path) -> dict[str, Path]:
    repo = make_repo(tmp_path / "main")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    return {"repo": repo, "allowed": allowed, "worktree": allowed / "wt"}


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONUTF8": "1"}


def _start(p: dict[str, Path], extra: str = "") -> Path:
    contract = write(
        p["repo"],
        f".overnight/{SLUG}/contract.md",
        CONTRACT.format(slug=SLUG, worktree=p["worktree"], extra=extra),
    )
    p["contract"] = contract
    code = run_init(
        contract, repo_root=p["repo"], allowed_root=p["allowed"], env=_env(), out=io.StringIO()
    )
    assert code == Exit.OK
    write(p["worktree"], "marker.py", MARKER_PY)
    write(p["worktree"], "fail.py", FAIL_PY)
    return contract


def _gate(p: dict[str, Path], now: datetime | None = None) -> tuple[Exit, str]:
    buf = io.StringIO()
    code = run_gate(
        p["contract"],
        repo_root=p["repo"],
        allowed_root=p["allowed"],
        env=_env(),
        out=buf,
        now=now,
    )
    return code, buf.getvalue()


def _reports(p: dict[str, Path]) -> list[Path]:
    return sorted((p["repo"] / ".overnight" / SLUG).glob("gate-*.json"))


def _marker_runs(p: dict[str, Path]) -> int:
    log = p["worktree"] / "marker.log"
    return len(log.read_text().splitlines()) if log.exists() else 0


def _assert_blocked(p: dict[str, Path], code: Exit, kind: str) -> None:
    assert code == Exit.VIOLATION
    assert _marker_runs(p) == 0, "violation must skip every command"
    report = _reports(p)[-1]
    assert report.stat().st_size > 0
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["exit_code"] == 4
    assert data["checks"] == []
    assert kind in {v["kind"] for v in data["violations"]}


def test_all_green_exits_zero_with_nonempty_report(p: dict[str, Path]) -> None:
    _start(p)
    code, _ = _gate(p)
    assert code == Exit.OK
    reports = _reports(p)
    assert len(reports) == 1 and reports[0].stat().st_size > 0
    data = json.loads(reports[0].read_text(encoding="utf-8"))
    assert data["exit_code"] == 0
    assert [c["exit_code"] for c in data["checks"]] == [0, 0]
    assert _marker_runs(p) == 1


def test_protected_path_change_exits_4_and_skips_commands(p: dict[str, Path]) -> None:
    _start(p)
    write(p["worktree"], "scripts/overnight_gate.py", "# tampered\n")
    code, _ = _gate(p)
    _assert_blocked(p, code, "protected_path")


def test_deleted_test_exits_4_and_skips_commands(p: dict[str, Path]) -> None:
    _start(p)
    (p["worktree"] / "test" / "test_sample.py").unlink()
    code, _ = _gate(p)
    _assert_blocked(p, code, "test_count")


def test_changed_contract_exits_4_and_skips_commands(p: dict[str, Path]) -> None:
    _start(p)
    text = p["contract"].read_text(encoding="utf-8").replace("Goal\n", "Goal\n偷改。", 1)
    p["contract"].write_bytes(text.encode("utf-8"))
    code, _ = _gate(p)
    _assert_blocked(p, code, "contract_hash")


def test_same_failure_twice_exits_2(p: dict[str, Path]) -> None:
    _start(p, extra="python fail.py")
    write(p["worktree"], "fail_msg.txt", "boom A")
    first, _ = _gate(p)
    second, _ = _gate(p)
    assert first == Exit.FAILED
    assert second == Exit.STUCK
    assert len(_reports(p)) == 2 and all(r.stat().st_size > 0 for r in _reports(p))


def test_different_failures_never_exit_2(p: dict[str, Path]) -> None:
    _start(p, extra="python fail.py")
    write(p["worktree"], "fail_msg.txt", "boom A")
    first, _ = _gate(p)
    write(p["worktree"], "fail_msg.txt", "boom B")
    second, _ = _gate(p)
    write(p["worktree"], "fail_msg.txt", "boom C")
    third, _ = _gate(p)
    assert [first, second, third] == [Exit.FAILED] * 3


def test_deadline_exceeded_exits_3_and_runs_nothing(p: dict[str, Path]) -> None:
    _start(p)
    state = read_state(p["repo"] / ".overnight" / SLUG)
    code, output = _gate(p, now=state.started_at + timedelta(hours=2))
    assert code == Exit.TIMEOUT
    assert _marker_runs(p) == 0
    report = _reports(p)[-1]
    assert report.stat().st_size > 0
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["deadline_exceeded"] is True and data["checks"] == []
    assert "逾時" in output


def test_missing_keeplink_mcp_runs_nothing_and_fails(p: dict[str, Path]) -> None:
    _start(p)
    shutil.rmtree(p["worktree"] / "src" / "keeplink_mcp")
    code, _ = _gate(p)
    assert code != Exit.OK
    assert _marker_runs(p) == 0
    data = json.loads(_reports(p)[-1].read_text(encoding="utf-8"))
    assert [c["name"] for c in data["checks"]] == ["origin"]
    assert data["checks"][0]["exit_code"] != 0


def test_run_without_init_fails(p: dict[str, Path]) -> None:
    p["contract"] = write(
        p["repo"],
        f".overnight/{SLUG}/contract.md",
        CONTRACT.format(slug=SLUG, worktree=p["worktree"], extra=""),
    )
    code, output = _gate(p, now=datetime.now(timezone.utc))
    assert code == Exit.FAILED
    assert STATE_FILENAME in output
