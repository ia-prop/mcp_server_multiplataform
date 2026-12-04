"""Tests for module self-descriptions (``static/description/mcp.json``)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema.validators import Draft202012Validator

from odoo_mcp_multiplat import module_description as md

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def _load(name: str) -> dict:
    return json.loads((EXAMPLES_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture
def account() -> dict:
    """A deep copy of the curated ``account`` example, safe to mutate."""
    return copy.deepcopy(_load("account.mcp.json"))


# --- schema and examples -----------------------------------------------------


def test_schema_is_a_valid_draft_2020_12_document() -> None:
    schema = md.load_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_every_example_validates() -> None:
    paths = sorted(EXAMPLES_DIR.glob("*.mcp.json"))
    assert paths, "examples directory must hold at least one description"
    for path in paths:
        assert md.validate_description(json.loads(path.read_text(encoding="utf-8"))) == [], path


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (lambda d: d.pop("module"), "module"),
        (lambda d: d.pop("summary"), "summary"),
        (lambda d: d.pop("schema_version"), "schema_version"),
        (lambda d: d.__setitem__("min_odoo_version", "17.0"), "min_odoo_version"),
        (lambda d: d.__setitem__("module", "Account"), "module"),
        (lambda d: d.__setitem__("summaryy", "typo"), "summaryy"),
        (lambda d: d["actions"][0].__setitem__("method", "Not-Python"), "method"),
    ],
)
def test_schema_violations_are_reported_with_the_offending_path(
    account: dict, mutate, needle: str
) -> None:
    mutate(account)
    errors = md.validate_description(account)
    assert errors, f"expected an error mentioning {needle!r}"
    assert any(needle in error for error in errors), errors


# --- cross-reference checks ----------------------------------------------------


def test_workflow_model_must_be_a_declared_business_object(account: dict) -> None:
    account["workflows"][0]["model"] = "sale.order"
    errors = md.validate_description(account)
    assert any("sale.order" in e and "business_objects" in e for e in errors), errors


def test_transition_action_must_be_a_declared_action(account: dict) -> None:
    account["workflows"][0]["transitions"][0]["action"] = "does_not_exist"
    errors = md.validate_description(account)
    assert any("does_not_exist" in e for e in errors), errors


def test_transition_states_must_be_declared_when_the_object_declares_states(
    account: dict,
) -> None:
    account["workflows"][0]["transitions"][0]["from"] = ["archived"]
    errors = md.validate_description(account)
    assert any("archived" in e for e in errors), errors


def test_action_outside_every_workflow_must_declare_its_model(account: dict) -> None:
    account["actions"].append({"name": "cleanup", "description": "d", "method": "action_cleanup"})
    errors = md.validate_description(account)
    assert any("cleanup" in e and "model" in e for e in errors), errors


def test_duplicate_action_names_are_rejected(account: dict) -> None:
    account["actions"].append(copy.deepcopy(account["actions"][0]))
    errors = md.validate_description(account)
    assert any("duplicate" in e and account["actions"][0]["name"] in e for e in errors), errors


def test_record_parameter_requires_a_model(account: dict) -> None:
    account["actions"][0]["parameters"] = [{"name": "journal", "type": "record_id"}]
    errors = md.validate_description(account)
    assert any("journal" in e and "model" in e for e in errors), errors


def test_minimal_description_with_no_lists_is_valid() -> None:
    data = {"schema_version": 1, "module": "tiny", "summary": "Does one thing."}
    assert md.validate_description(data) == []


# --- loading and normalizing --------------------------------------------------


def test_load_description_returns_normalized_copy(account: dict, tmp_path: Path) -> None:
    path = tmp_path / "my_module" / "static" / "description" / "mcp.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(account), encoding="utf-8")

    loaded = md.load_description(path)

    assert loaded["min_odoo_version"] == "18.0"
    assert loaded["tags"] == [] or isinstance(loaded["tags"], list)
    reset = next(a for a in loaded["actions"] if a["name"] == "reset_to_draft")
    assert reset["idempotent"] is False
    assert reset["parameters"] == []
    assert loaded is not account


def test_load_description_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(md.DescriptionError, match="invalid JSON"):
        md.load_description(path)


def test_load_description_rejects_invalid_utf8(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    path.write_bytes(b'{"summary": "caf\xe9"}')
    with pytest.raises(md.DescriptionError, match="not valid UTF-8"):
        md.load_description(path)


def test_load_description_reports_every_error_with_the_file_name(
    account: dict, tmp_path: Path
) -> None:
    path = tmp_path / "static" / "description" / "mcp.json"
    path.parent.mkdir(parents=True)
    account["module"] = "Not Valid"
    account["min_odoo_version"] = "17.0"
    path.write_text(json.dumps(account), encoding="utf-8")

    with pytest.raises(md.DescriptionError) as excinfo:
        md.load_description(path)

    message = str(excinfo.value)
    assert "mcp.json" in message
    assert "module" in message
    assert "min_odoo_version" in message


def test_find_description_locates_the_conventional_path(tmp_path: Path) -> None:
    module = tmp_path / "custom_module"
    (module / "static" / "description").mkdir(parents=True)
    assert md.find_description(module) is None

    expected = module / "static" / "description" / "mcp.json"
    expected.write_text("{}", encoding="utf-8")
    assert md.find_description(module) == expected
