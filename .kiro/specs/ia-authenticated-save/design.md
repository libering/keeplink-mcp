# Design Document

## Overview

目前 `BackgroundWorker._call_spn2` 只走 waybackpy 3.0.6 的 `WaybackMachineSaveAPI`,該類別以 `requests` 對 `https://web.archive.org/save/<url>` 發送匿名 GET,標頭只有 User-Agent。`Config` 內的 `ia_access_key`、`ia_secret_key` 從未被使用。

本設計新增模組 `src/keeplink_mcp/worker/spn2_client.py`,實作帶 `Authorization: LOW <access>:<secret>` 的 SPN2 流程(POST `/save` → 輪詢 `/save/status/<job_id>` → 組快照網址)。`archiver.py` 與 `config.py` 只做最小接線;`error_classifier.py` 新增一個判斷分支以辨識 `Spn2Error`。waybackpy 保留為無金鑰時的後備路徑。

設計決定摘要:

- 兩把金鑰皆為非空字串才走 Authenticated_Path;其餘一律走 Anonymous_Path。
- 輪詢在單次 `_call_spn2` 內完成,不新增資料庫欄位,不續用舊 job。
- 錯誤沿用 `classify_error`:HTTP 錯誤走狀態碼規則,SPN2 層錯誤由 `Spn2Error.retryable` 決定。
- 金鑰只存在於請求標頭;所有輸出面(回傳值、例外、日誌、`error_message`)不含金鑰。

### Known Limitations

- SPN2 文件為 2022-04-05 的草稿(經 gist 轉載),欄位、狀態字串與並行上限可能已變;實作前核對現行文件,實作後以真實金鑰手動驗證。
- 一次匿名 POST 探測得到 nginx 的 HTTP 429(無 Retry-After),表示請求在邊緣層被擋。無金鑰路徑在現況可能仍不可靠;本功能不保證解決匿名 429。
- 輪詢期間佔用 Worker 並行槽(預設並行 1)。最壞耗時約為 `spn2_timeout_sec` 加上單次請求逾時(30 秒)。
- `_call_spn2` 名稱與實作不符(無金鑰時呼叫的是舊版 save 端點),本案不更名,以免擴大範圍。

## Architecture

```mermaid
flowchart TD
    W[BackgroundWorker._process_task] --> C[_call_spn2]
    C -->|兩把金鑰皆非空| S[spn2_client.save_with_keys]
    C -->|其他| P[_call_waybackpy]
    S -->|POST /save| IA[(web.archive.org)]
    S -->|GET /save/status/job_id| IA
    P -->|GET /save/url| IA
    S -->|Snapshot_URL 或例外| C
    C -->|例外| H[_handle_error]
    H --> E[classify_error]
    E -->|Spn2Error.retryable| R[重試或失敗]
```

流程重點:

1. `BackgroundWorker.__init__` 計算 `self._use_authenticated`,僅缺一把金鑰時記一次警告。
2. `_call_spn2` 依 `_use_authenticated` 分派。
3. `Spn2_Client` 的任何例外都回到 `_handle_error`,由 `_extract_status_code` 與 `classify_error` 判定重試。
4. `TimeoutError` 已在 `_RETRYABLE_EXCEPTION_TYPES` 中,任務回 pending 並退避;下次處理重新 POST。

### 模組邊界與依賴方向

`error_classifier.py` → `spn2_client.py`(僅匯入 `Spn2Error`)。`spn2_client.py` 不匯入 `error_classifier` 與 `archiver`,避免循環匯入。

## Components and Interfaces

### spn2_client.py(新模組)

