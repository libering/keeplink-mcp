"""Unit tests for the helpers in scripts/verify_local.py (the loop itself is run by hand)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_local.py"
_spec = importlib.util.spec_from_file_location("verify_local", _SCRIPT)
verify_local = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify_local)


def test_write_evidence_writes_nonempty_json(tmp_path: Path) -> None:
    path = verify_local.write_evidence([{"check": "x", "ok": True}], tmp_path)
    assert path.stat().st_size > 0
    assert json.loads(path.read_text(encoding="utf-8"))[0]["check"] == "x"


def test_write_evidence_rejects_empty_result(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(verify_local.json, "dumps", lambda *a, **k: "")
    with pytest.raises(RuntimeError, match="empty"):
        verify_local.write_evidence([], tmp_path)


def test_free_port_is_usable_int() -> None:
    assert 1024 <= verify_local.free_port() <= 65535


def test_wait_ready_raises_when_process_died() -> None:
    class Dead:
        returncode = 3

        def poll(self) -> int:
            return 3

    with pytest.raises(RuntimeError, match="exited early"):
        verify_local.wait_ready("http://127.0.0.1:1", Dead())
