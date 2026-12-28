# Project Agent Rules (AGENTS.md)

- **Repo Navigation**: Read [docs/architecture-and-adr.md](./docs/architecture-and-adr.md) (ADR-001..008, env vars, v2.0+ roadmap), [GOTCHAS.md](./GOTCHAS.md), and [docs/version-gate-cli-contract.md](./docs/version-gate-cli-contract.md) before modifying architecture or release gates.
- **Version Gate**: `python scripts/check_version.py --json` checks `__init__.py` (`__version__`) against `README.md` plus `pyproject.toml` / `api/app.py` structural wiring (no `handoverbook.md` dependency).

- **Verify Loop**: `python scripts/verify_local.py` starts the real service, drives the API, writes evidence to `.verify-evidence/`; details in [docs/verify-keeplink.md](./docs/verify-keeplink.md). Attach its output before claiming done.
- **Overnight Contract**: unattended agent runs go through `python scripts/overnight_gate.py`; steps and exit codes in [docs/overnight-contract.md](./docs/overnight-contract.md).
<!-- CATEGORY_RULES_START:open_source -->
# 🤖 AI 助手規則 (開源專案)

<engineering_standards>
- ALWAYS apply Ponytail YAGNI + glue-coding reuse: prefer stdlib and mature packages; NEVER vendor/copy third-party source into the repo.
- ALWAYS prefer AST complexity checks over blind LOC (soft `< 500` lines/file, `<= 50` lines/fn); follow Interface-First, Deep Modules (push concurrency/cleanup down), and Fail-Fast without fake fallback hacks.
- ALWAYS work in small verifiable increments (One Module at a Time; New Feature = New Module) and keep unrelated refactors out of the current diff.
- ALWAYS follow language standard conventions (PEP8/Ruff/ESLint/Prettier), public API docstrings/JSDoc, UTF-8 I/O, and UTC + ISO 8601 timestamps.
- ALWAYS enforce Toulmin Debugging (Grounds -> Warrant -> Claim) and STOP/re-evaluate after 2 consecutive failed fix attempts on the same bug.
- ALWAYS verify parsers/binary/file logic against real-world samples (Dual-Evidence: automated tests + physical output); NEVER write mock-only false-green tests or weaken/skip existing tests alongside `src/` fixes.
- ALWAYS verify dependency license compatibility with the repo `LICENSE`, use Conventional Commits, and follow Fork/PR + DCO (`git commit -s`) upstream.
- ALWAYS run project linters/formatters and automated tests before tagging or releasing.
</engineering_standards>
<!-- CATEGORY_RULES_END -->
