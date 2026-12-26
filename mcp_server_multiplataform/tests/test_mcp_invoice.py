# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""Tests for MCP invoice service, idempotency record and HTTP invoice operations."""

import base64

from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError
from odoo.addons.mcp_server_multiplataform.tests.mcp_http_test_common import McpHttpTestCommon
from odoo.addons.mcp_server_multiplataform.tests.mcp_test_common import McpTestCommon
from odoo.tests import tagged

from odoo import Command


@tagged("post_install", "-at_install")
class TestMcpInvoiceService(McpTestCommon):
    """Unit tests for mcp.invoice.service and mcp.idempotency.record."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env["mcp.invoice.service"]
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Invoice Test Customer",
                "email": "customer@example.com",
            }
        )
        # Find or create a sales journal
        cls.sale_journal = cls.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", cls.env.company.id)], limit=1
        )
        # Find or create a bank journal for payments
        cls.bank_journal = cls.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", cls.env.company.id)], limit=1
        )

    def test_ensure_account_missing(self):
        """_ensure_account raises 404 module_not_installed when account.move is absent."""
        mock_env = {}
        with self.assertRaises(McpError) as ctx:
            self.service._ensure_account(mock_env)
        self.assertEqual(ctx.exception.code, "module_not_installed")
        self.assertEqual(ctx.exception.status, 404)

    def test_invoice_create_draft_and_status(self):
        """Create draft invoice and query its status."""
        lines = [
            {"name": "Consulting Services", "price_unit": 100.0, "quantity": 2.0},
            {"name": "Support", "price_unit": 50.0, "quantity": 1.0},
        ]
        result = self.service.invoice_create_draft(
            self.env,
            partner_id=self.partner.id,
            move_type="out_invoice",
            lines=lines,
            ref="TEST-REF-001",
        )
        self.assertTrue(result["id"])
        self.assertEqual(result["move_type"], "out_invoice")
        self.assertEqual(result["state"], "draft")
        self.assertEqual(result["partner_id"], self.partner.id)
        self.assertEqual(result["partner_name"], self.partner.name)
        self.assertEqual(result["amount_untaxed"], 250.0)
        self.assertEqual(result["lines_count"], 2)

        # Query status
        status = self.service.invoice_status(self.env, result["id"])
        self.assertEqual(status["id"], result["id"])
        self.assertEqual(status["state"], "draft")
        self.assertEqual(status["amount_untaxed"], 250.0)
        self.assertEqual(status["payment_state"], "not_paid")
        self.assertEqual(status["lines_count"], 2)

    def test_invoice_create_draft_validation_errors(self):
        """Validation errors on invalid parameters."""
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_create_draft(
                self.env, partner_id=self.partner.id, move_type="invalid_type"
            )
        self.assertEqual(ctx.exception.code, "invalid_request")

        with self.assertRaises(McpError) as ctx:
            self.service.invoice_create_draft(self.env, partner_id=None)
        self.assertEqual(ctx.exception.code, "invalid_request")

        with self.assertRaises(McpError) as ctx:
            self.service.invoice_create_draft(self.env, partner_id=999_999_999)
        self.assertEqual(ctx.exception.code, "not_found")

        with self.assertRaises(McpError) as ctx:
            self.service.invoice_create_draft(
                self.env,
                partner_id=self.partner.id,
                lines=[{"price_unit": 50.0}],  # missing name
            )
        self.assertEqual(ctx.exception.code, "invalid_request")

    def test_invoice_review_and_post(self):
        """Invoice review and posting, including dry-run rollback."""
        lines = [{"name": "Item A", "price_unit": 100.0, "quantity": 1.0}]
        draft = self.service.invoice_create_draft(
            self.env,
            partner_id=self.partner.id,
            lines=lines,
            ref="REVIEW-REF-1",
        )
        invoice_id = draft["id"]

        # Review valid draft
        review = self.service.invoice_review(self.env, invoice_id)
        self.assertEqual(review["invoice_id"], invoice_id)
        self.assertTrue(review["can_post"])
        self.assertEqual(review["blocking_issues"], [])
        self.assertTrue(review["checks"]["partner_set"])
        self.assertTrue(review["checks"]["lines_valid"])

        # Review invoice with no lines
        empty_move = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
            }
        )
        empty_review = self.service.invoice_review(self.env, empty_move.id)
        self.assertFalse(empty_review["can_post"])
        self.assertIn("Invoice must have at least one line.", empty_review["blocking_issues"])

        # Duplicate detection warning
        dup_draft = self.service.invoice_create_draft(
            self.env,
            partner_id=self.partner.id,
            lines=lines,
            ref="REVIEW-REF-1",
        )
        dup_review = self.service.invoice_review(self.env, dup_draft["id"])
        self.assertTrue(dup_review["checks"]["duplicate_detected"])
        self.assertTrue(any("Possible duplicate invoice" in w for w in dup_review["warnings"]))

        # Dry run post
        dry_res = self.service.invoice_post(self.env, invoice_id, dry_run=True)
        self.assertTrue(dry_res["dry_run"])
        self.assertTrue(dry_res["can_post"])
        move = self.env["account.move"].browse(invoice_id)
        self.assertEqual(move.state, "draft")

        # Real post
        post_res = self.service.invoice_post(self.env, invoice_id, dry_run=False)
        self.assertEqual(post_res["id"], invoice_id)
        self.assertEqual(post_res["state"], "posted")
        self.assertEqual(move.state, "posted")

        # Posting again raises validation error
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_post(self.env, invoice_id)
        self.assertEqual(ctx.exception.code, "validation_error")

    def test_invoice_pdf(self):
        """Render invoice PDF."""
        draft = self.service.invoice_create_draft(
            self.env,
            partner_id=self.partner.id,
            lines=[{"name": "PDF test line", "price_unit": 75.0, "quantity": 1.0}],
        )
        self.service.invoice_post(self.env, draft["id"])
        pdf_res = self.service.invoice_pdf(self.env, draft["id"])
        self.assertEqual(pdf_res["invoice_id"], draft["id"])
        self.assertTrue(pdf_res["filename"].endswith(".pdf"))
        self.assertGreater(pdf_res["file_size"], 0)
        # Must be valid base64
        decoded = base64.b64decode(pdf_res["content_base64"])
        self.assertEqual(len(decoded), pdf_res["file_size"])
        # In test mode without workers, Odoo's _render_qweb_pdf returns HTML fallback (see Odoo base ir_actions_report.py)
        self.assertTrue(decoded.startswith(b"%PDF") or decoded.startswith(b"<!DOCTYPE"))

    def test_invoice_register_payment(self):
        """Pay a posted invoice using the payment register wizard."""
        draft = self.service.invoice_create_draft(
            self.env,
            partner_id=self.partner.id,
            lines=[{"name": "Payment test item", "price_unit": 120.0, "quantity": 1.0}],
        )
        invoice_id = draft["id"]

        # Paying a draft invoice fails
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_register_payment(self.env, invoice_id, amount=120.0)
        self.assertEqual(ctx.exception.code, "invalid_request")

        # Post and pay
        self.service.invoice_post(self.env, invoice_id)
        pay_res = self.service.invoice_register_payment(
            self.env, invoice_id, amount=120.0, memo="Payment for test invoice"
        )
        self.assertEqual(pay_res["invoice_id"], invoice_id)
        self.assertIn(pay_res["payment_state"], ("paid", "in_payment"))
        self.assertEqual(pay_res["amount_residual"], 0.0)

    def test_invoice_reverse(self):
        """Reverse (refund) a posted invoice."""
        draft = self.service.invoice_create_draft(
            self.env,
            partner_id=self.partner.id,
            lines=[{"name": "Refundable item", "price_unit": 80.0, "quantity": 1.0}],
        )
        invoice_id = draft["id"]

        # Reversing a draft invoice fails
        with self.assertRaises(McpError) as ctx:
            self.service.invoice_reverse(self.env, invoice_id)
        self.assertEqual(ctx.exception.code, "invalid_request")

        # Post and reverse
        self.service.invoice_post(self.env, invoice_id)
        rev_res = self.service.invoice_reverse(self.env, invoice_id, reason="Customer dissatisfied")
        self.assertTrue(rev_res["credit_note_id"])
        self.assertEqual(rev_res["move_type"], "out_refund")
        self.assertEqual(rev_res["reversed_move_id"], invoice_id)

    def test_invoice_send(self):
        """Send invoice via chatter / email."""
        draft = self.service.invoice_create_draft(
            self.env,
            partner_id=self.partner.id,
            lines=[{"name": "Send test line", "price_unit": 60.0, "quantity": 1.0}],
        )
        invoice_id = draft["id"]
        self.service.invoice_post(self.env, invoice_id)
        send_res = self.service.invoice_send(
            self.env, invoice_id, email_to="test_recipient@example.com", subject="Your Invoice"
        )
        self.assertEqual(send_res["invoice_id"], invoice_id)
        self.assertTrue(send_res["sent"])
        self.assertEqual(send_res["email_to"], "test_recipient@example.com")
        self.assertEqual(send_res["subject"], "Your Invoice")

    def test_idempotency_record_operations(self):
        """mcp.idempotency.record get_result and store_result."""
        idemp_model = self.env["mcp.idempotency.record"]
        key = "idemp-key-xyz"
        user_id = self.env.user.id
        op = "invoice_create_draft"

        # Initial get is None
        self.assertIsNone(idemp_model.get_result(key, user_id, op))

        # Store result
        data = {"id": 42, "state": "draft"}
        stored = idemp_model.store_result(key, user_id, op, data, model="account.move", res_id=42)
        self.assertTrue(stored)

        # Retrieve result
        cached = idemp_model.get_result(key, user_id, op)
        self.assertEqual(cached, data)

        # A key already used cannot be claimed again, another one can
        with self.assertRaises(McpError) as ctx:
            idemp_model.reserve(key, user_id, op)
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("idempotency_conflict", 409))
        idemp_model.reserve("another-key", user_id, op)
        self.assertIsNone(idemp_model.get_result("another-key", user_id, op))

        # Update existing
        data2 = {"id": 42, "state": "posted"}
        idemp_model.store_result(key, user_id, op, data2, model="account.move", res_id=42)
        self.assertEqual(idemp_model.get_result(key, user_id, op), data2)


@tagged("post_install", "-at_install")
class TestMcpInvoiceHttp(McpHttpTestCommon):
    """HTTP integration tests for invoice operations through /mcp_multiplat/call."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Ensure user_http has account invoicing group
        invoice_group = cls.env.ref("account.group_account_invoice")
        groups_field = "group_ids" if "group_ids" in cls.env["res.users"]._fields else "groups_id"
        cls.user_http.write({groups_field: [Command.link(invoice_group.id)]})

        cls.partner = cls.env["res.partner"].create(
            {
                "name": "HTTP Test Customer",
                "email": "http_customer@example.com",
            }
        )

    def setUp(self):
        super().setUp()
        # Policy with read and billing scopes
        self.mcp_key_policy(self.user_http, [self.scope_read, self.scope_billing])

    def test_invoice_scope_required(self):
        """Operation requires billing scope."""
        # Key with only read scope
        key_read_only = self.generate_key(self.user_b, name="read only key")
        self.mcp_key_policy(self.user_b, [self.scope_read], name="read only key")

        status, body = self.call(
            {
                "operation": "invoice_create_draft",
                "partner_id": self.partner.id,
            },
            key=key_read_only,
        )
        self.assertEqual(status, 403)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "scope_required")

    def test_invoice_lifecycle_http(self):
        """Full HTTP invoice lifecycle: create, review, dry-run, post, pdf, payment, reverse."""
        # 1. Create draft invoice
        status, body = self.call(
            {
                "operation": "invoice_create_draft",
                "partner_id": self.partner.id,
                "lines": [{"name": "Web service", "price_unit": 200.0, "quantity": 1.0}],
                "ref": "HTTP-INV-001",
            }
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        invoice_id = body["result"]["id"]
        self.assertEqual(body["result"]["state"], "draft")
        self.assertEqual(body["result"]["amount_total"], 200.0)

        # 2. Review draft
        status, body = self.call(
            {
                "operation": "invoice_review",
                "invoice_id": invoice_id,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["result"]["can_post"])

        # 3. Dry run post
        status, body = self.call(
            {
                "operation": "invoice_post",
                "invoice_id": invoice_id,
                "dry_run": True,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["result"]["dry_run"])

        # 4. Status check - still draft
        status, body = self.call(
            {
                "operation": "invoice_status",
                "invoice_id": invoice_id,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["result"]["state"], "draft")

        # 5. Real post
        status, body = self.call(
            {
                "operation": "invoice_post",
                "invoice_id": invoice_id,
                "dry_run": False,
                "confirmed": True,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["result"]["state"], "posted")

        # 6. Status check - now posted
        status, body = self.call(
            {
                "operation": "invoice_status",
                "invoice_id": invoice_id,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["result"]["state"], "posted")

        # 7. Render PDF
        status, body = self.call(
            {
                "operation": "invoice_pdf",
                "invoice_id": invoice_id,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertGreater(body["result"]["file_size"], 0)

        # 8. Register payment
        status, body = self.call(
            {
                "operation": "invoice_register_payment",
                "invoice_id": invoice_id,
                "amount": 200.0,
                "memo": "Payment via HTTP",
                "confirmed": True,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertIn(body["result"]["payment_state"], ("paid", "in_payment"))

        # 9. Reverse invoice
        status, body = self.call(
            {
                "operation": "invoice_reverse",
                "invoice_id": invoice_id,
                "reason": "Test reverse",
                "confirmed": True,
            }
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["result"]["credit_note_id"])
        self.assertEqual(body["result"]["reversed_move_id"], invoice_id)

    def test_invoice_idempotency_http(self):
        """Idempotent draft invoice creation returns the cached result without duplicate records."""
        idemp_key = "idemp-http-tx-999"
        payload = {
            "operation": "invoice_create_draft",
            "partner_id": self.partner.id,
            "lines": [{"name": "Idempotent item", "price_unit": 99.0, "quantity": 1.0}],
            "idempotency_key": idemp_key,
        }

        # First call creates the invoice
        status1, body1 = self.call(payload)
        self.assertEqual(status1, 200, body1)
        created_id = body1["result"]["id"]

        # Second call with the same idempotency key
        status2, body2 = self.call(payload)
        self.assertEqual(status2, 200, body2)
        second_id = body2["result"]["id"]

        self.assertEqual(created_id, second_id)

        # A failed operation releases its key
        failing = {**payload, "partner_id": 999_999_999, "idempotency_key": "idemp-http-tx-1000"}
        for _attempt in range(2):
            status, body = self.call(failing)
            self.assertEqual((status, body["error"]["code"]), (404, "not_found"))
        status, body = self.call({**failing, "partner_id": self.partner.id})
        self.assertEqual(status, 200, body)

        # Verify only one move exists with that reference / id
        moves = self.env["account.move"].search([("id", "=", created_id)])
        self.assertEqual(len(moves), 1)
