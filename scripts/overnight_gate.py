"""Overnight gate CLI: argparse dispatch only. Logic lives in scripts/overnight/.

CONTRACT is a contract file path, or a bare slug resolved to
<repo_root>/.overnight/<slug>/contract.md. allowed_root (worktree sandbox) is
$OVERNIGHT_ALLOWED_ROOT, else the nearest ancestor directory named "vibe x",
else repo_root. Exit codes: 0 ok, 1 failed, 2 stuck, 3 timeout, 4 violation.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:  # script run directly: sys.path[0] is scripts/
    sys.path.insert(0, str(REPO_ROOT))

from scripts.overnight import audit_flow, flows  # noqa: E402
from scripts.overnight.contract import ContractError, load_contract  # noqa: E402
from scripts.overnight.model import Exit  # noqa: E402


def resolve_allowed_root(repo_root: Path) -> Path:
    env = os.environ.get("OVERNIGHT_ALLOWED_ROOT")
    if env:
        return Path(env).resolve()
    for parent in repo_root.parents:
        if parent.name.lower() == "vibe x":
            return parent
    return repo_root


def resolve_contract(arg: str, repo_root: Path) -> Path:
    path = Path(arg)
    if path.suffix or path.exists() or len(path.parts) > 1:
        return path
    return repo_root / flows.STATE_ROOT / arg / "contract.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-contract", action="store_true", help="validate the contract only")
    mode.add_argument("--init", action="store_true", help="create worktree and State_File")
    mode.add_argument("--run", action="store_true", help="run one gate pass")
    mode.add_argument("--audit", action="store_true", help="read-only post-night audit")
    parser.add_argument("--allow-dirty", action="store_true", help="with --init: allow dirty tree")
    parser.add_argument("contract", metavar="CONTRACT", help="contract path or slug")
    args = parser.parse_args(argv)
    kw = {"repo_root": REPO_ROOT, "allowed_root": resolve_allowed_root(REPO_ROOT)}
    path = resolve_contract(args.contract, REPO_ROOT)
    if args.check_contract:
        try:
            load_contract(path, allowed_root=kw["allowed_root"])
        except ContractError as exc:
            print(exc, file=sys.stderr)
            return int(Exit.FAILED)
        print("contract OK", file=sys.stderr)
        return int(Exit.OK)
    if args.init:
        return int(flows.run_init(path, allow_dirty=args.allow_dirty, **kw))
    if args.run:
        return int(flows.run_gate(path, **kw))
    return int(audit_flow.run_audit(path, **kw))


if __name__ == "__main__":
    sys.exit(main())
