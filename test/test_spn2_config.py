# Feature: ia-authenticated-save
"""Config.spn2_timeout_sec 預設值與環境變數覆寫(子行程隔離,不動全域模組狀態)。

Validates: Requirements 3.1
"""

import os
import subprocess
import sys

_ENV_KEY = "KEEPLINK_SPN2_TIMEOUT"
_CODE = "from keeplink_mcp.config import Config; print(Config().spn2_timeout_sec)"


def _run_config(override: str | None) -> str:
    env = os.environ.copy()
    env.pop(_ENV_KEY, None)
    if override is not None:
        env[_ENV_KEY] = override
    result = subprocess.run(
        [sys.executable, "-c", _CODE],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_spn2_timeout_default() -> None:
    assert _run_config(None) == "120.0"


def test_spn2_timeout_env_override() -> None:
    assert _run_config("45.5") == "45.5"
