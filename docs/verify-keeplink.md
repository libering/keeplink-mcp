# KeepLink 本機驗證迴路（Agent 的手與眼）

目的：讓 Agent 自己啟動真實服務、驅動 API、留下實物證據，不靠人肉轉述。
來源與取捨見 [research/prompt-clinic-vs-global-rules.md](./research/prompt-clinic-vs-global-rules.md)。

## 一行指令

```powershell
.\.venv\Scripts\python.exe scripts/verify_local.py
```

exit code：`0` 全過；`1` 有檢查失敗或服務沒起來；`2` Doctor 判定環境不適合（未在 venv、缺套件）。

## 五段

| 段 | 做法（`scripts/verify_local.py`） |
|---|---|
| Doctor | 檢查 `keeplink_mcp`、`uvicorn` 可 import，且在 virtualenv 內（GOTCHAS 6）。 |
| Launch | `python -m keeplink_mcp.main`，隔離的暫存 DB／log，空閒埠；移除所有 `KEEPLINK_*` 環境變數（含 IA 金鑰），`KEEPLINK_POLL_INTERVAL=3600`，worker 不會碰網路。輪詢 `/api/health` 到 200。 |
| Drive | `POST /api/archive`（201、pending）→ 同網址去重 → `GET /api/status/{id}` → 非法網址 422 → `POST /api/cite` → `/api/health` 的 `queue_depth >= 1`。 |
| Evidence | 寫 `.verify-evidence/verify-<UTC>.json`（已列入 `.gitignore`，只供本機稽核）；檔案為 0 byte 視為失敗。 |
| Cleanup | 只殺自己啟動的行程樹（Windows 用 `taskkill /T`，因 venv `python.exe` 是啟動器），只刪自己的暫存目錄。 |

## 邊界

- 不連真實 Internet Archive。真實存檔需住宅網路與 IA 金鑰（GOTCHAS 7–9），屬人工檢查。
- 證據檔不可含憑證；腳本不讀也不寫任何金鑰。
- 完成任何改動前，除 `pytest` 與 `ruff` 外，附上這支腳本的輸出與證據檔大小（Dual-Evidence）。
