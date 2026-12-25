# Requirements Document

## Introduction

`config.py` 已定義 `ia_access_key` 與 `ia_secret_key`(環境變數 `KEEPLINK_IA_ACCESS_KEY`、`KEEPLINK_IA_SECRET_KEY`),但 `src/` 內沒有任何程式使用它們。目前 `archiver.py` 的 `_call_spn2` 透過 waybackpy 3.0.6 的 `WaybackMachineSaveAPI` 以匿名 `GET https://web.archive.org/save/<url>` 存檔,請求標頭只有 User-Agent,無法帶驗證。

本功能新增 `spn2_client` 模組,在兩把金鑰都已設定時,改以 Save Page Now 2(SPN2)的 `POST https://web.archive.org/save` 送出請求,帶 `Authorization: LOW <access>:<secret>` 標頭,輪詢 `GET /save/status/<job_id>` 直到完成,並回傳快照網址。未設定金鑰時保留 waybackpy 後備路徑。

### Scope

- 納入:金鑰驗證的存檔請求、輪詢、`Spn2Error` 與可重試分類、`spn2_timeout_sec` 設定、金鑰不外洩保證、文件同步。
- 排除:升級 mcp 2.x、變更 MCP 工具對外介面與回應欄位、變更引用格式、新增第三方依賴、移除 waybackpy、資料庫 `job_id` 欄位、把 429 回應標頭寫入 `error_message`、`_call_spn2` 更名、版本號變更。

### Known Limitations

- SPN2 文件為 2022-04-05 的草稿(經 gist 轉載),欄位與限制可能已變更;實作前需再核對,實作後以真實金鑰手動驗證。
- 一次匿名 POST 探測得到 nginx 的 HTTP 429(無 Retry-After),無法分辨是 IP 節流或匿名 POST 不被接受;本功能不保證解決匿名 429。
- 輪詢期間佔用 Worker 並行槽(預設並行 1),逾時預設 120 秒。
- 2026-12-24 實測(非 VPN 網路):匿名 `POST /save` 回 HTTP 401(`You need to be logged in to use Save Page Now.`);帶金鑰的 POST 回 HTTP 200 加上 `status: error`(`error:too-many-daily-captures`),因此 POST 階段也必須解析 `status: error`(需求 4.10)。機房/VPN 網路出口(`x-nid: Datacamp Limited`)不論有無金鑰都在 nginx 邊緣層被回 429。

## Glossary

- **Spn2_Client**: 新模組 `src/keeplink_mcp/worker/spn2_client.py`,負責 POST `/save`、輪詢 `/save/status/<job_id>` 與組出快照網址。
- **Archiver**: `src/keeplink_mcp/worker/archiver.py` 的 `BackgroundWorker`,其 `_call_spn2` 為本功能的接點。
- **Config**: `src/keeplink_mcp/config.py` 的不可變設定物件。
- **Error_Classifier**: `src/keeplink_mcp/worker/error_classifier.py` 的 `classify_error`,決定錯誤為可重試或不可重試。
- **Spn2Error**: 定義於 Spn2_Client 的例外,攜帶 `status_ext` 字串與 `retryable` 屬性。
- **IA_Keys**: `ia_access_key` 與 `ia_secret_key` 兩把金鑰。
- **Auth_Header**: 值為 `LOW <access>:<secret>` 的 `Authorization` 請求標頭。
- **Anonymous_Path**: 以 waybackpy `WaybackMachineSaveAPI` 存檔、不帶驗證的路徑。
- **Authenticated_Path**: 經由 Spn2_Client 帶 Auth_Header 存檔的路徑。
- **Snapshot_URL**: 格式為 `https://web.archive.org/web/<timestamp>/<original_url>` 的快照網址。
- **Retryable_Status_Ext**: 可重試的 `status_ext` 集合:`error:too-many-requests`、`error:cannot-fetch`、`error:gateway-timeout`、`error:service-unavailable`、`error:read-timeout`、`error:browsing-timeout`、`error:internal-server-error`、`error:proxy-error`。
- **spn2_timeout_sec**: Config 欄位,Authenticated_Path 單次呼叫的輪詢總時限(秒),環境變數 `KEEPLINK_SPN2_TIMEOUT`,預設 120。