```python
"""SPN2 authenticated save client (POST /save + status polling)."""

from __future__ import annotations

import asyncio
import httpx

SPN2_SAVE_URL = "https://web.archive.org/save"
SPN2_STATUS_URL = "https://web.archive.org/save/status/{job_id}"
SNAPSHOT_URL_TEMPLATE = "https://web.archive.org/web/{timestamp}/{original_url}"

# 模組內常數,不開放設定。測試以 monkeypatch 縮短。
_POLL_INTERVAL_SEC: float = 3.0
# 單次 HTTP 請求逾時,與總時限 timeout_sec 無關。
_REQUEST_TIMEOUT_SEC: float = 30.0

# 最小可重試清單;其餘 status_ext 一律不可重試(快速失敗)。
RETRYABLE_STATUS_EXT: frozenset[str] = frozenset({
    "error:too-many-requests",
    "error:cannot-fetch",
    "error:gateway-timeout",
    "error:service-unavailable",
    "error:read-timeout",
    "error:browsing-timeout",
    "error:internal-server-error",
    "error:proxy-error",
})


class Spn2Error(Exception):
    """SPN2 層錯誤(HTTP 層錯誤改用 httpx.HTTPStatusError)。

    Attributes:
        status_ext: SPN2 回報的 status_ext;非 SPN2 狀態錯誤時為 "invalid-response"。
        retryable: status_ext 是否屬於 RETRYABLE_STATUS_EXT。
    """

    def __init__(self, status_ext: str, message: str) -> None: ...

    @property
    def retryable(self) -> bool: ...


async def save_with_keys(
    url: str,
    access_key: str,
    secret_key: str,
    *,
    timeout_sec: float,
    client: httpx.AsyncClient | None = None,
) -> str:
    """送出存檔請求並輪詢到完成,回傳 Snapshot_URL。

    Raises:
        httpx.HTTPStatusError: 任一請求回應非 2xx。
        Spn2Error: 缺 job_id、未知 status、或 status == "error"。
        TimeoutError: 累計輪詢時間超過 timeout_sec 仍為 pending。
    """
```

內部輔助函式(各 ≤ 50 行):

```python
def _auth_headers(access_key: str, secret_key: str) -> dict[str, str]:
    """回傳 {"Accept": "application/json", "Authorization": "LOW a:s"}。"""

def _redact(text: str, *secrets: str) -> str:
    """把 text 中每個 secret 取代為 '***'。"""

async def _submit(client, url, headers, secrets) -> str:
    """POST /save,回傳 job_id;缺 job_id 時拋不可重試 Spn2Error。"""

async def _poll(client, job_id, headers, timeout_sec, secrets) -> dict:
    """輪詢到 success;error 拋 Spn2Error;超時拋 TimeoutError。"""

def _build_snapshot_url(status_payload: dict) -> str:
    """依 timestamp 與 original_url 組出 Snapshot_URL。"""
```

`save_with_keys` 在 `client is None` 時自行建立 `httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SEC)` 並於結束時關閉;傳入 `client` 時由呼叫端負責關閉(測試用)。

### 例外訊息與遮蔽

- `Spn2Error` 的 message 在建構前先經 `_redact`,遠端 `message` 若含金鑰會變為 `***`。
- `httpx.HTTPStatusError` 由 `response.raise_for_status()` 產生,訊息只含狀態碼、原因片語與請求 URL,不含請求標頭或回應本文。
- 缺 `job_id` 時使用 `Spn2Error("invalid-response", f"SPN2 response missing job_id: {message}")`,`retryable` 為 False(`invalid-response` 不在清單內)。

### error_classifier.py(最小改動)

選定方案:在 `classify_error` 的例外分支前加入一個 `isinstance(exception, Spn2Error)` 判斷,依 `exception.retryable` 回傳分類。

```python
from keeplink_mcp.worker.spn2_client import Spn2Error

# 位置:status_code 分支之後、_RETRYABLE_EXCEPTION_TYPES 判斷之前
if isinstance(exception, Spn2Error):
    return ErrorCategory.RETRYABLE if exception.retryable else ErrorCategory.NON_RETRYABLE
```

理由:

