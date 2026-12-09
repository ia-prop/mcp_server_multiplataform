"""Tests for the text renderers of the Odoo endpoint results."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from odoo_mcp_multiplat.formatting import (
    render_capabilities,
    render_description,
    render_records,
    summarize_result,
)

ACCOUNT = json.loads(
    (Path(__file__).resolve().parent.parent / "examples" / "account.mcp.json").read_text(
        encoding="utf-8"
    )
)

CAPABILITIES: dict[str, Any] = {
    "user": {"id": 3, "login": "alice", "name": "Alice"},
    "scopes": ["read", "write"],
    "permissions": [
        {"model": "res.partner", "operation": "read", "action": None},
        {"model": "res.partner", "operation": "action", "action": "archive_partner"},
    ],
    "actions": [
        {
            "id": 1,
            "name": "archive_partner",
            "model": "res.partner",
            "method": "action_archive",
            "description": "Archive the selected partners",
            "scope": "write",
            "confirmation_required": True,
            "destructive": False,
            "idempotent": True,
        }
    ],
    "limits": {"default_limit": 25, "max_limit": 100},
}

DESCRIPTION_RESULT: dict[str, Any] = {
    "module": "account",
    "source": "curated",
    "description": ACCOUNT,
    "errors": [],
    "registered_actions": ["account_post"],
}


# --- render_records ---------------------------------------------------------------


def test_render_records_puts_one_record_per_line() -> None:
    records = [
        {"id": 7, "name": "Azure", "email": "azure@example.com"},
        {"id": 8, "name": "Bob"},
    ]

    text = render_records(records)

    assert text.splitlines() == [
        "2 records:",
        "#7: name=Azure | email=azure@example.com",
        "#8: name=Bob",
    ]


def test_render_records_without_records_says_so() -> None:
    assert render_records([]) == "No records."


def test_render_records_renders_json_values_booleans_and_null() -> None:
    records = [{"id": 1, "active": True, "partner_id": False, "lines": [1, 2], "note": None}]

    (line,) = render_records(records).splitlines()[1:]

    assert line == "#1: active=true | partner_id=false | lines=[1, 2] | note=null"


def test_render_records_marks_a_record_without_id() -> None:
    assert render_records([{"name": "no id"}]).splitlines()[1] == "#?: name=no id"


def test_render_records_truncates_long_values_at_80_characters() -> None:
    long_value = "x" * 200

    text = render_records([{"id": 1, "name": long_value}])

    line = text.splitlines()[1]
    assert line.startswith("#1: name=")
    assert len(line) == len("#1: name=") + 80
    assert line.endswith("...")
    assert "x" * 81 not in line


def test_render_records_replaces_base64_values_with_a_size_hint() -> None:
    base64 = "iVBORw0KGgoAAAANSUhEUgAA" * 40

    text = render_records([{"id": 1, "datas": base64, "name": "image.png"}])

    assert text.splitlines()[1] == f"#1: datas=[binary {len(base64)} chars] | name=image.png"


# --- render_description -----------------------------------------------------------


def test_render_description_covers_every_section() -> None:
    text = render_description(ACCOUNT)

    assert ACCOUNT["summary"].splitlines()[0] in text
    assert "Business objects" in text
    assert "Workflows" in text
    assert "Actions" in text
    assert "Reports" in text
    assert "Permissions" in text
    assert "Examples" in text

    business_object = ACCOUNT["business_objects"][0]
    assert business_object["model"] in text
    assert business_object["purpose"] in text
    for state in business_object["states"]:
        assert (state["name"] if isinstance(state, dict) else state) in text
    workflow = ACCOUNT["workflows"][0]
    assert workflow["name"] in text
    transition = workflow["transitions"][0]
    assert transition["action"] in text
    assert transition["to"] in text
    for action in ACCOUNT["actions"]:
        assert action["name"] in text
        assert "confirmation=" in text  # every action lists its flags
    for report in ACCOUNT["reports"]:
        assert report["name"] in text
    for permission in ACCOUNT["permissions"]:
        assert permission["name"] in text
    for example in ACCOUNT["examples"]:
        assert example["ask"] in text


def test_render_description_lists_action_flags() -> None:
    action = ACCOUNT["actions"][0]
    flags = render_description({**ACCOUNT, "actions": [action]})
    line = next(item for item in flags.splitlines() if item.startswith(f"- {action['name']} ("))

    assert f"confirmation={'required' if action['confirmation_required'] else 'none'}" in line
    assert f"idempotent={str(action['idempotent']).lower()}" in line
    assert f"destructive={str(action['destructive']).lower()}" in line


def test_render_description_skips_empty_sections() -> None:
    text = render_description(
        {
            "schema_version": 1,
            "module": "demo",
            "summary": "A small module.",
            "description": "Long text.",
        }
    )

    assert "demo: A small module." in text
    for section in ("Business objects", "Workflows", "Actions", "Reports"):
        assert section not in text


# --- render_capabilities ----------------------------------------------------------


def test_render_capabilities_lists_scopes_permissions_actions_and_limits() -> None:
    text = render_capabilities(CAPABILITIES)

    lines = text.splitlines()
    assert lines[0] == "User: Alice (alice, id 3)"
    assert "Scopes: read, write" in text
    assert "Limits: default 25 records, max 100" in text
    assert "res.partner: read" in text
    assert "res.partner: action (archive_partner)" in text
    action_line = next(line for line in lines if line.startswith("- archive_partner on "))
    assert "res.partner" in action_line
    assert "confirmation required" in action_line
    assert "write" in action_line


def test_render_capabilities_with_no_actions_says_so() -> None:
    text = render_capabilities({**CAPABILITIES, "actions": [], "permissions": []})

    assert "No actions available." in text
    assert "No permission lines." in text


# --- summarize_result -------------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "result", "expected"),
    [
        ("count", {"count": 3}, "3 records."),
        ("create", {"id": 12}, "Created record #12."),
        # The executor returns the ids of the written and deleted records, not a count.
        ("write", {"updated": [3, 7]}, "Updated records: 3, 7."),
        ("unlink", {"deleted": [5]}, "Deleted records: 5."),
        ("write", {"updated": []}, "Updated records: none."),
        ("unlink", {"deleted": []}, "Deleted records: none."),
        (
            "search_read",
            {"records": [{"id": 7, "name": "A"}], "total": 9, "limit": 5, "offset": 0},
            "1 records:\n#7: name=A\n(total 9, limit 5, offset 0)",
        ),
        (
            "read",
            {"records": [{"id": 7}], "missing": [8]},
            "1 records:\n#7: (no fields)\nMissing: 8",
        ),
        ("call_action", {"result": None, "ids": [7]}, "Action done on records 7. Result: null"),
        (
            "call_action",
            {"result": {"x": 1}, "ids": []},
            'Action done on no records. Result: {"x": 1}',
        ),
    ],
)
def test_summarize_result_renders_each_operation(
    operation: str, result: dict[str, Any], expected: str
) -> None:
    assert summarize_result(operation, result) == expected


def test_summarize_result_module_operations() -> None:
    modules = summarize_result(
        "modules_list",
        {"modules": [{"name": "account", "shortdesc": "Invoicing", "state": "installed"}]},
    )
    assert modules == "1 modules:\n- account: Invoicing (installed)"

    found = summarize_result(
        "capability_find",
        {
            "matches": [
                {
                    "module": "account",
                    "score": 6,
                    "summary": "Invoicing",
                    "source": "curated",
                    "matched": ["post"],
                }
            ]
        },
    )
    assert found == "- account (score 6, curated): Invoicing [matched: post]"

    registered = summarize_result(
        "register_actions_from_description",
        {
            "created": ["a_b"],
            "updated": [],
            "skipped": ["a_c"],
            "invalid": [{"name": "d", "reason": "m"}],
        },
    )
    assert registered == "Created: a_b | Updated: none | Skipped: a_c | Invalid: d (m)"

    draft = summarize_result(
        "description_draft", {"module": "account", "draft": ACCOUNT, "hint": "Edit it"}
    )
    assert "account" in draft
    assert "Edit it" in draft
    assert ACCOUNT["summary"].splitlines()[0] in draft

    described = summarize_result("module_describe", DESCRIPTION_RESULT)
    assert described.startswith("account (curated)")
    assert ACCOUNT["summary"].splitlines()[0] in described
    assert "Registered actions: account_post" in described


def test_summarize_result_reports_description_errors_and_actions() -> None:
    result = {**DESCRIPTION_RESULT, "errors": ["actions.0.name: bad"], "registered_actions": []}

    text = summarize_result("module_describe", result)

    assert "Errors: actions.0.name: bad" in text
    assert "Registered actions: none" in text


def test_summarize_result_renders_capabilities() -> None:
    assert summarize_result("capabilities", CAPABILITIES) == render_capabilities(CAPABILITIES)


@pytest.mark.parametrize("result", [{"anything": [1, 2]}, [1, 2], "text", None, 5])
def test_summarize_result_of_an_unknown_operation_is_pretty_json(result: Any) -> None:
    assert summarize_result("something_new", result) == json.dumps(result, indent=2)


def test_summarize_result_of_an_unserializable_value_falls_back_to_text() -> None:
    assert summarize_result("something_new", {"a": {1, 2}}) == repr({"a": {1, 2}})
