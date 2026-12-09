# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP controller: the ``/mcp_multiplat/call`` and ``/mcp_multiplat/health`` routes."""

import json
from unittest.mock import patch

from odoo.addons.mcp_server_multiplataform.models.mcp_compat import set_config_parameter
from odoo.addons.mcp_server_multiplataform.tests.mcp_http_test_common import (
    CALL_URL,
    HEALTH_URL,
    JSON_HEADERS,
    McpHttpTestCommon,
)
from odoo.tests import tagged

MAX_LIMIT_PARAM = "mcp_server_multiplataform.max_limit"
PARTNER = "res.partner"
AUDIT_LOG = "mcp.audit.log"
MISSING_ID = 999_999_999


@tagged("post_install", "-at_install")
class TestMcpController(McpHttpTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner_model = cls.env["ir.model"].sudo().search([("model", "=", PARTNER)])
        cls.partner_ids = cls.partners.ids
        cls.archive_action = (
            cls.env["mcp.action"]
            .sudo()
            .create(
                {
                    "name": "archive_partners",
                    "description": "Archive the given partners",
                    "model_id": cls.partner_model.id,
                    "method": "action_archive",
                    "scope_id": cls.scope_write.id,
                    "confirmation_required": True,
                }
            )
        )

    def setUp(self):
        super().setUp()
        # A second key of another user, without any policy.
        self.key_b = self.generate_key(self.user_b)

    def read_policy(self, *permissions):
        """Give ``user_http`` the read scope with ``permissions`` and return the policy."""
        return self.mcp_key_policy(self.user_http, [self.scope_read], permissions)

    def write_policy(self, *permissions):
        """Give ``user_http`` the read and write scopes with ``permissions``."""
        return self.mcp_key_policy(self.user_http, [self.scope_read, self.scope_write], permissions)

    def assertError(self, status, body, code):  # noqa: N802
        """Assert that ``(status, body)`` is the failure envelope of ``code``."""
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], code)
        self.assertTrue(body["request_id"])

    def audit_entry(self, request_id):
        """Return the single audit entry of the request ``request_id``."""
        entries = self.env[AUDIT_LOG].sudo().search([("request_id", "=", request_id)])
        self.assertEqual(len(entries), 1, "every authenticated request writes one audit entry")
        return entries

    def post(self, data, key=None):
        """POST the raw ``data`` with the bearer ``key``; return the response."""
        token = self.key_http if key is None else key
        headers = {**JSON_HEADERS, "Authorization": f"Bearer {token}"}
        response = self.url_open(CALL_URL, data=data, headers=headers)
        self.env.invalidate_all()
        return response

    # Entry rules

    def test_health_is_public(self):
        status, body = self.get(HEALTH_URL)
        self.assertEqual(status, 200)
        self.assertEqual(body, {"status": "ok", "module": "mcp_server_multiplataform"})

    def test_call_without_policy_is_forbidden(self):
        status, body = self.call({"operation": "capabilities"}, key=self.key_b)
        self.assertError(status, body, "no_policy")
        self.assertEqual(status, 403)

    def test_call_without_policy_is_audited(self):
        status, body = self.call({"operation": "capabilities"}, key=self.key_b)
        entry = self.audit_entry(body["request_id"])
        self.assertEqual(entry.user_id, self.user_b)
        self.assertFalse(entry.success)
        self.assertEqual(entry.error_code, "no_policy")
        self.assertIn("no MCP policy", entry.error_message)
        self.assertFalse(entry.operation)
        self.assertFalse(entry.payload)
        self.assertFalse(entry.result_summary)
        self.assertFalse(entry.apikey_id)

    def test_too_large_body_is_rejected_and_audited(self):
        response = self.post("x" * (2 * 1024 * 1024))
        self.assertEqual(response.status_code, 413)
        self.assertError(413, response.json(), "payload_too_large")
        entry = self.audit_entry(response.json()["request_id"])
        self.assertEqual(entry.user_id, self.user_http)
        self.assertEqual(entry.error_code, "payload_too_large")
        self.assertFalse(entry.success)
        self.assertFalse(entry.payload)

    def test_call_with_invalid_token_is_unauthorized(self):
        status, body = self.call({"operation": "capabilities"}, key="not-a-key")
        self.assertEqual(status, 401)

    def test_call_with_a_non_object_body_is_a_bad_request(self):
        self.read_policy()
        response = self.post(json.dumps([1, 2]))
        self.assertEqual(response.status_code, 400)
        self.assertError(400, response.json(), "invalid_request")
        entry = self.audit_entry(response.json()["request_id"])
        self.assertEqual(
            (entry.user_id, entry.error_code, entry.success),
            (
                self.user_http,
                "invalid_request",
                False,
            ),
        )
        self.assertFalse(entry.payload)

    def test_call_with_a_body_that_is_not_json_is_a_bad_request(self):
        self.read_policy()
        response = self.post("not json")
        self.assertEqual(response.status_code, 400)
        self.assertError(400, response.json(), "invalid_request")

    def test_wrong_parameter_types_are_bad_requests(self):
        self.read_policy((PARTNER, "read"))
        for payload in (
            {"operation": "search_read", "model": PARTNER, "fields": "name"},
            {"operation": "search_read", "model": PARTNER, "limit": "10"},
            {"operation": "count", "model": PARTNER, "domain": [[1, 2]]},
            {"operation": "count", "model": 5},
            {"operation": ["count"]},
        ):
            with self.subTest(payload=payload):
                status, body = self.call(payload)
                self.assertEqual(status, 400)
                self.assertError(status, body, "invalid_request")

    def test_orm_value_error_is_an_invalid_request_without_its_detail(self):
        self.read_policy((PARTNER, "read"))
        status, body = self.call(
            {
                "operation": "read",
                "model": PARTNER,
                "ids": [self.partner_ids[0]],
                "fields": ["no_such_field"],
            }
        )
        self.assertEqual(status, 400)
        self.assertEqual(
            body["error"], {"code": "invalid_request", "message": "Invalid request parameters"}
        )
        self.assertNotIn("no_such_field", json.dumps(body))
        entry = self.audit_entry(body["request_id"])
        self.assertEqual(entry.error_code, "invalid_request")
        self.assertIn("no_such_field", entry.error_message)

    def test_unknown_operation_is_a_bad_request(self):
        self.read_policy()
        status, body = self.call({"operation": "drop_tables"})
        self.assertEqual(status, 400)
        self.assertError(status, body, "invalid_request")

    def test_unknown_model_is_not_found(self):
        self.read_policy((PARTNER, "read"))
        status, body = self.call({"operation": "count", "model": "no.such.model"})
        self.assertEqual(status, 404)
        self.assertError(status, body, "not_found")

    # Scope and permission rules

    def test_capabilities_lists_the_key_policy(self):
        self.write_policy((PARTNER, "read"), (PARTNER, "action", "archive_partners"))
        status, body = self.call({"operation": "capabilities"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["request_id"])
        result = body["result"]
        self.assertEqual(
            result["user"],
            {"id": self.user_http.id, "login": "mcp_http_user", "name": "mcp_http_user"},
        )
        self.assertEqual(sorted(result["scopes"]), ["read", "write"])
        self.assertIn(
            {"model": PARTNER, "operation": "read", "action": None}, result["permissions"]
        )
        self.assertIn(
            {"model": PARTNER, "operation": "action", "action": "archive_partners"},
            result["permissions"],
        )
        self.assertEqual(len(result["actions"]), 1)
        archive = result["actions"][0]
        self.assertEqual(archive["name"], "archive_partners")
        self.assertEqual(archive["method"], "action_archive")
        self.assertEqual(archive["scope"], "write")
        self.assertTrue(archive["confirmation_required"])
        self.assertFalse(archive["destructive"])
        self.assertEqual(result["limits"], {"default_limit": 25, "max_limit": 100})

    def test_operation_without_scope_is_forbidden(self):
        self.mcp_key_policy(self.user_http, [self.scope_billing], [(PARTNER, "read")])
        status, body = self.call({"operation": "search_read", "model": PARTNER})
        self.assertEqual(status, 403)
        self.assertError(status, body, "scope_required")
        self.assertIn("'read'", body["error"]["message"])

    def test_operation_without_permission_is_forbidden(self):
        self.read_policy()
        status, body = self.call({"operation": "count", "model": PARTNER})
        self.assertEqual(status, 403)
        self.assertError(status, body, "permission_denied")

    def test_call_action_without_its_scope_is_forbidden(self):
        self.read_policy((PARTNER, "action"))
        status, body = self.call({"operation": "call_action", "action": "archive_partners"})
        self.assertEqual(status, 403)
        self.assertError(status, body, "scope_required")
        self.assertIn("'write'", body["error"]["message"])

    # Operations

    def test_search_read_respects_the_limits(self):
        set_config_parameter(self.env, MAX_LIMIT_PARAM, "5")
        self.read_policy((PARTNER, "read"))
        domain = [("name", "like", "MCP HTTP partner")]
        request = {
            "operation": "search_read",
            "model": PARTNER,
            "domain": domain,
            "fields": ["name"],
        }
        status, body = self.call({**request, "limit": 50})
        self.assertEqual(status, 200)
        result = body["result"]
        self.assertEqual(result["total"], 8)
        self.assertEqual(result["limit"], 5)
        self.assertEqual(len(result["records"]), 5)
        self.assertEqual(set(result["records"][0]), {"id", "name"})
        # Without a limit the default applies, clamped to the maximum.
        status, body = self.call(request)
        result = body["result"]
        self.assertEqual((status, result["limit"], len(result["records"])), (200, 5, 5))
        status, body = self.call({**request, "offset": 6})
        result = body["result"]
        self.assertEqual((status, result["offset"], len(result["records"])), (200, 6, 2))

    def test_count(self):
        self.read_policy((PARTNER, "read"))
        status, body = self.call(
            {"operation": "count", "model": PARTNER, "domain": [("name", "like", "MCP HTTP")]}
        )
        self.assertEqual((status, body["result"]), (200, {"count": 8}))

    def test_create_partner(self):
        self.write_policy((PARTNER, "create"))
        status, body = self.call(
            {
                "operation": "create",
                "model": PARTNER,
                "values": {"name": "Created by MCP"},
                "fields": ["name"],
            }
        )
        self.assertEqual(status, 200)
        result = body["result"]
        self.assertEqual(result["record"], {"id": result["id"], "name": "Created by MCP"})
        self.assertEqual(self.env[PARTNER].browse(result["id"]).name, "Created by MCP")

    def test_read_write_and_unlink_partner(self):
        self.write_policy((PARTNER, "read"), (PARTNER, "write"), (PARTNER, "unlink"))
        partner, other = self.partners[0], self.partners[1]
        status, body = self.call(
            {
                "operation": "read",
                "model": PARTNER,
                "ids": [partner.id, MISSING_ID],
                "fields": ["name"],
            }
        )
        result = body["result"]
        self.assertEqual(status, 200)
        self.assertEqual([record["id"] for record in result["records"]], [partner.id])
        self.assertEqual(result["missing"], [MISSING_ID])
        status, body = self.call(
            {
                "operation": "write",
                "model": PARTNER,
                "ids": [partner.id],
                "values": {"name": "Renamed"},
            }
        )
        self.assertEqual((status, body["result"]), (200, {"updated": [partner.id]}))
        self.assertEqual(self.env[PARTNER].browse(partner.id).name, "Renamed")
        status, body = self.call(
            {"operation": "write", "model": PARTNER, "ids": [MISSING_ID], "values": {"name": "x"}}
        )
        self.assertEqual(status, 404)
        self.assertError(status, body, "not_found")
        status, body = self.call({"operation": "unlink", "model": PARTNER, "ids": [other.id]})
        self.assertEqual((status, body["result"]), (200, {"deleted": [other.id]}))
        self.assertFalse(self.env[PARTNER].browse(other.id).exists())

    def test_read_audit_log_as_plain_user_is_denied(self):
        audit = self.env["mcp.audit.log"].sudo()._log(operation="test")
        self.read_policy((AUDIT_LOG, "read"))
        status, body = self.call({"operation": "read", "model": AUDIT_LOG, "ids": [audit.id]})
        self.assertEqual(status, 403)
        self.assertError(status, body, "access_error")

    def test_call_action_requires_confirmation(self):
        self.write_policy((PARTNER, "action"))
        ids = self.partner_ids[:2]
        status, body = self.call(
            {"operation": "call_action", "action": "archive_partners", "ids": ids}
        )
        self.assertEqual(status, 409)
        self.assertError(status, body, "confirmation_required")
        details = body["error"]["details"]
        self.assertEqual(details["action"], "archive_partners")
        self.assertEqual(details["description"], "Archive the given partners")
        self.assertEqual(details["model"], PARTNER)
        self.assertEqual(details["ids"], ids)
        self.assertTrue(details["confirmation_required"])
        self.assertTrue(all(self.env[PARTNER].browse(ids).mapped("active")))

    def test_call_action_confirmed(self):
        self.write_policy((PARTNER, "action"))
        ids = self.partner_ids[:2]
        status, body = self.call(
            {
                "operation": "call_action",
                "action": "archive_partners",
                "ids": ids,
                "confirmed": True,
            }
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["result"]["ids"], ids)
        self.assertNotIn(True, self.env[PARTNER].browse(ids).mapped("active"))

    def test_call_action_with_denylisted_method_is_rejected(self):
        self.env["mcp.action"].sudo().create(
            {
                "name": "sudo_partners",
                "model_id": self.partner_model.id,
                "method": "sudo",
                "scope_id": self.scope_write.id,
            }
        )
        self.write_policy((PARTNER, "action"))
        payload = {
            "operation": "call_action",
            "action": "sudo_partners",
            "ids": self.partner_ids[:1],
        }
        status, body = self.call(payload)
        self.assertEqual(status, 400)
        self.assertError(status, body, "invalid_request")

    def test_call_action_with_a_method_that_bypasses_the_checks_is_rejected(self):
        self.write_policy((PARTNER, "action"))
        for method in ("with_env", "search_read", "mapped", "load", "update"):
            with self.subTest(method=method):
                name = f"bypass_{method}"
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
                    "ids": self.partner_ids[:1],
                }
                status, body = self.call(payload)
                self.assertEqual(status, 400)
                self.assertError(status, body, "invalid_request")

    def test_unexpected_failure_hides_its_detail(self):
        self.read_policy((PARTNER, "read"))
        with patch.object(
            type(self.env["mcp.executor"]),
            "_run",
            side_effect=ZeroDivisionError("division by 7"),
        ):
            status, body = self.call({"operation": "count", "model": PARTNER})
        self.assertEqual(status, 500)
        self.assertError(status, body, "unexpected_error")
        text = json.dumps(body)
        self.assertNotIn("division by 7", text)
        self.assertNotIn("Traceback", text)
        self.assertIn(body["request_id"], body["error"]["message"])
        entry = self.audit_entry(body["request_id"])
        self.assertEqual((entry.error_code, entry.success), ("unexpected_error", False))
        self.assertIn("division by 7", entry.error_message)

    def test_call_action_unknown_is_not_found(self):
        self.write_policy((PARTNER, "action"))
        status, body = self.call({"operation": "call_action", "action": "no_such_action"})
        self.assertEqual(status, 404)
        self.assertError(status, body, "not_found")

    # Audit

    def test_audit_rows_record_success_and_failure(self):
        self.read_policy((PARTNER, "read"))
        status_ok, body_ok = self.call(
            {
                "operation": "count",
                "model": PARTNER,
                "domain": [],
                "password": "hidden",
                "nested": {"token": "hidden", "name": "kept"},
            }
        )
        status_ko, body_ko = self.call({"operation": "no_such_operation"})
        self.assertEqual((status_ok, status_ko), (200, 400))
        logs = (
            self.env["mcp.audit.log"]
            .sudo()
            .search([("request_id", "in", [body_ok["request_id"], body_ko["request_id"]])])
        )
        self.assertEqual(len(logs), 2)
        ok = logs.filtered("success")
        ko = logs - ok
        self.assertEqual(ok.request_id, body_ok["request_id"])
        self.assertEqual(ok.operation, "count")
        self.assertEqual(ok.model, PARTNER)
        self.assertEqual(ok.user_id, self.user_http)
        self.assertEqual(ok.apikey_id, self.apikey_of(self.user_http))
        self.assertEqual(set(ok.scope_codes.split(",")), {"read"})
        self.assertNotIn("password", ok.payload)
        self.assertNotIn("token", ok.payload["nested"])
        self.assertEqual(ok.payload["nested"]["name"], "kept")
        self.assertIn("count", ok.result_summary)
        self.assertFalse(ok.error_code)
        self.assertGreaterEqual(ok.duration_ms, 0)
        self.assertEqual(ko.request_id, body_ko["request_id"])
        self.assertEqual(ko.error_code, "invalid_request")
        self.assertTrue(ko.error_message)
        self.assertFalse(ko.result_summary)


