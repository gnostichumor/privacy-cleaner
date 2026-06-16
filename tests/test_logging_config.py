"""Tests for app.logging_config — structured (JSON) and text logging setup."""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Generator

import pytest

from app.logging_config import JsonFormatter, setup_logging


@pytest.fixture(autouse=True)
def _restore_root_logging() -> Generator[None, None, None]:
    """setup_logging() reconfigures the root logger with force=True; snapshot and
    restore handlers/level so it can't leak into other tests' caplog."""
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    yield
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)


def _make_record(**kwargs: object) -> logging.LogRecord:
    defaults: dict[str, object] = {
        "name": "app.test",
        "level": logging.INFO,
        "pathname": __file__,
        "lineno": 10,
        "msg": "hello %s",
        "args": ("world",),
        "exc_info": None,
    }
    defaults.update(kwargs)
    return logging.LogRecord(**defaults)  # type: ignore[arg-type]


def test_json_formatter_emits_valid_json() -> None:
    parsed = json.loads(JsonFormatter().format(_make_record()))
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "app.test"
    assert parsed["message"] == "hello world"
    assert "timestamp" in parsed


def test_json_formatter_includes_exception() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = _make_record(exc_info=sys.exc_info())
    parsed = json.loads(JsonFormatter().format(record))
    assert "boom" in parsed["exception"]


def test_setup_logging_json_mode_installs_json_formatter() -> None:
    setup_logging("INFO", "json")
    root = logging.getLogger()
    assert any(isinstance(h.formatter, JsonFormatter) for h in root.handlers)


def test_setup_logging_text_mode_installs_text_formatter() -> None:
    setup_logging("DEBUG", "text")
    root = logging.getLogger()
    assert root.handlers
    assert not any(isinstance(h.formatter, JsonFormatter) for h in root.handlers)
    assert root.level == logging.DEBUG


def test_setup_logging_defaults_to_text() -> None:
    setup_logging()
    root = logging.getLogger()
    assert not any(isinstance(h.formatter, JsonFormatter) for h in root.handlers)
