# Project Gotchas

> Verified, reproducible traps only (cap: <= 150 lines / <= 20 entries).
- **[2026-11-07] Never Move Pushed Release Tags**: Moved git tag v1.2.0 pointed to an older commit than the published artifact -> Retagging an already pushed tag creates local/remote tag drift -> Never move a pushed tag; delete only unuploaded draft releases if needed and publish a new patch version (Ref: `scripts/check_version.py`)
- **[2026-10-11] Per-Command Git Identity Without Editing Local Config**: Automated runs inherit stale repo-local user.name/email that overrides global git config -> git config --local takes precedence over --global in the same repository -> Pass identity per command via git -c user.name=... -c user.email=... without mutating repo .git/config (Ref: `.git/config`)
- **[2026-10-11] Run No-LLM Boundary Test in Clean .venv**: test_no_llm_client_module_exists fails when executed under global Python -> Test asserts find_spec("openai") is None and global site-packages contains openai -> Always run pytest inside the isolated project .venv (Ref: `test/`)
