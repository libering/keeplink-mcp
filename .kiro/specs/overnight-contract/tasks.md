# Implementation Plan: overnight-contract

## Overview

依 `design.md` 實作 `scripts/overnight_gate.py` 與 `scripts/overnight/` 套件(8 個模組)。順序遵循「介面先於實作」與「由純函式到整合」:先建型別與純邏輯並測試,再接 git 與行程,最後組成三個流程與 CLI。每個任務只動一個模組(One Module at a Time),測試與實作成對出現。

所有測試必須能在 Python 3.10 與 3.13、Windows 與 Ubuntu 上通過(CI 矩陣)。測試中的 `allowed_root` 一律用暫存目錄,不寫死 `D:\vibe x\`。執行 pytest 前,在 3.10 venv 需設 `PYTHONUTF8=1`(見 `GOTCHAS.md`)。

## Tasks

- [x] 1. 建立套件與 model 模組
  - [x] 1.1 建立 `scripts/overnight/__init__.py` 與 `scripts/overnight/model.py`
    - 定義 `Exit`(IntEnum 0–4)、`Contract`、`State`、`CheckResult`、`Violation`、`GateReport` dataclass
    - 實作 `sha256_of`、`write_state`(exclusive create,已存在擲 `StateExistsError`)、`read_state`
    - 只用標準庫;`State` 含 `base_branch`
    - _Requirements: 2.2, 2.4, 2.5, 3.6, 13.1_
  - [x] 1.2 撰寫 `test/test_overnight_model.py`
    - State 寫入再讀回相等;重複寫入擲錯;`Exit` 數值固定為 0–4
    - _Requirements: 2.2, 2.4, 13.1_

- [x] 2. 契約解析與驗證(contract 模組)
  - [x] 2.1 實作 `scripts/overnight/contract.py`
    - `parse_contract`、`validate_contract(parsed, *, allowed_root)`、`load_contract`
    - 驗證:五節與三欄位、slug `[a-z0-9-]+`、worktree 正規化後在 `allowed_root` 內、至少一個命令、Escape_Hatch 兩欄位、`dry_run_passed=false` 時時限 ≤ 1 小時、Permissions 含全部禁止項目、Protected_Paths 含契約檔
    - 命令以 `shlex.split` 切成 argv
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 6.3, 10.1, 10.2, 10.3_
  - [x] 2.2 撰寫契約生成器與 Property 1 測試
    - 在 `test/test_overnight_contract.py` 建立「有效契約」Hypothesis 生成器與 `render_contract`
    - **Property 1: 契約往返一致**
    - **Validates: Requirements 1.1, 1.7**
  - [x] 2.3 撰寫 Property 12 測試
    - **Property 12: 移除任一必要元素必被點名**
    - **Validates: Requirements 1.1, 1.2, 1.3, 1.4**
  - [x] 2.4 撰寫 Property 2 測試
    - **Property 2: worktree 路徑必須在允許根目錄內**(含 `..`、混合分隔符、符號連結以暫存目錄模擬)
    - **Validates: Requirements 1.5**
  - [x] 2.5 撰寫參數化範例測試
    - slug 字元、試跑時限上限、Permissions 用詞三組表格
    - _Requirements: 1.6, 6.3, 10.2, 10.3_
  - [x] 2.6 建立 `docs/overnight-contract-template.md` 並測試範本可用
    - 預填 pytest、ruff、`check_version`、`verify_local` 四項與預設 Protected_Paths;填入 slug 與 worktree 後通過 `validate_contract`
    - _Requirements: 1.7_

- [x] 3. 純函式判定(verdict 模組)
  - [x] 3.1 實作 `scripts/overnight/verdict.py`
    - `check_test_count`、`check_contract_hash`、`is_deadline_exceeded`、`decide_exit`、`failure_set`、`consecutive_same_problem`
    - 不做任何 I/O
    - _Requirements: 5.4, 5.5, 8.2, 8.3, 8.4, 9.2, 13.1, 13.2_
  - [x] 3.2 撰寫 Property 3 測試
    - **Property 3: 結束碼決定為優先順序純函式**
    - **Validates: Requirements 3.3, 3.4, 5.2, 13.1, 13.2**
  - [x] 3.3 撰寫 Property 6 測試
    - **Property 6: 測試數與契約雜湊比較**
    - **Validates: Requirements 5.4, 5.5, 10.4**
  - [x] 3.4 撰寫 Property 8 測試
    - **Property 8: 連續失敗計數**
    - **Validates: Requirements 8.2, 8.3, 8.4**
  - [x] 3.5 撰寫 Property 9 測試
    - **Property 9: 逾時判定**
    - **Validates: Requirements 9.2**

- [x] 4. 命令執行與失敗簽章(checks 模組)
  - [x] 4.1 實作環境淨化與遮罩
    - `sanitize_env`(移除 `KEEPLINK_*`)、`mask_secrets`(先精確替換被移除的值,再套通用樣式)
    - _Requirements: 3.7, 7.6_
  - [x] 4.2 撰寫 Property 4 測試
    - **Property 4: 環境淨化與遮罩**
    - **Validates: Requirements 3.7, 7.6**
  - [x] 4.3 擷取真實樣本到 `test/fixtures/overnight/`
    - 由實際指令產生:含一個刻意失敗測試的 `pytest --junitxml`、`ruff --output-format=json`、`pytest --collect-only -q` 輸出
    - 樣本內不得含本機路徑以外的敏感資訊;提交前掃描憑證樣式
    - _Requirements: 8.1_
  - [x] 4.4 實作 `classify`、`resolve_argv`、`signature_for`
    - pytest 取失敗測試 ID,ruff 取「檔案:規則碼」,其他取「名稱:exit code:最後一行 sha1」;XML 缺失或損毀時降級為 generic 並留痕
    - _Requirements: 8.1_
  - [x] 4.5 撰寫 Property 7 測試與真實樣本測試
    - **Property 7: Failure_Signature 具決定性且與輸出順序無關**
    - **Validates: Requirements 8.1**
  - [x] 4.6 實作 `run_check`
    - 參數陣列執行(不經 shell)、逾時處理、Windows 用 `taskkill /T /F` 殺行程樹、輸出遮罩後截尾
    - 對 pytest 附加 `--junitxml`,對 ruff 附加 `--output-format=json`
    - 範例測試:shell 特殊字元被當字面值;逾時被判失敗
    - _Requirements: 3.1, 3.8_

- [x] 5. git 介面(gitops 模組)
  - [x] 5.1 建立測試用暫存 git repo 輔助
    - `test/overnight_repo.py`:建立含最小 `src/keeplink_mcp/__init__.py` 與數個小測試的暫存 repo,固定測試用 git 身分(以 `git -c` 帶入,不改任何設定)
    - _Requirements: 2.1_
  - [x] 5.2 實作 `scripts/overnight/gitops.py`
    - `head_sha`、`current_branch`、`is_dirty`、`add_worktree`、`changed_paths`(合併 diff 與含未追蹤的 status)、`branch_tip`、`tags_created_since`、`reflog_entries_since`、`remote_tracking_exists`
    - 所有呼叫用參數陣列、明確 `cwd`、UTF-8 解碼;失敗擲 `GitError`
    - _Requirements: 2.1, 2.3, 5.1, 6.4_
  - [x] 5.3 撰寫 `test/test_overnight_gitops.py`
    - 在暫存 repo 上逐項驗證:dirty 偵測、worktree 建立、修改/刪除/重新命名/未追蹤檔案都被 `changed_paths` 抓到、新 tag 與 reflog 項目被偵測
    - _Requirements: 2.3, 5.1, 6.4_

- [x] 6. 需要 git 或行程的檢查(guards 模組)
  - [x] 6.1 實作 `scripts/overnight/guards.py`
    - `check_protected`、`check_origin`(子行程確認 `keeplink_mcp.__file__` 在 worktree 內)、`count_tests`(`-p no:cacheprovider`、`PYTHONDONTWRITEBYTECODE=1`)
    - _Requirements: 4.1, 4.2, 4.3, 5.1, 5.3_
  - [x] 6.2 撰寫 Property 5 測試
    - **Property 5: 受保護路徑偵測**
    - **Validates: Requirements 5.1, 5.2**
  - [x] 6.3 撰寫 `check_origin` 與 `count_tests` 範例測試
    - 來源在 worktree 內通過;缺失或在其他路徑則回錯誤;`count_tests` 對真實 collect-only 樣本與暫存 repo 都給出正確數字
    - _Requirements: 4.2, 4.3, 5.3_

- [~] 7. 檢查點:純邏輯與 git 層
  - 執行 `python -m pytest test/test_overnight_*.py -q`、`python -m ruff check src/ test/ scripts/`;全部通過後才繼續
  - 若同一測試連續修復失敗 2 次,停止並回報,不疊補丁

- [ ] 8. `--init` 流程(flows 模組)
  - [~] 8.1 實作 `scripts/overnight/flows.py` 的 `run_init`
    - 驗證契約 → 檢查 State 不存在 → 檢查 dirty(`--allow-dirty` 例外)→ 建 worktree 與分支 → 在 worktree 以 `PYTHONPATH` 收集基準測試數 → 以 `gitops.list_tags` 記錄 `tags_at_init` → 寫 State
    - 同時在 `scripts/overnight/model.py` 的 `State` 加入 `tags_at_init: tuple[str, ...] = ()`(讀寫須向下相容舊 state.json,即缺欄位時視為空),並在 `test/test_overnight_model.py` 補對應測試
    - 步驟 5 之後失敗時印出「worktree 已建立但初始化未完成」並保留現場,不自動回滾
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5_
  - [~] 8.2 撰寫 `--init` 整合測試
    - 成功情境、dirty 拒絕與 `--allow-dirty`、重複初始化拒絕、State 位於主工作樹
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5_

- [ ] 9. `--run` 流程(flows 模組)
  - [~] 9.1 實作 `run_gate`
    - 依設計的 11 個步驟:契約與雜湊 → 環境 → 來源檢查 → 受保護路徑與測試數 → 時限 → 依序執行命令 → 寫 `gate-<UTC>.json`(含微秒)→ 大小為 0 視為失敗 → 卡死判定 → `decide_exit`
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 4.1, 4.3, 5.1, 5.3, 5.5, 8.3, 9.2, 13.2_
  - [~] 9.2 撰寫 `--run` 整合測試
    - 全綠回 0 且報告非零大小;改動閘門、刪除測試、改契約各回 4;兩次相同失敗回 2,不同失敗不回 2;逾時回 3 且不跑命令;`keeplink_mcp` 缺失時不跑命令並回非零
    - _Requirements: 3.3, 3.5, 4.3, 5.2, 5.4, 5.5, 8.3, 8.4, 9.2_

- [ ] 10. `--audit` 流程(audit 模組)
  - [~] 10.1 實作決策日誌驗證
    - 欄位數、UTC ISO 8601、憑證樣式、`evidence` 檔存在且非空
    - _Requirements: 7.1, 7.4, 7.5, 7.6_
  - [~] 10.2 撰寫 Property 10 測試
    - **Property 10: 決策日誌驗證**
    - **Validates: Requirements 7.1, 7.4, 7.5, 7.6**
  - [~] 10.3 實作 `run_audit`
    - 契約雜湊、受保護路徑、測試數、分支尖端、`base_branch` 尖端、新 tag(與 `tags_at_init` 比對,另輔以 `tags_created_since`)、reflog、遠端追蹤分支、逾時後修改的檔案(排除 `.git`、`__pycache__`、`.pytest_cache`、`.verify-evidence`)、決策日誌;摘要含最終狀態、Gate_Report 數量、日誌列數、無效證據列數、Violation 清單
    - 全程唯讀;無 Final/Stuck Report 時狀態為未結束
    - _Requirements: 5.1, 5.3, 5.5, 6.4, 6.5, 9.4, 12.1, 12.2, 12.4_
  - [~] 10.4 撰寫 `--audit` 整合測試
    - commit、新增 tag、移動分支各自標為違規;逾時後的檔案被列出;未結束狀態
    - _Requirements: 6.4, 6.5, 9.4, 12.2_
  - [~] 10.5 撰寫 Property 11 測試
    - **Property 11: audit 為唯讀**(前後檔案樹快照:路徑、大小、修改時間)
    - **Validates: Requirements 12.4**

- [ ] 11. CLI 與專案接線
  - [~] 11.1 實作 `scripts/overnight_gate.py`
    - argparse 分派 `--check-contract`、`--init`、`--run`、`--audit`;以自己所在目錄為 `repo_root`;不含邏輯
    - _Requirements: 1.1, 2.1, 3.1, 12.1_
  - [~] 11.2 `.gitignore` 加入 `.overnight/`
    - _Requirements: 12.3_
  - [~] 11.3 撰寫結構測試 `test/test_overnight_structure.py`
    - AST 掃描 `scripts/overnight*` 只 import 標準庫;`.gitignore` 含 `.overnight/`;每個檔案低於 500 行、每個函式低於 50 行
    - _Requirements: 3.6, 12.3_
  - [~] 11.4 擴充 3.11+ API 守衛涵蓋 `scripts/`
    - 修改 `test/test_py310_compat.py`,讓 `test_src_has_no_py311_only_apis` 同時掃 `scripts/`;不改偵測函式
    - _Requirements: 3.6_
  - [~] 11.5 文件與指標
    - 新增 `docs/overnight-contract.md`(使用步驟:寫契約、`--check-contract`、`--init`、白天監看試跑、`--run`、`--audit`)
    - 在專案 `AGENTS.md` 加一行指向(維持 ≤ 120 行)
    - 在 `docs/enforcement-map.md` 補上本功能新增的機械檢查
    - _Requirements: 10.1_

- [ ] 12. 驗證與收尾
  - [~] 12.1 執行完整驗證
    - `python -m pytest test/ -q`(3.13 `.venv`)、`python -m ruff check src/ test/ scripts/`、`python scripts/check_version.py --json`、`python scripts/verify_local.py`
    - 在 3.10 venv(設 `PYTHONUTF8=1`)再跑一次完整測試
  - [~] 12.2 實體證據:白天監看試跑
    - 以暫存 slug 與一份只含 `check_version` 與 `ruff` 的小契約,實際執行 `--check-contract`、`--init`、`--run`、`--audit`
    - 保存非零大小的 Gate_Report 與 `--audit` 摘要輸出作為雙重證據;不留下殘留 worktree(用 `git worktree remove` 清理,並向使用者確認再刪)
    - _Requirements: 10.1, 12.1_
  - [~] 12.3 準備 commit
    - 逐檔暫存,呈現 `git diff --stat --cached`、訊息與目標分支,等使用者批准;不 push

## Notes

- 所有測試任務皆為必做。
- 每個 property 測試註解需含 `Feature: overnight-contract, Property N: ...`,Hypothesis 至少 100 迭代。
- 閘門只用標準庫;測試可用專案既有的 pytest 與 Hypothesis。
- 涉及檔案解析與命令輸出的測試必須使用真實樣本(任務 4.3),不得僅以手寫假資料斷言。
- 整合測試在暫存 git repo 中進行,不得改動本專案的 git 設定、分支或 tag。
- 本計畫的 commit 與 push 依全域 Git 規則由使用者批准,實作任務不自行 commit。
- 閘門永遠從主工作樹執行;worktree 內對 `scripts/overnight*` 的修改視為違規。
- L5(自動合併、bot)、雲端 VM 與修改全域規則不在本計畫內。

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "2.1", "3.1", "4.1", "4.3", "5.1"] },
    { "id": 2, "tasks": ["2.2", "2.4", "2.5", "2.6", "3.2", "3.3", "3.4", "3.5", "4.2", "4.4", "5.2"] },
    { "id": 3, "tasks": ["2.3", "4.5", "4.6", "5.3", "6.1"] },
    { "id": 4, "tasks": ["6.2", "6.3"] },
    { "id": 5, "tasks": ["7"] },
    { "id": 6, "tasks": ["8.1"] },
    { "id": 7, "tasks": ["8.2", "9.1", "10.1"] },
    { "id": 8, "tasks": ["9.2", "10.2", "10.3"] },
    { "id": 9, "tasks": ["10.4", "10.5", "11.1"] },
    { "id": 10, "tasks": ["11.2", "11.3", "11.4", "11.5"] },
    { "id": 11, "tasks": ["12.1"] },
    { "id": 12, "tasks": ["12.2"] },
    { "id": 13, "tasks": ["12.3"] }
  ]
}
```
