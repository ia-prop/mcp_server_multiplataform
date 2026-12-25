# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP Invoice Service: lifecycle operations for account.move and account.payment."""

import base64
import logging

from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError

from odoo import Command, api, models

_logger = logging.getLogger(__name__)

ALLOWED_MOVE_TYPES = frozenset(("out_invoice", "out_refund", "in_invoice", "in_refund"))


class McpInvoiceService(models.AbstractModel):
    _name = "mcp.invoice.service"
    _description = "MCP Invoice Service"

    @api.model
    def _ensure_account(self, env):
        """Raise 404 if the account module is not installed."""
        if "account.move" not in env:
            raise McpError("module_not_installed", "The account module is not installed.", 404)

    @api.model
    def invoice_create_draft(
        self,
        env,
        partner_id,
        move_type="out_invoice",
        invoice_date=None,
        invoice_date_due=None,
        lines=None,
        currency_id=None,
        ref=None,
        journal_id=None,
    ):
        """Create a draft invoice or credit note and return its summary."""
        self._ensure_account(env)
        if move_type not in ALLOWED_MOVE_TYPES:
            raise McpError(
                "invalid_request",
                f"Invalid move_type {move_type!r}. Allowed: {', '.join(sorted(ALLOWED_MOVE_TYPES))}.",
                400,
            )
        if not partner_id or not isinstance(partner_id, int):
            raise McpError("invalid_request", "partner_id is required.", 400)
        partner = env["res.partner"].browse(partner_id).exists()
        if not partner:
            raise McpError("not_found", f"Partner {partner_id} not found.", 404)

        invoice_line_ids = []
        for line in lines or []:
            if not isinstance(line, dict):
                raise McpError("invalid_request", "Each invoice line must be an object.", 400)
            name = line.get("name")
            if not name or not isinstance(name, str):
                raise McpError(
                    "invalid_request", "Line 'name' is required and must be a string.", 400
                )
            line_vals = {
                "name": name,
                "price_unit": float(line.get("price_unit", 0.0)),
                "quantity": float(line.get("quantity", 1.0)),
            }
            if line.get("product_id"):
                line_vals["product_id"] = int(line["product_id"])
            if line.get("tax_ids") is not None:
                tax_ids = line["tax_ids"]
                if not isinstance(tax_ids, list):
                    raise McpError("invalid_request", "tax_ids must be a list of integers.", 400)
                line_vals["tax_ids"] = [Command.set([int(t) for t in tax_ids])]
            invoice_line_ids.append(Command.create(line_vals))

        vals = {
            "move_type": move_type,
            "partner_id": partner.id,
        }
        if invoice_date:
            vals["invoice_date"] = invoice_date
        if invoice_date_due:
            vals["invoice_date_due"] = invoice_date_due
        if currency_id:
            vals["currency_id"] = currency_id
        if ref:
            vals["ref"] = ref
        if journal_id:
            vals["journal_id"] = journal_id
        if invoice_line_ids:
            vals["invoice_line_ids"] = invoice_line_ids

        move = env["account.move"].create(vals)
        return {
            "id": move.id,
            "name": move.name,
            "move_type": move.move_type,
            "state": move.state,
            "partner_id": move.partner_id.id,
            "partner_name": move.partner_id.name,
            "invoice_date": str(move.invoice_date) if move.invoice_date else None,
            "invoice_date_due": str(move.invoice_date_due) if move.invoice_date_due else None,
            "amount_untaxed": move.amount_untaxed,
            "amount_tax": move.amount_tax,
            "amount_total": move.amount_total,
            "lines_count": len(move.invoice_line_ids),
        }

    @api.model
    def invoice_review(self, env, invoice_id):
        """Review an invoice and check partner, lines, taxes, journal and duplicates."""
        self._ensure_account(env)
        if not invoice_id or not isinstance(invoice_id, int):
            raise McpError("invalid_request", "invoice_id is required.", 400)
        move = env["account.move"].browse(invoice_id).exists()
        if not move:
            raise McpError("not_found", f"Invoice {invoice_id} not found.", 404)

        blocking_issues = []
        warnings = []

        # Partner check
        if not move.partner_id:
            blocking_issues.append("Partner is missing.")
        elif not move.partner_id.active:
            blocking_issues.append("Partner is archived / inactive.")

        # Lines check
        non_section_lines = move.invoice_line_ids.filtered(
            lambda line: line.display_type not in ("line_section", "line_note")
        )
        if not non_section_lines:
            blocking_issues.append("Invoice must have at least one line.")
        else:
            valid_lines = non_section_lines.filtered(
                lambda line: line.price_unit != 0 and line.quantity != 0
            )
            if not valid_lines:
                blocking_issues.append(
                    "Invoice must have at least one line with non-zero price and quantity."
                )
            zero_lines = non_section_lines.filtered(
                lambda line: line.price_unit == 0 or line.quantity == 0
            )
            if zero_lines:
                warnings.append(f"{len(zero_lines)} line(s) have zero price or zero quantity.")
            lines_without_taxes = non_section_lines.filtered(lambda line: not line.tax_ids)
            if lines_without_taxes:
                warnings.append(f"{len(lines_without_taxes)} line(s) have no taxes configured.")

        # Journal check
        if not move.journal_id:
            blocking_issues.append("Journal is missing.")
        elif not move.journal_id.active:
            blocking_issues.append("Journal is archived / inactive.")

        # Duplicate check
        duplicate_found = False
        duplicate_domain = [
            ("id", "!=", move.id),
            ("partner_id", "=", move.partner_id.id),
            ("state", "!=", "cancel"),
            ("move_type", "=", move.move_type),
        ]
        if move.partner_id:
            duplicates = env["account.move"].search(duplicate_domain)
            if move.ref:
                same_ref = duplicates.filtered(lambda m: m.ref and m.ref == move.ref)
                if same_ref:
                    duplicate_found = True
                    warnings.append(
                        f"Possible duplicate invoice with reference {move.ref!r} "
                        f"(invoice ID {same_ref[0].id}, {same_ref[0].name})."
                    )
            if not duplicate_found and move.amount_total and move.invoice_date:
                same_amount = duplicates.filtered(
                    lambda m: (
                        m.amount_total == move.amount_total and m.invoice_date == move.invoice_date
                    )
                )
                if same_amount:
                    duplicate_found = True
                    warnings.append(
                        f"Possible duplicate invoice with same amount ({move.amount_total}) "
                        f"and date ({move.invoice_date}) (invoice ID {same_amount[0].id}, {same_amount[0].name})."
                    )

        # State check
        if move.state != "draft":
            blocking_issues.append(
                f"Invoice is not in draft state (current state: {move.state!r})."
            )

        can_post = move.state == "draft" and len(blocking_issues) == 0
        return {
            "invoice_id": move.id,
            "name": move.name,
            "state": move.state,
            "can_post": can_post,
            "blocking_issues": blocking_issues,
            "warnings": warnings,
            "checks": {
                "partner_set": bool(move.partner_id),
                "partner_active": bool(move.partner_id.active if move.partner_id else False),
                "lines_present": bool(non_section_lines),
                "lines_valid": bool(
                    non_section_lines.filtered(
                        lambda line: line.price_unit != 0 and line.quantity != 0
                    )
                ),
                "taxes_configured": not bool(
                    non_section_lines.filtered(lambda line: not line.tax_ids)
                ),
                "journal_set": bool(move.journal_id),
                "duplicate_detected": duplicate_found,
            },
            "totals": {
                "amount_untaxed": move.amount_untaxed,
                "amount_tax": move.amount_tax,
                "amount_total": move.amount_total,
            },
        }

    @api.model
    def invoice_post(self, env, invoice_id, dry_run=False, confirmed=False):
        """Post a draft invoice after reviewing, optionally as a dry run in a savepoint."""
        self._ensure_account(env)
        review = self.invoice_review(env, invoice_id)
        if review["blocking_issues"]:
            raise McpError(
                "validation_error",
                f"Invoice cannot be posted: {', '.join(review['blocking_issues'])}",
                400,
                details={
                    "blocking_issues": review["blocking_issues"],
                    "warnings": review["warnings"],
                },
            )
        move = env["account.move"].browse(invoice_id)
        if dry_run:

            class _DryRunRollbackError(Exception):
                pass

            try:
                with env.cr.savepoint():
                    move.action_post()
                    raise _DryRunRollbackError()
            except _DryRunRollbackError:
                env.invalidate_all()
            return {
                "dry_run": True,
                "can_post": True,
                "review": review,
            }

        move.action_post()
        return {
            "id": move.id,
            "name": move.name,
            "state": "posted",
            "amount_total": move.amount_total,
            "amount_residual": move.amount_residual,
            "invoice_date": str(move.invoice_date) if move.invoice_date else None,
        }

    @api.model
    def invoice_status(self, env, invoice_id):
        """Return the detailed status, amounts, PDF availability and payment info of an invoice."""
        self._ensure_account(env)
        if not invoice_id or not isinstance(invoice_id, int):
            raise McpError("invalid_request", "invoice_id is required.", 400)
        move = env["account.move"].browse(invoice_id).exists()
        if not move:
            raise McpError("not_found", f"Invoice {invoice_id} not found.", 404)

        has_pdf = bool(
            move.invoice_pdf_report_id
            or env["ir.attachment"].search_count(
                [
                    ("res_model", "=", "account.move"),
                    ("res_id", "=", move.id),
                    ("mimetype", "=", "application/pdf"),
                ]
            )
        )
        payment_ids = (
            move.reconciled_payment_ids.ids if hasattr(move, "reconciled_payment_ids") else []
        )
        return {
            "id": move.id,
            "name": move.name,
            "move_type": move.move_type,
            "state": move.state,
            "payment_state": move.payment_state,
            "amount_untaxed": move.amount_untaxed,
            "amount_tax": move.amount_tax,
            "amount_total": move.amount_total,
            "amount_residual": move.amount_residual,
            "partner_id": move.partner_id.id if move.partner_id else None,
            "partner_name": move.partner_id.name if move.partner_id else None,
            "invoice_date": str(move.invoice_date) if move.invoice_date else None,
            "invoice_date_due": str(move.invoice_date_due) if move.invoice_date_due else None,
            "lines_count": len(move.invoice_line_ids),
            "has_pdf": has_pdf,
            "payment_ids": payment_ids,
        }

    @api.model
    def invoice_pdf(self, env, invoice_id):
        """Render and return the PDF content and file size of an invoice."""
        self._ensure_account(env)
        if not invoice_id or not isinstance(invoice_id, int):
            raise McpError("invalid_request", "invoice_id is required.", 400)
        move = env["account.move"].browse(invoice_id).exists()
        if not move:
            raise McpError("not_found", f"Invoice {invoice_id} not found.", 404)

        report = env.ref("account.account_invoices", raise_if_not_found=False)
        if not report:
            report = env["ir.actions.report"]._get_report("account.account_invoices")
        if not report:
            report = env.ref("account.action_report_invoice", raise_if_not_found=False)
        if not report:
            raise McpError("not_found", "Invoice PDF report action not found.", 404)

        pdf_bytes, _ = env["ir.actions.report"]._render_qweb_pdf(report, res_ids=[move.id])
        filename = (
            f"{move.name.replace('/', '_')}.pdf"
            if move.name and move.name != "/"
            else f"invoice_{move.id}.pdf"
        )
        return {
            "invoice_id": move.id,
            "name": move.name,
            "filename": filename,
            "content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
            "file_size": len(pdf_bytes),
        }

    @api.model
    def invoice_register_payment(
        self, env, invoice_id, amount=None, journal_id=None, payment_date=None, memo=None
    ):
        """Register and post a payment for a posted invoice using the payment wizard."""
        self._ensure_account(env)
        if not invoice_id or not isinstance(invoice_id, int):
            raise McpError("invalid_request", "invoice_id is required.", 400)
        move = env["account.move"].browse(invoice_id).exists()
        if not move:
            raise McpError("not_found", f"Invoice {invoice_id} not found.", 404)
        if move.state != "posted":
            raise McpError("invalid_request", "Only posted invoices can be paid.", 400)

        wizard_ctx = {"active_model": "account.move", "active_ids": [move.id]}
        wizard_vals = {}
        if amount is not None:
            wizard_vals["amount"] = float(amount)
        if journal_id is not None:
            wizard_vals["journal_id"] = int(journal_id)
        if payment_date is not None:
            wizard_vals["payment_date"] = payment_date
        if memo is not None:
            wizard_vals["communication"] = memo

        wizard = env["account.payment.register"].with_context(**wizard_ctx).create(wizard_vals)
        wizard.action_create_payments()
        return {
            "invoice_id": move.id,
            "payment_state": move.payment_state,
            "amount_residual": move.amount_residual,
        }

    @api.model
    def invoice_reverse(self, env, invoice_id, reason=None, date=None, journal_id=None):
        """Create a reversal credit note for a posted invoice."""
        self._ensure_account(env)
        if not invoice_id or not isinstance(invoice_id, int):
            raise McpError("invalid_request", "invoice_id is required.", 400)
        move = env["account.move"].browse(invoice_id).exists()
        if not move:
            raise McpError("not_found", f"Invoice {invoice_id} not found.", 404)
        if move.state != "posted":
            raise McpError("invalid_request", "Only posted invoices can be reversed.", 400)

        default_values = {}
        if reason:
            default_values["ref"] = reason
        if date:
            default_values["date"] = date
            default_values["invoice_date"] = date
        if journal_id:
            default_values["journal_id"] = int(journal_id)

        reverse_move = move._reverse_moves(default_values_list=[default_values])
        return {
            "credit_note_id": reverse_move.id,
            "name": reverse_move.name,
            "move_type": reverse_move.move_type,
            "state": reverse_move.state,
            "reversed_move_id": move.id,
        }

    @api.model
    def invoice_send(self, env, invoice_id, email_to=None, subject=None):
        """Send invoice via chatter / email with attachment."""
        self._ensure_account(env)
        if not invoice_id or not isinstance(invoice_id, int):
            raise McpError("invalid_request", "invoice_id is required.", 400)
        move = env["account.move"].browse(invoice_id).exists()
        if not move:
            raise McpError("not_found", f"Invoice {invoice_id} not found.", 404)
        if move.state == "cancel":
            raise McpError("invalid_request", "Cancelled invoices cannot be sent.", 400)

        subject = subject or f"Invoice {move.name}"
        body = f"<p>Please find attached invoice {move.name}.</p>"
        partner_ids = []
        if email_to:
            partner = env["res.partner"].search([("email", "=", email_to)], limit=1)
            if not partner:
                partner = env["res.partner"].create({"name": email_to, "email": email_to})
            partner_ids.append(partner.id)
        elif move.partner_id:
            partner_ids.append(move.partner_id.id)

        attachment_ids = []
        try:
            report = env.ref("account.account_invoices", raise_if_not_found=False)
            if not report:
                report = env["ir.actions.report"]._get_report("account.account_invoices")
            if not report:
                report = env.ref("account.action_report_invoice", raise_if_not_found=False)
            if report:
                pdf_bytes, _ = env["ir.actions.report"]._render_qweb_pdf(report, res_ids=[move.id])
                filename = (
                    f"{move.name.replace('/', '_')}.pdf"
                    if move.name and move.name != "/"
                    else f"invoice_{move.id}.pdf"
                )
                att = env["ir.attachment"].create(
                    {
                        "name": filename,
                        "type": "binary",
                        "datas": base64.b64encode(pdf_bytes),
                        "res_model": "account.move",
                        "res_id": move.id,
                        "mimetype": "application/pdf",
                    }
                )
                attachment_ids.append(att.id)
        except Exception as exc:
            _logger.warning("Could not render invoice PDF for sending: %s", exc)

        msg = move.message_post(
            body=body,
            subject=subject,
            partner_ids=partner_ids,
            attachment_ids=attachment_ids,
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
        )
        if hasattr(move, "is_move_sent"):
            move.write({"is_move_sent": True})
        return {
            "invoice_id": move.id,
            "name": move.name,
            "sent": True,
            "message_id": msg.id,
            "email_to": email_to or (move.partner_id.email if move.partner_id else None),
            "subject": subject,
        }