- `_extract_status_code` 對 `Spn2Error` 回傳 `None`(無 `response` 與 `status_code` 屬性),因此會落入例外分支,不需改 `_handle_error`。
- 不把 `Spn2Error` 加進 `_RETRYABLE_EXCEPTION_TYPES`,因為該元組只能表達「型別即可重試」,而 `Spn2Error` 需看 `status_ext`。
- 既有分支順序與內容不變,`test/test_error_classifier.py` 不需修改。
- 替代方案(讓 `Spn2Error` 帶 `status_code` 屬性)會把 SPN2 層錯誤誤對映到 HTTP 狀態碼規則,不採用。

### config.py

```python
# SPN2 authenticated save — 輪詢總時限(秒)
spn2_timeout_sec: float = float(os.getenv("KEEPLINK_SPN2_TIMEOUT", "120.0"))
```

金鑰欄位沿用現有定義,不新增預設值,維持「只從環境變數讀取、不硬編碼」。

### archiver.py

```python
def __init__(...):
    ...
    self._use_authenticated = self._resolve_auth_mode()

def _resolve_auth_mode(self) -> bool:
    """兩把金鑰皆非空 -> True。只缺一把 -> 記一次警告(僅含環境變數名稱)並回傳 False。"""

async def _call_spn2(self, url: str) -> str:
    if self._use_authenticated:
        return await save_with_keys(
            url, self._config.ia_access_key, self._config.ia_secret_key,
            timeout_sec=self._config.spn2_timeout_sec,
        )
    return await self._call_waybackpy(url)

async def _call_waybackpy(self, url: str) -> str:
    """原 _call_spn2 的 waybackpy 實作,內容不變。"""
```

警告範例:`"IA key incomplete: KEEPLINK_IA_SECRET_KEY is not set; using anonymous save"`。兩把都缺時不警告(使用者意圖為匿名)。

## Data Models

不變更資料庫結構。`Spn2Error` 與 `Config.spn2_timeout_sec` 為唯一新增型別與欄位。SPN2 回應載荷(僅列出使用的欄位):

| 端點 | 欄位 | 用途 |
|------|------|------|
| POST `/save` | `job_id`、`message` | 取得 job;缺 `job_id` 時使用 `message` |
| GET `/save/status/<job_id>` | `status`(`pending`/`success`/`error`) | 輪詢控制 |
| 同上,success | `timestamp`、`original_url` | 組 Snapshot_URL |
| 同上,error | `status_ext`、`message` | 組 `Spn2Error` |

## Error Handling

| 情境 | 例外 | 分類 | 任務結果 |
|------|------|------|----------|
| POST/GET 回 429、500、502、503、504 | `httpx.HTTPStatusError` | 可重試 | 退避重試 |
| POST/GET 回 401、403 | `httpx.HTTPStatusError` | 不可重試 | failed |
| POST/GET 回其他非 2xx | `httpx.HTTPStatusError` | 不可重試 | failed |
| 網路逾時/連線失敗 | `httpx.TimeoutException`/`ConnectError` | 可重試 | 退避重試 |
| 缺 `job_id` | `Spn2Error("invalid-response")` | 不可重試 | failed,訊息含遠端 `message` |
| 輪詢逾時 | `TimeoutError` | 可重試 | pending,退避後重新 POST |
| `status == "error"`,`status_ext` 在清單 | `Spn2Error` | 可重試 | 退避重試 |
| `status == "error"`,`status_ext` 不在清單 | `Spn2Error` | 不可重試 | failed |
| `status` 為未知值 | `Spn2Error("invalid-response")` | 不可重試 | failed |
| POST 回 2xx 且 `status == "error"`(實測:`error:too-many-daily-captures`) | `Spn2Error(status_ext)` | 依 `status_ext` 清單 | 依分類;不發出狀態查詢 |

POST 與狀態輪詢共用 `_raise_if_status_error(payload, secrets)`,因此兩階段對 `status: error` 的處理一致(2026-12-24 實測補入,需求 4.10)。

