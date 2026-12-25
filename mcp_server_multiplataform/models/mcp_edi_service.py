# Part of MCP Server Multiplataform. See LICENSE file for full copyright and licensing details.
"""MCP Multi-Country Electronic Invoicing Service: adapters for ES, MX, AR, CL, PE, CO and generic EDI."""

import base64
import logging

from odoo.addons.mcp_server_multiplataform.models.mcp_exceptions import McpError

from odoo import api, models

_logger = logging.getLogger(__name__)

# Registry of 10 supported country adapters with graceful degradation.
EDI_ADAPTER_REGISTRY = (
    {
        "adapter": "es_verifactu",
        "country": "ES",
        "name": "VeriFactu",
        "module": "l10n_es_edi_verifactu",
        "description": "Spanish Veri*Factu electronic invoicing (AEAT verifiable/non-verifiable systems)",
    },
    {
        "adapter": "es_tbai",
        "country": "ES",
        "name": "TicketBAI",
        "module": "l10n_es_edi_tbai",
        "description": "Basque Country TicketBAI / Batuz electronic invoicing",
    },
    {
        "adapter": "es_facturae",
        "country": "ES",
        "name": "Facturae",
        "module": "l10n_es_edi_facturae",
        "description": "Spanish Facturae format for B2G public administration invoicing",
    },
    {
        "adapter": "es_sii",
        "country": "ES",
        "name": "SII",
        "module": "l10n_es_edi_sii",
        "description": "Spanish SII (Suministro Inmediato de Información) VAT reporting",
    },
    {
        "adapter": "mx_cfdi",
        "country": "MX",
        "name": "CFDI 4.0",
        "module": "l10n_mx_edi",
        "description": "Mexican CFDI 4.0 electronic invoicing with SAT fiscal stamping",
    },
    {
        "adapter": "ar_afip",
        "country": "AR",
        "name": "AFIP/ARCA",
        "module": "l10n_ar_edi",
        "description": "Argentine AFIP / ARCA electronic invoicing with CAE generation",
    },
    {
        "adapter": "cl_sii",
        "country": "CL",
        "name": "SII DTE",
        "module": "l10n_cl_edi",
        "description": "Chilean SII DTE (Documento Tributario Electrónico)",
    },
    {
        "adapter": "pe_sunat",
        "country": "PE",
        "name": "SUNAT",
        "module": "l10n_pe_edi",
        "description": "Peruvian SUNAT electronic invoicing (OSE/UBL 2.1)",
    },
    {
        "adapter": "co_dian",
        "country": "CO",
        "name": "DIAN",
        "module": "l10n_co_edi",
        "description": "Colombian DIAN electronic invoicing with CUFE validation",
    },
    {
        "adapter": "generic_edi",
        "country": None,
        "name": "Generic EDI",
        "module": "account_edi",
        "description": "Standard Odoo electronic data interchange (account_edi fallback)",
    },
)

KNOWN_ADAPTER_NAMES = frozenset(item["adapter"] for item in EDI_ADAPTER_REGISTRY)


