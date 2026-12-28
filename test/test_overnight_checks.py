"""Tests for scripts/overnight/checks.py (environment sanitising, secret masking).

Sections:
  * Property 4: env sanitising and secret masking (task 4.2)
  * Property 7 / real-sample tests are appended by task 4.5.

All secrets are fake values generated here; real os.environ is never read.
"""

from __future__ import annotations

import sys
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.overnight.checks import (  # noqa: E402
    mask_secrets,
    sanitize_env,
    secret_values_from_env,
)

PBT = settings(max_examples=150, deadline=None)

# ---------------------------------------------------------------------------
# Property 4: 環境淨化與遮罩
# ---------------------------------------------------------------------------
# Feature: overnight-contract, Property 4: 環境淨化與遮罩
# Validates: Requirements 3.7, 7.6

_NORMAL_KEYS = ["PATH", "HOME", "PYTHONPATH", "USERPROFILE", "Temp", "LANG"]
_NEAR_MISSES = ["KEEPLINK", "MYKEEPLINK_X", "KEEPLIN_X", "KEEPLINKX", "xKEEPLINK_"]


@st.composite
def _keeplink_keys(draw: st.DrawFn) -> str:
    suffix = draw(st.sampled_from(["IA_ACCESS_KEY", "X", "Y", "TOKEN", "A_B"]))
    name = "KEEPLINK_" + suffix
    flips = draw(st.lists(st.booleans(), min_size=len(name), max_size=len(name)))
    return "".join(c.lower() if f else c.upper() for c, f in zip(name, flips))


_ENV_KEYS = st.one_of(st.sampled_from(_NORMAL_KEYS + _NEAR_MISSES), _keeplink_keys())
_ENV_VALUES = st.text(alphabet="abcXYZ019 /:._-", max_size=20)
_ENV = st.dictionaries(_ENV_KEYS, _ENV_VALUES, max_size=10)
_EXTRA = st.dictionaries(
    st.sampled_from(["KEEPLINK_BASE", "keeplink_extra", "PYTHONUTF8", "CI"]),
    _ENV_VALUES,
    max_size=4,
)


@PBT
@given(env=_ENV, extra=_EXTRA)
def test_sanitize_env_drops_keeplink_keeps_rest(env: dict, extra: dict) -> None:
    snapshot = dict(env)
    out = sanitize_env(env, extra=extra)
    assert env == snapshot  # input not mutated
    for key in out:
        if key not in extra:
            assert not key.upper().startswith("KEEPLINK_")
    for key, value in env.items():
        if key.upper().startswith("KEEPLINK_") or key in extra:
            continue
        assert out[key] == value
    for key, value in extra.items():  # documented: extra is never filtered
        assert out[key] == value


@PBT
@given(env=_ENV)
def test_sanitize_env_without_extra_has_no_keeplink_keys(env: dict) -> None:
    out = sanitize_env(env, extra={})
    assert not any(k.upper().startswith("KEEPLINK_") for k in out)
    expected = {k: v for k, v in env.items() if not k.upper().startswith("KEEPLINK_")}
    assert out == expected


# Secrets: letters/digits/punctuation, 8..64 chars, fake by construction.
_SECRET = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&()*+,-./:;<=>?@[]^_{|}~",
    min_size=8,
    max_size=64,
)
# Surrounding text restricted to short lowercase words, spaces and short paths so
# the generic >=32-char token rule can never fire on it (words <= 8 chars).
_WORD = st.text(alphabet="abcdefghij", min_size=1, max_size=8)
_PLAIN_TEXT = st.lists(
    st.one_of(_WORD, st.builds(lambda a, b: f"{a}/{b}.py", _WORD, _WORD)),
    max_size=8,
).map(" ".join)


@PBT
@given(secret=_SECRET, before=_PLAIN_TEXT, after=_PLAIN_TEXT)
def test_mask_secrets_removes_known_secret(secret: str, before: str, after: str) -> None:
    text = f"{before} {secret} {after}"
    out = mask_secrets(text, known_secrets=[secret])
    assert secret not in out


@PBT
@given(text=_PLAIN_TEXT)
def test_mask_secrets_plain_text_unchanged(text: str) -> None:
    assert mask_secrets(text) == text
    assert mask_secrets(text, known_secrets=["", ""]) == text


# --- deterministic examples ------------------------------------------------


def test_authorization_low_keeps_scheme_removes_credential() -> None:
    out = mask_secrets("Authorization: LOW abc123:def456")
    assert "LOW" in out
    assert "abc123" not in out
    assert "def456" not in out


def test_bearer_token_masked() -> None:
    out = mask_secrets("curl -H Bearer abcdefgh12345 url")
    assert "abcdefgh12345" not in out
    assert "Bearer" in out


def test_git_sha_and_sha256_survive() -> None:
    sha1 = "0123456789abcdef0123456789abcdef01234567"
    sha256 = "0123456789abcdef" * 4
    assert len(sha1) == 40 and len(sha256) == 64
    assert mask_secrets(f"commit {sha1} digest {sha256}") == f"commit {sha1} digest {sha256}"


