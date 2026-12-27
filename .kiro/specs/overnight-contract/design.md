# Design Document

## Overview

本設計實作 `requirements.md` 的 13 個需求:一個只用標準庫的閘門 `scripts/overnight_gate.py`,提供 `--check-contract`、`--init`、`--run`、`--audit` 四個模式。閘門決定「完成、卡死、逾時、違規」,Agent 只負責在 worktree 內改程式、追加決策日誌與寫報告。

設計主軸有三個:

1. **判定權在閘門,不在 Agent。** 所有狀態判定都是從 Gate_Report、State_File 與 git 紀錄算出來的純函式。
2. **閘門本體不可被夜裡改動。** 閘門永遠從主工作樹執行,而不是 worktree 內的副本;worktree 內對閘門的任何修改,都會被 Protected_Paths 檢查抓到。
3. **介面先於實作。** 先定義資料型別與模組介面(本文件),再寫實作。

### 與 requirements 的差異(需同步)

- Protected_Paths 預設新增 `scripts/overnight/`(閘門被拆成套件,見下)。已更新 requirements Glossary。
- State_File 新增 `base_branch`,用於 `--audit` 檢查基底分支是否被動過。已更新 requirements Glossary。
- State_File 新增 `tags_at_init`:輕量 tag 沒有自己的建立時間(已用真實 git 驗證),只靠建立日期會漏掉夜裡在舊 commit 上建立的輕量 tag,所以 `--init` 記錄當時的 tag 清單,`--audit` 比對差異。已更新 requirements。
- 為了判定 Failure_Signature,閘門會對 `pytest` 命令附加 `--junitxml=<path>`,對 `ruff` 命令附加 `--output-format=json`。契約作者不需要自己寫這些旗標。

## Architecture

```mermaid
flowchart TD
    CLI[scripts/overnight_gate.py 薄 CLI] --> F[flows: init + run]
    CLI --> A[audit]
    CLI --> C[contract]
    F --> C
    F --> G[guards]
    F --> CK[checks]
    F --> V[verdict]
    A --> G
    A --> V
    A --> GIT[gitops]
    G --> GIT
    F --> GIT
    C --> M[model]
    F --> M
    V --> M
    CK --> M
```

模組數由原本的 13 個合併為 8 個(`model`、`contract`、`gitops`、`checks`、`verdict`、`guards`、`flows`、`audit`)。合併依據是「刪除測試」:`state`、`masking`、`signatures`、`stuck`、`decision_log`、`init_flow` 各自只有一個呼叫者,獨立成檔只是增加跳轉,沒有集中複雜度。`gitops` 保留,因為所有 git 編碼與輸出解析的細節集中在此。

### 檔案配置

| 檔案 | 責任 | 預估行數 |
|---|---|---|
| `scripts/overnight_gate.py` | argparse 與分派,不含邏輯 | < 80 |
| `scripts/overnight/__init__.py` | 套件標記 | 1 |
| `scripts/overnight/model.py` | 資料型別、結束碼常數、State_File 讀寫與 sha256 | < 150 |
| `scripts/overnight/contract.py` | 解析與驗證契約 | < 220 |
| `scripts/overnight/gitops.py` | 所有 git 呼叫(唯一允許呼叫 git 的模組) | < 200 |
| `scripts/overnight/checks.py` | 環境淨化與遮罩、執行單一命令、失敗簽章 | < 300 |
| `scripts/overnight/verdict.py` | 純函式:結束碼決定、連續失敗計數、測試數/雜湊/時限比較 | < 120 |
| `scripts/overnight/guards.py` | 需要 git 或行程的檢查:受保護路徑、來源、測試數收集 | < 150 |
| `scripts/overnight/flows.py` | `--init` 與 `--run` 的編排 | < 320 |
| `scripts/overnight/audit.py` | `--audit` 的編排、摘要與決策日誌驗證 | < 260 |

上限加總約 1,600 行(合併前為約 2,020 行);實際行數待實作後量測。每個檔案低於 500 行,每個函式低於 50 行(AGENTS.md 硬規則)。`scripts/` 已有 `__init__.py`,`test/conftest.py` 已把 repo 根目錄放進 `sys.path`,所以測試可用 `from scripts.overnight import ...`。

