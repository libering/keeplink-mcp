# 規則 ↔ 強制手段對照表

原則：重複發生（>= 2 次）的錯誤，優先變成程式、型別、lint 或測試；文件最後才寫。
每條檢查都要證明能在真實的過去錯誤上失敗。新增一條就補一列。

| 重複錯誤 | 證據（commit） | 強制手段 | 證明能抓到真錯誤 |
|---|---|---|---|
| src 用了 Python 3.11+ API，但專案支援 3.10；本機 `.venv` 是 3.13，CI 才發現 | `4890279`（`asyncio.timeout`）、`b4d1e55`（3.10 相容修補） | `test/test_py310_compat.py`（AST 掃 `src/`） | 對 `4890279^` 的 `health.py` 執行偵測函式，回報 `line 160: asyncio.timeout` |

## 已評估、尚未固化（只發生 1 次，或無法在本機測）

| 項目 | 原因 |
|---|---|
| CI 的 `pip-audit` 反覆調整（`fe2b33f`、`ac9fe8f`、`d912f31`、`f477e15`） | 屬 CI 設定與外部漏洞資料庫，本機無法以測試重現 |
| GOTCHAS 的 in-memory aiosqlite 並行測試不穩 | 只記錄 1 次；若再發生，改成測試 fixture 預設 `worker_concurrency=1` |
| GOTCHAS 的 `httpx.AsyncClient` 建構慢 | 只記錄 1 次；若再發生，改成共用 client fixture |
| 版本號漂移、tag 移動 | 已由 `scripts/check_version.py` 強制 |
