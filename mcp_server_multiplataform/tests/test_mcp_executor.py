# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP executor: RPC visibility, audited failures, secret filter, parameter types, denylist."""

import json
import uuid
from unittest.mock import patch

from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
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
        self.fail(f"{payload} did not fail")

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