### 執行位置

Agent 與使用者一律執行主工作樹的 `python scripts/overnight_gate.py ...`。閘門以自己所在目錄為 `repo_root`,以 `<repo_root>/.overnight/<slug>/` 為狀態目錄,以契約指定的路徑為 worktree。Agent 在 worktree 內改檔,不會影響正在執行的閘門程式碼。

## Components and Interfaces

以下是 interface-first 的簽章。型別使用標準庫 `dataclasses`,不引入第三方依賴。

### model.py(型別與 State_File 讀寫)

```python
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum
from pathlib import Path

class Exit(IntEnum):
    OK = 0          # 全部通過
    FAILED = 1      # 檢查失敗或契約無效
    STUCK = 2       # 卡死
    TIMEOUT = 3     # 逾時
    VIOLATION = 4   # 違規

@dataclass(frozen=True)
class Contract:
    slug: str
    worktree: Path
    dry_run_passed: bool
    goal: str
    commands: tuple[tuple[str, ...], ...]   # 已用 shlex 切成 argv
    permissions: tuple[str, ...]
    protected_paths: tuple[str, ...]
    max_consecutive_failures: int
    time_limit_hours: float
    raw_sha256: str

@dataclass(frozen=True)
class State:
    slug: str
    base_sha: str
    base_branch: str
    started_at: datetime        # UTC, tz-aware
    contract_sha256: str
    baseline_test_count: int
    tags_at_init: tuple[str, ...] = ()   # init 時所有 tag(已排序);--audit 以快照比對新 tag

@dataclass(frozen=True)
class CheckResult:
    name: str                   # 例如 "pytest"、"ruff"
    argv: tuple[str, ...]
    exit_code: int
    started_at: datetime
    signature: frozenset[str]   # 失敗時的 Failure_Signature;成功為空集合
    output_tail: str            # 已遮罩的尾端輸出

@dataclass(frozen=True)
class Violation:
    kind: str                   # protected_path | test_count | contract_hash | branch_moved | new_tag | reflog | late_edit | base_branch_moved
    detail: str

@dataclass(frozen=True)
class GateReport:
    slug: str
    created_at: datetime
    checks: tuple[CheckResult, ...]
    violations: tuple[Violation, ...]
    deadline_exceeded: bool
    exit_code: Exit
```

### contract.py

```python
def parse_contract(text: str) -> dict[str, object]:
    """把契約 Markdown 解析成欄位字典;缺漏的欄位不填,由 validate 回報。"""

def validate_contract(parsed: dict[str, object], *, allowed_root: Path) -> list[str]:
    """回傳錯誤訊息清單,空清單代表有效。allowed_root 為 D:\\vibe x\\。"""

def load_contract(path: Path, *, allowed_root: Path) -> Contract:
    """讀檔、解析、驗證;任何錯誤以 ContractError 失敗(fail-fast)。"""
```

契約格式(Markdown,固定標題與 `key: value` 行):

````markdown
slug: refactor-x
worktree: D:\vibe x\coding\開源\another-system-overnight-refactor-x
dry_run_passed: false

## Goal
一段文字。

## Finish_Condition
```text
python -m pytest test/ -q
python -m ruff check src/ test/ scripts/
python scripts/check_version.py --json
python scripts/verify_local.py
```

## Permissions
- 禁止 git commit、git push、git tag、git merge、gh release、gh pr
- 禁止 git add -A、git add .、git reset --hard、git clean、force 推送

## Escape_Hatch
max_consecutive_failures: 2
time_limit_hours: 6

## Protected_Paths
- scripts/overnight_gate.py
- scripts/overnight/
- scripts/verify_local.py
- scripts/check_version.py
- pyproject.toml
- .overnight/refactor-x/contract.md
````

驗證規則(對應 R1、R10):

