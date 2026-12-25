# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP executor: RPC visibility, audited failures, secret filter, parameter types, denylist."""

import json
import uuid
from unittest.mock import patch

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import set_config_parameter
from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.addons.mcp_server_multiplataform.models.mcp_executor import capability_score
from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo import Command

PARTNER = "res.partner"
AUDIT_LOG = "mcp.audit.log"


@tagged("at_install")
class TestMcpExecutor(McpTestCommon):
    """A key of ``user_a`` allowed to read, write and call actions on partners."""

    def setUp(self):
        super().setUp()
        self.generate_key(self.user_a)
        self.partner_model = self.env.ref("base.model_res_partner")
        self.partner = self.env[PARTNER].create({"name": "Executor partner"})
        lines = self.env["mcp.permission"].sudo()
        for operation in ("read", "write", "action"):
            lines.create({"model_id": self.partner_model.id, "operation": operation})
        self.policy = (
            self.env["mcp.key.policy"]
            .sudo()
            .create(
                {
                    "apikey_id": self.apikey_of(self.user_a).id,
                    "scope_ids": [Command.set((self.scope_read | self.scope_write).ids)],
                }
            )
        )
        self.executor = self.env["mcp.executor"]
        self.request_id = uuid.uuid4().hex

    def dispatch(self, payload):
        """Run ``payload`` with ``self.request_id``; raise its ``McpError`` if it fails."""
        return self.executor.dispatch(self.policy, payload, request_id=self.request_id)

    def failing(self, payload):
        """Run a ``payload`` that must fail and return its ``McpError``.

        ``assertRaises`` is deliberately not used: its savepoint rolls back everything the
        failed call wrote, the audit entry included.
        """
        try:
            self.dispatch(payload)
        except McpError as error:
            return error
        raise AssertionError(f"{payload} did not fail")

    def audit_entry(self):
        """Return the single audit entry of the last dispatch."""
        entries = self.env[AUDIT_LOG].sudo().search([("request_id", "=", self.request_id)])
        self.assertEqual(len(entries), 1, "every dispatch writes exactly one audit entry")
        return entries

    def assertInvalid(self, payload):  # noqa: N802
        """Assert that ``payload`` fails as ``invalid_request`` (400), never as a server error."""
        error = self.failing(payload)
        self.assertEqual((error.code, error.status), ("invalid_request", 400))
        entry = self.audit_entry()
        self.assertEqual((entry.success, entry.error_code), (False, "invalid_request"))

    # RPC visibility

    def test_dispatch_is_not_callable_by_rpc(self):
        self.assertIs(self.executor.dispatch._api_private, True)

    # Failures

    def test_unexpected_failure_is_audited_in_full_and_answered_generically(self):
        payload = {"operation": "count", "model": PARTNER}
        with patch.object(
            type(self.executor), "_run", side_effect=ZeroDivisionError("division by 7")
        ):
            error = self.failing(payload)
        self.assertEqual((error.code, error.status), ("unexpected_error", 500))
        self.assertEqual(
            error.client_message,
            f"Unexpected server error; see the audit log with request id {self.request_id}.",
        )
        entry = self.audit_entry()
        self.assertFalse(entry.success)
        self.assertEqual(entry.error_code, "unexpected_error")
        self.assertIn("division by 7", entry.error_message)
        self.assertEqual(entry.payload, payload)
        self.assertFalse(entry.result_summary)

    def test_orm_value_error_is_an_invalid_request_that_keeps_its_detail_in_the_audit(self):
        payload = {
            "operation": "read",
            "model": PARTNER,
            "ids": [self.partner.id],
            "fields": ["no_such_field"],
        }
        error = self.failing(payload)
        self.assertEqual((error.code, error.status), ("invalid_request", 400))
        self.assertEqual(error.client_message, "Invalid request parameters")
        entry = self.audit_entry()
        self.assertEqual(entry.error_code, "invalid_request")
        self.assertIn("no_such_field", entry.error_message)

    def test_orm_validation_error_is_answered_with_its_message(self):
        # a business validation is meant for the user: its message is answered
        with patch.object(
            type(self.executor),
            "_count",
            side_effect=ValidationError("Partner locked"),
        ):
            error = self.failing({"operation": "count", "model": PARTNER})
        self.assertEqual(
            (error.code, error.status, error.client_message),
            ("validation_error", 400, "Partner locked"),
        )

    # Secret filter

    def test_secrets_are_dropped_from_the_audited_payload_and_result(self):
        payload = {
            "operation": "count",
            "model": PARTNER,
            "limit": 5,
            "api_key": "a",
            "access-key": "b",
            "authorization": "c",
            "PRIVATE KEY": "d",
            "passwd": "e",
            "credential": "f",
            "secret_key": "g",
            "monkey": "kept",
        }
        result = {
            "token": "x",
            "kept": "y",
            "nested": {"refresh-token": "z", "name": "n", "X-Api-Key": "w"},
        }
        with patch.object(type(self.executor), "_run", return_value=result):
            answered = self.dispatch(payload)
        # the client gets the real result; only the audit entry is redacted
        self.assertEqual(answered, result)
        entry = self.audit_entry()
        self.assertEqual(set(entry.payload), {"operation", "model", "limit", "monkey"})
        self.assertEqual(json.loads(entry.result_summary), {"kept": "y", "nested": {"name": "n"}})

    # Parameter types

    def test_parameters_of_wrong_types_are_invalid_requests(self):
        base = {"operation": "search_read", "model": PARTNER}
        for payload in (
            {"operation": ["count"]},
            {"operation": None},
            {**base, "model": 5},
            {**base, "model": ["res.partner"]},
            {**base, "fields": "name"},
            {**base, "fields": ["name", 5]},
            {**base, "domain": ("name", "=", "x")},
            {**base, "domain": "name = x"},
            {**base, "order": 5},
            {**base, "limit": "10"},
            {**base, "limit": 2.5},
            {**base, "limit": -1},
            {**base, "offset": "5"},
            {**base, "offset": -1},
            {"operation": "read", "model": PARTNER, "ids": "1"},
            {"operation": "read", "model": PARTNER, "ids": ["1"]},
            {"operation": "write", "model": PARTNER, "ids": [self.partner.id], "values": "x"},
            {"operation": "create", "model": PARTNER, "values": [("name", "x")]},
            {"operation": "call_action", "action": ["archive"], "kwargs": "x"},
        ):
            with self.subTest(payload=payload):
                self.request_id = uuid.uuid4().hex
                self.assertInvalid(payload)

    def test_valid_parameters_are_accepted(self):
        result = self.dispatch(
            {
                "operation": "search_read",
                "model": PARTNER,
                "domain": [("name", "=", "Executor partner")],
                "fields": ["name"],
                "order": "name asc",
                "limit": 0,
                "offset": 0,
            }
        )
        self.assertEqual([record["name"] for record in result["records"]], ["Executor partner"])

    # Action denylist

    def test_action_methods_that_bypass_the_checks_are_rejected(self):
        for method in (
            "update",
            "load",
            "with_env",
            "with_prefetch",
            "search_read",
            "search_count",
            "name_search",
            "read_group",
            "fetch",
            "mapped",
            "filtered",
            "sorted",
            "exists",
        ):
            with self.subTest(method=method):
                name = f"deny_{method}"
                self.env["mcp.action"].sudo().create(
                    {
                        "name": name,
                        "model_id": self.partner_model.id,
                        "method": method,
                        "scope_id": self.scope_write.id,
                    }
                )
                payload = {
                    "operation": "call_action",
                    "action": name,
                    "ids": [self.partner.id],
                }
                self.request_id = uuid.uuid4().hex
                self.assertInvalid(payload)
                # nothing ran with the rights of the key
                self.assertEqual(self.partner.name, "Executor partner")

    # Active records

    def test_archived_action_is_not_found_whatever_the_context(self):
        action = (
            self.env["mcp.action"]
            .sudo()
            .create(
                {
                    "name": "archive_partner",
                    "model_id": self.partner_model.id,
                    "method": "action_archive",
                    "scope_id": self.scope_write.id,
                }
            )
        )
        executor = self.env["mcp.executor"].with_context(active_test=False)
        self.assertEqual(executor._find_action("archive_partner"), action)
        action.active = False
        with self.assertRaises(McpError) as caught:
            executor._find_action("archive_partner")
        self.assertEqual((caught.exception.code, caught.exception.status), ("not_found", 404))

    # Module operations

    def admin_policy(self, *scopes):
        """Create a key and a policy with ``admin`` plus ``scopes`` for the MCP administrator."""
        self.generate_key(self.mcp_admin)
        return (
            self.env["mcp.key.policy"]
            .sudo()
            .create(
                {
                    "apikey_id": self.apikey_of(self.mcp_admin).id,
                    "scope_ids": [
                        Command.set((self.scope_admin | self.env["mcp.scope"].concat(*scopes)).ids)
                    ],
                }
            )
        )

    def failing_as(self, policy, payload):
        """Like ``failing`` for another policy: ``assertRaises`` would roll back the audit entry."""
        try:
            self.executor.dispatch(policy, payload, request_id=self.request_id)
        except McpError as error:
            return error
        raise AssertionError(f"{payload} did not fail")

    def install_fake(self, name, shortdesc=None):
        """Mark the listed module ``name`` as installed (nothing is really installed)."""
        module = self.env["ir.module.module"].search([("name", "=", name)])
        if not module:
            module = self.env["ir.module.module"].create({"name": name})
        module.write({"state": "installed", **({"shortdesc": shortdesc} if shortdesc else {})})
        return module

    def test_module_parameters_of_wrong_types_are_invalid_requests(self):
        for payload in (
            {"operation": "modules_list", "query": ["mcp"]},
            {"operation": "module_describe", "module": 5},
            {"operation": "capability_find", "query": "keys", "limit": "5"},
            {"operation": "description_draft", "module": ["base"]},
            {
                "operation": "register_actions_from_description",
                "module": "base",
                "overwrite": "yes",
            },
        ):
            with self.subTest(payload=payload):
                self.request_id = uuid.uuid4().hex
                self.assertInvalid(payload)

    def test_module_operations_check_the_scope_before_the_module(self):
        # this key holds read and write, not admin: refused before the module is looked up
        error = self.failing({"operation": "description_draft", "module": "no_such_module"})
        self.assertEqual((error.code, error.status), ("scope_required", 403))
        self.assertEqual(self.audit_entry().error_code, "scope_required")

    def test_module_operations_need_an_installed_module(self):
        policy = self.admin_policy(self.scope_read)
        for operation in (
            "module_describe",
            "description_draft",
            "register_actions_from_description",
        ):
            with self.subTest(operation=operation):
                self.request_id = uuid.uuid4().hex
                payload = {"operation": operation, "module": "no_such_module"}
                error = self.failing_as(policy, payload)
                self.assertEqual((error.code, error.status), ("not_found", 404))
                entry = self.audit_entry()
                self.assertEqual(
                    (entry.model, entry.success, entry.error_code),
                    ("no_such_module", False, "not_found"),
                )
        self.install_fake("zz_fake_uninstalled", "Fake")
        self.env["ir.module.module"].search(
            [("name", "=", "zz_fake_uninstalled")]
        ).state = "uninstalled"
        self.request_id = uuid.uuid4().hex
        error = self.failing({"operation": "module_describe", "module": "zz_fake_uninstalled"})
        self.assertEqual((error.code, error.status), ("not_found", 404))
        self.assertIn("uninstalled", error.message)

    def test_modules_list_counts_come_from_description_files(self):
        self.install_fake("zz_fake_installed", "Fake installed")
        self.install_fake("account")  # listed but not installed in this database: curated file
        modules = {
            module["name"]: module
            for module in self.dispatch({"operation": "modules_list"})["modules"]
        }
        fake = modules["zz_fake_installed"]
        self.assertEqual(fake["shortdesc"], "Fake installed")
        self.assertEqual(
            (fake["description_source"], fake["models"], fake["actions"]), ("auto", 0, 0)
        )
        # a curated file is counted without running the discovery
        account = modules["account"]
        self.assertEqual(
            (account["description_source"], account["models"], account["actions"]),
            ("curated", 2, 5),
        )
        narrowed = self.dispatch({"operation": "modules_list", "query": "fake INSTALLED"})[
            "modules"
        ]
        self.assertEqual([module["name"] for module in narrowed], ["zz_fake_installed"])

    def test_capability_score_takes_the_best_weight_of_every_token(self):
        texts = [
            ("Customer invoices, credit notes", 1),
            ("invoicing", 2),
            ("account.move", 2),
            ("Post invoice", 3),
            ("Partner", 1),
        ]
        self.assertEqual(
            capability_score(texts, ["invoice", "move"]),
            # "invoice": best 3 (action title), "move": 2 (model name); "invoicing" has no
            # "invoice" substring; matched texts by weight, then position
            (5, ["Post invoice", "account.move", "Customer invoices, credit notes"]),
        )
        self.assertEqual(capability_score(texts, ["nothing"]), (0, []))
        self.assertEqual(
            capability_score(texts[:4] * 2, ["invoice"]),
            (3, ["Post invoice", "Customer invoices, credit notes"]),
        )

    def test_capability_find_ranks_curated_and_auto_modules(self):
        self.install_fake("account")
        set_config_parameter(self.env, "mcp_server_multiplataform.max_limit", "2")
        result = self.dispatch(
            {"operation": "capability_find", "query": "Post invoice", "limit": 50}
        )
        matches = result["matches"]
        self.assertGreaterEqual(len(matches), 1)
        self.assertLessEqual(len(matches), 2)  # clamped to the maximum
        self.assertEqual(matches[0]["module"], "account")
        self.assertEqual((matches[0]["score"], matches[0]["source"]), (6, "curated"))
        self.assertEqual(
            matches[0]["summary"],
            "Invoicing and accounting: customer invoices, credit notes, vendor bills and payments.",
        )
        self.assertIn("Post invoice", matches[0]["matched"])
        self.assertEqual(
            [(match["score"], match["module"]) for match in matches],
            sorted(
                ((match["score"], match["module"]) for match in matches),
                key=lambda m: (-m[0], m[1]),
            ),
        )
        result = self.dispatch(
            {"operation": "capability_find", "query": "Post invoice", "limit": 0}
        )
        self.assertLessEqual(len(result["matches"]), 2)
        set_config_parameter(self.env, "mcp_server_multiplataform.max_limit", "100")
        # without a limit: the default of 10 matches, clamped to the maximum
        result = self.dispatch({"operation": "capability_find", "query": "Post invoice"})
        self.assertLessEqual(len(result["matches"]), 10)
        self.assertEqual(result["matches"][0]["module"], "account")

    def test_capability_find_without_a_searchable_token_is_an_invalid_request(self):
        for query in ("", "  ", "ab"):
            with self.subTest(query=query):
                self.request_id = uuid.uuid4().hex
                self.assertInvalid({"operation": "capability_find", "query": query})

    def test_module_describe_lists_the_actions_registered_from_the_module(self):
        partner_model = self.partner_model.id
        write_scope = self.scope_write.id
        self.env["mcp.action"].sudo().create(
            [
                {
                    "name": "base_x",
                    "method": "action_archive",
                    "model_id": partner_model,
                    "scope_id": write_scope,
                    "source": "module",
                },
                {
                    "name": "base_x_archived",
                    "method": "action_archive",
                    "model_id": partner_model,
                    "scope_id": write_scope,
                    "source": "module",
                    "active": False,
                },
                {
                    "name": "other_y",
                    "method": "action_archive",
                    "model_id": partner_model,
                    "scope_id": write_scope,
                    "source": "module",
                },
                {
                    "name": "base_z",
                    "method": "action_archive",
                    "model_id": partner_model,
                    "scope_id": write_scope,
                    "source": "manual",
                },
            ]
        )
        result = self.dispatch({"operation": "module_describe", "module": "base"})
        self.assertEqual(result["module"], "base")
        self.assertEqual(result["registered_actions"], ["base_x", "base_x_archived"])
        self.assertIn("summary", result["description"])

    def test_register_actions_from_description_creates_updates_and_skips(self):
        policy = self.admin_policy()
        reader = type(self.env["mcp.module.description"])
        description = {
            "module": "base",
            "source": "own",
            "errors": [],
            "description": {
                "actions": [
                    {
                        "name": "good",
                        "title": "Confirm",
                        "description": "Confirm the partners",
                        "method": "action_confirm",
                        "model": "res.partner",
                        "confirmation_required": True,
                        "destructive": True,
                        "idempotent": False,
                    },
                    {
                        "name": "bad",
                        "description": "No such model",
                        "method": "action_confirm",
                        "model": "no.such.model",
                    },
                    {
                        "name": "orphan",
                        "description": "No model at all",
                        "method": "action_confirm",
                    },
                ]
            },
        }
        payload = {"operation": "register_actions_from_description", "module": "base"}

        def register(**extra):
            with patch.object(reader, "for_module", return_value=description):
                return self.executor.dispatch(
                    policy, {**payload, **extra}, request_id=uuid.uuid4().hex
                )

        result = register()
        self.assertEqual(result["created"], ["base_good"])
        self.assertEqual([item["name"] for item in result["invalid"]], ["base_bad", "base_orphan"])
        self.assertTrue(all("model" in item["reason"] for item in result["invalid"]))
        action = self.env["mcp.action"].sudo().search([("name", "=", "base_good")])
        self.assertEqual(action.model_id, self.partner_model)
        self.assertEqual(action.method, "action_confirm")
        self.assertEqual(action.scope_id, self.scope_write)
        self.assertEqual(action.source, "module")
        self.assertEqual(action.description, "[base] Confirm the partners")
        self.assertEqual(
            (action.confirmation_required, action.destructive, action.idempotent),
            (True, True, False),
        )
        self.assertFalse(
            self.env["mcp.action"].sudo().search([("name", "in", ["base_bad", "base_orphan"])])
        )
        # a second call skips; overwrite updates the fields of the existing action
        action.write({"description": "edited", "confirmation_required": False})
        self.assertEqual(register()["skipped"], ["base_good"])
        self.assertEqual(action.description, "edited")
        self.assertEqual(register(overwrite=True)["updated"], ["base_good"])
        self.assertEqual(action.description, "[base] Confirm the partners")
        self.assertTrue(action.confirmation_required)
        self.assertEqual(len(self.env["mcp.action"].sudo().search([("name", "=", "base_good")])), 1)

    def test_register_actions_from_description_refuses_a_description_with_errors(self):
        policy = self.admin_policy()
        reader = type(self.env["mcp.module.description"])
        broken = {
            "module": "base",
            "source": "own",
            "errors": ["summary: must be a non-empty string"],
            "description": {
                "actions": [{"name": "x", "method": "action_confirm", "model": "res.partner"}]
            },
        }
        self.request_id = uuid.uuid4().hex
        with patch.object(reader, "for_module", return_value=broken):
            error = self.failing_as(
                policy, {"operation": "register_actions_from_description", "module": "base"}
            )
        self.assertEqual((error.code, error.status), ("invalid_request", 400))
        self.assertEqual(error.details, {"errors": ["summary: must be a non-empty string"]})
        self.assertFalse(self.env["mcp.action"].sudo().search([("name", "=", "base_x")]))
        self.assertEqual(self.audit_entry().error_code, "invalid_request")

    def test_register_actions_from_description_skips_the_actions_of_unregistered_models(self):
        # A module whose declared model is not in ir.model: actions are skipped with an invalid entry
        policy = self.admin_policy()
        self.install_fake("fake_unregistered_module")
        fake_desc = {
            "module": "fake_unregistered_module",
            "source": "own",
            "errors": [],
            "description": {
                "actions": [
                    {"name": "post", "method": "action_post", "model": "fake.unregistered.model"}
                ]
            },
        }
        reader = type(self.env["mcp.module.description"])
        with patch.object(reader, "for_module", return_value=fake_desc):
            result = self.executor.dispatch(
                policy,
                {
                    "operation": "register_actions_from_description",
                    "module": "fake_unregistered_module",
                },
                request_id=uuid.uuid4().hex,
            )
        self.assertEqual(result["created"], [])
        self.assertEqual(len(result["invalid"]), 1)
        self.assertIn("fake.unregistered.model", result["invalid"][0]["reason"])
        self.assertFalse(
            self.env["mcp.action"].sudo().search([("name", "=like", "fake_unregistered_module_%")])
        )
