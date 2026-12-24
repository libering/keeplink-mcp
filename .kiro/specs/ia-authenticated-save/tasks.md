# Implementation Plan: ia-authenticated-save

## Overview

先在新模組 `src/keeplink_mcp/worker/spn2_client.py` 定義介面與常數,再實作 `save_with_keys`,接著只對 `config.py` 與 `archiver.py` 做最小接線,並在 `error_classifier.py` 加入 `Spn2Error` 的辨識分支。測試放在新檔,不修改既有測試。最後同步文件並執行品質閘門。本計畫不 bump 版本、不新增依賴、不實作 mcp 2.x 升級。實作前需再核對現行 SPN2 文件(2022 年草稿可能已過時)。

## Tasks

- [x] 1. 定義 spn2_client 介面與常數
  - [x] 1.1 建立 spn2_client.py 的型別、常數與函式簽名
    - 新建 `src/keeplink_mcp/worker/spn2_client.py`,加入 `SPN2_SAVE_URL`、`SPN2_STATUS_URL`、`SNAPSHOT_URL_TEMPLATE`、`_POLL_INTERVAL_SEC`、`_REQUEST_TIMEOUT_SEC`、`RETRYABLE_STATUS_EXT`
    - 定義 `Spn2Error(status_ext, message)` 與 `retryable` 屬性(依 `RETRYABLE_STATUS_EXT` 判斷)
    - 宣告 `save_with_keys`、`_auth_headers`、`_redact`、`_submit`、`_poll`、`_build_snapshot_url` 的簽名與 docstring;不得匯入 `error_classifier` 或 `archiver`
    - 實作前先再查現行 SPN2 文件,核對端點、標頭、狀態字串;若與 design.md 不符,先回報再繼續
    - _Requirements: 2.1, 3.4, 4.5, 4.6, 6.2_

- [x] 2. 實作 spn2_client
  - [x] 2.1 實作 save_with_keys 與輔助函式
    - `_auth_headers` 回傳 `Accept: application/json` 與 `Authorization: LOW <access>:<secret>`
    - `_submit`:POST `/save` 表單 `url`,`raise_for_status()`,取 `job_id`;缺 `job_id` 拋不可重試 `Spn2Error("invalid-response", ...)` 並附遠端 `message`
    - `_poll`:以 `asyncio` 事件迴圈時鐘計算總時限,`pending` 時 `asyncio.sleep(_POLL_INTERVAL_SEC)`(於呼叫時讀取模組常數),`error` 拋 `Spn2Error(status_ext, message)`,未知 `status` 或 success 缺欄位拋 `Spn2Error("invalid-response", ...)`,逾時拋 `TimeoutError`
    - 所有 `Spn2Error` 訊息先經 `_redact` 遮蔽 `access_key` 與 `secret_key`
    - `client is None` 時自建 `httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SEC)` 並在結束時關閉;每個函式 ≤ 50 行,檔案 ≤ 500 行
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 3.2, 3.4, 4.1, 4.4, 4.5, 4.9, 5.1, 5.2, 5.4, 6.2_

- [x] 3. Config 與 Archiver 接線
  - [x] 3.1 在 config.py 新增 spn2_timeout_sec
    - 新增 `spn2_timeout_sec: float = float(os.getenv("KEEPLINK_SPN2_TIMEOUT", "120.0"))`,放在 Internet Archive 區塊,加註解說明用途
    - 不新增任何金鑰預設值,不修改既有欄位
    - _Requirements: 3.1_

  - [x] 3.2 在 archiver.py 接線路徑選擇
    - 新增 `_resolve_auth_mode`(兩把金鑰皆非空 → True;只缺一把 → 記一次警告,僅含缺少的環境變數名稱,回傳 False;兩把都缺 → False 且不警告),於 `__init__` 呼叫並存入 `self._use_authenticated`
    - 將原 `_call_spn2` 的 waybackpy 內容原樣搬到 `_call_waybackpy`;`_call_spn2(url) -> str` 依 `self._use_authenticated` 分派到 `save_with_keys(..., timeout_sec=self._config.spn2_timeout_sec)` 或 `_call_waybackpy`
    - 不更名 `_call_spn2`,不改 `_handle_error`、`_extract_status_code` 與其他方法
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 3.3, 5.3, 6.1, 6.3_

