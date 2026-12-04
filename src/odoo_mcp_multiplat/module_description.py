"""Load, validate and normalize Odoo module self-descriptions.

A module describes itself to the MCP server with a ``static/description/mcp.json``
file. The file follows :data:`SCHEMA_FILE` (JSON Schema 2020-12) plus the
cross-reference rules in :func:`_check_references`. Modules without the file are
still operable through runtime discovery; the file only makes them *easy* to use.
"""

from __future__ import annotations

import copy
import functools
import json
from importlib import resources
from pathlib import Path
from typing import Any, cast

from jsonschema.validators import Draft202012Validator

SCHEMA_VERSION = 1
SUPPORTED_ODOO_VERSIONS: tuple[str, ...] = ("18.0", "19.0", "20.0")
DESCRIPTION_DIR = Path("static") / "description"
DESCRIPTION_FILE = "mcp.json"
NARRATIVE_FILE = "mcp.md"
SCHEMA_FILE = "module-description-v1.json"

_LIST_KEYS = (
    "depends",
    "tags",
    "business_objects",
    "workflows",
    "actions",
    "reports",
    "integrations",
    "permissions",
    "examples",
)
_ACTION_FLAGS = ("idempotent", "destructive", "confirmation_required")
_RECORD_TYPES = ("record_id", "record_ids")


class DescriptionError(ValueError):
    """A description file is invalid; ``errors`` lists every problem found."""

    def __init__(self, source: str, errors: list[str]) -> None:
        self.source = source
        self.errors = errors
        super().__init__(f"{source}: " + "; ".join(errors))


def schema_path() -> Path:
    """Return the schema bundled with the package (``odoo_mcp_multiplat/schema``)."""
    path = Path(str(resources.files(__name__).joinpath("schema").joinpath(SCHEMA_FILE)))
    if not path.is_file():
        raise FileNotFoundError(f"{SCHEMA_FILE} is missing from the {__name__} package")
    return path


@functools.lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    """Return the module-description schema."""
    with schema_path().open(encoding="utf-8") as handle:
        return json.load(handle)


def validate_description(data: object, *, schema: dict[str, Any] | None = None) -> list[str]:
    """Return every problem of ``data`` against the schema and the cross-reference rules.

    An empty list means the description is valid. Cross-reference rules run only
    when the document is structurally valid.
    """
    validator = Draft202012Validator(schema or load_schema())
    errors = [
        f"{_format_path(error.absolute_path)}: {error.message}"
        for error in validator.iter_errors(cast(Any, data))
    ]
    if errors:
        return errors
    assert isinstance(data, dict)
    return _check_references(data)


def normalize_description(data: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of a valid description with defaults filled in.

    Actions used by a workflow inherit its ``model``; list sections and action
    flags default to empty lists and ``False``.
    """
    doc = copy.deepcopy(data)
    doc.setdefault("min_odoo_version", SUPPORTED_ODOO_VERSIONS[0])
    for key in _LIST_KEYS:
        doc.setdefault(key, [])
    for obj in doc["business_objects"]:
        for key in ("identifiers", "key_fields", "states"):
            obj.setdefault(key, [])
    inherited: dict[str, str] = {}
    for workflow in doc["workflows"]:
        workflow.setdefault("state_field", "state")
        for transition in workflow["transitions"]:
            transition.setdefault("from", [])
            inherited.setdefault(transition["action"], workflow["model"])
    for action in doc["actions"]:
        for key in ("parameters", "preconditions", "effects"):
            action.setdefault(key, [])
        for flag in _ACTION_FLAGS:
            action.setdefault(flag, False)
        if "model" not in action and action["name"] in inherited:
            action["model"] = inherited[action["name"]]
        for parameter in action["parameters"]:
            parameter.setdefault("required", False)
    return doc


def load_description(path: Path | str) -> dict[str, Any]:
    """Read, validate and normalize the description at ``path``.

    Raises:
        DescriptionError: the file cannot be read, is not JSON, or is invalid.
    """
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DescriptionError(str(path), [f"cannot read file: {exc}"]) from None
    except UnicodeDecodeError as exc:
        raise DescriptionError(str(path), [f"not valid UTF-8: {exc}"]) from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DescriptionError(str(path), [f"invalid JSON: {exc}"]) from None
    errors = validate_description(data)
    if errors:
        raise DescriptionError(str(path), errors)
    assert isinstance(data, dict)
    return normalize_description(data)


def find_description(module_path: Path | str) -> Path | None:
    """Return ``module_path/static/description/mcp.json`` when it exists, else ``None``."""
    candidate = Path(module_path) / DESCRIPTION_DIR / DESCRIPTION_FILE
    return candidate if candidate.is_file() else None


def _format_path(parts: Any) -> str:
    return "/".join(str(part) for part in parts) or "<root>"


def _check_references(doc: dict[str, Any]) -> list[str]:
    """Check cross-references on a structurally valid, non-normalized document."""
    errors: list[str] = []
    objects: dict[str, dict[str, Any]] = {}
    for index, obj in enumerate(doc.get("business_objects", [])):
        if obj["model"] in objects:
            errors.append(f"business_objects/{index}/model: duplicate {obj['model']!r}")
        objects[obj["model"]] = obj

    actions: dict[str, tuple[int, dict[str, Any]]] = {}
    for index, action in enumerate(doc.get("actions", [])):
        if action["name"] in actions:
            errors.append(f"actions/{index}/name: duplicate action name {action['name']!r}")
            continue
        actions[action["name"]] = (index, action)

    workflow_names: set[str] = set()
    used_in: dict[str, str] = {}
    for w_index, workflow in enumerate(doc.get("workflows", [])):
        if workflow["name"] in workflow_names:
            errors.append(f"workflows/{w_index}/name: duplicate workflow name {workflow['name']!r}")
        workflow_names.add(workflow["name"])
        model = workflow["model"]
        if model not in objects:
            errors.append(
                f"workflows/{w_index}/model: {model!r} is not declared in business_objects"
            )
        states = {state["name"] for state in objects.get(model, {}).get("states", [])}
        for t_index, transition in enumerate(workflow["transitions"]):
            ref = f"workflows/{w_index}/transitions/{t_index}"
            action_name = transition["action"]
            if action_name not in actions:
                errors.append(f"{ref}/action: {action_name!r} is not declared in actions")
            else:
                used_in.setdefault(action_name, model)
            for state in [*transition.get("from", []), transition["to"]]:
                if states and state not in states:
                    errors.append(f"{ref}: state {state!r} is not declared for {model!r}")

    for name, (index, action) in actions.items():
        if "model" not in action and name not in used_in:
            errors.append(
                f"actions/{index}: action {name!r} is not used by any workflow, "
                "so it must declare model"
            )
        for p_index, parameter in enumerate(action.get("parameters", [])):
            if parameter["type"] in _RECORD_TYPES and "model" not in parameter:
                errors.append(
                    f"actions/{index}/parameters/{p_index}: record parameter "
                    f"{parameter['name']!r} must declare model"
                )
    return errors
