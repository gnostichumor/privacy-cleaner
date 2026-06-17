"""Tests for app.config — Pydantic config models and load_config()."""

import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.config import KNOWN_TEMPLATES, Config, load_config


def _write_config(data: dict[str, Any], dirpath: str) -> str:
    """Helper: write a dict as YAML to a temp file. Returns the file path."""
    # Use a temp dir so the filename is inside it
    target = Path(dirpath) / "config.yaml"
    target.write_text(yaml.dump(data))
    return str(target)


# ---------------------------------------------------------------------------
# Config model construction
# ---------------------------------------------------------------------------


def test_config_loads_and_returns_correct_types() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "phone": "555-1234",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {
            "smtp_host": "smtp.example.com",
            "smtp_port": 587,
            "smtp_user": "jane",
            "smtp_password": "test-password",  # pragma: allowlist secret
            "imap_host": "imap.example.com",
            "imap_user": "jane",
            "imap_password": "test-password",  # pragma: allowlist secret
        },
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)

    assert isinstance(config, Config)
    assert config.profile.first_name == "Jane"
    assert config.profile.last_name == "Doe"
    assert config.profile.email == "jane@example.com"
    assert config.profile.phone == "555-1234"
    assert config.email.smtp_host == "smtp.example.com"
    assert config.email.smtp_port == 587
    # defaults
    assert config.email.imap_poll_interval_seconds == 900
    assert config.email.default_template == "TEMPLATE_GENERIC"
    assert config.schedule.cron == "0 9 1 * *"
    assert config.schedule.batch_size == 10
    assert config.schedule.inter_request_delay_seconds == 5
    assert config.schedule.re_lists_after_days == 30
    assert config.captcha.provider == "capsolver"
    assert config.captcha.api_key.get_secret_value() == ""
    assert config.options.screenshot_on_error is False
    assert config.options.dry_run is False
    assert config.options.log_level == "INFO"


def test_missing_profile_field_raises_error() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            # missing last_name
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        with pytest.raises(Exception) as exc_info:
            load_config(path)
    # The error should mention the missing field
    assert "last_name" in str(exc_info.value)


def test_missing_profile_section_raises_value_error() -> None:
    data = {
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        with pytest.raises(ValueError, match="profile"):
            load_config(path)


def test_missing_email_section_raises_value_error() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        with pytest.raises(ValueError, match="email"):
            load_config(path)


def test_empty_addresses_list_raises_validation_error() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        with pytest.raises(Exception) as exc_info:
            load_config(path)
    assert "address" in str(exc_info.value).lower()


def test_default_template_invalid_value_raises_error() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com", "default_template": "INVALID_TEMPLATE"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        with pytest.raises(Exception) as exc_info:
            load_config(path)
    assert "INVALID_TEMPLATE" in str(exc_info.value)


def test_batch_size_defaults_to_10_when_omitted() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    assert config.schedule.batch_size == 10


def test_cron_defaults_when_omitted() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    assert config.schedule.cron == "0 9 1 * *"


def test_re_lists_after_days_accessible() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    assert config.schedule.re_lists_after_days == 30


def test_file_not_found_raises() -> None:
    with pytest.raises(FileNotFoundError):
        load_config("/nonexistent/config.yaml")


def test_config_json_dump() -> None:
    """Smoke: ensure model_dump_json works."""
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    result = config.model_dump_json(indent=2)
    assert "Jane" in result
    assert "smtp.example.com" in result


def test_known_templates_contains_expected() -> None:
    assert "TEMPLATE_GENERIC" in KNOWN_TEMPLATES
    assert "TEMPLATE_CCPA" in KNOWN_TEMPLATES
    assert "TEMPLATE_CONFIRMATION_REQUIRED" in KNOWN_TEMPLATES


def test_pydantic_coerces_types() -> None:
    """String values that look like ints should be coerced to int."""
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {
            "smtp_host": "smtp.example.com",
            "smtp_port": "587",  # str, should coerce to int
        },
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    assert config.email.smtp_port == 587  # str "587" coerced to int


def test_overridden_schedule_values() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
        "schedule": {
            "cron": "0 12 15 * *",
            "batch_size": 20,
            "inter_request_delay_seconds": 10,
            "re_lists_after_days": 60,
        },
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    assert config.schedule.cron == "0 12 15 * *"
    assert config.schedule.batch_size == 20
    assert config.schedule.inter_request_delay_seconds == 10
    assert config.schedule.re_lists_after_days == 60


def test_imap_poll_interval_defaults_to_900_when_omitted() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    assert config.email.imap_poll_interval_seconds == 900


def test_imap_poll_interval_override() -> None:
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {
            "smtp_host": "smtp.example.com",
            "imap_poll_interval_seconds": 300,
        },
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)
    assert config.email.imap_poll_interval_seconds == 300


