# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-25

### Added
- **Odoo Core Module (`mcp_server_multiplataform`)**:
  - Scoped API key policies (`mcp.key.policy`) linked to Odoo API keys with scope enforcement (`read`, `write`, `billing`, `admin`).
  - Granular model and operation permissions (`mcp.permission`).
  - Callable action registry (`mcp.action`) and audit logging (`mcp.audit.log`).
  - Secure `/mcp_multiplat/call` JSON endpoint with Bearer authentication and secret redaction.
  - Multi-version compatibility layer (`mcp_compat.py`) supporting Odoo 18.0, 19.0, and 20.0 (Community and Enterprise).
- **Module Self-Description & Auto-Discovery**:
  - `module-description-v1.json` JSON Schema specification.
  - Curated and per-module descriptions loaded from `static/description/mcp.json`.
  - Automatic introspection fallback extracting models, fields, view buttons, reports, and groups for undocumented modules.
- **Python MCP Server (`odoo-mcp-multiplat`)**:
  - 26 Model Context Protocol (MCP) tools, resources, and prompts.
  - Local **stdio** transport for desktop AI clients (Claude Desktop, Cursor, VS Code, Gemini CLI).
  - Remote **Streamable-HTTP** ASGI gateway with OAuth 2.1 support (RFC 7636 PKCE S256, RFC 7591 Dynamic Client Registration, RFC 8414 Authorization Server Metadata, RFC 9728 Protected Resource Metadata).
  - Multi-tenant routing via path (`/t/{tenant}/mcp`), headers (`X-Odoo-Tenant`), query parameters, or default configuration.
- **Invoicing Lifecycle Service**:
  - 8 core operations: `invoice_create_draft`, `invoice_review` pre-posting checklist, `invoice_post` with `dry_run` simulation, `invoice_pdf` QWeb generation, `invoice_status`, `invoice_register_payment`, `invoice_reverse`, and `invoice_send`.
  - Idempotency record tracking (`mcp.idempotency.record`) preventing duplicate charge submissions.
- **Multi-Country Electronic Invoicing (EDI)**:
  - 10 country EDI adapters: Spain (VeriFactu, TicketBAI, Facturae, SII), Mexico (CFDI 4.0), Argentina (AFIP/ARCA), Chile (SII DTE), Peru (SUNAT), Colombia (DIAN), and generic `account_edi`.
  - Operations for checking EDI support, status, document submission, cancellation, and artifact downloads.
- **Odoo 20 Enterprise Bridge Addon (`mcp_server_multiplataform_ai_bridge`)**:
  - Auto-install bridge addon exposing MCP Multiplataform business actions as native `ai_mcp` server actions (`ir.actions.server` with `use_in_mcp=True`).
  - Strict caller permission re-verification ensuring safe execution even under `ai_mcp` sudo dispatching.
- **CLI Utilities & CI Verification**:
  - `odoo-mcp-multiplat serve` supporting both stdio and HTTP transports.
  - `odoo-mcp-multiplat validate-description` verifying `mcp.json` files against the schema.
  - `odoo-mcp-multiplat check-odoo-module` linting and verifying Odoo module structures, manifests, and data files without executing code.
  - Comprehensive GitHub Actions CI matrix for Python 3.10–3.13 and Odoo 18, 19, and 20 in Docker.
