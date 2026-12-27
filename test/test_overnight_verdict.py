"""Property tests for scripts/overnight/verdict.py.

Sections are appended per property (3, 6, 8, 9). Add new ones above the
final marker.
"""

from __future__ import annotations

import inspect
import itertools
from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from scripts.overnight.model import CheckResult, Exit, GateReport, State, Violation
from scripts.overnight.verdict import (
    check_contract_hash,
    check_test_count,
    consecutive_same_problem,
    decide_exit,
    is_deadline_exceeded,
)

# ---------------------------------------------------------------------------
# SHARED HELPERS / STRATEGIES
# ---------------------------------------------------------------------------

_KINDS = (
    "protected_path",
    "test_count",
    "contract_hash",
    "branch_moved",
    "new_tag",
    "reflog",
    "late_edit",
    "base_branch_moved",
)

violation_st = st.builds(
    Violation,
    kind=st.sampled_from(_KINDS),
    detail=st.text(max_size=20),
)
violations_st = st.lists(violation_st, min_size=0, max_size=3)

# ---------------------------------------------------------------------------
# PROPERTY 3: 結束碼決定為優先順序純函式
# ---------------------------------------------------------------------------


def _oracle(has_violations: bool, deadline: bool, stuck: bool, failed: bool) -> int:
    """Independent expectation: literal priority 4 > 3 > 2 > 1 > 0."""
    if has_violations:
        return 4
    if deadline:
        return 3
    if stuck:
        return 2
    if failed:
        return 1
    return 0


def _make_violations(has_violations: bool) -> list[Violation]:
    return [Violation("late_edit", "x")] if has_violations else []


def _assert_exit(result: Exit, expected: int, clean: bool) -> None:
    assert isinstance(result, Exit)
    assert 0 <= int(result) <= 4
    assert int(result) == expected
    assert (int(result) == 0) == clean


# Feature: overnight-contract, Property 3: 結束碼決定為優先順序純函式
# Validates: Requirements 3.3, 3.4, 5.2, 13.1, 13.2
@pytest.mark.parametrize(
    ("has_violations", "deadline", "stuck", "failed"),
    list(itertools.product([False, True], repeat=4)),
)
def test_property3_decide_exit_exhaustive(has_violations, deadline, stuck, failed):
    result = decide_exit(
        violations=_make_violations(has_violations),
        deadline_exceeded=deadline,
        stuck=stuck,
        any_failed=failed,
    )
    clean = not (has_violations or deadline or stuck or failed)
    _assert_exit(result, _oracle(has_violations, deadline, stuck, failed), clean)


# Feature: overnight-contract, Property 3: 結束碼決定為優先順序純函式
# Validates: Requirements 3.3, 3.4, 5.2, 13.1, 13.2
@settings(max_examples=100, deadline=None)
@given(
    violations=violations_st,
    deadline=st.booleans(),
    stuck=st.booleans(),
    failed=st.booleans(),
)
def test_property3_decide_exit_priority(violations, deadline, stuck, failed):
    result = decide_exit(
        violations=violations,
        deadline_exceeded=deadline,
        stuck=stuck,
        any_failed=failed,
    )
    has_v = len(violations) > 0
    clean = not (has_v or deadline or stuck or failed)
    _assert_exit(result, _oracle(has_v, deadline, stuck, failed), clean)


# ---------------------------------------------------------------------------
# PROPERTY 6: 測試數與契約雜湊比較
# ---------------------------------------------------------------------------

_count_st = st.integers(min_value=0, max_value=10_000)
_sha_st = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
_UTC_START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _state_with(sha: str) -> State:
    return State(
        slug="s",
        base_sha="a" * 40,
        base_branch="main",
        started_at=_UTC_START,
        contract_sha256=sha,
        baseline_test_count=0,
    )


# Feature: overnight-contract, Property 6: 測試數與契約雜湊比較
# Validates: Requirements 5.4, 5.5, 10.4
@settings(max_examples=100, deadline=None)
@given(current=_count_st, baseline=_count_st)
def test_property6_test_count(current, baseline):
    result = check_test_count(current, baseline)
    if current < baseline:
        assert len(result) > 0
        for v in result:
            assert isinstance(v, Violation)
            assert v.kind == "test_count"
            assert str(current) in v.detail
            assert str(baseline) in v.detail
    else:
        assert result == []


# Feature: overnight-contract, Property 6: 測試數與契約雜湊比較
# Validates: Requirements 5.4, 5.5, 10.4
@pytest.mark.parametrize(
    ("current", "baseline", "violates"),
    [(5, 5, False), (7, 0, False), (0, 0, False), (9, 10, True), (0, 1, True)],
)
def test_property6_test_count_edges(current, baseline, violates):
    assert (len(check_test_count(current, baseline)) > 0) is violates