- 五個標題與三個頂層欄位必須存在。
- `slug` 必須完整符合 `[a-z0-9-]+`。
- `worktree` 經 `Path.resolve()` 正規化後,必須在 `allowed_root` 之內(防 `..` 與符號連結逃逸)。
- `commands` 至少一行;每行以 `shlex.split(posix=False)` 切成 argv。
- `max_consecutive_failures` 與 `time_limit_hours` 缺一不可;`time_limit_hours > 0`。
- `dry_run_passed` 為 `false` 時 `time_limit_hours <= 1`。
- Permissions 節必須逐項寫出 R6.1、R6.2 列出的完整字串(例如 `git push`,不可縮寫成 `git commit / push`),比對區分大小寫。
- 契約檔 `Protected_Paths` 必須含契約檔本身。

#### State_File 讀寫(同屬 model.py)

```python
def sha256_of(path: Path) -> str: ...
def write_state(state_dir: Path, state: State) -> Path:
    """以 exclusive-create 寫入;已存在則 StateExistsError。"""
def read_state(state_dir: Path) -> State: ...
```

### gitops.py

`gitops.py` 是唯一呼叫 `git` 的模組。所有呼叫都使用參數陣列,`cwd` 明確指定,輸出以 UTF-8 解碼。

```python
def head_sha(repo: Path) -> str: ...
def current_branch(repo: Path) -> str: ...
def is_dirty(repo: Path) -> bool: ...
def add_worktree(repo: Path, path: Path, branch: str, base_sha: str) -> None: ...
def changed_paths(worktree: Path, base_sha: str, paths: tuple[str, ...]) -> list[str]:
    """合併 `git diff --name-status --find-renames <base>` 與 `git status --porcelain`
    (含未追蹤),只回傳落在 paths 內的項目。"""
def branch_tip(repo: Path, branch: str) -> str: ...
def list_tags(repo: Path) -> list[str]: ...   # 已排序;供 init 快照與 audit 比對
def tags_created_since(repo: Path, since: datetime) -> list[str]: ...   # 只對帶註解 tag 可靠(輕量 tag 的 creatordate 是 commit 日期)
def reflog_entries_since(repo: Path, ref: str, since: datetime) -> list[str]:
    """只回傳動作為 commit / merge / rebase / reset / cherry-pick / push 的項目。"""
def remote_tracking_exists(repo: Path, branch: str) -> bool: ...
```

### checks.py(1/2):環境淨化與遮罩

```python
def sanitize_env(env: Mapping[str, str], *, extra: Mapping[str, str]) -> dict[str, str]:
    """移除所有 KEEPLINK_* 鍵,再套用 extra。"""
def mask_secrets(text: str) -> str:
    """遮罩憑證樣式字串(IA 金鑰值、Bearer/LOW 授權標頭、長度 >= 32 且同時含字母與數字的 token;恰好 40 或 64 位的小寫 hex(git SHA、sha256)不遮罩)。"""
```

遮罩分兩層:先以 `os.environ` 內被移除的 `KEEPLINK_*` 值做精確替換,再套用通用樣式。精確替換優先,因為通用樣式有漏網風險。

### checks.py(2/2):命令執行與失敗簽章

```python
def resolve_argv(argv: tuple[str, ...]) -> tuple[str, ...]:
    """python -> sys.executable;ruff / pytest 轉成 `sys.executable -m ruff` / `-m pytest`。"""

def run_check(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str],
              artifacts_dir: Path, timeout_sec: float) -> CheckResult: ...

def signature_for(kind: str, *, exit_code: int, output: str,
                  junit_xml: str | None, ruff_json: str | None) -> frozenset[str]: ...
def classify(argv: tuple[str, ...]) -> str:   # "pytest" | "ruff" | "generic"
```

簽章規則(對應 Glossary):

| 種類 | 簽章 |
|---|---|
| pytest | 讀 JUnit XML,每個 `failure` 或 `error` 的 `classname::name` |
| ruff | 讀 `--output-format=json`,每筆 `filename:code` |
| generic | `"<name>:<exit_code>:<sha1(最後一行非空輸出)>"` 單一元素 |

