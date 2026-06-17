"""Config loading and validation via Pydantic models."""

import logging
import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator

logger = logging.getLogger(__name__)

KNOWN_TEMPLATES = {"TEMPLATE_GENERIC", "TEMPLATE_CCPA", "TEMPLATE_CONFIRMATION_REQUIRED"}

# Container defaults; overridable via env so local/CI/container behave identically.
DEFAULT_CONFIG_PATH = "/app/config.yaml"
DEFAULT_DATABASE_PATH = "/app/state.db"


def get_config_path() -> str:
    """Resolve the config file path from CONFIG_PATH, defaulting to the container layout."""
    return os.environ.get("CONFIG_PATH", DEFAULT_CONFIG_PATH)


def get_database_path() -> str:
    """Resolve the SQLite DB path from DATABASE_PATH, defaulting to the container layout."""
    return os.environ.get("DATABASE_PATH", DEFAULT_DATABASE_PATH)


class Address(BaseModel):
    street: str
    city: str
    state: str
    zip: str


class ProfileConfig(BaseModel):
    first_name: str
    last_name: str
    email: str
    phone: str = ""
    addresses: list[Address]

    @field_validator("addresses")
    @classmethod
    def at_least_one_address(cls, v: list[Address]) -> list[Address]:
        if len(v) < 1:
            msg = "profile.addresses: at least one address is required"
            raise ValueError(msg)
        return v


class EmailConfig(BaseModel):
    smtp_host: str
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: SecretStr = SecretStr("")
    imap_poll_interval_seconds: int = 900
    default_template: str = "TEMPLATE_GENERIC"

    @field_validator("default_template")
    @classmethod
    def valid_template(cls, v: str) -> str:
        if v not in KNOWN_TEMPLATES:
            msg = f"email.default_template: '{v}' is not a known template. Valid: {sorted(KNOWN_TEMPLATES)}"
            raise ValueError(msg)
        return v


class ScheduleConfig(BaseModel):
    cron: str = "0 9 1 * *"
    batch_size: int = 10
    inter_request_delay_seconds: int = 5
    re_lists_after_days: int = 30


class CaptchaConfig(BaseModel):
    provider: str = "capsolver"
    api_key: SecretStr = SecretStr("")


class OptionsConfig(BaseModel):
    screenshot_on_error: bool = False
    dry_run: bool = False
    log_level: str = "INFO"
    # "text" for human-readable logs (default) or "json" for structured output.
    log_format: str = "text"
    validate_urls: bool = True
    # When set, all /api/* routes require this key via the X-API-Key header.
    # Empty = auth disabled (a startup warning is logged).
    dashboard_api_key: SecretStr = SecretStr("")

    @field_validator("log_format")
    @classmethod
    def valid_log_format(cls, v: str) -> str:
        if v not in {"text", "json"}:
            msg = f"options.log_format: '{v}' is not valid. Use 'text' or 'json'."
            raise ValueError(msg)
        return v


class Config(BaseModel):
    profile: ProfileConfig
    email: EmailConfig
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    captcha: CaptchaConfig = Field(default_factory=CaptchaConfig)
    options: OptionsConfig = Field(default_factory=OptionsConfig)


# Secret env vars override the corresponding (section, key) in the YAML, so the
# config file can stay secret-free. Env always wins (12-factor).
_SECRET_ENV: dict[tuple[str, str], str] = {
    ("email", "smtp_password"): "SMTP_PASSWORD",
    ("email", "imap_password"): "IMAP_PASSWORD",
    ("captcha", "api_key"): "CAPSOLVER_API_KEY",
    ("options", "dashboard_api_key"): "DASHBOARD_API_KEY",
}


def _warn_if_world_readable(config_path: Path) -> None:
    """Warn if the config file is group/other-accessible — it may hold secrets."""
    try:
        mode = config_path.stat().st_mode
    except OSError:
        return
    if mode & 0o077:
        logger.warning(
            "Config file %s is group/other-readable (mode %o) and may contain "
            "secrets. Restrict it with: chmod 600 %s",
            config_path,
            mode & 0o777,
            config_path,
        )


def _apply_secret_env(raw: dict[str, Any]) -> None:
    """Override secret fields in the raw config from environment variables."""
    for (section, key), env_name in _SECRET_ENV.items():
        value = os.environ.get(env_name)
        if not value:
            continue
        existing = raw.get(section)
        if not isinstance(existing, dict):
            existing = {}
            raw[section] = existing
        existing[key] = value


def load_config(path: str) -> Config:
    """Load and validate config from a YAML file.

    Args:
        path: Path to the config YAML file.

    Returns:
        Validated Config instance.

    Raises:
        FileNotFoundError: If the config file does not exist.
        ValueError: If required fields are missing or invalid.
    """
    config_path = Path(path)
    if not config_path.exists():
        msg = f"Config file not found: {config_path.resolve()}"
        raise FileNotFoundError(msg)

    _warn_if_world_readable(config_path)

    raw: dict[str, Any] = yaml.safe_load(config_path.read_text()) or {}

    # Top-level section validation
    for section in ("profile", "email"):
        if section not in raw or raw[section] is None:
            msg = f"Missing required config section: '{section}'"
            raise ValueError(msg)

    # Secrets may come from the environment instead of the YAML file.
    _apply_secret_env(raw)

    try:
        config = Config.model_validate(raw)
    except Exception as e:
        logger.error("Config validation failed: %s", e)
        raise

    logger.info(
        "Config loaded: profile=%s %s <%s>",
        config.profile.first_name,
        config.profile.last_name,
        config.profile.email,
    )
    return config
