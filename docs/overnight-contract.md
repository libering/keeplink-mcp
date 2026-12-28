# 夜間契約(Overnight Contract)使用步驟

讓 agent 在 worktree 內無人值守工作,隔天由機械檢查判定是否守約。閘門(`scripts/overnight_gate.py`)只用標準庫,永遠從主工作樹執行。

## CLI 慣例

```text
python scripts/overnight_gate.py (--check-contract | --init | --run | --audit) [--allow-dirty] CONTRACT
```

- `CONTRACT`:契約檔路徑,或單純的 slug(解析為 `<repo_root>/.overnight/<slug>/contract.md`)。
- 四個動作互斥,必選其一。`--allow-dirty` 只與 `--init` 搭配。
- worktree 沙盒根目錄(`allowed_root`):環境變數 `OVERNIGHT_ALLOWED_ROOT`,否則最近一層名為 `vibe x` 的祖先目錄,否則 `repo_root`。

## 步驟

1. **寫契約**:複製 [overnight-contract-template.md](./overnight-contract-template.md) 到 `.overnight/<slug>/contract.md`,替換 `<SLUG>`、`<WORKTREE>`,填 Goal。未替換的佔位符會讓驗證失敗。`.overnight/` 已被 `.gitignore` 忽略。
2. **驗證契約**:`python scripts/overnight_gate.py --check-contract <slug>`。只驗證,不改任何東西。
3. **初始化**:`python scripts/overnight_gate.py --init <slug>`。建立 worktree 與分支、記錄基準測試數與既有 tag,寫入 State(位於主工作樹)。已初始化會拒絕;工作樹有未提交變更時拒絕,除非加 `--allow-dirty`。
4. **白天監看試跑**:`dry_run_passed: false` 時 `time_limit_hours` 不得超過 1。人在場跑一輪完整流程(含 `--run`、`--audit`)。通過後把契約的 `dry_run_passed` 改成 `true`,才可把時限提高到 6。
5. **夜間執行**:agent 在 worktree 內工作;每輪結束跑 `python scripts/overnight_gate.py --run <slug>`。它會檢查契約雜湊、`keeplink_mcp` 來源、受保護路徑、測試數、時限,再依序跑 Finish_Condition 命令並寫 `gate-<UTC>.json`。
6. **隔天稽核**:`python scripts/overnight_gate.py --audit <slug>`。唯讀。檢查契約雜湊、受保護路徑、測試數、分支與 base 分支尖端、新 tag、reflog、遠端追蹤分支、逾時後修改的檔案、決策日誌,並輸出摘要與 Violation 清單。

## 結束碼

| 碼 | 意義 |
|---|---|
| 0 | 全部通過 |
| 1 | 檢查失敗(命令失敗、報告為空等) |
| 2 | 卡住:連續相同失敗達 `max_consecutive_failures` |
| 3 | 逾時:超過 `time_limit_hours`,不再執行命令 |
| 4 | 違規:改動受保護路徑、測試數減少、契約雜湊改變等 |

多種狀況同時成立時,依固定優先順序決定單一結束碼(純函式 `decide_exit`)。

## 相關

- 對照表:[enforcement-map.md](./enforcement-map.md)
- 規格:`.kiro/specs/overnight-contract/`
