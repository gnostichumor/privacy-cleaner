"""Tests for broker actions in data/brokers.yaml."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

VALID_ACTION_TYPES = {"navigate", "fill", "click", "wait", "select_option", "screenshot", "extract"}

TEMPLATE_VARS = {
    "profile_url",
    "email",
    "first_name",
    "last_name",
    "street",
    "city",
    "state",
    "zip",
    "phone",
}

CSS_SELECTOR_RE = re.compile(r"^[\w\.#\[\]=\"'\s\->:,*^$|~\s\+()]+$")


@pytest.fixture(scope="module")
def brokers_yaml() -> dict[str, Any]:
    path = Path(__file__).parent.parent / "data" / "brokers.yaml"
    data: dict[str, Any] = yaml.safe_load(path.read_text())
    assert "brokers" in data
    return data


@pytest.fixture(scope="module")
def form_brokers(brokers_yaml: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for b in brokers_yaml["brokers"] if b["method"] == "form"]


def test_every_form_broker_has_actions_field(form_brokers: list[dict[str, Any]]) -> None:
    missing = [b["name"] for b in form_brokers if "actions" not in b]
    assert not missing, f"Form brokers missing 'actions' field: {missing}"


def test_every_form_broker_has_non_null_actions(form_brokers: list[dict[str, Any]]) -> None:
    null_actions = [b["name"] for b in form_brokers if b.get("actions") is None]
    assert not null_actions, f"Form brokers with null actions: {null_actions}"


def test_actions_have_valid_types(form_brokers: list[dict[str, Any]]) -> None:
    for broker in form_brokers:
        for action in broker.get("actions", []):
            assert action["type"] in VALID_ACTION_TYPES, (
                f"{broker['name']}: invalid action type '{action['type']}'"
            )


def test_selectors_use_css_syntax(form_brokers: list[dict[str, Any]]) -> None:
    xpath_patterns = ["//", "/html", "@", "[@"]
    for broker in form_brokers:
        for action in broker.get("actions", []):
            sel = action.get("selector", "")
            for xp in xpath_patterns:
                assert xp not in sel, (
                    f"{broker['name']}: selector '{sel}' appears to use XPath syntax ({xp})"
                )


def test_template_variables_are_valid(form_brokers: list[dict[str, Any]]) -> None:
    template_re = re.compile(r"\{\{(\w+)\}\}")
    for broker in form_brokers:
        for action in broker.get("actions", []):
            value = action.get("value", "")
            if isinstance(value, str):
                vars_used = set(template_re.findall(value))
                unknown = vars_used - TEMPLATE_VARS
                assert not unknown, (
                    f"{broker['name']}: unknown template variables in '{value}': {unknown}"
                )


def test_peopleconnect_only_one_leader_with_actions(form_brokers: list[dict[str, Any]]) -> None:
    pc_brokers = [b for b in form_brokers if b.get("ownership_group") == "PeopleConnect"]
    assert len(pc_brokers) == 7, f"Expected 7 PeopleConnect brokers, got {len(pc_brokers)}"

    with_actions = [b["name"] for b in pc_brokers if b.get("actions")]
    without_actions = [b["name"] for b in pc_brokers if not b.get("actions")]

    assert len(with_actions) == 1, (
        f"PeopleConnect should have exactly 1 leader with actions. "
        f"With actions: {with_actions}, Without: {without_actions}"
    )


def test_beenverified_is_peopleconnect_leader(form_brokers: list[dict[str, Any]]) -> None:
    bv = next((b for b in form_brokers if b["name"] == "BeenVerified"), None)
    assert bv is not None, "BeenVerified not found"
    assert bv.get("actions"), "BeenVerified should have actions (group leader)"
    assert bv.get("ownership_group") == "PeopleConnect"


def test_preferred_template_set_for_confirm_required(form_brokers: list[dict[str, Any]]) -> None:
    # PeopleConnect non-leaders are skipped entirely — they don't need preferred_template
    pc_non_leaders = {
        b["name"]
        for b in form_brokers
        if b.get("ownership_group") == "PeopleConnect" and b["name"] != "BeenVerified"
    }
    requires_confirm = [
        b["name"]
        for b in form_brokers
        if b.get("requires_email_confirmation")
        and not b.get("preferred_template")
        and b["name"] not in pc_non_leaders
    ]
    assert not requires_confirm, (
        f"Brokers requiring email confirmation missing preferred_template: {requires_confirm}"
    )


def test_peopleconnect_non_leaders_have_empty_actions(form_brokers: list[dict[str, Any]]) -> None:
    pc_non_leaders = [
        b
        for b in form_brokers
        if b.get("ownership_group") == "PeopleConnect" and b["name"] != "BeenVerified"
    ]
    for b in pc_non_leaders:
        assert b.get("actions") == [], (
            f"{b['name']}: PeopleConnect non-leader should have actions: []"
        )


def test_template_resolves_with_profile_fixture(form_brokers: list[dict[str, Any]]) -> None:
    """Verify template variables resolve against a profile fixture."""
    profile = {
        "profile_url": "https://example.com/profile/123",
        "email": "test@example.com",
        "first_name": "Jane",
        "last_name": "Doe",
        "street": "123 Main St",
        "city": "Oakland",
        "state": "CA",
        "zip": "94612",
        "phone": "555-1234",
    }
    template_re = re.compile(r"\{\{(\w+)\}\}")

    for broker in form_brokers:
        for action in broker.get("actions", []):
            value = action.get("value", "")
            if isinstance(value, str):
                # All template vars in this action should be resolvable
                resolved = template_re.sub(lambda m: profile.get(m.group(1), m.group(0)), value)
                assert "{{" not in resolved, (
                    f"{broker['name']}: unresolved template in '{value}' → '{resolved}'"
                )


def test_total_form_brokers(form_brokers: list[dict[str, Any]]) -> None:
    assert len(form_brokers) == 15, f"Expected 15 form brokers, got {len(form_brokers)}"


def test_peopleconnect_brokers_count(form_brokers: list[dict[str, Any]]) -> None:
    pc = [b for b in form_brokers if b.get("ownership_group") == "PeopleConnect"]
    assert len(pc) == 7