## Requirements

### Requirement 1: 路徑選擇

**User Story:** As a KeepLink 使用者, I want 設定金鑰後存檔請求自動改走驗證路徑, so that 我能使用登入帳號的 SPN2 額度。

#### Acceptance Criteria

1. WHEN Archiver 處理任務且 `ia_access_key` 與 `ia_secret_key` 皆為非空字串, THE Archiver SHALL 透過 Spn2_Client 的 `save_with_keys` 取得 Snapshot_URL。
2. WHEN Archiver 處理任務且 `ia_access_key` 或 `ia_secret_key` 為 `None` 或空字串, THE Archiver SHALL 透過 waybackpy 的 `WaybackMachineSaveAPI` 取得 Snapshot_URL。
3. WHEN Archiver 初始化且僅有一把金鑰為非空字串, THE Archiver SHALL 記錄一則警告,內容指出缺少的環境變數名稱。
4. WHEN Archiver 初始化且僅有一把金鑰為非空字串, THE Archiver SHALL 繼續啟動並對所有任務使用 Anonymous_Path。
5. THE Archiver SHALL 在每次 Archiver 初始化時最多記錄一次金鑰缺漏警告。

### Requirement 2: 驗證式存檔請求

**User Story:** As a KeepLink 使用者, I want 存檔請求帶上我的 IA 金鑰, so that 請求以我的帳號身分送出。

#### Acceptance Criteria

1. WHEN `save_with_keys` 被呼叫, THE Spn2_Client SHALL 向 `https://web.archive.org/save` 發送 HTTP POST,表單欄位 `url` 為待存檔網址。
2. WHEN `save_with_keys` 發送請求, THE Spn2_Client SHALL 設定標頭 `Authorization` 為 `LOW <access>:<secret>`,並設定 `Accept` 為 `application/json`。
3. WHEN Spn2_Client 收到 2xx 回應且 JSON 含非空 `job_id`, THE Spn2_Client SHALL 向 `https://web.archive.org/save/status/<job_id>` 發送 HTTP GET,並使用相同的 Auth_Header 與 `Accept` 標頭。
4. WHILE 狀態回應的 `status` 為 `pending`, THE Spn2_Client SHALL 以模組內固定的輪詢間隔重複查詢狀態。
5. WHEN 狀態回應的 `status` 為 `success`, THE Spn2_Client SHALL 回傳 `https://web.archive.org/web/<timestamp>/<original_url>`,其中 `timestamp` 與 `original_url` 取自狀態回應。
6. WHEN Anonymous_Path 發送請求, THE Archiver SHALL 保持現有 waybackpy 行為,請求不帶 `Authorization` 標頭。

### Requirement 3: 逾時與設定

**User Story:** As a 維運者, I want 輪詢有可設定的總時限, so that 長時間 pending 的 job 不會無限佔用 Worker。

#### Acceptance Criteria

1. THE Config SHALL 提供 `spn2_timeout_sec` 欄位,預設值為 120.0 秒,可由環境變數 `KEEPLINK_SPN2_TIMEOUT` 覆寫。
2. WHEN 輪詢累計時間超過 `timeout_sec` 且狀態仍為 `pending`, THE Spn2_Client SHALL 拋出 `TimeoutError`。
3. WHEN Archiver 因 `TimeoutError` 處理失敗, THE Archiver SHALL 將任務排入重試,下次重試重新送出 POST 請求,不續用舊 `job_id`。
4. THE Spn2_Client SHALL 將輪詢間隔定義為模組內常數,不提供設定介面。

### Requirement 4: 錯誤處理與分類

**User Story:** As a 維運者, I want 驗證路徑的錯誤沿用現有的重試規則, so that 暫時性失敗會退避重試而永久性失敗會快速結束。

#### Acceptance Criteria

