# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- API-key authentication required on all `/api/*` routes when configured.
- Environment-based configuration with secrets stored as `SecretStr`.
- `.dockerignore` to keep build context small and avoid leaking local files.
- Env-driven `CONFIG_PATH` and `DATABASE_PATH` settings.
- Supply-chain security CI: Dependabot, pip-audit, detect-secrets, Trivy,
  and a `CODEOWNERS` file.
- Structured JSON logging.
- Deep `/readyz` readiness probe that checks DB and scheduler health.
- Per-broker and per-run failure surfacing with PII redaction.
- Background job queue backing `/api/submit`.
- `docker-compose` healthcheck targeting `/readyz`.
- End-to-end container smoke test in CI.
- Governance files: `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`.

### Changed

- Dashboard bound to loopback; secret environment variables passed through
  explicitly rather than inherited.
- Configuration loading moved to environment-driven, secret-aware models.