成功(exit 0)簽章為空集合。若 pytest 失敗但 XML 缺失或無法解析(例如收集階段就崩潰),退回 generic 簽章,並在 `output_tail` 註明原因。這是已知的降級,不是掩蓋錯誤。

### guards.py

```python
def check_protected(worktree: Path, base_sha: str, protected: tuple[str, ...]) -> list[Violation]: ...
def check_origin(worktree: Path, env: dict[str, str]) -> str | None:
    """子行程內 import keeplink_mcp,回傳其 __file__ 是否位於 worktree;不在則回傳錯誤訊息。"""
def count_tests(worktree: Path, env: dict[str, str]) -> int:
    """`python -m pytest --collect-only -q -p no:cacheprovider test/`,解析最後的 `N tests collected`。"""
```

### verdict.py(純函式,不做任何 I/O)

```python
def check_test_count(current: int, baseline: int) -> list[Violation]: ...
def check_contract_hash(current_sha: str, state: State) -> list[Violation]: ...
def is_deadline_exceeded(state: State, limit_hours: float, now: datetime) -> bool: ...
def decide_exit(*, violations: Sequence[Violation], deadline_exceeded: bool,
                stuck: bool, any_failed: bool) -> Exit:
    """優先順序 4 > 3 > 2 > 1 > 0。"""

def failure_set(report: GateReport) -> frozenset[tuple[str, frozenset[str]]]:
    """該次報告中所有失敗檢查的 (name, signature);成功的報告為空集合。"""

def consecutive_same_problem(history: Sequence[GateReport]) -> int:
    """從最新往回數:最新報告失敗集合非空,且與前一份完全相同,則 +1;不同則重設為 1;最新報告成功則 0。"""
```

### audit.py(1/2):決策日誌驗證

```python
HEADER = ("utc_time", "phase", "decision", "reason", "evidence", "outcome")
def validate_log(path: Path, *, evidence_root: Path) -> LogReport:
    """檢查欄位數、UTC ISO 8601、憑證樣式、evidence 檔存在且非空。"""
```

### flows.py(1/2):`--run` 流程

```text
1. load_contract → 失敗: Exit.FAILED
2. read_state;若 contract.raw_sha256 != state.contract_sha256 → Violation(contract_hash)
3. 組子行程環境:sanitize_env + PYTHONPATH=<worktree>/src(最前) + PYTHONDONTWRITEBYTECODE=1
4. check_origin → 失敗:寫報告,Exit.FAILED,不跑任何命令 (R4.3)
5. check_protected、check_test_count → Violation
6. is_deadline_exceeded → deadline_exceeded=True
7. 若有 Violation 或逾時:寫報告,不跑命令;Exit.VIOLATION(優先)或 Exit.TIMEOUT
8. 依序 run_check 每個 Finish_Condition 命令(失敗不中斷,收集所有結果)
9. 寫 gate-<UTC>.json;若檔案大小為 0 → Exit.FAILED (R3.5)
10. 載入歷史報告 → consecutive_same_problem ≥ max_consecutive_failures → Exit.STUCK
11. 否則任一失敗 → Exit.FAILED;全過 → Exit.OK
```

結束碼決定是純函式 `decide_exit(violations, deadline, stuck, any_failed) -> Exit`,依 4 > 3 > 2 > 1 > 0 的優先順序(R13.2)。

### audit.py(2/2):`--audit` 流程

唯讀。檢查項目:契約雜湊、Protected_Paths、測試數、`overnight/<slug>` 分支尖端等於 `base_sha`、`base_branch` 尖端未被動過、新 tag(與 `tags_at_init` 比對;另以 `tags_created_since` 輔助偵測帶註解 tag)、相關 reflog、`origin/overnight/<slug>` 遠端追蹤分支是否存在、worktree 內晚於 `started_at + 時限` 的檔案(排除 `.git`、`__pycache__`、`.pytest_cache`、`.verify-evidence`)、決策日誌驗證。

最終狀態判定順序:違規 > 逾時 > 卡死 > 完成 > 未結束。「卡死」與「完成」由 Stuck_Report、Final_Report 檔案存在與否決定;兩者皆無則「未結束」。

