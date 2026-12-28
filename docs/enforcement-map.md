# 規則 ↔ 強制手段對照表

原則：重複發生（>= 2 次）的錯誤，優先變成程式、型別、lint 或測試；文件最後才寫。
每條檢查都要證明能在真實的過去錯誤上失敗。新增一條就補一列。

| 重複錯誤 | 證據（commit） | 強制手段 | 證明能抓到真錯誤 |
|---|---|---|---|
| src 用了 Python 3.11+ API，但專案支援 3.10；本機 `.venv` 是 3.13，CI 才發現 | `4890279`（`asyncio.timeout`）、`b4d1e55`（3.10 相容修補） | `test/test_py310_compat.py`（AST 掃 `src/`） | 對 `4890279^` 的 `health.py` 執行偵測函式，回報 `line 160: asyncio.timeout` |
| 夜間無人執行時 agent 改動閘門、刪測試或改契約（預防性；規格 `.kiro/specs/overnight-contract/`，尚無過去 commit） | 規格 Req 5 | `scripts/overnight_gate.py --run`（契約雜湊、受保護路徑、測試數，違規回 exit 4）；`--audit` 隔天唯讀複查 | `test/test_overnight_run.py`：改閘門、刪測試、改契約各回 4；`test/test_overnight_audit.py`：commit、新 tag、移動分支標為違規 |
| 夜間重複同一失敗、超時仍繼續（預防性） | 規格 Req 8、9 | `--run` 連續相同失敗簽章回 2、逾時回 3 且不跑命令 | `test/test_overnight_run.py`：兩次相同失敗回 2、不同失敗不回 2、逾時回 3 |
| 閘門套件引入第三方依賴或 3.11+ API、檔案過長（預防性） | 規格 Req 3.6 | `test/test_overnight_structure.py`（AST 掃 `scripts/overnight*`）；`test/test_py310_compat.py`（已含 `scripts/`） | 對應測試在違規輸入上失敗 |

## 已評估、尚未固化（只發生 1 次，或無法在本機測）

| 項目 | 原因 |
|---|---|
| CI 的 `pip-audit` 反覆調整（`fe2b33f`、`ac9fe8f`、`d912f31`、`f477e15`） | 屬 CI 設定與外部漏洞資料庫，本機無法以測試重現 |
| GOTCHAS 的 in-memory aiosqlite 並行測試不穩 | 只記錄 1 次；若再發生，改成測試 fixture 預設 `worker_concurrency=1` |
| GOTCHAS 的 `httpx.AsyncClient` 建構慢 | 只記錄 1 次；若再發生，改成共用 client fixture |
| 版本號漂移、tag 移動 | 已由 `scripts/check_version.py` 強制 |
