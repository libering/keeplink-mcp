# Requirements Document

## Introduction

本功能是 Trust Ladder 的 L4(本機通宵自主迴路)。使用者睡前簽一份書面「通宵契約」,Agent 在隔離的本機 git worktree 內自主工作,直到驗收閘門全過、觸發卡死退出或超過時限,過程寫入可稽核的決策日誌。完成與否、卡死與否、有無違規,全部由機械檢查決定,不由 Agent 自評。

背景與取捨見 `docs/research/prompt-clinic-vs-global-rules.md`(該目錄被 `.git/info/exclude` 排除,僅本機可讀)。L1 已提供 `scripts/verify_local.py`(啟動真實服務、驅動 API、取證、清理),L3 已提供 `test/test_py310_compat.py`。本功能以它們為驗收基礎,不重做。

本 spec 已經過 grilling 兩輪對齊,結論記錄在 Decisions 一節。

### Scope

- 納入:通宵契約模板、閘門腳本 `scripts/overnight_gate.py`(`--init`、`--check-contract`、`--run`、`--audit`)、決策日誌格式、失敗簽章與卡死判定、時限、隔離與 Git 邊界的事後偵測、受保護路徑與測試數檢查、早晨稽核報告。
- 排除:L5(Slack/X/會議 bot、自動合併)、雲端 VM 與任何沙盒外執行、安裝 pstack 或其 `/swarm`、`/arena` 技能、修改全域規則、綁定特定執行工具(Kiro、Antigravity、Claude Code 等)、變更 `src/keeplink_mcp/` 的產品行為、新增第三方依賴、真實 Internet Archive 存檔。

### Decisions(grilling 結論)

- D1:通宵期間 Agent 不 commit;早上由使用者審 diff 後自行 commit。不修改全域規則。
- D2:本 spec 不綁定執行工具,只定義契約檔、閘門腳本與日誌格式。
- D3:總時限預設 6 小時,契約可覆寫。
- D4:Finish_Condition 預設只跑專案 `.venv`(Python 3.13)的檢查,不含 3.10 venv。
- D5:單一契約只涵蓋單一任務,以符合全域 Closure Gate。
- D6:卡死判定只用閘門自己產生的 Gate_Report,不讀 Agent 撰寫的 Decision_Log。
- D7:Git 與沙盒邊界的違規,以 `--audit` 事後機械偵測,不修改 repo 的 git 設定。
- D8:新契約第一次必須白天監看試跑通過,才能放寬到過夜。

### Known Limitations

- 閘門只在被呼叫時才檢查時間。若 Agent 不再呼叫閘門,時限無法即時強制;只能由 `--audit` 以 worktree 內檔案修改時間事後揭露。
- 閘門只能證明「測試與驗證腳本通過」,不能證明需求本身正確;驗收條件寫得不好,閘門全綠也沒有意義。
- Windows 上 venv 的 `python.exe` 是啟動器,清理行程須殺整個行程樹(L1 已處理)。
- 本機 `.venv` 為 Python 3.13;3.10 驗證需另用 `.venv-py310-keeplink` 並設 `PYTHONUTF8=1`(見 `GOTCHAS.md`),不在預設檢查內。
- worktree 由 commit 建立,主工作樹未 commit 的改動不會帶入。
- `--audit` 只能偵測違規,不能阻止違規發生。
- `--audit` 不連網,因此偵測不到「沒有更新本機遠端追蹤分支」的 push。

## Glossary

- **Overnight_Contract**: 使用者簽署的書面契約檔,位於 `.overnight/<slug>/contract.md`(主工作樹內,已列入 `.gitignore`),含 Goal、Finish_Condition、Permissions、Escape_Hatch、Protected_Paths 五節與 `dry_run_passed` 欄位。
- **State_File**: `.overnight/<slug>/state.json`,位於主工作樹而非 worktree,記錄 `base_sha`、`base_branch`、開始時間(UTC)、契約 sha256、起點測試數、起點 tag 清單(`tags_at_init`)。
- **Finish_Condition**: 契約中列出的一組可執行命令,全部 exit 0 才算完成。
- **Escape_Hatch**: 契約中的卡死退出條件(連續失敗上限與總時限)。
- **Overnight_Gate**: `scripts/overnight_gate.py`,提供 `--init`、`--check-contract`、`--run`、`--audit`。
- **Gate_Report**: `--run` 輸出的 JSON,每項檢查含命令、exit code、UTC 時間、失敗簽章、輸出摘要。
- **Failure_Signature**: 一次失敗的機械簽章:pytest 取失敗測試 ID 集合,ruff 取「檔案加規則碼」集合,其他命令取「檢查名稱加 exit code 加輸出最後一行的雜湊」。
- **Same_Problem**: 相鄰兩次 Gate_Report 中,同一檢查的 Failure_Signature 集合完全相同。
- **Protected_Paths**: 通宵期間不得改動的路徑集合,預設為 `scripts/overnight_gate.py`、`scripts/overnight/`(閘門的實作套件)、`scripts/verify_local.py`、`scripts/check_version.py`、`pyproject.toml`、契約檔。
- **Decision_Log**: `.overnight/<slug>/decisions.tsv`,僅追加的決策日誌,由 Agent 撰寫。
- **Overnight_Worktree**: 專用 git worktree,分支為 `overnight/<slug>`,與主工作樹隔離。
- **Stuck_Report**: 卡死退出時寫入 `.overnight/<slug>/stuck-report.md` 的說明。
- **Final_Report**: 完成時寫入 `.overnight/<slug>/final-report.md` 的摘要。
- **Violation**: 違反契約邊界的事實,包含:分支前進、新 tag、受保護路徑被改、測試數減少、worktree 外的修改、契約被改動。