- [x] 4. 錯誤分類接點
  - [x] 4.1 讓 classify_error 辨識 Spn2Error
    - 在 `error_classifier.py` 匯入 `Spn2Error`,於 `status_code` 分支之後、`_RETRYABLE_EXCEPTION_TYPES` 判斷之前加入 `isinstance(exception, Spn2Error)` 分支,依 `exception.retryable` 回傳分類
    - 不改動既有常數與分支順序;不修改 `test/test_error_classifier.py`
    - _Requirements: 4.6, 4.7, 4.8_

- [x] 5. 撰寫測試
  - [x] 5.1 撰寫 spn2_client 的 example 測試
    - 新建 `test/test_spn2_client.py`,檔頭標記 `# Feature: ia-authenticated-save`;以 respx 攔截,以 monkeypatch 縮短 `_POLL_INTERVAL_SEC`
    - 涵蓋:標頭恰為 `LOW <access>:<secret>`(POST 與 GET)、pending 數次後 success、缺 `job_id`(不可重試且訊息含遠端 `message`)、`status == "error"` 的 `Spn2Error.status_ext`、持續 pending 拋 `TimeoutError`、`save_with_keys` 簽名無輪詢間隔參數
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 3.2, 3.4, 4.4, 4.5, 7.1_

  - [x] 5.2 撰寫 Property 1、2、5 的 property test
    - 新建 `test/test_spn2_client_properties.py`;`@settings(max_examples=100)`;註解標記 `# Feature: ia-authenticated-save, Property N: ...`
    - **Property 1: 請求標頭與表單內容**
    - **Property 2: 快照網址組成**
    - **Property 5: 未知狀態快速失敗**
    - **Validates: Requirements 2.1, 2.2, 2.3, 2.5, 4.9, 7.1**
    - _Requirements: 2.1, 2.2, 2.3, 2.5, 4.9, 7.1_

  - [x] 5.3 撰寫 Property 4、6 的 property test 與分類 example 測試
    - 在 `test/test_spn2_client_properties.py` 加入 Property 4 與 Property 6,`@settings(max_examples=100)`,註解標記 `Feature: ia-authenticated-save, Property N: ...`
    - 在 `test/test_spn2_client.py` 加入分類 example:清單內 8 個 `status_ext` 各一例為可重試,另取 `error:invalid-url` 等為不可重試;429/503 可重試,401/403 不可重試
    - 確認既有 `test/test_error_classifier.py` 未修改且全綠
    - **Property 4: status_ext 可重試性**
    - **Property 6: HTTP 錯誤分類**
    - **Validates: Requirements 4.1, 4.2, 4.3, 4.5, 4.6, 4.7, 4.8**
    - _Requirements: 4.1, 4.2, 4.3, 4.5, 4.6, 4.7, 4.8_

  - [x] 5.4 撰寫 Archiver 的 Property 3、7 property test
    - 新建 `test/test_spn2_archiver_properties.py`;`@settings(max_examples=100)`;註解標記 `# Feature: ia-authenticated-save, Property N: ...`
    - Property 3:金鑰組合取自 `{None, "", 非空}`;只替換 `waybackpy.WaybackMachineSaveAPI` 與 `save_with_keys` 的呼叫邊界以斷言誰被呼叫,不替換 `_call_spn2` 的分派邏輯
    - Property 7:金鑰產生器產生長度 ≥ 8、帶固定前綴的英數字串,避免與日誌固定文字碰撞;涵蓋成功、HTTP 錯誤、缺 `job_id`、`status == "error"`、遠端 `message` 含金鑰;收集回傳值、例外字串、`caplog` 與 `error_message`
    - **Property 3: 路徑選擇**
    - **Property 7: 金鑰不外洩**
    - **Validates: Requirements 1.1, 1.2, 1.4, 5.1, 5.2, 5.3, 5.4, 7.2, 7.3**
    - _Requirements: 1.1, 1.2, 1.4, 5.1, 5.2, 5.3, 5.4, 7.2, 7.3_

  - [x] 5.5 撰寫 Archiver 整合測試
    - 新建 `test/test_spn2_archiver_integration.py`,沿用 `test/test_worker.py` 的 DB 與 session fixture 風格
    - 涵蓋:有金鑰時任務經 respx 模擬的 POST+GET 進入 success 並寫入 `result_url`;持續 pending 逾時後任務回 pending 且下次處理再次 POST(不續用舊 `job_id`);HTTP 401 任務進入 failed;只設一把金鑰時初始化記恰好一則警告、內容含缺少的環境變數名稱、不含金鑰值,且處理多個任務不再重複警告
    - _Requirements: 1.3, 1.5, 3.3, 4.3, 5.3, 7.1_

  - [x] 5.6 撰寫 Config 的 example 測試
    - 新建 `test/test_spn2_config.py`:預設 `spn2_timeout_sec == 120.0`;以子行程或 `importlib.reload` 驗證 `KEEPLINK_SPN2_TIMEOUT` 覆寫(測後還原模組狀態,避免影響其他測試)
    - _Requirements: 3.1_

