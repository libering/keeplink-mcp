# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.3.0] - 2026-12-26

### Added
- `archive_and_cite` supports a `wikitext` citation format (Wikipedia `{{cite web}}` with `archive-url`, `archive-date` and `url-status`). (#17)
- Authenticated SPN2 saves: when `KEEPLINK_IA_ACCESS_KEY` and `KEEPLINK_IA_SECRET_KEY` are both set, saves use the SPN2 API with `LOW` authorization. If only one key is set, KeepLink logs a warning and falls back to anonymous saves. (#21)

### Fixed
- Rate limiter: a lone waiter no longer times out. `TokenBucket.acquire` computes the wait and sleeps under its deadline instead of waiting on an event only another caller could set. (#24)
- Rate limiter: the bucket now refills `KEEPLINK_RATE_LIMIT_TOKENS` per `KEEPLINK_RATE_LIMIT_INTERVAL_SEC` (default 7 per 60 s), as documented in ADR-006. It previously refilled one token per interval. (#24)
- Rate-limited tasks are deferred without incrementing `retry_count`, so local throttling no longer consumes the retry budget. (#24)
- `BlockedSiteError` and `NoCDXRecordFound` are classified as non-retryable. (#24)
- SPN2 responses with HTTP 200 and `status: error` (e.g. `error:too-many-daily-captures`) are treated as failures on submit and poll. (#21)
- URL validation rejects URLs with embedded credentials and private or local hosts; Docker Compose publishes the API port on `127.0.0.1` only. (#18)
- Console logs go to stderr so MCP stdio output stays clean. (#19)

### Changed
- Architecture notes moved from `handoverbook.md` to `docs/architecture-and-adr.md`; `handoverbook.md` is retired. (#20)
- Documented verified Internet Archive egress, SPN2 and test-infrastructure gotchas in `GOTCHAS.md`. (#23)

[1.3.0]: https://github.com/libering/keeplink-mcp/compare/v1.2.1...v1.3.0
