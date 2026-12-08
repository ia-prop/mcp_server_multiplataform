# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Read how a module describes itself to the MCP server.

Priority: a curated file shipped in this module (``data/module_descriptions/<name>.mcp.json``),
the module's own ``static/description/mcp.json``, the automatic description of the installed
module, nothing. Only a light structural validation runs here: the JSON Schema validation stays
in the Python package (``odoo-mcp-multiplat validate-description`` and CI).
"""

import copy
import json
import logging
import re
from pathlib import Path

from odoo.tools.misc import file_path

from odoo import api, models, release

_logger = logging.getLogger(__name__)

CURATED_MODULE = "mcp_server_multiplataform"
CURATED_PARTS = ("data", "module_descriptions")
OWN_PARTS = ("static", "description", "mcp.json")
SUPPORTED_VERSIONS = ("18.0", "19.0", "20.0")
MAX_SUMMARY = 300
LIST_KEYS = (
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
ACTION_FLAGS = ("idempotent", "destructive", "confirmation_required")
MODEL_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
TECHNICAL_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def running_series():
    """Return the running Odoo series, e.g. ``"18.0"``."""
    return f"{release.version_info[0]}.0"


def resource_path(module, *parts):
    """Return the path of ``parts`` inside the module ``module``, or ``None`` when absent."""
    try:
        return file_path("/".join((module, *parts)))
    except (FileNotFoundError, ValueError):
        return None


class McpModuleDescription(models.AbstractModel):
    _name = "mcp.module.description"
    _description = "MCP: module description reader"

    @api.model
    def for_module(self, module_name):
        """Return ``{module, source, description, errors}`` for ``module_name``.

        ``source`` is ``curated``, ``own``, ``auto`` or ``none``. A curated or own file with
        errors is returned as is (source ``curated``/``own``, raw data); an installed module
        without a file gets its automatic description.
        """
        for source, path in (
            ("curated", self._curated_path(module_name)),
            ("own", self._own_path(module_name)),
        ):
            if path:
                result = self._read_file(module_name, path)
                result["source"] = source
                return result
        # Structural metadata only; readable by every MCP key, not just system users.
        module = self.env["ir.module.module"].sudo().search([("name", "=", module_name)], limit=1)
        if module.state == "installed":
            return {
                "module": module_name,
                "source": "auto",
                "description": module._mcp_auto_description(module_name),
                "errors": [],
            }
        return {"module": module_name, "source": "none", "description": {}, "errors": []}

    @api.model
    def _curated_path(self, module_name):
        """Return the curated description of ``module_name`` shipped in this module, if any."""
        return resource_path(CURATED_MODULE, *CURATED_PARTS, f"{module_name}.mcp.json")

    @api.model
    def _own_path(self, module_name):
        """Return the path of the module's own ``static/description/mcp.json``, or ``None``."""
        return resource_path(module_name, *OWN_PARTS)

    @api.model
    def _read_own(self, module_name, module_path=None):
        """Read ``<module_path>/static/description/mcp.json``; without ``module_path``, the module's own file."""
        if module_path is None:
            path = self._own_path(module_name)
            if path is None:
                return {"module": module_name, "description": {}, "errors": []}
        else:
            path = Path(module_path, *OWN_PARTS)
        return self._read_file(module_name, path)

    @api.model
    def _read_file(self, module_name, path):
        """Read and validate the file at ``path``; problems are reported, never raised."""
        try:
            raw = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return {
                "module": module_name,
                "description": {},
                "errors": [f"cannot read file: {exc}"],
            }
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            return {"module": module_name, "description": {}, "errors": [f"invalid JSON: {exc}"]}
        errors = self._validate(data, module_name)
        if errors:
            _logger.warning("Invalid MCP description of module %s: %s", module_name, errors)
            return {
                "module": module_name,
                "description": data if isinstance(data, dict) else {},
                "errors": errors,
            }
        return {"module": module_name, "description": self._normalize(data), "errors": []}

    @api.model
    def _validate(self, data, module_name):
        """Return the structural problems of ``data`` (runtime gate; the full schema is in the package)."""
        if not isinstance(data, dict):
            return [f"description: expected an object, got {type(data).__name__}"]
        errors = []
        if data.get("schema_version") != 1:
            errors.append(f"schema_version: {data.get('schema_version')!r} is not 1")
        if data.get("module") != module_name:
            errors.append(
                f"module: {data.get('module')!r} does not name the module {module_name!r}"
            )
        summary = data.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_SUMMARY:
            errors.append(
                f"summary: must be a non-empty string of at most {MAX_SUMMARY} characters"
            )
        if "description" in data and not isinstance(data["description"], str):
            errors.append("description: must be a string")
        version = data.get("min_odoo_version")
        if "min_odoo_version" in data and version not in SUPPORTED_VERSIONS:
            errors.append(
                f"min_odoo_version: {version!r} is not one of {', '.join(SUPPORTED_VERSIONS)}"
            )
        elif version in SUPPORTED_VERSIONS and float(version) > float(running_series()):
            errors.append(
                f"min_odoo_version: {version!r} is above the running series {running_series()}"
            )
        for key in LIST_KEYS:
            if key in data and not isinstance(data[key], list):
                errors.append(f"{key}: must be a list")
        models = set()
        for index, obj in enumerate(data.get("business_objects") or []):
            if not isinstance(obj, dict):
                errors.append(f"business_objects/{index}: must be an object")
                continue
            model = obj.get("model")
            if not isinstance(model, str) or not MODEL_NAME.match(model):
                errors.append(f"business_objects/{index}/model: {model!r} is not a model name")
            else:
                models.add(model)
        action_names = set()
        for index, action in enumerate(data.get("actions") or []):
            if not isinstance(action, dict):
                errors.append(f"actions/{index}: must be an object")
                continue
            for key in ("name", "method"):
                value = action.get(key)
                if not isinstance(value, str) or not TECHNICAL_NAME.match(value):
                    errors.append(f"actions/{index}/{key}: {value!r} is not a technical name")
            if isinstance(action.get("name"), str):
                action_names.add(action["name"])
        for w_index, workflow in enumerate(data.get("workflows") or []):
            if not isinstance(workflow, dict):
                errors.append(f"workflows/{w_index}: must be an object")
                continue
            model = workflow.get("model")
            if model not in models:
                errors.append(
                    f"workflows/{w_index}/model: {model!r} is not declared in business_objects"
                )
            for t_index, transition in enumerate(workflow.get("transitions") or []):
                if not isinstance(transition, dict):
                    errors.append(f"workflows/{w_index}/transitions/{t_index}: must be an object")
                    continue
                action = transition.get("action")
                if action not in action_names:
                    errors.append(
                        f"workflows/{w_index}/transitions/{t_index}/action: "
                        f"{action!r} is not declared in actions"
                    )
        return errors

    @api.model
    def _normalize(self, data):
        """Return a deep copy of a valid description with the defaults of the Python package filled in."""
        doc = copy.deepcopy(data)
        doc.setdefault("min_odoo_version", SUPPORTED_VERSIONS[0])
        for key in LIST_KEYS:
            doc.setdefault(key, [])
        for obj in doc["business_objects"]:
            for key in ("identifiers", "key_fields", "states"):
                obj.setdefault(key, [])
        inherited = {}
        for workflow in doc["workflows"]:
            workflow.setdefault("state_field", "state")
            for transition in workflow["transitions"]:
                transition.setdefault("from", [])
                inherited.setdefault(transition["action"], workflow["model"])
        for action in doc["actions"]:
            for key in ("parameters", "preconditions", "effects"):
                action.setdefault(key, [])
            for flag in ACTION_FLAGS:
                action.setdefault(flag, False)
            if "model" not in action and action["name"] in inherited:
                action["model"] = inherited[action["name"]]
            for parameter in action["parameters"]:
                parameter.setdefault("required", False)
        return doc