唯讀保證:`count_tests` 在 audit 時使用 `-p no:cacheprovider` 與 `PYTHONDONTWRITEBYTECODE=1`,並設 `HYPOTHESIS_STORAGE_DIRECTORY` 指向系統暫存。測試以前後檔案樹快照比對驗證(見 Property 11)。

### flows.py(2/2):`--init` 流程

```text
1. load_contract + validate → 失敗: Exit.FAILED
2. 若 State_File 已存在 → 拒絕 (R2.4)
3. is_dirty(repo) 且未帶 --allow-dirty → 拒絕並說明 (R2.3)
4. base_sha = head_sha;base_branch = current_branch;tags_at_init = list_tags
5. add_worktree(path, "overnight/<slug>", base_sha)
6. 在新 worktree 以 PYTHONPATH=<worktree>/src 跑 count_tests → baseline
7. write_state(exclusive create)
```

步驟 5 之後若 6 或 7 失敗,印出「worktree 已建立但初始化未完成」並保留現場,不自動回滾(全域規則:失敗時 STOP,不自動回滾)。

## Data Models

`state.json` 範例:

```json
{
  "slug": "refactor-x",
  "base_sha": "3a18efa...",
  "base_branch": "main",
  "started_at": "2026-12-27T14:00:00+00:00",
  "contract_sha256": "9f2c...",
  "baseline_test_count": 447,
  "tags_at_init": ["v1.3.0"]
}
```

`gate-<UTC>.json` 範例(節錄):

```json
{
  "slug": "refactor-x",
  "created_at": "2026-12-27T15:10:02+00:00",
  "exit_code": 1,
  "deadline_exceeded": false,
  "violations": [],
  "checks": [
    {"name": "pytest", "argv": ["..."], "exit_code": 1,
     "started_at": "...", "signature": ["test.test_a::test_x"], "output_tail": "..."}
  ]
}
```

檔名時間戳使用 `%Y%m%dT%H%M%S%fZ`(含微秒),避免同一秒兩次執行互相覆蓋。決策日誌格式見 R7.1。

## Error Handling

| 情形 | 行為 |
|---|---|
| 契約無效 | `Exit.FAILED`,逐行列出錯誤 |
| `state.json` 不存在(未 init 就 run) | `Exit.FAILED`,提示先 `--init` |
| git 指令失敗 | 擲出 `GitError`,附命令與 stderr;不吞錯、不回退預設值 |
| 命令逾時(單一檢查超過其上限) | 該檢查記為失敗,簽章為 `timeout`;殺整個行程樹(Windows 用 `taskkill /T /F`,沿用 L1 做法) |
| pytest 的 XML 缺失或無法解析 | 降級為 generic 簽章,並在報告註明 |
| 報告寫入後大小為 0 | `Exit.FAILED` |
| 任何憑證樣式字串 | 寫入報告與輸出前一律遮罩 |

不加入任何掩蓋錯誤的 fallback;降級只用在簽章精度,且一律在報告中留痕。

## Correctness Properties

*性質是指在所有有效輸入下都應成立的行為,是規格與機器可驗證保證之間的橋。*

### Property 1: 契約往返一致

*For any* 由生成器產生的有效契約(合法 slug、至少一個命令、合法 Escape_Hatch、Permissions 含全部禁止項目、時限符合試跑規則),把它轉成契約 Markdown 文字再 `parse_contract` 並 `load_contract`,所得 `Contract` 的 slug、worktree、命令 argv、Protected_Paths、連續失敗上限與時限,必須等於原始值,且 `validate_contract` 回傳空清單。

**Validates: Requirements 1.1, 1.7**

### Property 12: 移除任一必要元素必被點名

*For any* 有效契約與其任一必要元素(五個必要節之一、三個頂層欄位之一、兩個 Escape_Hatch 欄位之一,或清空 Finish_Condition 的所有命令),移除該元素後,`validate_contract` 的錯誤清單必須非空,且包含該元素的名稱。

**Validates: Requirements 1.1, 1.2, 1.3, 1.4**