class McpEdiService(models.AbstractModel):
    _name = "mcp.edi.service"
    _description = "MCP Multi-Country Electronic Invoicing Service"

    @api.model
    def _ensure_account(self, env):
        """Raise 404 if the account module is not installed."""
        if "account.move" not in env:
            raise McpError("module_not_installed", "The account module is not installed.", 404)

    @api.model
    def _get_move(self, env, invoice_id):
        """Validate invoice_id and return the account.move record."""
        self._ensure_account(env)
        if not invoice_id or not isinstance(invoice_id, int):
            raise McpError("invalid_request", "invoice_id is required.", 400)
        move = env["account.move"].browse(invoice_id).exists()
        if not move:
            raise McpError("not_found", f"Invoice {invoice_id} not found.", 404)
        return move

    @api.model
    def _installed_modules(self, env):
        """Return the set of installed EDI module names."""
        if hasattr(env, "__getitem__") and "ir.module.module" in env:
            module_names = [item["module"] for item in EDI_ADAPTER_REGISTRY]
            records = (
                env["ir.module.module"]
                .sudo()
                .search([("name", "in", module_names), ("state", "=", "installed")])
            )
            return set(records.mapped("name"))
        return set()

    @api.model
    def _detect_adapter(self, env, move, adapter_name=None):
        """Detect or validate the applicable EDI adapter for the given invoice."""
        installed = self._installed_modules(env)

        if adapter_name is not None:
            if adapter_name not in KNOWN_ADAPTER_NAMES:
                raise McpError("invalid_request", f"Unknown EDI adapter {adapter_name!r}.", 400)
            target = next(item for item in EDI_ADAPTER_REGISTRY if item["adapter"] == adapter_name)
            return adapter_name if target["module"] in installed else None

        country_code = (move.company_id.country_code or "").upper()

        # Check explicit move properties for installed modules
        if "l10n_es_edi_verifactu" in installed and (
            getattr(move, "l10n_es_edi_verifactu_required", False)
            or getattr(move, "l10n_es_edi_verifactu_document_ids", None)
        ):
            return "es_verifactu"
        if "l10n_es_edi_tbai" in installed and (
            getattr(move, "l10n_es_tbai_is_required", False)
            or getattr(move, "l10n_es_tbai_post_document_id", None)
        ):
            return "es_tbai"
        if "l10n_es_edi_sii" in installed and (
            getattr(move, "l10n_es_edi_is_required", False)
            or getattr(move, "l10n_es_edi_csv", None)
        ):
            return "es_sii"
        if "l10n_es_edi_facturae" in installed and getattr(
            move, "l10n_es_edi_facturae_xml_id", None
        ):
            return "es_facturae"

        if "l10n_mx_edi" in installed and (
            getattr(move, "l10n_mx_edi_is_cfdi_needed", False)
            or getattr(move, "l10n_mx_edi_cfdi_uuid", None)
        ):
            return "mx_cfdi"

        if "l10n_ar_edi" in installed and (
            getattr(move, "l10n_ar_afip_auth_code", None)
            or (
                hasattr(move, "_is_argentina_electronic_invoice")
                and move._is_argentina_electronic_invoice()
            )
        ):
            return "ar_afip"

        if "l10n_cl_edi" in installed and (
            getattr(move, "l10n_cl_dte_status", None) or getattr(move, "l10n_cl_sii_barcode", None)
        ):
            return "cl_sii"

        if "l10n_pe_edi" in installed and getattr(move, "l10n_pe_edi_is_required", False):
            return "pe_sunat"

        if "l10n_co_edi" in installed and getattr(move, "l10n_co_edi_cufe_cude_ref", None):
            return "co_dian"

        # Match by company country if the corresponding module is installed
        if country_code == "ES":
            for candidate in ("es_verifactu", "es_tbai", "es_sii", "es_facturae"):
                mod = next(
                    item["module"] for item in EDI_ADAPTER_REGISTRY if item["adapter"] == candidate
                )
                if mod in installed:
                    return candidate
        elif country_code == "MX" and "l10n_mx_edi" in installed:
            return "mx_cfdi"
        elif country_code == "AR" and "l10n_ar_edi" in installed:
            return "ar_afip"
        elif country_code == "CL" and "l10n_cl_edi" in installed:
            return "cl_sii"
        elif country_code == "PE" and "l10n_pe_edi" in installed:
            return "pe_sunat"
        elif country_code == "CO" and "l10n_co_edi" in installed:
            return "co_dian"

        # Fallback to generic account_edi if installed and active on the move
        if (
            "account_edi" in installed
            and hasattr(move, "edi_document_ids")
            and move.edi_document_ids
        ):
            return "generic_edi"

        return None

    @api.model
    def _extract_account_edi_docs(self, move):
        """Extract documents list from account.move.edi_document_ids."""
        docs = []
        if hasattr(move, "edi_document_ids"):
            for doc in move.edi_document_ids:
                docs.append(
                    {
                        "id": doc.id,
                        "edi_format": getattr(doc.edi_format_id, "name", None),
                        "state": doc.state,
                        "error": getattr(doc, "error", None) or None,
                    }
                )
        return docs

    @api.model
    def _build_status(self, env, move, adapter_name):
        """Build the full status dictionary for an applicable adapter."""
        country = move.company_id.country_code or None
        state = "draft" if move.state == "draft" else "to_send"
        is_signed = False
        legal_identifier = None
        errors = []
        documents = []

        if adapter_name == "es_verifactu":
            if move.state != "draft":
                state = getattr(move, "l10n_es_edi_verifactu_state", False) or "to_send"
            is_signed = bool(
                getattr(move, "l10n_es_edi_verifactu_state", None)
                in ("accepted", "registered_with_errors")
            )
            legal_identifier = getattr(move, "l10n_es_edi_verifactu_qr_code", None) or move.name
            warning = getattr(move, "l10n_es_edi_verifactu_warning", None)
            if warning:
                errors.append(str(warning))
            for doc in getattr(move, "l10n_es_edi_verifactu_document_ids", []):
                documents.append(
                    {
                        "id": doc.id,
                        "state": getattr(doc, "state", None),
                        "name": getattr(doc, "name", None) or f"VeriFactu {doc.id}",
                    }
                )

        elif adapter_name == "es_tbai":
            if move.state != "draft":
                state = getattr(move, "l10n_es_tbai_state", False) or "to_send"
            is_signed = bool(
                getattr(move, "l10n_es_tbai_state", None) == "sent"
                or getattr(move, "l10n_es_tbai_post_document_id", False)
            )
            legal_identifier = getattr(move, "l10n_es_tbai_chain_index", None) or move.name
            post_doc = getattr(move, "l10n_es_tbai_post_document_id", None)
            msg = getattr(post_doc, "response_message", None) if post_doc else None
            if msg and getattr(move, "l10n_es_tbai_state", None) != "sent":
                errors.append(str(msg))
            if getattr(move, "l10n_es_tbai_post_document_id", None):
                documents.append(
                    {
                        "id": move.l10n_es_tbai_post_document_id.id,
                        "name": move.l10n_es_tbai_post_document_id.name,
                        "format": "xml",
                    }
                )
            if getattr(move, "l10n_es_tbai_cancel_document_id", None):
                documents.append(
                    {
                        "id": move.l10n_es_tbai_cancel_document_id.id,
                        "name": move.l10n_es_tbai_cancel_document_id.name,
                        "format": "xml",
                    }
                )

        elif adapter_name == "es_facturae":
            if getattr(move, "l10n_es_edi_facturae_xml_id", False):
                state = "sent"
                is_signed = True
            legal_identifier = move.name
            if getattr(move, "l10n_es_edi_facturae_xml_id", False):
                documents.append(
                    {
                        "id": move.l10n_es_edi_facturae_xml_id.id,
                        "name": move.l10n_es_edi_facturae_xml_id.name,
                        "format": "xml",
                    }
                )

        elif adapter_name == "es_sii":
            if getattr(move, "l10n_es_edi_csv", False):
                state = "sent"
                is_signed = True
            elif move.state != "draft":
                state = getattr(move, "edi_state", False) or "to_send"
                is_signed = bool(getattr(move, "edi_state", None) == "sent")
            legal_identifier = getattr(move, "l10n_es_edi_csv", None) or move.name
            err = getattr(move, "edi_error_message", None)
            if err:
                errors.append(str(err))
            documents = self._extract_account_edi_docs(move)

        elif adapter_name == "mx_cfdi":
            if move.state != "draft":
                state = getattr(move, "l10n_mx_edi_cfdi_state", False) or "to_send"
            is_signed = bool(
                getattr(move, "l10n_mx_edi_cfdi_uuid", False)
                or getattr(move, "l10n_mx_edi_cfdi_state", None) == "sent"
            )
            legal_identifier = getattr(move, "l10n_mx_edi_cfdi_uuid", None)
            for doc in getattr(move, "l10n_mx_edi_invoice_document_ids", []):
                if getattr(doc, "state", None) in (
                    "invoice_sent_failed",
                    "invoice_cancel_failed",
                ):
                    msg = getattr(doc, "message", None)
                    if msg:
                        errors.append(str(msg))
            if getattr(move, "l10n_mx_edi_cfdi_attachment_id", False):
                documents.append(
                    {
                        "id": move.l10n_mx_edi_cfdi_attachment_id.id,
                        "name": move.l10n_mx_edi_cfdi_attachment_id.name,
                        "format": "xml",
                    }
                )

        elif adapter_name == "ar_afip":
            afip_res = getattr(move, "l10n_ar_afip_result", None)
            if afip_res == "A":
                state = "accepted"
            elif afip_res == "R":
                state = "rejected"
            elif getattr(move, "l10n_ar_afip_auth_code", None):
                state = "sent"
            is_signed = bool(getattr(move, "l10n_ar_afip_auth_code", False))
            legal_identifier = getattr(move, "l10n_ar_afip_auth_code", None)
            if afip_res == "R" and getattr(move, "l10n_ar_afip_xml_response", None):
                errors.append(str(move.l10n_ar_afip_xml_response))

        elif adapter_name == "cl_sii":
            if move.state != "draft":
                state = getattr(move, "l10n_cl_dte_status", False) or "not_sent"
            is_signed = bool(
                getattr(move, "l10n_cl_dte_status", None) == "accepted"
                or getattr(move, "l10n_cl_sii_barcode", False)
            )
            legal_identifier = getattr(move, "l10n_cl_sii_send_ident", None) or move.name
            dte_st = getattr(move, "l10n_cl_dte_status", None)
            if dte_st in ("rejected", "objected"):
                errors.append(str(dte_st))
            if getattr(move, "l10n_cl_dte_file", False):
                documents.append(
                    {
                        "id": move.l10n_cl_dte_file.id,
                        "name": move.l10n_cl_dte_file.name,
                        "format": "xml",
                    }
                )

        elif adapter_name == "pe_sunat":
            if move.state != "draft":
                state = getattr(move, "edi_state", False) or "to_send"
            is_signed = bool(getattr(move, "edi_state", None) in ("sent", "to_cancel"))
            legal_identifier = move.name
            err = getattr(move, "edi_error_message", None)
            if err:
                errors.append(str(err))
            documents = self._extract_account_edi_docs(move)

        elif adapter_name == "co_dian":
            if getattr(move, "l10n_co_edi_cufe_cude_ref", False):
                state = "sent"
                is_signed = True
            elif move.state != "draft":
                state = getattr(move, "edi_state", False) or "to_send"
                is_signed = bool(getattr(move, "edi_state", None) == "sent")
            legal_identifier = getattr(move, "l10n_co_edi_cufe_cude_ref", None) or move.name
            err = getattr(move, "edi_error_message", None)
            if err:
                errors.append(str(err))
            documents = self._extract_account_edi_docs(move)

        elif adapter_name == "generic_edi":
            if move.state != "draft":
                state = getattr(move, "edi_state", False) or "to_send"
            is_signed = bool(getattr(move, "edi_state", None) in ("sent", "to_cancel"))
            legal_identifier = move.name
            err = getattr(move, "edi_error_message", None)
            if err:
                errors.append(str(err))
            documents = self._extract_account_edi_docs(move)

        # Fallback to search any XML attachments on account.move if none recorded
        if not documents:
            attachments = (
                env["ir.attachment"]
                .sudo()
                .search(
                    [
                        ("res_model", "=", "account.move"),
                        ("res_id", "=", move.id),
                        "|",
                        ("mimetype", "in", ("application/xml", "text/xml")),
                        ("name", "=ilike", "%.xml"),
                    ]
                )
            )
            for att in attachments:
                documents.append({"id": att.id, "name": att.name, "format": "xml"})

        return {
            "invoice_id": move.id,
            "name": move.name,
            "country": country,
            "adapter": adapter_name,
            "applicable": True,
            "state": state,
            "is_signed": is_signed,
            "legal_identifier": legal_identifier,
            "errors": errors,
            "documents": documents,
        }

    # Public operations

    @api.model
    def invoice_edi_supported(self, env):
        """Return the list of all 10 registered EDI adapters with installation status."""
        installed = self._installed_modules(env)
        return [
            {
                "adapter": item["adapter"],
                "country": item["country"],
                "name": item["name"],
                "module": item["module"],
                "installed": item["module"] in installed,
                "description": item["description"],
            }
            for item in EDI_ADAPTER_REGISTRY
        ]

    @api.model
    def invoice_edi_status(self, env, invoice_id):
        """Return the electronic invoicing status for the given invoice."""
        move = self._get_move(env, invoice_id)
        country = move.company_id.country_code or None
        adapter_name = self._detect_adapter(env, move)

        if not adapter_name:
            return {
                "invoice_id": move.id,
                "name": move.name,
                "country": country,
                "adapter": None,
                "applicable": False,
                "state": "not_applicable",
                "is_signed": False,
                "legal_identifier": None,
                "errors": [],
                "documents": [],
            }

        return self._build_status(env, move, adapter_name)

    @api.model
    def invoice_edi_send(self, env, invoice_id, adapter=None):
        """Send the invoice electronically via the applicable country EDI adapter."""
        move = self._get_move(env, invoice_id)
        if move.state == "draft":
            raise McpError(
                "validation_error",
                f"Cannot send draft invoice {move.name or move.id}. Post the invoice first.",
                400,
            )
        adapter_name = self._detect_adapter(env, move, adapter_name=adapter)
        if not adapter_name:
            raise McpError(
                "not_found",
                f"No applicable electronic invoicing module found for invoice {invoice_id}.",
                404,
            )

        if adapter_name == "es_verifactu":
            if hasattr(move, "_l10n_es_edi_verifactu_mark_for_next_batch"):
                move._l10n_es_edi_verifactu_mark_for_next_batch()
            if "l10n_es_edi_verifactu.document" in env:
                docs = (
                    move.l10n_es_edi_verifactu_document_ids._filter_waiting()
                    if hasattr(move, "l10n_es_edi_verifactu_document_ids")
                    else env["l10n_es_edi_verifactu.document"]
                )
                if hasattr(docs, "_send_as_batch"):
                    docs._send_as_batch()
        elif adapter_name == "es_tbai":
            if hasattr(move, "l10n_es_tbai_post"):
                move.l10n_es_tbai_post()
            elif hasattr(move, "l10n_es_tbai_send_bill"):
                move.l10n_es_tbai_send_bill()
        elif adapter_name == "es_facturae":
            if hasattr(move, "_l10n_es_edi_facturae_render_facturae"):
                move._l10n_es_edi_facturae_render_facturae()
            elif hasattr(move, "_l10n_es_edi_facturae_export_facturae"):
                move._l10n_es_edi_facturae_export_facturae()
        elif adapter_name == "mx_cfdi":
            if hasattr(move, "_l10n_mx_edi_cfdi_invoice_try_send"):
                move._l10n_mx_edi_cfdi_invoice_try_send()
            elif hasattr(move, "_l10n_mx_edi_cfdi_invoice_retry_send"):
                move._l10n_mx_edi_cfdi_invoice_retry_send()
        elif adapter_name == "ar_afip":
            if hasattr(move, "_l10n_ar_do_afip_ws_request_cae"):
                move._l10n_ar_do_afip_ws_request_cae()
            elif hasattr(move, "l10n_ar_verify_on_afip"):
                move.l10n_ar_verify_on_afip()
        elif adapter_name == "cl_sii":
            if hasattr(move, "l10n_cl_send_dte_to_sii"):
                move.l10n_cl_send_dte_to_sii()
        else:
            # es_sii, pe_sunat, co_dian, generic_edi
            if hasattr(move, "action_process_edi_web_services"):
                move.action_process_edi_web_services()
            elif hasattr(move, "button_process_edi_web_services"):
                move.button_process_edi_web_services()

        return self.invoice_edi_status(env, move.id)

    @api.model
    def invoice_edi_cancel(
        self, env, invoice_id, reason=None, cancellation_type=None, replacement_uuid=None
    ):
        """Cancel an electronic invoice with the applicable country authority."""
        move = self._get_move(env, invoice_id)
        adapter_name = self._detect_adapter(env, move)
        if not adapter_name:
            raise McpError(
                "not_found",
                f"No applicable electronic invoicing module found for invoice {invoice_id}.",
                404,
            )

        if adapter_name == "mx_cfdi":
            if cancellation_type and hasattr(move, "l10n_mx_edi_invoice_cancellation_reason"):
                move.l10n_mx_edi_invoice_cancellation_reason = cancellation_type
            elif reason and hasattr(move, "l10n_mx_edi_invoice_cancellation_reason"):
                move.l10n_mx_edi_invoice_cancellation_reason = reason
            if replacement_uuid and hasattr(move, "l10n_mx_edi_cfdi_origin"):
                move.l10n_mx_edi_cfdi_origin = f"04|{replacement_uuid}"
            if hasattr(move, "_l10n_mx_edi_cfdi_invoice_try_cancel"):
                move._l10n_mx_edi_cfdi_invoice_try_cancel()
            elif hasattr(move, "button_request_cancel"):
                move.button_request_cancel()
        elif adapter_name == "es_tbai":
            if hasattr(move, "l10n_es_tbai_cancel"):
                move.l10n_es_tbai_cancel()
        elif adapter_name == "es_verifactu":
            if hasattr(move, "l10n_es_edi_verifactu_button_cancel"):
                move.l10n_es_edi_verifactu_button_cancel()
        else:
            if hasattr(move, "button_cancel_posted_moves"):
                move.button_cancel_posted_moves()

        return self.invoice_edi_status(env, move.id)

    @api.model
    def invoice_edi_download(self, env, invoice_id, file_format="xml"):
        """Download the signed XML document for the invoice."""
        move = self._get_move(env, invoice_id)
        if (file_format or "").lower() != "xml":
            raise McpError(
                "invalid_request",
                f"Unsupported file_format {file_format!r}. Only 'xml' is supported.",
                400,
            )

        attachment = None
        # 1. Check known adapter-specific attachment fields on the move
        for field_name in (
            "l10n_mx_edi_cfdi_attachment_id",
            "l10n_es_edi_facturae_xml_id",
            "l10n_cl_dte_file",
        ):
            candidate = getattr(move, field_name, None)
            if candidate and getattr(candidate, "datas", None):
                attachment = candidate
                break

        # 2. Check account_edi documents
        if not attachment and hasattr(move, "edi_document_ids"):
            for doc in move.edi_document_ids:
                if getattr(doc, "attachment_id", None) and getattr(
                    doc.attachment_id, "datas", None
                ):
                    attachment = doc.attachment_id
                    break

        # 3. Check attachments linked to the move
        if not attachment:
            domain = [
                ("res_model", "=", "account.move"),
                ("res_id", "=", move.id),
                "|",
                ("mimetype", "in", ("application/xml", "text/xml")),
                ("name", "=ilike", "%.xml"),
            ]
            attachment = env["ir.attachment"].sudo().search(domain, limit=1, order="id desc")

        has_content = attachment and (
            getattr(attachment, "raw", None) or getattr(attachment, "datas", None)
        )
        if not has_content:
            raise McpError(
                "not_found", "No electronic invoice XML document found for this invoice.", 404
            )

        if getattr(attachment, "raw", None):
            raw = attachment.raw
            raw_bytes = raw.content if hasattr(raw, "content") else bytes(raw)
            content_base64 = base64.b64encode(raw_bytes).decode("ascii")
            file_size = len(raw_bytes)
        else:
            datas = attachment.datas
            content_base64 = datas.decode("ascii") if isinstance(datas, bytes) else (datas or "")
            file_size = getattr(attachment, "file_size", 0) or len(content_base64)

        return {
            "invoice_id": move.id,
            "filename": attachment.name or f"invoice_{move.id}.xml",
            "format": "xml",
            "content_base64": content_base64,
            "file_size": file_size,
        }