MODULE = "mcp_server_multiplataform"
REGISTERED = f"{MODULE}_action_create"  # the wizard button, named <module>_<action>


@tagged("post_install", "-at_install")
class TestMcpModuleOperations(McpHttpTestCommon):
    """Module operations: structural metadata (``read``) and registration (``admin``).

    None of them needs a permission line: the scope of the key is the only gate, plus the
    Odoo rights of the key's user when the operation writes (``register_actions_from_description``).
    """

    def setUp(self):
        super().setUp()
        self.key_admin = self.generate_key(self.mcp_admin)

    def assertError(self, status, body, code):  # noqa: N802
        """Assert that ``(status, body)`` is the failure envelope of ``code``."""
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], code)
        self.assertTrue(body["request_id"])

    def audit_entry(self, request_id):
        """Return the single audit entry of the request ``request_id``."""
        entries = self.env[AUDIT_LOG].sudo().search([("request_id", "=", request_id)])
        self.assertEqual(len(entries), 1, "every authenticated request writes one audit entry")
        return entries

    def read_policy(self):
        """Give ``user_http`` the read scope alone (no permission line); return the policy."""
        return self.mcp_key_policy(self.user_http, [self.scope_read])

    def write_policy(self):
        """Give ``user_http`` the read and write scopes (no permission line): never ``admin``."""
        return self.mcp_key_policy(self.user_http, [self.scope_read, self.scope_write])

    def admin_key(self):
        """Give the MCP administrator the ``admin`` scope alone and return his raw key."""
        self.mcp_key_policy(self.mcp_admin, [self.scope_admin])
        return self.key_admin

    def module_names(self, body):
        return [module["name"] for module in body["result"]["modules"]]

    # modules_list

    def test_modules_list_requires_the_read_scope(self):
        self.mcp_key_policy(self.user_http, [self.scope_billing])
        status, body = self.call({"operation": "modules_list"})
        self.assertEqual(status, 403)
        self.assertError(status, body, "scope_required")

    def test_modules_list_describes_the_installed_modules(self):
        self.read_policy()  # read scope and not one permission line
        status, body = self.call({"operation": "modules_list"})
        self.assertEqual(status, 200, body)
        modules = body["result"]["modules"]
        names = [module["name"] for module in modules]
        self.assertEqual(names, sorted(names))
        self.assertEqual(
            set(names),
            set(
                self.env["ir.module.module"]
                .sudo()
                .search([("state", "=", "installed")])
                .mapped("name")
            ),
        )
        own = next(module for module in modules if module["name"] == MODULE)
        self.assertEqual(
            own,
            {
                "name": MODULE,
                "shortdesc": "MCP Server Multiplataform",
                "state": "installed",
                "description_source": "auto",  # no file of its own: automatic discovery
                "models": 0,  # counts come from curated or own files only
                "actions": 0,
            },
        )
        self.assertNotIn("account", names)  # curated here, but not installed in this database
        # the query is a case-insensitive substring of the name or the short description
        status, body = self.call({"operation": "modules_list", "query": "MCP"})
        narrowed = self.module_names(body)
        self.assertEqual(status, 200, body)
        self.assertIn(MODULE, narrowed)
        self.assertLess(len(narrowed), len(names))

    # module_describe

    def test_module_describe(self):
        self.read_policy()
        status, body = self.call({"operation": "module_describe", "module": "base"})
        self.assertEqual(status, 200, body)
        result = body["result"]
        self.assertEqual(result["module"], "base")
        self.assertEqual(result["source"], "auto")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["registered_actions"], [])
        objects = [obj["model"] for obj in result["description"]["business_objects"]]
        self.assertIn("ir.module.module", objects)

    def test_module_describe_unknown_or_not_installed_module_is_not_found(self):
        self.read_policy()
        for module in ("account", "no_such_module"):
            with self.subTest(module=module):
                status, body = self.call({"operation": "module_describe", "module": module})
                self.assertEqual(status, 404)
                self.assertError(status, body, "not_found")

    def test_module_describe_requires_the_read_scope(self):
        self.mcp_key_policy(self.user_http, [self.scope_write])
        status, body = self.call({"operation": "module_describe", "module": "base"})
        self.assertEqual(status, 403)
        self.assertError(status, body, "scope_required")

    # capability_find

    def test_capability_find_ranks_the_modules(self):
        self.read_policy()
        status, body = self.call({"operation": "capability_find", "query": "api key"})
        self.assertEqual(status, 200, body)
        matches = body["result"]["matches"]
        self.assertTrue(matches)
        self.assertEqual(
            [(match["score"], match["module"]) for match in matches],
            sorted(
                ((match["score"], match["module"]) for match in matches),
                key=lambda m: (-m[0], m[1]),
            ),
        )
        # our own models (MCP Key Policy, MCP Key Wizard...) mention keys
        own = next(match for match in matches if match["module"] == MODULE)
        self.assertGreaterEqual(own["score"], 2)  # "key" in a model name or description
        self.assertEqual(own["source"], "auto")
        self.assertEqual(own["summary"], "MCP Server Multiplataform")
        self.assertTrue(1 <= len(own["matched"]) <= 5)
        self.assertTrue(all("key" in text.lower() for text in own["matched"]))
        self.assertEqual(set(own), {"module", "score", "summary", "source", "matched"})
        status, body = self.call({"operation": "capability_find", "query": "api key", "limit": 1})
        self.assertEqual(len(body["result"]["matches"]), 1)

    def test_capability_find_with_no_searchable_token_is_a_bad_request(self):
        self.read_policy()
        for query in ("", "   ", "ab !!"):
            with self.subTest(query=query):
                status, body = self.call({"operation": "capability_find", "query": query})
                self.assertEqual(status, 400)
                self.assertError(status, body, "invalid_request")

    def test_capability_find_requires_the_read_scope(self):
        self.mcp_key_policy(self.user_http, [self.scope_admin])
        status, body = self.call({"operation": "capability_find", "query": "api key"})
        self.assertEqual(status, 403)
        self.assertError(status, body, "scope_required")

    # description_draft

    def test_description_draft_requires_the_admin_scope(self):
        self.write_policy()  # read and write are not enough
        status, body = self.call({"operation": "description_draft", "module": "base"})
        self.assertEqual(status, 403)
        self.assertError(status, body, "scope_required")
        self.assertIn("'admin'", body["error"]["message"])

    def test_description_draft(self):
        self.mcp_key_policy(self.user_http, [self.scope_admin])
        status, body = self.call({"operation": "description_draft", "module": "base"})
        self.assertEqual(status, 200, body)
        result = body["result"]
        self.assertEqual(result["module"], "base")
        self.assertEqual(result["draft"]["module"], "base")
        self.assertEqual(result["draft"]["schema_version"], 1)
        self.assertIn("static/description/mcp.json", result["hint"])
        self.assertIn("odoo-mcp-multiplat validate-description", result["hint"])
        status, body = self.call({"operation": "description_draft", "module": "account"})
        self.assertEqual(status, 404)
        self.assertError(status, body, "not_found")

    # register_actions_from_description

    def test_register_actions_from_description(self):
        key = self.admin_key()
        payload = {"operation": "register_actions_from_description", "module": MODULE}
        status, body = self.call(payload, key=key)
        self.assertEqual(status, 200, body)
        result = body["result"]
        # every action of the automatic description, under the registry name <module>_<action>
        draft = self.env["ir.module.module"]._mcp_auto_description(MODULE)
        expected = [f"{MODULE}_{action['name']}" for action in draft["actions"]]
        self.assertIn(REGISTERED, expected)  # the wizard button is one of them
        self.assertEqual(result["created"], expected)
        self.assertEqual((result["updated"], result["skipped"], result["invalid"]), ([], [], []))
        action = self.env["mcp.action"].sudo().search([("name", "=", REGISTERED)])
        self.assertEqual(action.source, "module")
        self.assertEqual((action.model, action.method), ("mcp.key.wizard", "action_create"))
        self.assertEqual(action.scope_id, self.scope_write)
        self.assertEqual(
            action.description,
            f"[{MODULE}] Button 'Generate Key' on the mcp.key.wizard form; calls action_create",
        )
        self.assertEqual(
            (action.confirmation_required, action.destructive, action.idempotent),
            (False, False, False),
        )
        # the description now tells which of its actions are registered
        self.read_policy()
        status, body = self.call({"operation": "module_describe", "module": MODULE})
        self.assertEqual(body["result"]["registered_actions"], sorted(expected))
        # a second call skips the existing actions, overwrite updates them
        status, body = self.call(payload, key=key)
        self.assertEqual(
            body["result"],
            {"created": [], "updated": [], "skipped": expected, "invalid": []},
        )
        action.description = "edited by hand"
        status, body = self.call({**payload, "overwrite": True}, key=key)
        self.assertEqual(
            body["result"], {"created": [], "updated": expected, "skipped": [], "invalid": []}
        )
        self.assertIn("Button 'Generate Key'", action.description)
        self.assertEqual(len(self.env["mcp.action"].sudo().search([("name", "=", REGISTERED)])), 1)

    def test_register_actions_from_description_requires_the_admin_scope(self):
        self.write_policy()
        payload = {"operation": "register_actions_from_description", "module": MODULE}
        status, body = self.call(payload)
        self.assertEqual(status, 403)
        self.assertError(status, body, "scope_required")
        self.assertFalse(self.env["mcp.action"].sudo().search([("name", "=", REGISTERED)]))

    def test_register_actions_from_description_runs_as_the_user_of_the_key(self):
        # The scope alone does not grant the Odoo rights: a plain MCP user may not create
        # actions, so the registry is refused by the access rules of that user.
        self.mcp_key_policy(self.user_http, [self.scope_admin])
        payload = {"operation": "register_actions_from_description", "module": MODULE}
        status, body = self.call(payload)
        self.assertEqual(status, 403)
        self.assertError(status, body, "access_error")
        self.assertFalse(self.env["mcp.action"].sudo().search([("name", "=", REGISTERED)]))

    def test_register_actions_from_description_not_installed_module_is_not_found(self):
        key = self.admin_key()
        payload = {"operation": "register_actions_from_description", "module": "account"}
        status, body = self.call(payload, key=key)
        self.assertEqual(status, 404)
        self.assertError(status, body, "not_found")

    # Audit

    def test_module_operations_are_audited_with_their_module(self):
        self.read_policy()
        status_ok, body_ok = self.call({"operation": "module_describe", "module": "base"})
        status_ko, body_ko = self.call(
            {"operation": "capability_find", "query": "invoicing", "token": "hidden"}
        )
        self.assertEqual((status_ok, status_ko), (200, 200))
        ok = self.audit_entry(body_ok["request_id"])
        self.assertEqual((ok.operation, ok.model, ok.success), ("module_describe", "base", True))
        self.assertEqual(ok.user_id, self.user_http)
        self.assertEqual(ok.payload, {"operation": "module_describe", "module": "base"})
        self.assertIn("business_objects", ok.result_summary)
        self.assertFalse(ok.error_code)
        found = self.audit_entry(body_ko["request_id"])
        self.assertEqual((found.operation, found.model), ("capability_find", False))
        self.assertNotIn("token", found.payload)
        status_ko, body_ko = self.call(
            {"operation": "description_draft", "module": "no_such_module"}, key=self.admin_key()
        )
        self.assertEqual(status_ko, 404)
        ko = self.audit_entry(body_ko["request_id"])
        self.assertEqual(
            (ko.operation, ko.model, ko.success, ko.error_code),
            ("description_draft", "no_such_module", False, "not_found"),
        )