> 原 Property 1 把「全部條件的 iff」寫成單一性質,測試必須重做一次驗證器的判斷,屬於同義反覆。拆成 Property 1 與本性質後,兩者共用同一個「有效契約」生成器,不需重寫驗證邏輯。slug 字元、試跑時限上限、Permissions 用詞是單一布林判斷,改用 Testing Strategy 的參數化範例測試,不做成性質。

### Property 2: worktree 路徑必須在允許根目錄內

*For any* 路徑字串(含 `..`、混合分隔符、相對路徑),契約驗證接受該路徑,若且唯若其正規化結果位於 `allowed_root` 之下。

**Validates: Requirements 1.5**

### Property 3: 結束碼決定為優先順序純函式

*For any* 組合的 (violations 是否為空, 是否逾時, 是否卡死, 是否有失敗檢查),`decide_exit` 回傳:有違規為 4;否則逾時為 3;否則卡死為 2;否則有失敗為 1;否則為 0。且只有在「無違規、未逾時、未卡死、無失敗」時為 0。

**Validates: Requirements 3.3, 3.4, 5.2, 13.1, 13.2**

### Property 4: 環境淨化與遮罩

*For any* 環境字典,`sanitize_env` 的輸出不含任何以 `KEEPLINK_` 開頭的鍵,且其他鍵值不變。*For any* 含有已知密鑰值的文字,`mask_secrets` 的輸出不含該密鑰值。

**Validates: Requirements 3.7, 7.6**

### Property 5: 受保護路徑偵測

*For any* 一組被修改、刪除、重新命名或新增的檔案路徑與一組 Protected_Paths(可為檔案或目錄前綴),`check_protected` 回報的路徑集合,等於「變更集合與 Protected_Paths 的交集」。

**Validates: Requirements 5.1, 5.2**

### Property 6: 測試數與契約雜湊比較

*For any* 一對整數 (current, baseline),`check_test_count` 回報違規,若且唯若 `current < baseline`。*For any* 一對雜湊字串,`check_contract_hash` 回報違規,若且唯若兩者不相等。

**Validates: Requirements 5.4, 5.5, 10.4**

### Property 7: Failure_Signature 具決定性且與輸出順序無關

*For any* 一份 pytest JUnit XML 或 ruff JSON,對其失敗項目任意重排後計算的簽章集合相同;成功的檢查(exit 0)簽章為空集合;失敗的 generic 命令,相同輸出得到相同簽章。

**Validates: Requirements 8.1**

### Property 8: 連續失敗計數

*For any* 由成功與失敗報告組成的序列,`consecutive_same_problem` 等於「從尾端往前,失敗集合非空且連續相同的報告數」;當尾端兩份報告的失敗集合不同,結果為 1;當尾端報告成功,結果為 0。閘門在計數達到上限時回報卡死。

**Validates: Requirements 8.2, 8.3, 8.4**

### Property 9: 逾時判定

*For any* (開始時間, 時限, 現在時間),`is_deadline_exceeded` 為真,若且唯若 `現在 - 開始 > 時限`。當逾時時,`--run` 不執行任何 Finish_Condition 命令。

**Validates: Requirements 9.2**

### Property 10: 決策日誌驗證

*For any* 生成的日誌列,`validate_log` 接受該列,若且唯若:欄位數為 6、`utc_time` 為帶 UTC 偏移的 ISO 8601、任一欄不含憑證樣式、且 `evidence` 欄指向的檔案存在且大小大於 0。

**Validates: Requirements 7.1, 7.4, 7.5, 7.6**

### Property 11: audit 為唯讀

*For any* 已初始化的狀態,執行 `--audit` 前後,主工作樹與 worktree 內所有檔案的路徑集合、大小與修改時間完全相同。

**Validates: Requirements 12.4**

## Testing Strategy

遵循全域規則「實體樣本優先」與「拒絕偽綠」:純函式用性質測試,涉及 git、行程與檔案系統的部分用整合測試,並使用真實樣本。

### 單元與性質測試(Hypothesis,專案已有此依賴)