def test_mixed_36_char_token_masked() -> None:
    token = "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xYz"
    assert len(token) == 36
    assert token not in mask_secrets(f"token={token}")


def test_ordinary_text_survives() -> None:
    for text in ("low priority", "src/keeplink_mcp/x.py"):
        assert mask_secrets(text) == text


def test_empty_known_secrets_ignored() -> None:
    assert mask_secrets("hello world", known_secrets=["", ""]) == "hello world"


def test_overlapping_secrets_longest_first() -> None:
    short, long_ = "fakesecret", "fakesecret-suffix99"
    out = mask_secrets(f"a {long_} b {short} c", known_secrets=[short, long_])
    assert short not in out
    assert "suffix99" not in out


def test_secret_values_from_env_filters_names_and_empty() -> None:
    env = {
        "KEEPLINK_IA_ACCESS_KEY": "fake-access",
        "keeplink_api_secret": "fake-secret",
        "Keeplink_Token": "fake-token",
        "KEEPLINK_EMPTY_KEY": "",
        "KEEPLINK_BASE_URL": "http://localhost",
        "OTHER_API_KEY": "unrelated",
        "PATH": "/bin",
    }
    assert sorted(secret_values_from_env(env)) == ["fake-access", "fake-secret", "fake-token"]


# ---------------------------------------------------------------------------
# Property 7: Failure_Signature 具決定性且與輸出順序無關 (task 4.5)
# ---------------------------------------------------------------------------
# Feature: overnight-contract, Property 7: Failure_Signature 具決定性且與輸出順序無關
# Validates: Requirements 8.1

import json  # noqa: E402
import re  # noqa: E402
import xml.etree.ElementTree as ET  # noqa: E402

from scripts.overnight.checks import signature_for  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "overnight"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _sig_pytest(xml: str | None, code: int = 1, output: str = "", name: str = "t") -> frozenset:
    return signature_for("pytest", exit_code=code, output=output, junit_xml=xml,
                         ruff_json=None, name=name)


def _sig_ruff(js: str | None, code: int = 1, output: str = "", name: str = "r") -> frozenset:
    return signature_for("ruff", exit_code=code, output=output, junit_xml=None,
                         ruff_json=js, name=name)


def _sig_generic(name: str, code: int, output: str) -> frozenset:
    return signature_for("generic", exit_code=code, output=output, junit_xml=None,
                         ruff_json=None, name=name)


# --- real-sample tests (Ground-Truth fixtures) ------------------------------


def test_real_junit_failures_and_errors() -> None:
    sig = _sig_pytest(_read("pytest_junit_fail.xml"), 1)
    assert sig == {"tests.test_sample::test_fail_deliberate",
                   "tests.test_sample::test_error_in_fixture"}
    assert not any("test_pass" in s for s in sig)


def test_real_junit_exit_zero_is_empty() -> None:
    assert _sig_pytest(_read("pytest_junit_fail.xml"), 0) == frozenset()


def test_real_ruff_collapses_duplicate_codes() -> None:
    sig = _sig_ruff(_read("ruff_check.json"), 1)
    assert sig == {"lint_sample.py:F401", "lint_sample.py:F841"}


def test_real_ruff_windows_paths_same_signature() -> None:
    items = json.loads(_read("ruff_check.json"))
    assert len(items) == 3
    for item in items:
        item["filename"] = "C:\\Users\\x\\proj\\lint_sample.py"
    win = _sig_ruff(json.dumps(items), 1)
    assert win == _sig_ruff(_read("ruff_check.json"), 1)
    assert win == {"lint_sample.py:F401", "lint_sample.py:F841"}


def test_real_collect_only_last_line_format() -> None:
    lines = [ln for ln in _read("pytest_collect_only.txt").splitlines() if ln.strip()]
    last = lines[-1].strip()
    assert re.match(r"^\d+ tests? collected", last)
    assert re.match(r"^(\d+)", last).group(1) == "4"


# --- Hypothesis strategies ---------------------------------------------------

_IDENT = st.text(alphabet="abcdefghijXYZ019_.", min_size=1, max_size=10)
_CASE = st.tuples(_IDENT, _IDENT, st.sampled_from(["pass", "failure", "error"]))
# At least one failing case so the structured (non-degraded) path is exercised.
_CASES = st.tuples(
    st.lists(_CASE, max_size=8),
    st.tuples(_IDENT, _IDENT, st.sampled_from(["failure", "error"])),
).map(lambda t: [*t[0], t[1]])


def _build_junit(cases: list[tuple[str, str, str]]) -> str:
    suite = ET.Element("testsuite")
    for classname, name, outcome in cases:
        case = ET.SubElement(suite, "testcase", classname=classname, name=name)
        if outcome != "pass":
            ET.SubElement(case, outcome, message="x")
    return ET.tostring(suite, encoding="unicode")


