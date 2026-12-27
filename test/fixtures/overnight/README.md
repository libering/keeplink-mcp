# test/fixtures/overnight

Real tool outputs (not hand-written) used by overnight-contract tests (Requirement 8.1).

## Tool versions
- Python 3.13.1 (project `.venv`)
- pytest 9.1.1
- ruff 0.16.0

## Throwaway project (temp dir outside the repo, deleted after capture)
`tests/test_sample.py` had 4 tests: `test_pass_one`, `test_pass_two` (pass),
`test_fail_deliberate` (`assert 1 + 1 == 3`), `test_error_in_fixture`
(uses a fixture that raises `RuntimeError` -> error at setup).
`lint_sample.py`:
```python
import os
import sys


def f():
    unused = 1
    return 2
```

## How each file was produced
Run from the throwaway project root, with `PYTHONUTF8=1`:

| File | Command |
|---|---|
| `pytest_junit_fail.xml` | `<venv>\Scripts\python.exe -m pytest tests --junitxml=out.xml -p no:cacheprovider -q` |
| `pytest_collect_only.txt` | `<venv>\Scripts\python.exe -m pytest --collect-only -q -p no:cacheprovider` (stdout) |
| `ruff_check.json` | `<venv>\Scripts\ruff.exe check lint_sample.py --output-format=json --no-cache --isolated` (stdout) |

## Edits after capture (structure unchanged)
- `pytest_junit_fail.xml`: the `hostname` attribute of `<testsuite>` was replaced with `"localhost"` (original machine name intentionally not recorded).
  `classname`/`name` and all other attributes untouched.
- `ruff_check.json`: `filename` values rewritten from the Windows temp path
  to `/tmp/sample/lint_sample.py`. Note: real ruff emits absolute paths, so a
  parser must use the basename (`lint_sample.py`) for signatures.
- `pytest_collect_only.txt`: unmodified.

## Expected facts (tests may assert)
- junit: `testsuite` tests=4, failures=1, errors=1, skipped=0.
  - Failing test: classname `tests.test_sample`, name `test_fail_deliberate` (`<failure>`)
  - Erroring test: classname `tests.test_sample`, name `test_error_in_fixture` (`<error>`)
  - Passing: `test_pass_one`, `test_pass_two`
- ruff: 3 violations, all in `lint_sample.py`:
  F401 (row 1, `os`), F401 (row 2, `sys`), F841 (row 6, `unused`).
  Distinct signature set: `{lint_sample.py:F401, lint_sample.py:F841}`.
- collect-only: 4 node ids (`tests/test_sample.py::<name>`); last line is
  `4 tests collected in 0.14s` (timing varies by run; count is 4).
- No credentials or personal data (regex scan for key/secret/token/password and user profile path: clean).