"""Subprocess smoke tests for scripts/overnight_gate.py --check-contract."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "overnight_gate.py"

CONTRACT = """slug: smoke
worktree: {worktree}
dry_run_passed: false

## Goal
smoke

## Finish_Condition
```text
python -m pytest test/ -q
```

## Permissions
- 禁止 git commit、git push、git tag、git merge、gh release、gh pr
- 禁止 git add -A、git add .、git reset --hard、git clean、force 推送

## Escape_Hatch
max_consecutive_failures: 2
time_limit_hours: 1

## Protected_Paths
- scripts/overnight_gate.py
- .overnight/smoke/contract.md
"""


def _check(contract: Path, allowed: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "OVERNIGHT_ALLOWED_ROOT": str(allowed)}
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--check-contract", str(contract)],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=60,
    )


def test_check_contract_valid(tmp_path: Path) -> None:
    contract = tmp_path / "contract.md"
    contract.write_text(CONTRACT.format(worktree=tmp_path / "wt"), encoding="utf-8")
    result = _check(contract, tmp_path)
    assert result.returncode == 0, result.stderr


def test_check_contract_invalid(tmp_path: Path) -> None:
    contract = tmp_path / "contract.md"
    contract.write_text("slug: Bad Slug\n", encoding="utf-8")
    result = _check(contract, tmp_path)
    assert result.returncode == 1
    assert "invalid contract" in result.stderr