# Feature: overnight-contract, Property 6: 測試數與契約雜湊比較
# Validates: Requirements 5.4, 5.5, 10.4
@settings(max_examples=100, deadline=None)
@given(recorded=_sha_st, other=_sha_st, same=st.booleans())
def test_property6_contract_hash(recorded, other, same):
    current = recorded if same else other
    result = check_contract_hash(current, _state_with(recorded))
    if current != recorded:
        assert len(result) > 0
        assert all(isinstance(v, Violation) for v in result)
        assert all(v.kind == "contract_hash" for v in result)
    else:
        assert result == []


# Feature: overnight-contract, Property 6: 測試數與契約雜湊比較
# Validates: Requirements 5.4, 5.5, 10.4
def test_property6_contract_hash_is_case_sensitive():
    # verdict.py compares with plain `!=`; sha256_of always emits lowercase,
    # so an uppercase digest of the same bytes is reported as a violation.
    digest = "ab" * 32
    result = check_contract_hash(digest.upper(), _state_with(digest))
    assert [v.kind for v in result] == ["contract_hash"]


# ---------------------------------------------------------------------------
# PROPERTY 8: 連續失敗計數
# ---------------------------------------------------------------------------

_E = frozenset()


def make_report(failures: dict[str, frozenset[str]]) -> GateReport:
    """One CheckResult per name; an empty signature means the check passed."""
    checks = tuple(
        CheckResult(
            name=name,
            argv=(name,),
            exit_code=1 if sig else 0,
            started_at=_UTC_START,
            signature=sig,
            output_tail="",
        )
        for name, sig in failures.items()
    )
    failed = any(c.exit_code != 0 for c in checks)
    return GateReport("s", _UTC_START, checks, (), False, Exit.FAILED if failed else Exit.OK)


_PASS = {"pytest": _E}
_A = {"pytest": frozenset({"a"})}
_AB = {"pytest": frozenset({"a", "b"})}
_AX = {"pytest": frozenset({"a"}), "ruff": frozenset({"x"})}
_X = {"ruff": frozenset({"x"})}
_A_RUFF_OK = {"pytest": frozenset({"a"}), "ruff": _E}  # same failures as _A
_POOL = [_PASS, _A, _AB, _AX, _X, _A_RUFF_OK, {}]


def _failing(report: GateReport) -> frozenset:
    return frozenset((c.name, c.signature) for c in report.checks if c.exit_code != 0)


def _p8_oracle(history: list[GateReport]) -> int:
    if not history or not _failing(history[-1]):
        return 0
    newest = _failing(history[-1])
    count = 0
    for report in reversed(history):
        if _failing(report) != newest:
            break
        count += 1
    return count


_history_st = st.lists(st.sampled_from(_POOL), min_size=0, max_size=8).map(
    lambda pats: [make_report(p) for p in pats]
)


# Feature: overnight-contract, Property 8: 連續失敗計數
# Validates: Requirements 8.2, 8.3, 8.4
@settings(max_examples=200, deadline=None)
@given(history=_history_st)
def test_property8_matches_oracle(history):
    assert consecutive_same_problem(history) == _p8_oracle(history)


# Feature: overnight-contract, Property 8: 連續失敗計數
# Validates: Requirements 8.2, 8.3, 8.4
@pytest.mark.parametrize(
    ("patterns", "expected"),
    [
        ([_A, _A], 2),
        ([_A, _AB], 1),
        ([_A, _PASS], 0),
        ([_PASS, _A, _A, _A], 3),
        ([_A, _AB, _AB], 2),
        ([], 0),
        ([_A, _A_RUFF_OK], 2),
    ],
)
def test_property8_examples(patterns, expected):
    assert consecutive_same_problem([make_report(p) for p in patterns]) == expected


# Feature: overnight-contract, Property 8: 連續失敗計數
# Validates: Requirements 8.2, 8.3, 8.4
def test_property8_limit_two_is_reached_by_two_identical():
    # The stuck decision for max_consecutive_failures=2 lives in the flow;
    # here we only pin the count the flow compares against.
    assert consecutive_same_problem([make_report(_A), make_report(_A)]) >= 2