- [x] 6. 檢查點 - 確認測試通過
  - 執行 `pytest test/ -q`,確認既有測試與新測試皆通過。有疑問時詢問使用者。

- [x] 7. 更新文件
  - [x] 7.1 更新 docs/handoverbook.md(該檔已於 PR #20 退役,內容併入 docs/architecture-and-adr.md 第 3 節;2026-12-24 另補實測觀察)
    - 在環境變數表(`KEEPLINK_IA_SECRET_KEY` 附近,約第 233 行)新增 `KEEPLINK_SPN2_TIMEOUT | 120.0 | 驗證式存檔輪詢總時限(秒)`,並把兩個金鑰列的說明改為「兩把皆設定時,存檔請求帶 `Authorization: LOW` 標頭走 SPN2」
    - 在第 9 節「安全性摘要」表新增一列:IA 金鑰僅存於環境變數與請求標頭,不寫入日誌、`error_message`、例外或回傳值;只設一把金鑰時退回匿名路徑並警告
    - 只改這兩處,不更動版本標記與其他段落;寫入後讀回檔案確認繁體中文無亂碼
    - _Requirements: 7.5_

  - [x] 7.2 同步 README 與 testing-manual 的環境變數說明
    - `README.md`(約第 288 行)新增 `KEEPLINK_SPN2_TIMEOUT` 列並更新金鑰說明;`docs/testing-manual.md`(約第 340 行)有同表,一併新增
    - 不更動版本標記(含徽章與版本字串);寫入後讀回確認無亂碼
    - _Requirements: 7.5_

- [x] 8. 最終驗證
  - [x] 8.1 執行品質閘門
    - 執行 `ruff check src/ test/`、`pytest test/ -q`、`python scripts/check_version.py`,三者皆須通過
    - 執行 `git diff --stat` 與 `git diff -- pyproject.toml`,確認無版本號與依賴變更;確認 `git diff` 不含任何真實金鑰
    - 提醒使用者:以自己的真實金鑰手動跑一次存檔,確認任務進入 success 並取得 `result_url`(金鑰只放環境變數,不寫入任何提交檔案或對話);此項不屬於自動化任務
    - _Requirements: 6.2, 7.4_

## Notes

- 所有測試任務皆為必做。
- 每個 property 測試註解需含 `Feature: ia-authenticated-save, Property N: ...`,hypothesis 至少 100 迭代。
- 測試以 respx 攔截 HTTP,不得以 Mock 取代 `save_with_keys`、`_call_spn2` 分派或 `classify_error` 的被測邏輯。
- 本功能不保證解決匿名 429;驗收以真實金鑰手動驗證為準。

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["2.1", "3.1"] },
    { "id": 2, "tasks": ["3.2", "4.1", "5.1", "5.6"] },
    { "id": 3, "tasks": ["5.2", "5.4", "5.5"] },
    { "id": 4, "tasks": ["5.3", "7.1", "7.2"] },
    { "id": 5, "tasks": ["8.1"] }
  ]
}
```
