# KeepLink-MCP Architecture Decisions, Ubiquitous Language & Operations

> Consolidated from archived `docs/handoverbook.md` (including in-progress `ia-authenticated-save` env & security updates). Verified traps live in [../GOTCHAS.md](../GOTCHAS.md); version gate contract lives in [version-gate-cli-contract.md](./version-gate-cli-contract.md).

## 1. Architecture Decision Records (ADR-001 .. ADR-008)

- **ADR-001 — SQLite + WAL Queue (no Redis)**: Zero external services, persistent queue across restarts, sufficient for single-host `<100` QPS.
- **ADR-002 — Dual-Process Architecture**: MCP `stdio` client process proxies non-blocking (`httpx` -> `127.0.0.1:19210`) to a standalone FastAPI + BackgroundWorker daemon.
- **ADR-003 — Exponential Backoff**: `base_backoff * 2^retry_count`, capped at 5 retries (up to 16m window).
- **ADR-004 — 24h Deduplication Window**: Avoids duplicate SPN2 submissions while never blocking retries for `failed` tasks.
- **ADR-005 — Error Classification**: Retry `429` / `5xx` / network errors; fail fast on `401` / `403` and unknown errors.
- **ADR-006 — Token Bucket Rate Limiter**: Smooth bursty SPN2 load (default `7 req / 60s`, configurable vs IA's ~`15 req/min`).
- **ADR-007 — Health Check (`GET /api/health`)**: Exposes DB reachability, Worker status, and queue depth.
- **ADR-008 — Rejected Expansions (Scope Guardrails)**:
  1. Reject universal multi-backend archiver (`keeplink-v2-universal-archiver`) — collides head-on with ArchiveBox.
  2. Reject whole-site crawl orchestration (`discover_urls` / `archive_batch`) — overlaps ArchiveTeam/grab-site and shifts LLM web-discovery responsibility wrongly.
  3. Reject built-in LLM decisioning — archiving is strictly deterministic; KeepLink stays LLM-free (`archive_and_cite` generates citations deterministically without fetching pages).

## 2. Ubiquitous Language

`MCP` | `SPN2` | `WAL` | `ArchiveTask` (`pending -> processing -> success/failed`) | `Deduplication Window` (24h) | `next_retry_at` | `Error Classifier` | `Background Worker`.

## 3. Environment Variables & Security Controls

| Variable | Default | Notes |
| --- | --- | --- |
| `KEEPLINK_API_HOST` / `KEEPLINK_API_PORT` | `127.0.0.1` / `19210` | Loopback daemon bind address |
| `KEEPLINK_DB_PATH` | `./data/task.db` | SQLite WAL file path |
| `KEEPLINK_MAX_RETRIES` / `KEEPLINK_BASE_BACKOFF` | `5` / `300.0` | Retry ceiling and base backoff seconds |
| `KEEPLINK_WORKER_CONCURRENCY` / `KEEPLINK_POLL_INTERVAL` | `1` / `5.0` | Worker batch & poll cadence |
| `KEEPLINK_IA_ACCESS_KEY` / `KEEPLINK_IA_SECRET_KEY` | `—` | When both set, sends `Authorization: LOW` header for SPN2 polling; setting only one warns once (missing var name only, never key values) and falls back to anonymous path |
| `KEEPLINK_SPN2_TIMEOUT` | `120.0` | Authenticated SPN2 save polling timeout (sec) |
| `KEEPLINK_RATE_LIMIT_TOKENS` / `_INTERVAL_SEC` / `_TIMEOUT` | `7` / `60.0` / `30.0` | Worker Token Bucket quota controls |
| `KEEPLINK_LOG_LEVEL` / `KEEPLINK_LOG_FILE` / `_MAX_BYTES` / `_BACKUP_COUNT` | `INFO` / `./data/archiver.log` / `10MB` / `5` | Rotating file logger |

- **Security Invariants**: Loopback-only (`127.0.0.1`), SQLAlchemy ORM (no raw SQL), URL validation blocks `userinfo` / loopback / private IP literals / `>2048` chars (known limit: no DNS rebinding / non-standard `127.1` / CGNAT defense), IA keys live only in env + request headers (never logs/`error_message`/exceptions/return values), anonymous `web.archive.org` requests may encounter HTTP 429 on nginx edge.

- **SPN2 field observations (2026-12-24, manual probes, not automated)**:
  - Anonymous `POST https://web.archive.org/save` returns HTTP 401 (`You need to be logged in to use Save Page Now.`), so the 2022 SPN2 draft's "anonymous allowed" no longer holds. Anonymous legacy `GET /save/<url>` (the waybackpy path) was not rejected but produced no successful capture in 3 attempts (429, 523).
  - Authenticated `POST /save` reaches the SPN2 app layer, and can answer HTTP 200 with `{"status":"error","status_ext":...}` at submit time (observed `error:too-many-daily-captures`). `spn2_client` parses `status: error` on both POST and status polling (requirement 4.10). A successful authenticated capture was observed end to end on 2026-12-25 from a non-VPN egress: task `success`, `retry_count` 0, `result_url` `https://web.archive.org/web/20261225113107/https://twpf.jp/mofujiro_mofum2`.
  - Datacenter/VPN egress (`x-nid: Datacamp Limited`) got nginx-edge HTTP 429 with and without keys, so keys do not help there; residential/mobile egress reached the app layer. Causation is inferred, not confirmed by IA.
  - The read-only Availability API (`archive.org/wayback/available`) answered normally from the same blocked egress; it only finds existing snapshots and cannot create one.

## 4. CI/CD & v2.0+ Feasibility Roadmap

- **CI/CD (`ci.yml`, `publish.yml`)**: `scripts/check_version.py` gates `src/keeplink_mcp/__init__.py` against `README.md` (and `STRUCTURE_SPECS` for `pyproject.toml` + `api/app.py`). `pip-audit` runs on Python `3.13` only (`filelock>=4.2.1` requires `>=3.11`).
- **v2.0+ Phase 1 (Availability Verification)**: Read-only IA Wayback Availability API (`/wayback/available?url=`) & Common Crawl CDX lookup populating nullable `CitationResponse.alternate_snapshots`.
- **v2.0+ Phase 2 (Multi-Backend Archive)**: Extract `ArchiveBackend` Protocol, isolate `internet_archive.py`, optional best-effort `archive_today.py` (`ArchiveTask.backend` default `"internet_archive"`). Rejected: WARC site crawl, Amber (`amberlink.org`).