# ---------------------------------------------------------------------------
# Secret handling
# ---------------------------------------------------------------------------


def test_secret_fields_are_masked_but_retrievable() -> None:
    from pydantic import SecretStr

    from app.config import CaptchaConfig, EmailConfig

    email = EmailConfig(
        smtp_host="smtp.example.com",
        smtp_password=SecretStr("smtp-topsecret"),  # pragma: allowlist secret
        imap_password=SecretStr("imap-topsecret"),  # pragma: allowlist secret
    )
    captcha = CaptchaConfig(api_key=SecretStr("capsolver-topsecret"))  # pragma: allowlist secret

    blob = (
        repr(email)
        + str(email)
        + email.model_dump_json()
        + repr(captcha)
        + captcha.model_dump_json()
    )
    # Secrets must never appear in reprs/logs/dumps.
    assert "smtp-topsecret" not in blob
    assert "imap-topsecret" not in blob
    assert "capsolver-topsecret" not in blob

    # ...but the real value is retrievable for use at the call site.
    assert email.smtp_password.get_secret_value() == "smtp-topsecret"
    assert email.imap_password.get_secret_value() == "imap-topsecret"
    assert captcha.api_key.get_secret_value() == "capsolver-topsecret"


def test_secrets_sourced_from_env_override_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_PASSWORD", "env-smtp")  # pragma: allowlist secret
    monkeypatch.setenv("IMAP_PASSWORD", "env-imap")  # pragma: allowlist secret
    monkeypatch.setenv("CAPSOLVER_API_KEY", "env-capsolver")  # pragma: allowlist secret
    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        # No secrets in the YAML at all.
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        config = load_config(path)

    assert config.email.smtp_password.get_secret_value() == "env-smtp"
    assert config.email.imap_password.get_secret_value() == "env-imap"
    assert config.captcha.api_key.get_secret_value() == "env-capsolver"


def test_world_readable_config_warns(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    import os

    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        os.chmod(path, 0o644)  # group- and world-readable
        with caplog.at_level(logging.WARNING, logger="app.config"):
            load_config(path)
    assert any("readable" in r.getMessage().lower() for r in caplog.records)


def test_owner_only_config_does_not_warn(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    import os

    data = {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_config(data, tmp)
        os.chmod(path, 0o600)  # owner-only
        with caplog.at_level(logging.WARNING, logger="app.config"):
            load_config(path)
    assert not any("readable" in r.getMessage().lower() for r in caplog.records)


def test_get_config_path_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without CONFIG_PATH set, the container default is returned."""
    from app.config import DEFAULT_CONFIG_PATH, get_config_path

    monkeypatch.delenv("CONFIG_PATH", raising=False)
    assert get_config_path() == DEFAULT_CONFIG_PATH


def test_get_config_path_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """CONFIG_PATH overrides the default."""
    from app.config import get_config_path

    monkeypatch.setenv("CONFIG_PATH", "/tmp/custom-config.yaml")
    assert get_config_path() == "/tmp/custom-config.yaml"


def test_get_database_path_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without DATABASE_PATH set, the container default is returned."""
    from app.config import DEFAULT_DATABASE_PATH, get_database_path

    monkeypatch.delenv("DATABASE_PATH", raising=False)
    assert get_database_path() == DEFAULT_DATABASE_PATH


def test_get_database_path_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """DATABASE_PATH overrides the default."""
    from app.config import get_database_path

    monkeypatch.setenv("DATABASE_PATH", "/tmp/custom-state.db")
    assert get_database_path() == "/tmp/custom-state.db"


def test_path_defaults_match_container_layout() -> None:
    """Defaults retain the documented /app container paths."""
    from app.config import DEFAULT_CONFIG_PATH, DEFAULT_DATABASE_PATH

    assert DEFAULT_CONFIG_PATH == "/app/config.yaml"
    assert DEFAULT_DATABASE_PATH == "/app/state.db"


def _minimal_config_data() -> dict[str, Any]:
    return {
        "profile": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "addresses": [
                {"street": "123 Main St", "city": "Oakland", "state": "CA", "zip": "94612"}
            ],
        },
        "email": {"smtp_host": "smtp.example.com"},
    }


def test_log_format_defaults_to_text() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        config = load_config(_write_config(_minimal_config_data(), tmp))
    assert config.options.log_format == "text"


def test_log_format_json_accepted() -> None:
    data = _minimal_config_data()
    data["options"] = {"log_format": "json"}
    with tempfile.TemporaryDirectory() as tmp:
        config = load_config(_write_config(data, tmp))
    assert config.options.log_format == "json"


def test_log_format_invalid_rejected() -> None:
    data = _minimal_config_data()
    data["options"] = {"log_format": "xml"}
    with tempfile.TemporaryDirectory() as tmp, pytest.raises(Exception, match="log_format"):
        load_config(_write_config(data, tmp))
