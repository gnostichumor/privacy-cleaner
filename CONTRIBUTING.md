# Contributing to privacy-cleaner

Thanks for your interest in contributing! This guide covers how to set up a
development environment, the checks your changes must pass, and the conventions
this project follows.

> **Authoritative reference:** [`AGENTS.md`](AGENTS.md) is the primary
> reference for architecture, the module map, per-module exports/coverage,
> conventions, and the "do not modify" list. Read it before making changes.

## Prerequisites

- **Python 3.12** (the venv and the Docker image are both pinned to 3.12).
- **Docker** (for `docker compose` lifecycle and the container smoke test).

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
playwright install --with-deps chromium
```

Install the pre-commit hooks once so checks run automatically on commit:

```bash
pre-commit install
```

## The development gate

Run the full gate before committing — it must pass:

```bash
make check
```

`make check` runs, in order:

- **ruff** — lint plus format check (`make fmt` auto-fixes).
- **mypy** — strict type checking over `app/`.
- **pytest** — the test suite with coverage; it **fails under 80% coverage**.

A single test can be run directly, e.g.:

```bash
.venv/bin/python -m pytest tests/test_browser_engine.py::test_name
```

## Conventions

- **All-async in `app/`.** No synchronous I/O in application code.
- **Raise, don't swallow.** Log at the call site before re-raising; every
  module uses `logging.getLogger(__name__)`.
- **Full type annotations.** mypy runs in strict mode; annotate everything.
- **Test-driven development.** Write tests first; use the doubles in
  `tests/fixtures/` rather than hand-rolling mocks.

## Branch & PR workflow

1. Create a feature branch off `main`.
2. Make your changes with focused, atomic commits.
3. Ensure `make check` passes locally.
4. Open a pull request against `main`.
5. CI must be green before a PR can merge.

By contributing you agree that your contributions are licensed under the
project's [MIT License](LICENSE).