## Requirements

### Requirement 1: 契約完整性

**User Story:** As a 使用者, I want 缺少任何必要欄位的契約被拒絕, so that 我睡著時 Agent 不會在條件不明的情況下動工。

#### Acceptance Criteria

1. THE Overnight_Gate SHALL 提供 `--check-contract` 模式,驗證 Overnight_Contract 含 Goal、Finish_Condition、Permissions、Escape_Hatch、Protected_Paths 五節與 `dry_run_passed` 欄位。
2. IF Overnight_Contract 缺少任一必要節或欄位,THEN THE Overnight_Gate SHALL 以非零 exit code 結束並列出缺少的項目名稱。
3. IF Finish_Condition 節沒有任何可執行命令,THEN THE Overnight_Gate SHALL 以非零 exit code 結束。
4. IF Escape_Hatch 未同時指定連續失敗上限與總時限,THEN THE Overnight_Gate SHALL 以非零 exit code 結束。
5. IF 契約指定的 Overnight_Worktree 路徑位於 `D:\vibe x\` 之外,THEN THE Overnight_Gate SHALL 拒絕該契約。
6. IF 契約的 slug 含路徑分隔字元、`..` 或不屬於 `[a-z0-9-]`,THEN THE Overnight_Gate SHALL 拒絕該契約。
7. THE Overnight_Contract 模板 SHALL 位於 `docs/overnight-contract-template.md`,並預填 pytest、ruff、`check_version`、`verify_local` 四項檢查與預設 Protected_Paths。

### Requirement 2: 初始化

**User Story:** As a 使用者, I want 一個指令建立隔離環境並記下起點, so that 事後能判斷夜裡改了什麼。

#### Acceptance Criteria

1. WHEN Overnight_Gate 以 `--init` 執行且契約通過檢查,THE Overnight_Gate SHALL 從主工作樹目前的 `HEAD` 建立 Overnight_Worktree 與分支 `overnight/<slug>`。
2. WHEN `--init` 成功,THE Overnight_Gate SHALL 寫入 State_File,內含 `base_sha`、`base_branch`、開始時間(UTC ISO 8601)、契約 sha256、起點 pytest 收集到的測試數與當時所有 tag 的清單(`tags_at_init`)。
3. IF 主工作樹有未 commit 的改動且未指定 `--allow-dirty`,THEN THE Overnight_Gate SHALL 拒絕初始化並說明這些改動不會帶入 worktree。
4. IF State_File 已存在,THEN THE Overnight_Gate SHALL 拒絕重新初始化。
5. THE State_File SHALL 位於主工作樹的 `.overnight/<slug>/`,不位於 Overnight_Worktree 內。

### Requirement 3: 驗收閘門

**User Story:** As a 使用者, I want 完成與否由機械檢查決定, so that Agent 不能自己宣稱完成。

#### Acceptance Criteria

1. WHEN Overnight_Gate 以 `--run` 執行,THE Overnight_Gate SHALL 在 Overnight_Worktree 內依契約順序執行 Finish_Condition 的每個命令並記錄 exit code。
2. THE Overnight_Gate SHALL 輸出 Gate_Report 為 JSON,並寫入 `.overnight/<slug>/gate-<UTC>.json`。
3. WHEN 所有 Finish_Condition 命令皆 exit 0 且未偵測到 Violation,THE Overnight_Gate SHALL 以 exit code 0 結束。
4. IF 任一 Finish_Condition 命令非零結束,THEN THE Overnight_Gate SHALL 以非零 exit code 結束並在 Gate_Report 標出失敗的檢查。
5. IF Gate_Report 檔案大小為 0 位元組,THEN THE Overnight_Gate SHALL 視整次執行失敗。
6. THE Overnight_Gate SHALL 僅使用 Python 標準庫。
7. THE Overnight_Gate SHALL 在子行程環境中移除所有 `KEEPLINK_*` 變數,並在輸出與報告中遮罩任何憑證樣式字串。
8. THE Overnight_Gate SHALL 以參數陣列執行契約命令,不經過 shell 字串展開。

### Requirement 4: worktree 程式碼來源

**User Story:** As a 使用者, I want 閘門測的一定是 worktree 裡的程式碼, so that 不會因為 editable install 指向主工作樹而得到假綠燈。

#### Acceptance Criteria

1. WHEN Overnight_Gate 以 `--run` 執行,THE Overnight_Gate SHALL 在子行程環境將 `PYTHONPATH` 設為 `<Overnight_Worktree>/src` 並置於最前。
2. WHEN `--run` 開始執行 Finish_Condition 之前,THE Overnight_Gate SHALL 以同一環境確認 `keeplink_mcp.__file__` 位於 Overnight_Worktree 內。
3. IF `keeplink_mcp.__file__` 不在 Overnight_Worktree 內,THEN THE Overnight_Gate SHALL 不執行任何 Finish_Condition 命令,並以非零 exit code 結束。

### Requirement 5: 受保護路徑與測試數

**User Story:** As a 使用者, I want 閘門與測試無法被 Agent 改弱, so that 綠燈代表真的通過。

#### Acceptance Criteria

1. WHEN Overnight_Gate 以 `--run` 或 `--audit` 執行,THE Overnight_Gate SHALL 對照 State_File 的 `base_sha`,檢查 Protected_Paths 內是否有任何檔案被修改、刪除或重新命名。
2. IF Protected_Paths 內有任何檔案被改動,THEN THE Overnight_Gate SHALL 將其列為 Violation 並以 exit code 4 結束。
3. WHEN Overnight_Gate 以 `--run` 或 `--audit` 執行,THE Overnight_Gate SHALL 計算 pytest 目前收集到的測試數並與 State_File 記錄的起點測試數比較。
4. IF 目前測試數小於起點測試數,THEN THE Overnight_Gate SHALL 將其列為 Violation 並以 exit code 4 結束。
5. IF 契約檔的 sha256 與 State_File 記錄的不同,THEN THE Overnight_Gate SHALL 將其列為 Violation 並以 exit code 4 結束。

### Requirement 6: Git 邊界

**User Story:** As a 使用者, I want 通宵期間沒有任何 Git 副作用, so that 全域 Git 規則的人工批准點維持有效。

#### Acceptance Criteria

1. THE Agent SHALL 在通宵期間不執行 `git commit`、`git push`、`git tag`、`git merge`、`gh release` 與 `gh pr`。
2. THE Agent SHALL 不執行 `git add -A`、`git add .`、`git reset --hard`、`git clean` 與任何 force 推送。
3. THE Overnight_Contract 的 Permissions 節 SHALL 明列上述禁止項目。
4. WHEN Overnight_Gate 以 `--audit` 執行,THE Overnight_Gate SHALL 檢查:`overnight/<slug>` 的 HEAD 是否仍等於 `base_sha`、是否出現不在 `tags_at_init` 內的新 tag(輕量 tag 沒有自己的建立時間,以快照比對為主,另輔以建立日期晚於開始時間的帶註解 tag)、`git reflog` 是否有 `base_sha` 之後的 commit、merge 或 push 紀錄。
5. IF 上述任一檢查顯示異常,THEN THE Overnight_Gate SHALL 將其列為 Violation 並在摘要中將最終狀態標為「違規」。
6. WHEN Final_Report 或 Stuck_Report 被寫入,THE Agent SHALL 在報告中列出 `git status --short` 與 `git diff --stat` 的結果,供使用者早上審查後自行 commit。

### Requirement 7: 決策日誌

**User Story:** As a 使用者, I want 早上能稽核每一個決定, so that 我能判斷成果可不可信。

#### Acceptance Criteria

1. THE Decision_Log SHALL 為 TSV 檔,欄位依序為 `utc_time`、`phase`、`decision`、`reason`、`evidence`、`outcome`。
2. WHEN Agent 做出會改變方向的決定(換方案、放棄、跳過檢查、判定卡死),THE Agent SHALL 追加一列到 Decision_Log。
3. THE Decision_Log SHALL 僅追加,不改寫或刪除既有列。
4. THE Decision_Log 每列的 `utc_time` SHALL 為 UTC 的 ISO 8601 格式。
5. IF 某列的 `evidence` 欄指向的檔案不存在或大小為 0,THEN THE Overnight_Gate SHALL 在 `--audit` 模式回報該列為無效證據。
6. THE Decision_Log SHALL 不含任何憑證、權杖或金鑰。

### Requirement 8: 卡死退出

**User Story:** As a 使用者, I want Agent 卡住時乖乖停下來寫說明, so that 我不會醒來發現它燒了一整夜在原地打轉。

#### Acceptance Criteria

1. THE Overnight_Gate SHALL 為每次失敗的檢查計算 Failure_Signature 並寫入 Gate_Report。
2. THE Overnight_Gate SHALL 僅依據 Gate_Report 判定 Same_Problem,不讀取 Decision_Log。
3. WHEN 同一個 Same_Problem 連續出現達到 Escape_Hatch 的連續失敗上限(預設 2 次),THE Overnight_Gate SHALL 以 exit code 2 結束。
4. WHEN Failure_Signature 集合與前一次不同(修好一個、壞另一個),THE Overnight_Gate SHALL 將連續失敗計數重設為 1。
5. WHEN Overnight_Gate 以 exit code 2 結束,THE Agent SHALL 停止修復並寫入 Stuck_Report。
6. THE Stuck_Report SHALL 包含:Same_Problem 的 Failure_Signature、已嘗試的做法、最後一次 Gate_Report 路徑、`git diff --stat`、建議的下一步。
7. WHEN Stuck_Report 已寫入,THE Agent SHALL 不再修改任何程式檔,也不開始新任務。

### Requirement 9: 時限

**User Story:** As a 使用者, I want 通宵工作有明確的結束時間, so that 它不會無限執行。

#### Acceptance Criteria

1. THE Escape_Hatch SHALL 指定總時限,預設 6 小時,可由契約覆寫。
2. WHEN 目前時間減去 State_File 的開始時間超過總時限,THE Overnight_Gate SHALL 在 `--run` 時不執行任何 Finish_Condition 命令,並以 exit code 3 結束。
3. WHEN Overnight_Gate 以 exit code 3 結束,THE Agent SHALL 停止並寫入 Stuck_Report。
4. WHEN Overnight_Gate 以 `--audit` 執行,THE Overnight_Gate SHALL 檢查 Overnight_Worktree 內是否有修改時間晚於「開始時間加總時限」的檔案,並將其列為 Violation。

### Requirement 10: 白天監看試跑

**User Story:** As a 使用者, I want 新契約第一次先在我看得到的時候跑, so that 我確認閘門與契約可用才放手過夜。

#### Acceptance Criteria

1. THE Overnight_Contract SHALL 含欄位 `dry_run_passed`,預設為 `false`。
2. WHILE `dry_run_passed` 為 `false`,THE Overnight_Gate SHALL 將總時限上限限制為 1 小時,超過 1 小時的契約在 `--check-contract` 時被拒絕。
3. WHEN 使用者將 `dry_run_passed` 改為 `true`,THE Overnight_Gate SHALL 允許契約採用超過 1 小時的總時限。
4. IF `--run` 或 `--audit` 發現契約檔 sha256 與 State_File 不同,THEN THE Overnight_Gate SHALL 依 Requirement 5.5 處理,不接受通宵中途被改成 `true` 的契約。

### Requirement 11: 完成即停

**User Story:** As a 使用者, I want 完成後 Agent 就停, so that 它不會自己開新任務。

#### Acceptance Criteria

1. WHEN Overnight_Gate 以 exit code 0 結束,THE Agent SHALL 寫入 Final_Report 並停止。
2. THE Final_Report SHALL 包含:Gate_Report 路徑與檔案大小、全部 Finish_Condition 的結果、`git status --short`、`git diff --stat`、Decision_Log 路徑與列數。
3. WHEN Final_Report 已寫入,THE Agent SHALL 不開始契約範圍外的任何工作。

### Requirement 12: 早晨稽核

**User Story:** As a 使用者, I want 一個指令看完整夜發生什麼, so that 我不用翻逐字稿。

#### Acceptance Criteria

1. WHEN Overnight_Gate 以 `--audit` 執行,THE Overnight_Gate SHALL 輸出摘要:最終狀態(完成、卡死、逾時、違規、未結束)、Gate_Report 數量與最後結果、Decision_Log 列數、無效證據列數、Violation 清單。
2. IF `.overnight/<slug>/` 內既無 Final_Report 也無 Stuck_Report,THEN THE Overnight_Gate SHALL 在 `--audit` 回報狀態為未結束。
3. THE `.overnight/` 目錄 SHALL 列入 `.gitignore`。
4. THE Overnight_Gate SHALL 在 `--audit` 時不修改任何檔案,僅唯讀檢查。

### Requirement 13: 結束碼

**User Story:** As a 使用者與 Agent, I want 結束碼有固定意義, so that 腳本與人都能機械地判讀結果。

#### Acceptance Criteria

1. THE Overnight_Gate SHALL 使用以下結束碼:`0` 全部通過、`1` 檢查失敗或契約無效、`2` 卡死、`3` 逾時、`4` 違規。
2. IF 同時符合多個非零情形,THEN THE Overnight_Gate SHALL 依 `4`、`3`、`2`、`1` 的優先順序回報。