def _junit_oracle(cases: list[tuple[str, str, str]]) -> set[str]:
    return {f"{cn}::{n}" for cn, n, outcome in cases if outcome != "pass"}


# --- order independence ------------------------------------------------------


@settings(max_examples=150, deadline=None)
@given(data=st.data(), cases=_CASES)
def test_junit_signature_order_independent(data: st.DataObject, cases: list) -> None:
    shuffled = data.draw(st.permutations(cases))
    sig_a = _sig_pytest(_build_junit(cases))
    sig_b = _sig_pytest(_build_junit(list(shuffled)))
    assert sig_a == sig_b == _junit_oracle(cases)


_DIRS = st.lists(_IDENT, max_size=3)
_SEPS = st.sampled_from(["/", "\\"])
_CODE = st.sampled_from(["F401", "F841", "E501", "W291", "B008"])


@st.composite
def _diagnostic(draw: st.DrawFn) -> tuple[str, str, str]:
    """(full filename, basename, code); mixed separators on purpose."""
    base = draw(_IDENT) + ".py"
    parts = [*draw(_DIRS), base]
    sep = draw(_SEPS)
    return sep.join(parts), base, draw(_CODE)


_DIAGS = st.lists(_diagnostic(), min_size=1, max_size=10)


def _ruff_json(diags: list[tuple[str, str, str]]) -> str:
    return json.dumps([{"filename": f, "code": c, "message": "m"} for f, _b, c in diags])


@settings(max_examples=150, deadline=None)
@given(data=st.data(), diags=_DIAGS)
def test_ruff_signature_order_independent(data: st.DataObject, diags: list) -> None:
    shuffled = data.draw(st.permutations(diags))
    oracle = {f"{b}:{c}" for _f, b, c in diags}
    sig_a = _sig_ruff(_ruff_json(diags))
    sig_b = _sig_ruff(_ruff_json(list(shuffled)))
    assert sig_a == sig_b == oracle
    assert _sig_ruff(_ruff_json(diags + diags)) == oracle  # duplicates collapse


# --- success / generic / degraded ---------------------------------------------


@settings(max_examples=150, deadline=None)
@given(kind=st.sampled_from(["pytest", "ruff", "generic"]), out=st.text(max_size=60),
       xml=st.one_of(st.none(), st.text(max_size=40)),
       js=st.one_of(st.none(), st.text(max_size=40)))
def test_exit_zero_always_empty(kind: str, out: str, xml: str | None, js: str | None) -> None:
    sig = signature_for(kind, exit_code=0, output=out, junit_xml=xml, ruff_json=js, name="n")
    assert sig == frozenset()


_LINE = st.text(alphabet="abcXYZ019 :._-", min_size=1, max_size=20).filter(lambda s: s.strip())
_OUT = st.lists(st.one_of(_LINE, st.just("")), max_size=6).map("\n".join)


@settings(max_examples=150, deadline=None)
@given(name=_IDENT, code=st.integers(1, 255), out=_OUT, pad=st.integers(0, 4))
def test_generic_deterministic_and_trailing_blanks_ignored(
    name: str, code: int, out: str, pad: int
) -> None:
    first = _sig_generic(name, code, out)
    assert first == _sig_generic(name, code, out)
    assert len(first) == 1
    assert first == _sig_generic(name, code, out + "\n" * pad + "  \n" * pad)


@settings(max_examples=150, deadline=None)
@given(name=_IDENT, code=st.integers(1, 255), head=_OUT, a=_LINE, b=_LINE)
def test_generic_different_last_line_differs(
    name: str, code: int, head: str, a: str, b: str
) -> None:
    if a.strip() == b.strip():
        return
    assert _sig_generic(name, code, f"{head}\n{a}") != _sig_generic(name, code, f"{head}\n{b}")


# Garbage that can never be a well-formed report with failing testcases.
_GARBAGE = st.one_of(st.none(), st.just(""), st.just("  \n"),
                     st.text(alphabet="<>{}[]x y", max_size=30))


def _is_degraded(sig: frozenset) -> bool:
    return len(sig) == 1 and next(iter(sig)).startswith("degraded:")


@settings(max_examples=150, deadline=None)
@given(xml=_GARBAGE, out=_OUT, code=st.integers(1, 255))
def test_pytest_degraded_on_unusable_xml(xml: str | None, out: str, code: int) -> None:
    sig = _sig_pytest(xml, code, out)
    assert _is_degraded(sig)
    assert sig == _sig_pytest(xml, code, out)


@settings(max_examples=150, deadline=None)
@given(js=_GARBAGE, out=_OUT, code=st.integers(1, 255))
def test_ruff_degraded_on_non_json(js: str | None, out: str, code: int) -> None:
    sig = _sig_ruff(js, code, out)
    assert _is_degraded(sig)
    assert sig == _sig_ruff(js, code, out)


# --- end of Property 7 / signature sections (task 4.5) ---
