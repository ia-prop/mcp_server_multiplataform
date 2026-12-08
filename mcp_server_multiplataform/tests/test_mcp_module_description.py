# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Description reader: curated file, module's own file, light validation and defaults."""

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_path

from odoo import release

READER = "odoo.addons.mcp_server_multiplataform.models.mcp_module_description"
CURATED_FILE = "mcp_server_multiplataform/data/module_descriptions/account.mcp.json"
LIST_KEYS = ("depends", "tags", "reports", "integrations", "permissions", "examples")
VALID = {
    "schema_version": 1,
    "module": "zz_own",
    "summary": "Own description.",
    "business_objects": [{"model": "zz_own.model", "purpose": "A model."}],
    "workflows": [
        {"name": "flow", "model": "zz_own.model", "transitions": [{"action": "go", "to": "done"}]}
    ],
    "actions": [{"name": "go", "title": "Go", "description": "Go.", "method": "action_go"}],
}
# One override per validation rule; the key is the text one error must mention.
INVALID = [
    ("schema_version", {"schema_version": 2}),
    ("module", {"module": "other"}),
    ("summary", {"summary": " "}),
    ("min_odoo_version", {"min_odoo_version": "17.0"}),
    ("min_odoo_version", {"min_odoo_version": "99.0"}),
    ("min_odoo_version", {"min_odoo_version": f"{release.version_info[0] + 1}.0"}),
    ("description", {"description": ["not", "a", "string"]}),
    ("tags", {"tags": "invoicing"}),
    ("business_objects/0/model", {"business_objects": [{"model": "Bad.Model"}]}),
    (
        "actions/0/name",
        {"actions": [{"name": "Go", "title": "Go", "description": "Go.", "method": "go"}]},
    ),
    (
        "actions/0/method",
        {"actions": [{"name": "go", "title": "Go", "description": "Go.", "method": "go-go"}]},
    ),
    (
        "workflows/0/model",
        {
            "workflows": [
                {
                    "name": "flow",
                    "model": "zz_other.model",
                    "transitions": [{"action": "go", "to": "done"}],
                }
            ]
        },
    ),
    (
        "workflows/0/transitions/0/action",
        {
            "workflows": [
                {
                    "name": "flow",
                    "model": "zz_own.model",
                    "transitions": [{"action": "unknown", "to": "done"}],
                }
            ]
        },
    ),
]


def write_own_file(module_path, data):
    """Write ``data`` as ``<module_path>/static/description/mcp.json``."""
    directory = Path(module_path, "static", "description")
    directory.mkdir(parents=True)
    text = data if isinstance(data, str) else json.dumps(data)
    (directory / "mcp.json").write_text(text, encoding="utf-8")


@tagged("at_install")
class TestMcpModuleDescription(TransactionCase):
    def setUp(self):
        super().setUp()
        self.descriptions = self.env["mcp.module.description"]

    def read_own(self, data):
        """Return the result of ``_read_own`` on ``data`` written in a temporary module."""
        with tempfile.TemporaryDirectory() as module_path:
            write_own_file(module_path, data)
            return self.descriptions._read_own("zz_own", module_path=module_path)

    def test_curated_file_has_priority(self):
        curated = json.loads(Path(file_path(CURATED_FILE)).read_text(encoding="utf-8"))

        result = self.descriptions.for_module("account")

        self.assertEqual(result["module"], "account")
        self.assertEqual(result["source"], "curated")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["description"]["summary"], curated["summary"])
        self.assertEqual(result["description"]["reports"][0]["name"], "invoice_pdf")

    def test_installed_module_without_file_falls_back_to_auto(self):
        result = self.descriptions.for_module("base")
        self.assertEqual(result["source"], "auto")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["description"]["tags"], ["base"])
        self.assertTrue(result["description"]["business_objects"])

    def test_unknown_module_has_no_description(self):
        result = self.descriptions.for_module("zz_no_such_module")
        self.assertEqual(result["source"], "none")
        self.assertEqual(result["description"], {})
        self.assertEqual(result["errors"], [])

    def test_own_file_has_priority_over_auto(self):
        with tempfile.TemporaryDirectory() as module_path:
            write_own_file(module_path, VALID)

            def fake_resource_path(module, *parts):
                # the curated file of zz_own does not exist; its own file lives in the temp dir
                return str(Path(module_path, *parts)) if module == "zz_own" else None

            with patch(f"{READER}.resource_path", side_effect=fake_resource_path):
                result = self.descriptions.for_module("zz_own")

        self.assertEqual(result["source"], "own")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["description"]["summary"], "Own description.")
        self.assertEqual(result["description"]["min_odoo_version"], "18.0")

    def test_own_file_is_normalized(self):
        result = self.read_own(VALID)
        self.assertEqual(result["errors"], [])
        description = result["description"]
        self.assertEqual(description["min_odoo_version"], "18.0")
        for key in LIST_KEYS:
            self.assertEqual(description[key], [], key)
        self.assertEqual(description["business_objects"][0]["identifiers"], [])
        workflow = description["workflows"][0]
        self.assertEqual(workflow["state_field"], "state")
        self.assertEqual(workflow["transitions"][0]["from"], [])
        action = description["actions"][0]
        self.assertEqual(action["model"], "zz_own.model")
        for flag in ("idempotent", "destructive", "confirmation_required"):
            self.assertFalse(action[flag], flag)

    def test_invalid_json_is_reported(self):
        result = self.read_own("{not json")
        self.assertEqual(len(result["errors"]), 1)
        self.assertTrue(result["errors"][0].startswith("invalid JSON"), result["errors"])
        self.assertEqual(result["description"], {})

    def test_unreadable_file_is_reported(self):
        with tempfile.TemporaryDirectory() as module_path:
            result = self.descriptions._read_own("zz_own", module_path=module_path)
        self.assertEqual(len(result["errors"]), 1)
        self.assertTrue(result["errors"][0].startswith("cannot read file"), result["errors"])

    def test_invalid_file_reports_the_offending_key(self):
        # A broken model or action name also breaks the cross-references that use it
        for key, override in INVALID:
            with self.subTest(key, override=override), tempfile.TemporaryDirectory() as module_path:
                write_own_file(module_path, {**VALID, **override})
                result = self.descriptions._read_own("zz_own", module_path=module_path)
                self.assertEqual(
                    sum(key in error for error in result["errors"]), 1, result["errors"]
                )

    def test_valid_file_passes_every_rule(self):
        data = {
            **VALID,
            "min_odoo_version": f"{release.version_info[0]}.0",
            "depends": ["base"],
            "actions": [
                {
                    "name": "go",
                    "title": "Go",
                    "description": "Go.",
                    "method": "action_go",
                    "parameters": [{"name": "reason", "type": "string"}],
                }
            ],
        }
        result = self.read_own(data)
        self.assertEqual(result["errors"], [])
        self.assertFalse(result["description"]["actions"][0]["parameters"][0]["required"])
