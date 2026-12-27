"""The shipped contract template must load once its placeholders are filled."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.overnight.contract import ContractError, load_contract

TEMPLATE = Path(__file__).resolve().parents[1] / "docs" / "overnight-contract-template.md"

DEFAULT_COMMANDS = (
    ("python", "-m", "pytest", "test/", "-q"),
    ("python", "-m", "ruff", "check", "src/", "test/", "scripts/"),
    ("python", "scripts/check_version.py", "--json"),
    ("python", "scripts/verify_local.py"),
)


def _template_text() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "contract.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_filled_template_loads(tmp_path: Path) -> None:
    worktree = tmp_path / "wt"
    text = _template_text().replace("<SLUG>", "sample-run").replace("<WORKTREE>", str(worktree))
    contract = load_contract(_write(tmp_path, text), allowed_root=tmp_path)

    assert contract.slug == "sample-run"
    assert contract.worktree == worktree.resolve()
    assert contract.dry_run_passed is False
    assert contract.max_consecutive_failures == 2
    assert contract.time_limit_hours == 1.0
    assert contract.commands == DEFAULT_COMMANDS
    assert ".overnight/sample-run/contract.md" in contract.protected_paths
    for path in ("scripts/overnight_gate.py", "scripts/overnight/", "pyproject.toml"):
        assert path in contract.protected_paths


def test_unfilled_template_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ContractError, match="slug must fully match"):
        load_contract(_write(tmp_path, _template_text()), allowed_root=tmp_path)


def test_template_without_worktree_substitution_is_rejected(tmp_path: Path) -> None:
    text = _template_text().replace("<SLUG>", "sample-run")
    with pytest.raises(ContractError, match="worktree"):
        load_contract(_write(tmp_path, text), allowed_root=tmp_path)
