"""Tests for scripts/overnight/model.py (State I/O, Exit codes, sha256_of)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts.overnight.model import (
    STATE_FILENAME,
    Exit,
    State,
    StateExistsError,
    read_state,
    sha256_of,
    write_state,
)


def _make_state(**overrides) -> State:
    fields = {
        "slug": "night-run-1",
        "base_sha": "a" * 40,
        "base_branch": "main",
        "started_at": datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=timezone.utc),
        "contract_sha256": "b" * 64,
        "baseline_test_count": 123,
    }
    fields.update(overrides)
    return State(**fields)


def test_state_roundtrip_equal(tmp_path):
    state = _make_state()
    target = write_state(tmp_path / "run", state)
    assert target == tmp_path / "run" / STATE_FILENAME
    assert target.stat().st_size > 0
    loaded = read_state(tmp_path / "run")
    assert loaded == state
    assert loaded.started_at.utcoffset() == timedelta(0)


def test_state_roundtrip_all_fields(tmp_path):
    state = _make_state(base_branch="feat/長夜", baseline_test_count=0)
    write_state(tmp_path, state)
    loaded = read_state(tmp_path)
    assert loaded.base_branch == "feat/長夜"
    assert loaded.baseline_test_count == 0
    assert loaded.slug == state.slug
    assert loaded.base_sha == state.base_sha
    assert loaded.contract_sha256 == state.contract_sha256


def test_non_utc_aware_datetime_normalized_to_utc(tmp_path):
    tz8 = timezone(timedelta(hours=8))
    local = datetime(2026, 5, 6, 10, 0, 0, tzinfo=tz8)
    write_state(tmp_path, _make_state(started_at=local))
    loaded = read_state(tmp_path)
    assert loaded.started_at == local
    assert loaded.started_at.utcoffset() == timedelta(0)
    raw = json.loads((tmp_path / STATE_FILENAME).read_text(encoding="utf-8"))
    assert raw["started_at"].endswith("+00:00")


def test_tags_at_init_roundtrip(tmp_path):
    state = _make_state(tags_at_init=("v1.0.0", "v1.3.0"))
    write_state(tmp_path, state)
    raw = json.loads((tmp_path / STATE_FILENAME).read_text(encoding="utf-8"))
    assert raw["tags_at_init"] == ["v1.0.0", "v1.3.0"]
    loaded = read_state(tmp_path)
    assert loaded == state
    assert isinstance(loaded.tags_at_init, tuple)


def test_tags_at_init_defaults_to_empty():
    assert _make_state().tags_at_init == ()


def test_legacy_state_without_tags_at_init_reads_as_empty(tmp_path):
    write_state(tmp_path, _make_state(tags_at_init=("v9",)))
    path = tmp_path / STATE_FILENAME
    raw = json.loads(path.read_text(encoding="utf-8"))
    del raw["tags_at_init"]
    path.write_text(json.dumps(raw), encoding="utf-8")
    loaded = read_state(tmp_path)
    assert loaded.tags_at_init == ()
    assert loaded == _make_state()


def test_second_write_raises_and_keeps_original(tmp_path):
    first = _make_state()
    write_state(tmp_path, first)
    before = (tmp_path / STATE_FILENAME).read_bytes()
    with pytest.raises(StateExistsError):
        write_state(tmp_path, _make_state(slug="other", baseline_test_count=9))
    assert (tmp_path / STATE_FILENAME).read_bytes() == before
    assert read_state(tmp_path) == first


def test_state_exists_error_is_file_exists_error():
    assert issubclass(StateExistsError, FileExistsError)


def test_naive_datetime_rejected_without_writing(tmp_path):
    naive = datetime(2026, 1, 2, 3, 4, 5)
    with pytest.raises(ValueError):
        write_state(tmp_path, _make_state(started_at=naive))
    assert not (tmp_path / STATE_FILENAME).exists()


def test_exit_values_fixed():
    assert int(Exit.OK) == 0
    assert int(Exit.FAILED) == 1
    assert int(Exit.STUCK) == 2
    assert int(Exit.TIMEOUT) == 3
    assert int(Exit.VIOLATION) == 4
    assert {m.name: m.value for m in Exit} == {
        "OK": 0,
        "FAILED": 1,
        "STUCK": 2,
        "TIMEOUT": 3,
        "VIOLATION": 4,
    }


def test_sha256_of_matches_independent_digest(tmp_path):
    data = b"overnight\x00\xff" * 200_000  # > 1 MiB, exercises chunking
    path = tmp_path / "blob.bin"
    path.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert sha256_of(path) == expected
    assert len(expected) == 64


def test_sha256_of_empty_file(tmp_path):
    path = tmp_path / "empty"
    path.write_bytes(b"")
    assert sha256_of(path) == hashlib.sha256(b"").hexdigest()
