# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Tests for MCP Multi-Country EDI Service (mcp.edi.service) and executor integration."""

import base64

from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.addons.mcp_server_multiplataform.tests.mcp_http_test_common import McpHttpTestCommon
from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.tests import tagged

from odoo import Command

EXPECTED_ADAPTER_NAMES = {
    "es_verifactu",
    "es_tbai",
    "es_facturae",
    "es_sii",
    "mx_cfdi",
    "ar_afip",
    "cl_sii",
    "pe_sunat",
    "co_dian",
    "generic_edi",
}


@tagged("post_install", "-at_install")
class TestMcpEdiService(McpTestCommon):
    """Unit tests for mcp.edi.service."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env["mcp.edi.service"]
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "EDI Test Customer",
                "email": "customer.edi@example.com",
            }
        )
        cls.sale_journal = cls.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", cls.env.company.id)], limit=1
        )
        cls.invoice = cls.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": cls.partner.id,
                "journal_id": cls.sale_journal.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "EDI Consulting Line",
                            "price_unit": 100.0,
                            "quantity": 1.0,
                        }
                    )
                ],
            }
        )

    def test_ensure_account_missing(self):
        """_ensure_account raises 404 module_not_installed when account.move is absent."""
        mock_env = {}
        with self.assertRaises(McpError) as ctx:
            self.service._ensure_account(mock_env)
        self.assertEqual(ctx.exception.code, "module_not_installed")
        self.assertEqual(ctx.exception.status, 404)

    def test_invoice_edi_supported(self):
        """invoice_edi_supported returns all 10 registered adapters with their metadata."""
        adapters = self.service.invoice_edi_supported(self.env)
        self.assertEqual(len(adapters), 10)
        names = {item["adapter"] for item in adapters}
        self.assertEqual(names, EXPECTED_ADAPTER_NAMES)

        for item in adapters:
            self.assertIn("adapter", item)
            self.assertIn("country", item)
            self.assertIn("name", item)
            self.assertIn("module", item)
            self.assertIn("installed", item)
            self.assertIn("description", item)
            self.assertIsInstance(item["installed"], bool)
            self.assertIsInstance(item["description"], str)

    def test_invoice_edi_status_not_applicable(self):
        """invoice_edi_status on an invoice with no active EDI returns applicable: False."""
        status = self.service.invoice_edi_status(self.env, self.invoice.id)
        self.assertEqual(status["invoice_id"], self.invoice.id)
        self.assertEqual(status["name"], self.invoice.name)
        self.assertFalse(status["applicable"])
        self.assertEqual(status["state"], "not_applicable")
        self.assertIsNone(status["adapter"])
        self.assertFalse(status["is_signed"])
        self.assertIsNone(status["legal_identifier"])
        self.assertEqual(status["errors"], [])
        self.assertEqual(status["documents"], [])

    def test_invoice_edi_status_invalid_invoice(self):
        """invoice_edi_status validates the invoice_id parameter."""
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_status(self.env, None)
        self.assertEqual(ctx.exception.code, "invalid_request")

        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_status(self.env, "not_an_int")
        self.assertEqual(ctx.exception.code, "invalid_request")

        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_status(self.env, 999_999_999)
        self.assertEqual(ctx.exception.code, "not_found")

    def test_invoice_edi_send_draft_raises_validation_error(self):
        """invoice_edi_send on a draft invoice raises validation_error."""
        self.assertEqual(self.invoice.state, "draft")
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_send(self.env, self.invoice.id)
        self.assertEqual(ctx.exception.code, "validation_error")
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("draft", ctx.exception.message.lower())

    def test_invoice_edi_send_invalid_invoice(self):
        """invoice_edi_send validates the invoice_id parameter."""
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_send(self.env, None)
        self.assertEqual(ctx.exception.code, "invalid_request")

        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_send(self.env, 999_999_999)
        self.assertEqual(ctx.exception.code, "not_found")

    def test_invoice_edi_download_missing_xml(self):
        """invoice_edi_download on an invoice without XML attachment raises not_found (404)."""
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_download(self.env, self.invoice.id)
        self.assertEqual(ctx.exception.code, "not_found")
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(
            ctx.exception.message, "No electronic invoice XML document found for this invoice."
        )

    def test_invoice_edi_download_success(self):
        """invoice_edi_download returns the XML attachment content in base64."""
        xml_bytes = b"<Invoice xmlns='urn:oasis:names:specification:ubl:schema:xsd:Invoice-2'/>"
        b64_content = base64.b64encode(xml_bytes).decode("ascii")

        attachment = self.env["ir.attachment"].create(
            {
                "name": "invoice_test.xml",
                "res_model": "account.move",
                "res_id": self.invoice.id,
                "mimetype": "application/xml",
                "raw": xml_bytes,
            }
        )
        self.addCleanup(attachment.unlink)

        result = self.service.invoice_edi_download(self.env, self.invoice.id)
        self.assertEqual(result["invoice_id"], self.invoice.id)
        self.assertEqual(result["filename"], "invoice_test.xml")
        self.assertEqual(result["format"], "xml")
        self.assertEqual(result["content_base64"], b64_content)
        self.assertGreater(result["file_size"], 0)

    def test_invoice_edi_download_invalid_format(self):
        """invoice_edi_download rejects non-xml format requests."""
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_download(self.env, self.invoice.id, file_format="pdf")
        self.assertEqual(ctx.exception.code, "invalid_request")
        self.assertEqual(ctx.exception.status, 400)

    def test_invoice_edi_cancel_invalid_invoice(self):
        """invoice_edi_cancel validates invoice_id."""
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_cancel(self.env, None)
        self.assertEqual(ctx.exception.code, "invalid_request")

        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_cancel(self.env, 999_999_999)
        self.assertEqual(ctx.exception.code, "not_found")

    def test_invoice_edi_cancel_not_applicable(self):
        """invoice_edi_cancel when no EDI module is applicable raises not_found."""
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_edi_cancel(self.env, self.invoice.id)
        self.assertEqual(ctx.exception.code, "not_found")
        self.assertEqual(ctx.exception.status, 404)


@tagged("post_install", "-at_install")
class TestMcpEdiHttp(McpHttpTestCommon):
    """HTTP integration tests for EDI operations."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        invoice_group = cls.env.ref("account.group_account_invoice")
        groups_field = "group_ids" if "group_ids" in cls.env["res.users"]._fields else "groups_id"
        cls.user_http.write({groups_field: [Command.link(invoice_group.id)]})
        cls.scope_read = cls.env.ref("mcp_server_multiplataform.mcp_scope_read")
        cls.scope_billing = cls.env.ref("mcp_server_multiplataform.mcp_scope_billing")
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "HTTP EDI Partner",
                "email": "http.edi@example.com",
            }
        )
        cls.sale_journal = cls.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", cls.env.company.id)], limit=1
        )
        cls.invoice = cls.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": cls.partner.id,
                "journal_id": cls.sale_journal.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Line 1",
                            "price_unit": 50.0,
                            "quantity": 1.0,
                        }
                    )
                ],
            }
        )

    def test_edi_scope_restrictions(self):
        """Read scope allows supported, status, download; billing scope allows send, cancel."""
        # 1. Key with no scope: all 5 EDI operations denied with 403
        self.mcp_key_policy(self.user_http, [])
        for op, payload in (
            ("invoice_edi_supported", {}),
            ("invoice_edi_status", {"invoice_id": self.invoice.id}),
            ("invoice_edi_download", {"invoice_id": self.invoice.id}),
            ("invoice_edi_send", {"invoice_id": self.invoice.id}),
            ("invoice_edi_cancel", {"invoice_id": self.invoice.id}),
        ):
            status, body = self.call({"operation": op, **payload})
            self.assertEqual(status, 403, f"{op} should fail without scope")
            self.assertEqual(body["error"]["code"], "scope_required")

        # 2. Key with only read scope
        self.mcp_key_policy(self.user_http, [self.scope_read])
        # invoice_edi_supported succeeds (200)
        status, body = self.call({"operation": "invoice_edi_supported"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["result"]), 10)

        # invoice_edi_status succeeds (200)
        status, body = self.call({"operation": "invoice_edi_status", "invoice_id": self.invoice.id})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertFalse(body["result"]["applicable"])

        # invoice_edi_download succeeds (404 not found since no XML, but passed scope check)
        status, body = self.call(
            {"operation": "invoice_edi_download", "invoice_id": self.invoice.id}
        )
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")

        # invoice_edi_send forbidden (403 requires billing)
        status, body = self.call({"operation": "invoice_edi_send", "invoice_id": self.invoice.id})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "scope_required")

        # invoice_edi_cancel forbidden (403 requires billing)
        status, body = self.call({"operation": "invoice_edi_cancel", "invoice_id": self.invoice.id})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "scope_required")

        # 3. Key with billing scope
        self.mcp_key_policy(self.user_http, [self.scope_billing])
        # invoice_edi_send passes scope check and returns 400 validation_error on draft
        status, body = self.call(
            {
                "operation": "invoice_edi_send",
                "invoice_id": self.invoice.id,
                "confirmed": True,
            }
        )
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "validation_error")

    def test_edi_download_http(self):
        """invoice_edi_download returns XML content through HTTP API."""
        self.mcp_key_policy(self.user_http, [self.scope_read])

        xml_bytes = b"<test_edi_xml/>"
        b64_content = base64.b64encode(xml_bytes).decode("ascii")
        attachment = self.env["ir.attachment"].create(
            {
                "name": "test_doc.xml",
                "res_model": "account.move",
                "res_id": self.invoice.id,
                "mimetype": "application/xml",
                "raw": xml_bytes,
            }
        )
        self.addCleanup(attachment.unlink)

        status, body = self.call(
            {"operation": "invoice_edi_download", "invoice_id": self.invoice.id}
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["result"]["filename"], "test_doc.xml")
        self.assertEqual(body["result"]["format"], "xml")
        self.assertEqual(body["result"]["content_base64"], b64_content)

    def test_edi_parameter_types_validation(self):
        """Invalid types for new EDI parameters raise 400 invalid_request."""
        self.mcp_key_policy(self.user_http, [self.scope_read, self.scope_billing])

        for param, invalid_val in (
            ("cancellation_type", 123),
            ("replacement_uuid", 456),
            ("file_format", 789),
            ("adapter", ["not_a_str"]),
        ):
            status, body = self.call(
                {
                    "operation": "invoice_edi_status",
                    "invoice_id": self.invoice.id,
                    param: invalid_val,
                }
            )
            self.assertEqual(status, 400, f"Param {param} should fail type check")
            self.assertEqual(body["error"]["code"], "invalid_request")
