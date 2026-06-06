"""Tests for app/email_templates.py — Jinja2 plain-text opt-out templates."""

from __future__ import annotations

import pytest
from jinja2 import Template

from app.email_templates import (
    TEMPLATE_CCPA,
    TEMPLATE_CONFIRMATION_REQUIRED,
    TEMPLATE_GENERIC,
    TEMPLATES,
)

RENDER_ARGS: dict[str, str] = {
    "first_name": "Jane",
    "last_name": "Doe",
    "email": "jane.doe@example.com",
    "broker_name": "TestBroker",
}


def test_templates_dict_contains_all_three() -> None:
    """TEMPLATES dict has exactly the three known template keys."""
    assert set(TEMPLATES.keys()) == {
        "TEMPLATE_GENERIC",
        "TEMPLATE_CCPA",
        "TEMPLATE_CONFIRMATION_REQUIRED",
    }


def test_generic_renders_without_error() -> None:
    """TEMPLATE_GENERIC renders with all required variables."""
    result = TEMPLATE_GENERIC.render(**RENDER_ARGS)
    assert isinstance(result, str)
    assert len(result) > 50


def test_ccpa_renders_without_error() -> None:
    """TEMPLATE_CCPA renders with all required variables."""
    result = TEMPLATE_CCPA.render(**RENDER_ARGS)
    assert isinstance(result, str)
    assert len(result) > 50


def test_confirmation_renders_without_error() -> None:
    """TEMPLATE_CONFIRMATION_REQUIRED renders with all required variables."""
    result = TEMPLATE_CONFIRMATION_REQUIRED.render(**RENDER_ARGS)
    assert isinstance(result, str)
    assert len(result) > 50


def test_all_variables_substituted_in_generic() -> None:
    """TEMPLATE_GENERIC output contains each substituted value and no raw template markers."""
    result = TEMPLATE_GENERIC.render(**RENDER_ARGS)
    assert "Jane" in result
    assert "Doe" in result
    assert "jane.doe@example.com" in result
    assert "TestBroker" in result
    assert "{{" not in result


def test_all_variables_substituted_in_ccpa() -> None:
    """TEMPLATE_CCPA output contains each substituted value and no raw template markers."""
    result = TEMPLATE_CCPA.render(**RENDER_ARGS)
    assert "Jane" in result
    assert "Doe" in result
    assert "jane.doe@example.com" in result
    assert "TestBroker" in result
    assert "{{" not in result
    assert "CCPA" in result
    assert "Do Not Sell" in result


def test_all_variables_substituted_in_confirmation() -> None:
    """TEMPLATE_CONFIRMATION_REQUIRED output contains each substituted value."""
    result = TEMPLATE_CONFIRMATION_REQUIRED.render(**RENDER_ARGS)
    assert "Jane" in result
    assert "Doe" in result
    assert "jane.doe@example.com" in result
    assert "TestBroker" in result
    assert "{{" not in result


def test_all_templates_are_plain_text() -> None:
    """No template output contains HTML tags."""
    for name, template in TEMPLATES.items():
        result = template.render(**RENDER_ARGS)
        assert "<html" not in result.lower(), f"{name} contains <html>"
        assert "<p>" not in result, f"{name} contains <p>"
        assert "<br" not in result.lower(), f"{name} contains <br>"
        assert "<div" not in result, f"{name} contains <div>"


def test_templates_dict_values_are_template_instances() -> None:
    """Every value in TEMPLATES is a jinja2.Template."""
    for name, template in TEMPLATES.items():
        assert isinstance(template, Template), f"{name} is not a Template"


def test_unknown_template_key_raises_keyerror() -> None:
    """Accessing a non-existent template key raises KeyError."""
    with pytest.raises(KeyError):
        TEMPLATES["NONEXISTENT_TEMPLATE"]