1. IF SPN2 回應 HTTP 非 2xx 狀態碼, THEN THE Spn2_Client SHALL 拋出 `httpx.HTTPStatusError`。
2. WHEN `httpx.HTTPStatusError` 的狀態碼為 429、500、502、503 或 504, THE Error_Classifier SHALL 將其分類為可重試。
3. WHEN `httpx.HTTPStatusError` 的狀態碼為 401 或 403, THE Error_Classifier SHALL 將其分類為不可重試。
4. IF POST 回應為 2xx 但 JSON 缺少非空 `job_id`, THEN THE Spn2_Client SHALL 拋出不可重試的 `Spn2Error`,訊息包含回應的 `message` 欄位。
5. IF 狀態回應的 `status` 為 `error`, THEN THE Spn2_Client SHALL 拋出 `Spn2Error`,其 `status_ext` 取自回應。
6. WHEN `Spn2Error.status_ext` 屬於 Retryable_Status_Ext, THE Error_Classifier SHALL 將其分類為可重試。
7. WHEN `Spn2Error.status_ext` 不屬於 Retryable_Status_Ext, THE Error_Classifier SHALL 將其分類為不可重試。
8. THE Error_Classifier SHALL 對本功能之前已支援的所有狀態碼與例外類型維持原有分類結果。
9. IF 狀態回應的 `status` 不是 `pending`、`success` 或 `error`, THEN THE Spn2_Client SHALL 拋出不可重試的 `Spn2Error`。
10. IF POST `/save` 回應為 2xx 且 JSON 的 `status` 為 `error`, THEN THE Spn2_Client SHALL 拋出 `Spn2Error`,其 `status_ext` 取自回應,且不發出任何狀態查詢。

### Requirement 5: 金鑰安全

**User Story:** As a 使用者, I want 金鑰只出現在請求標頭, so that 日誌與資料庫不會洩漏我的帳號憑證。

#### Acceptance Criteria

1. THE Spn2_Client SHALL 僅在 HTTP 請求標頭中使用 `access_key` 與 `secret_key`。
2. THE Spn2_Client SHALL 使回傳值與所有拋出的例外訊息不包含 `access_key` 或 `secret_key` 字串。
3. THE Archiver SHALL 使日誌紀錄(含警告)與任務的 `error_message` 不包含 `access_key` 或 `secret_key` 字串。
4. IF 遠端回應內容包含 `access_key` 或 `secret_key` 字串, THEN THE Spn2_Client SHALL 在例外訊息中將該字串取代為 `***`。

### Requirement 6: 相容性

**User Story:** As a 維護者, I want 變更不影響既有介面, so that 現有客戶端與測試維持可用。

#### Acceptance Criteria

1. THE Archiver SHALL 維持 `_call_spn2(url) -> str` 的簽名與回傳語意。
2. THE Spn2_Client SHALL 使用專案既有的 `httpx` 套件發送請求,不新增第三方依賴。
3. THE Archiver SHALL 維持 MCP 工具的對外介面、回應欄位與引用格式不變。

### Requirement 7: 驗收與文件

**User Story:** As a 維護者, I want 明確的驗收證據與文件, so that 變更可被獨立驗證與交接。

#### Acceptance Criteria

1. THE 測試套件 SHALL 以 respx 攔截 HTTP,並斷言有金鑰時請求標頭 `Authorization` 恰為 `LOW <access>:<secret>`、無金鑰時請求不含 `Authorization`。
2. THE 測試套件 SHALL 包含屬性測試,驗證任意金鑰與 URL 下金鑰字串不出現在任何輸出。
3. THE 測試套件 SHALL 包含屬性測試,驗證只設定一把金鑰時永遠走 Anonymous_Path。
4. WHEN 使用者以自己的真實金鑰手動執行一次存檔, THE 系統 SHALL 使任務進入 `success` 並取得 `result_url`;金鑰僅存在於環境變數。
5. THE 文件 SHALL 在 `docs/architecture-and-adr.md`(原 `docs/handoverbook.md`,已於 PR #20 退役併入)的環境變數表與安全不變式記載 `KEEPLINK_SPN2_TIMEOUT` 與金鑰用途,且不更動任何版本標記。