# Feature: overnight-contract, Property 8: 連續失敗計數
# Validates: Requirements 8.1, 8.2
@settings(max_examples=100, deadline=None)
@given(history=_history_st, data=st.data())
def test_property8_independent_of_check_order(history, data):
    expected = consecutive_same_problem(history)
    shuffled = list(history)
    for idx in (len(shuffled) - 1, len(shuffled) - 2):
        if idx < 0:
            continue
        rep = shuffled[idx]
        order = data.draw(st.permutations(rep.checks))
        shuffled[idx] = GateReport(
            rep.slug, rep.created_at, tuple(order), rep.violations,
            rep.deadline_exceeded, rep.exit_code,
        )
    assert consecutive_same_problem(shuffled) == expected


# Feature: overnight-contract, Property 8: 連續失敗計數
# Validates: Requirements 8.2
def test_property8_takes_only_history():
    params = list(inspect.signature(consecutive_same_problem).parameters)
    assert params == ["history"]

# ---------------------------------------------------------------------------
# PROPERTY 9: 逾時判定
# ---------------------------------------------------------------------------
# The R9.2 consequence (when exceeded, --run runs no Finish_Condition command)
# belongs to the flow tests (task 9.2), not here.

_P9_LIMIT_HOURS = 1.0
_P9_PLUS8 = timezone(timedelta(hours=8))


def _p9_state(started_at: datetime) -> State:
    return State(
        slug="s",
        base_sha="a" * 40,
        base_branch="main",
        started_at=started_at,
        contract_sha256="0" * 64,
        baseline_test_count=0,
    )


_started_st = st.datetimes(
    min_value=datetime(2026, 1, 1),
    max_value=datetime(2027, 12, 31),
    timezones=st.just(timezone.utc),
)
_limit_st = st.floats(min_value=0.01, max_value=24, allow_nan=False, allow_infinity=False)
_offset_st = st.floats(
    min_value=-3600, max_value=200_000, allow_nan=False, allow_infinity=False
)


# Feature: overnight-contract, Property 9: 逾時判定
# Validates: Requirements 9.2
@settings(max_examples=200, deadline=None)
@given(started=_started_st, limit=_limit_st, offset=_offset_st)
def test_property9_matches_oracle(started, limit, offset):
    now = started + timedelta(seconds=offset)
    elapsed = (now - started).total_seconds()
    expected = elapsed > limit * 3600
    assert is_deadline_exceeded(_p9_state(started), limit, now) is expected


# Feature: overnight-contract, Property 9: 逾時判定
# Validates: Requirements 9.2
@settings(max_examples=100, deadline=None)
@given(started=_started_st, limit=_limit_st, offset=_offset_st)
def test_property9_timezone_offset_invariant(started, limit, offset):
    now = started + timedelta(seconds=offset)
    base = is_deadline_exceeded(_p9_state(started), limit, now)
    shifted = is_deadline_exceeded(
        _p9_state(started.astimezone(_P9_PLUS8)), limit, now.astimezone(_P9_PLUS8)
    )
    assert shifted is base


# Feature: overnight-contract, Property 9: 逾時判定
# Validates: Requirements 9.2
def test_property9_boundary_exactly_at_limit_not_exceeded():
    now = _UTC_START + timedelta(hours=_P9_LIMIT_HOURS)
    assert is_deadline_exceeded(_p9_state(_UTC_START), _P9_LIMIT_HOURS, now) is False


# Feature: overnight-contract, Property 9: 逾時判定
# Validates: Requirements 9.2
def test_property9_one_microsecond_after_limit_exceeded():
    now = _UTC_START + timedelta(hours=_P9_LIMIT_HOURS, microseconds=1)
    assert is_deadline_exceeded(_p9_state(_UTC_START), _P9_LIMIT_HOURS, now) is True


# Feature: overnight-contract, Property 9: 逾時判定
# Validates: Requirements 9.2
def test_property9_now_before_start_not_exceeded():
    now = _UTC_START - timedelta(seconds=1)
    assert is_deadline_exceeded(_p9_state(_UTC_START), _P9_LIMIT_HOURS, now) is False


# Feature: overnight-contract, Property 9: 逾時判定
# Validates: Requirements 9.2
def test_property9_naive_now_raises():
    naive_now = datetime(2026, 1, 1, 0, 30)
    with pytest.raises(ValueError):
        is_deadline_exceeded(_p9_state(_UTC_START), _P9_LIMIT_HOURS, naive_now)


# Feature: overnight-contract, Property 9: 逾時判定
# Validates: Requirements 9.2
def test_property9_naive_started_at_raises():
    # model.State does not validate tz-awareness; verdict.py rejects it.
    state = _p9_state(datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        is_deadline_exceeded(state, _P9_LIMIT_HOURS, _UTC_START)


# ---------------------------------------------------------------------------
# END OF FILE
# ---------------------------------------------------------------------------
