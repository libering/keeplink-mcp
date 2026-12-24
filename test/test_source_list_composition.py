"""Example tests — 真實來源一致性、來源清單組成與失敗訊息（handoverbook 已退役）.

# Feature: version-consistency-gate

以 import ``scripts.check_version`` 的函式為受測對象（Req 9.6，不重複實作），
涵蓋三個面向：

1. **真實來源一致性（Req 9.2）**：``collect_sources(REPO_ROOT)`` 無擷取錯誤，
   且每個 VersionSource 的版本值皆等於權威 ``__version__``。
2. **來源清單組成（Req 1.1, 1.3）**：檢視集中維護的 ``SOURCE_SPECS``——
   恰 2 項 2-tuple，全為 Manual、零 Derived；首筆為權威來源
   ``src/keeplink_mcp/__init__.py``，非權威者為 ``README.md``。
   Derived 接線由 ``check_structure`` 於 commit 當下驗證。
3. **失敗訊息內容（Req 9.4）**：以合成的來源清單注入一處不一致，經
   ``check_consistency`` + ``render_report`` 後，報告含每個受檢來源名稱與其版本值。

Validates: Requirements 1.1, 1.3, 9.2, 9.4
"""

from __future__ import annotations

from keeplink_mcp import __version__
from scripts.check_version import (
    REPO_ROOT,
    SOURCE_SPECS,
    VersionSource,
    check_consistency,
    collect_sources,
    render_report,
)

# 權威來源顯示名（SOURCE_SPECS 首筆），集中為常數避免各斷言 drift。
_AUTHORITATIVE_NAME = "src/keeplink_mcp/__init__.py"
# 需人工維護（Manual）且非權威的來源。
_EXPECTED_NON_AUTHORITATIVE = {"README.md"}


class TestRealSourceConsistency:
    """真實來源一致性：collect_sources 所得全部 == __version__（Req 9.2）。"""

    def test_collect_sources_all_equal_authoritative(self) -> None:
        """每個蒐集到的 VersionSource 版本 SHALL 等於權威 __version__。

        Validates: Requirement 9.2
        """
        sources, extraction_error = collect_sources(REPO_ROOT)
        assert extraction_error is None, (
            f"來源擷取失敗（fail-fast）：{extraction_error}"
        )
        assert sources, "collect_sources 未回傳任何來源"
        for source in sources:
            assert source.version == __version__, (
                f"來源 '{source.name}' 版本 '{source.version}' "
                f"不等於權威 __version__ '{__version__}'"
            )


class TestSourceListComposition:
    """來源清單組成：恰 2 項 2-tuple，全為 Manual、首筆為權威（Req 1.1, 1.3）。"""

    def test_authoritative_source_is_init(self) -> None:
        """權威來源 SHALL 為 src/keeplink_mcp/__init__.py，且置於 SOURCE_SPECS 首位。

        Validates: Requirement 1.1
        """
        first_name, _extractor = SOURCE_SPECS[0]
        assert first_name == _AUTHORITATIVE_NAME, (
            f"SOURCE_SPECS 首筆為 '{first_name}'，應為權威來源 "
            f"'{_AUTHORITATIVE_NAME}'"
        )

    def test_manual_non_authoritative_sources(self) -> None:
        """非權威來源 SHALL 恰為 {README.md}（Req 1.3）。

        Validates: Requirement 1.3
        """
        non_authoritative = {
            name
            for name, _extractor in SOURCE_SPECS
            if name != _AUTHORITATIVE_NAME
        }
        assert len(non_authoritative) == 1, (
            f"非權威來源應為 1 個，實為 "
            f"{len(non_authoritative)}：{sorted(non_authoritative)}"
        )
        assert non_authoritative == _EXPECTED_NON_AUTHORITATIVE, (
            f"非權威來源為 {sorted(non_authoritative)}，"
            f"應為 {sorted(_EXPECTED_NON_AUTHORITATIVE)}"
        )

    def test_source_specs_partition_is_exhaustive(self) -> None:
        """權威 + 非權威 SHALL 恰好覆蓋全部納管來源（互斥且窮盡，共 2 項）。

        Validates: Requirements 1.1, 1.3
        """
        all_names = {name for name, _extractor in SOURCE_SPECS}
        partition = {_AUTHORITATIVE_NAME} | _EXPECTED_NON_AUTHORITATIVE
        assert all_names == partition, (
            f"SOURCE_SPECS 來源集 {sorted(all_names)} 與預期分類 "
            f"{sorted(partition)} 不一致"
        )
        assert len(SOURCE_SPECS) == 2, (
            f"SOURCE_SPECS 應恰 2 項，實為 {len(SOURCE_SPECS)}"
        )


class TestFailureMessageContent:
    """失敗訊息內容：報告含每個不一致來源與其版本值（Req 9.4）。"""

    def test_report_lists_every_source_and_version(self) -> None:
        """檢查失敗時 Version_Report SHALL 含每個受檢來源名稱與其版本值。

        以合成來源清單注入一處不一致，經 check_consistency + render_report。

        Validates: Requirement 9.4
        """
        authoritative = "1.2.0"
        sources = [
            VersionSource(name="src/keeplink_mcp/__init__.py", version="1.2.0"),
            VersionSource(name="README.md", version="9.9.9"),
        ]

        result = check_consistency(authoritative, sources, [])
        assert not result.ok, "注入不一致後 check_consistency.ok 應為 False"
        assert result.mismatches == {"README.md": "9.9.9"}, (
            f"mismatches 應恰含不一致來源，實為 {result.mismatches}"
        )

        report = render_report(result)
        for source in sources:
            assert source.name in report, (
                f"報告缺少來源名稱 '{source.name}'：\n{report}"
            )
            assert source.version in report, (
                f"報告缺少版本值 '{source.version}'：\n{report}"
            )