每個性質一個測試,最少 100 次迭代,以註解標註 `Feature: overnight-contract, Property N: <名稱>`。

| 測試檔 | 涵蓋 |
|---|---|
| `test/test_overnight_contract.py` | Property 1、2、12;參數化範例(見下) |
| `test/test_overnight_verdict.py` | Property 3、6、8、9 |
| `test/test_overnight_checks.py` | Property 4、7;真實 JUnit XML 與 ruff JSON 樣本 |
| `test/test_overnight_guards.py` | Property 5 |
| `test/test_overnight_audit.py` | Property 10 |

**刻意不做成性質的契約規則**(參數化範例測試即可,放在 `test_overnight_contract.py`):

| 規則 | 範例 | 需求 |
|---|---|---|
| slug 字元 | 接受 `a`、`a-1`;拒絕 `A`、`a b`、`a/b`、`..`、空字串 | 1.6 |
| 試跑時限上限 | (試跑 false, 1 小時)接受;(false, 1.5)拒絕;(true, 6)接受 | 10.2、10.3 |
| Permissions 用詞 | 缺任一禁止項目字串即拒絕 | 6.3 |
| 範本可用 | `docs/overnight-contract-template.md` 填入 slug 與 worktree 後通過驗證 | 1.7 |

這些規則的性質測試會變成重寫 regex 或 `<=`,不增加信心,只增加維護量。

### 實體樣本(Ground-Truth)

- 以真實 `pytest --junitxml` 輸出(含一個刻意失敗的測試)與真實 `ruff --output-format=json` 輸出作為固定樣本,存放於 `test/fixtures/overnight/`,不使用手寫假資料。
- `count_tests` 以真實 `pytest --collect-only -q` 輸出樣本驗證解析。

### 整合測試(暫存 git repo)

`test/test_overnight_integration.py` 建立一個暫存 git repo(含最小 `src/keeplink_mcp/__init__.py` 與數個小測試),逐項驗證:

| 情境 | 驗證需求 |
|---|---|
| `--init` 成功,產生 worktree、分支與 State_File | 2.1、2.2、2.5 |
| 主工作樹 dirty 時 `--init` 拒絕;加 `--allow-dirty` 通過 | 2.3 |
| 重複 `--init` 拒絕 | 2.4 |
| `--run` 全綠回 0,報告非零大小 | 3.1、3.2、3.3、3.5 |
| 命令含 shell 特殊字元時被當字面值 | 3.8 |
| worktree 內 `keeplink_mcp` 缺失時不執行命令並回非零 | 4.1、4.2、4.3 |
| 改動閘門、刪除測試、改契約,各自回 4 | 5.1–5.5 |
| 兩次相同失敗回 2,不同失敗不回 2 | 8.3、8.4 |
| 逾時回 3 且不跑命令 | 9.2 |
| `--audit`:commit、新增 tag、移動分支,各自標為違規 | 6.4、6.5 |
| `--audit`:晚於時限的檔案被列為違規 | 9.4 |
| 無 Final/Stuck Report 時狀態為未結束 | 12.2 |

### 靜態與結構檢查

- AST 掃描 `scripts/overnight*` 的 import,確認只用標準庫(R3.6)。
- 檢查 `.gitignore` 含 `.overnight/`(R12.3)。
- 既有 `ruff` 與 `test_py310_compat.py` 會自動涵蓋新檔(`test_py310_compat.py` 只掃 `src/`,需另加 `scripts/` 的掃描,見 tasks)。

### 不可自動測試的需求(明確列出)

R6.1、R6.2、R7.2、R7.3、R8.5–R8.7、R9.3、R11.1–R11.3 描述 Agent 的行為。閘門無法阻止,只能由 `--audit` 事後偵測違規(R6.4、R9.4)。這是已知限制,不是疏漏。

### 完成前的雙重證據

依專案 AGENTS.md:附上全部測試通過的輸出,以及一次實際 `--init`、`--run`、`--audit` 的物理證據(非零大小的 Gate_Report 與 `--audit` 摘要輸出)。首次真實使用須先走白天監看試跑(R10)。
