"""Unit / edge case tests for 擷取層（extraction layer）of check_version.py.

對 repo 內真實的 `src/keeplink_mcp/__init__.py` 與 `README.md` 斷言擷取成功，
且回傳值符合 Semver_Format、與權威 `__version__` 一致（handoverbook 已退役）。
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

from keeplink_mcp import __version__

# repo 根目錄：本檔位於 <repo>/test/，上溯一層即 repo 根（跨平台以 pathlib 解析）。
_REPO_ROOT = Path(__file__).resolve().parent.parent

# Semver_Format：與 check_version.py 常數一致，供 example 斷言擷取值格式合法。
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _load_check_version() -> ModuleType:
    """Load scripts/check_version.py as a module (scripts 尚未註冊為 package).

    以 importlib 直接依檔案路徑載入，避免對 sys.path 佈局做假設。

    Returns:
        已載入的 check_version 模組。
    """
    module_path = _REPO_ROOT / "scripts" / "check_version.py"
    spec = importlib.util.spec_from_file_location("check_version", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"無法從 {module_path} 建立 module spec")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestExtractRealSources:
    """example：對真實來源檔斷言擷取成功且與權威版本一致（Req 5.2）。"""

    def test_extract_init_version_matches_authoritative(self) -> None:
        """extract_init_version 對真實 __init__.py 擷取到權威版本。"""
        check_version = _load_check_version()
        version = check_version.extract_init_version(_REPO_ROOT)
        assert _SEMVER_RE.match(version), f"擷取值 '{version}' 不符 Semver_Format"
        assert version == __version__, (
            f"__init__.py 擷取版本 '{version}' 不等於權威 '{__version__}'"
        )

    def test_extract_readme_version_matches_authoritative(self) -> None:
        """extract_readme_version 對真實 README.md 擷取成功且與權威一致。"""
        check_version = _load_check_version()
        version = check_version.extract_readme_version(_REPO_ROOT)
        assert _SEMVER_RE.match(version), f"擷取值 '{version}' 不符 Semver_Format"
        assert version == __version__, (
            f"README.md 擷取版本 '{version}' 不等於權威 '{__version__}'"
        )