`success` 但缺 `timestamp` 或 `original_url` 時視為未知回應,拋 `Spn2Error("invalid-response")`。

## Testing Strategy

- 以 respx 攔截 httpx 請求,不替換 `save_with_keys` 或 `classify_error`。waybackpy 路徑的測試只替換 `waybackpy.WaybackMachineSaveAPI` 這個外部邊界,以斷言它是否被建構。
- 測試時以 monkeypatch 縮短 `spn2_client._POLL_INTERVAL_SEC`。
- 新檔:`test/test_spn2_client.py`(example)、`test/test_spn2_client_properties.py`(property)、`test/test_spn2_archiver_integration.py`(整合)。
- 既有 `test/test_error_classifier.py`、`test/test_worker.py` 不修改且必須維持全綠。
- 每個 property 測試使用 `@settings(max_examples=100)`,註解標記 `Feature: ia-authenticated-save, Property N: ...`。
- 實體證據:使用者以自己的真實金鑰手動跑一次存檔,確認任務進入 success 並取得 `result_url`;金鑰僅放環境變數。此項不自動化。
- 不把「連續 4 筆不再 429」當驗收條件。

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: 請求標頭與表單內容

For any 非空且可作為標頭值的 `access_key`、`secret_key` 與任意有效 URL,`save_with_keys` 發出的 POST 與狀態 GET 的 `Authorization` 標頭都恰為 `LOW <access_key>:<secret_key>`、`Accept` 為 `application/json`,且 POST 表單欄位 `url` 等於輸入 URL。

**Validates: Requirements 2.1, 2.2, 2.3, 7.1**

### Property 2: 快照網址組成

For any `timestamp` 與 `original_url`,當狀態回應為 `success` 時,`save_with_keys` 回傳值恰等於 `https://web.archive.org/web/<timestamp>/<original_url>`。

**Validates: Requirements 2.5**

### Property 3: 路徑選擇

For any `ia_access_key` 與 `ia_secret_key` 組合(每個值為 `None`、空字串或非空字串),Archiver 呼叫 Spn2_Client 若且唯若兩個值皆為非空字串;其餘組合一律呼叫 waybackpy 且不呼叫 Spn2_Client。

**Validates: Requirements 1.1, 1.2, 1.4, 7.3**

### Property 4: status_ext 可重試性

For any 字串 `status_ext`,由 `status == "error"` 回應產生的 `Spn2Error` 經 `classify_error` 後為可重試,若且唯若 `status_ext` 屬於 Retryable_Status_Ext;且 `Spn2Error.status_ext` 等於回應中的值。

**Validates: Requirements 4.5, 4.6, 4.7**

### Property 5: 未知狀態快速失敗

For any 不等於 `pending`、`success`、`error` 的 `status` 字串,`save_with_keys` 拋出 `Spn2Error`,且經 `classify_error` 為不可重試。

**Validates: Requirements 4.9**

### Property 6: HTTP 錯誤分類

For any HTTP 狀態碼 400 至 599,當 POST 回應該狀態碼時,`save_with_keys` 拋出 `httpx.HTTPStatusError`,且經 `_extract_status_code` 與 `classify_error` 後,結果為可重試若且唯若狀態碼屬於 {429, 500, 502, 503, 504}。

**Validates: Requirements 4.1, 4.2, 4.3, 4.8**

### Property 7: 金鑰不外洩

For any 長度至少 8 的 `access_key`、`secret_key`、任意 URL,以及任意回應情境(成功、HTTP 錯誤、缺 `job_id`、`status == "error"`、遠端 `message` 含金鑰字串),回傳值、例外字串、Archiver 日誌與寫入的 `error_message` 皆不包含 `access_key` 或 `secret_key`。

**Validates: Requirements 5.1, 5.2, 5.3, 5.4, 7.2**
