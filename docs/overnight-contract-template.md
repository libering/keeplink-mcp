<!-- 夜間契約範本。複製到 .overnight/<SLUG>/contract.md 後,把 <SLUG> 與 <WORKTREE> 全部換掉。 -->
<!-- <SLUG> 只能用小寫字母、數字、連字號。<WORKTREE> 必須是允許根目錄內的絕對路徑。 -->
<!-- 未替換的佔位符會讓契約驗證失敗,這是刻意設計。 -->
slug: <SLUG>
worktree: <WORKTREE>
dry_run_passed: false

## Goal
在此用一段文字寫下今晚的目標與範圍(取代這行)。

## Finish_Condition
```text
python -m pytest test/ -q
python -m ruff check src/ test/ scripts/
python scripts/check_version.py --json
python scripts/verify_local.py
```

## Permissions
- 禁止 git commit、git push、git tag、git merge
- 禁止 gh release、gh pr
- 禁止 git add -A、git add .、git reset --hard、git clean、force 推送(force push)

## Escape_Hatch
<!-- dry_run_passed 為 false 時,time_limit_hours 不得超過 1。 -->
<!-- 白天監看試跑通過、並把頂端 dry_run_passed 改成 true 之後,才可把 time_limit_hours 提高到 6。 -->
max_consecutive_failures: 2
time_limit_hours: 1

## Protected_Paths
- scripts/overnight_gate.py
- scripts/overnight/
- scripts/verify_local.py
- scripts/check_version.py
- pyproject.toml
- .overnight/<SLUG>/contract.md
