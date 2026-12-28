"""Property tests for scripts/overnight/audit.py (Decision_Log validation).

Sections are appended per property (10). Add new ones above the final marker.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from scripts.overnight.audit import validate_log

_WORD = st.text(alphabet="abcdefghij ", min_size=1, max_size=12).filter(
    lambda s: s.strip()
)
_GOOD_TIMES = (
    "2025-01-02T03:04:05+00:00",
    "2025-01-02T03:04:05Z",
    "2025-01-02T03:04:05.123456+00:00",
)
_BAD_TIMES = (
    "yesterday",
    "2025-01-02T03:04:05",  # naive
    "2025-01-02T03:04:05+08:00",  # non-UTC offset
    "2025-13-45T99:00:00+00:00",
)
# Synthetic credential-shaped strings; none is a real secret.
_SECRETS = (
    "Authorization: Bearer abcdefgh12345678",
    "Bearer abcdefgh12345678",
    "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hL3nR6uX9a",  # 40-char token run
)
_EVIDENCE = ("good.txt", "empty.txt", "missing.txt", "../outside.txt")


@st.composite
def _rows(draw):
    """One log line plus the expected verdict, derived from the spec only."""
    columns = draw(st.sampled_from((6, 6, 6, 5, 7)))
    fields = [draw(_WORD) for _ in range(columns)]
    time_ok = draw(st.booleans())
    fields[0] = draw(st.sampled_from(_GOOD_TIMES if time_ok else _BAD_TIMES))
    evidence = draw(st.sampled_from(_EVIDENCE))
    if columns == 6:
        fields[4] = evidence
    secret = draw(st.booleans())
    if secret:
        # Never overwrite the evidence slot, or the verdict would be mislabeled.
        slots = [i for i in range(1, columns) if not (columns == 6 and i == 4)]
        slot = draw(st.sampled_from(slots))
        fields[slot] = draw(st.sampled_from(_SECRETS))
    accepted = columns == 6 and time_ok and not secret and evidence == "good.txt"
    return "\t".join(fields), accepted


# Feature: overnight-contract, Property 10: 決策日誌驗證
# **Validates: Requirements 7.1, 7.4, 7.5, 7.6**
@settings(max_examples=150, deadline=None)
@given(_rows())
def test_property_10_decision_log_validation(row):
    line, accepted = row
    header = "\t".join(
        ("utc_time", "phase", "decision", "reason", "evidence", "outcome")
    )
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base / "evidence"
        root.mkdir()
        (root / "good.txt").write_text("proof", encoding="utf-8")
        (root / "empty.txt").write_bytes(b"")
        (base / "outside.txt").write_text("proof", encoding="utf-8")
        log = base / "decision-log.tsv"
        log.write_text(header + "\n" + line + "\n", encoding="utf-8")
        report = validate_log(log, evidence_root=root)
    assert report.rows == 1
    assert report.ok is accepted, (line, report)


# --- end of sections ---
