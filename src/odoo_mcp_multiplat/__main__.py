"""Command-line entry point of ``odoo-mcp-multiplat``.

Commands:
    serve [--transport {stdio,streamable-http}] [--host HOST] [--port PORT] [--oauth/--no-oauth] [--health-check]
        run the MCP server over stdio or streamable-http (reads ODOO_URL, ODOO_MCP_KEY,
        or multi-tenant configuration; see config.py and tenant.py);
        exit 2 when the configuration is missing or invalid, 3 when --health-check
        finds the Odoo module unreachable, 0 when the server stops
    validate-description MCP_JSON [MCP_JSON ...]
        validate Odoo module description files (static/description/mcp.json);
        exit 0 when every file is valid, 1 otherwise
    check-odoo-module PATH [PATH ...]
        check the structure of Odoo module directories (manifest, __init__.py,
        XML data files, description file, forbidden content);
        exit 0 when every module is valid, 1 otherwise
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from . import __version__, module_description, odoo_structure
from .config import ConfigError, Settings
from .gateway import create_gateway_app
from .odoo_client import OdooMcpClient, OdooMcpError
from .server import build_server
from .tenant import TenantError, TenantRegistry

PROG = "odoo-mcp-multiplat"


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "MCP server for Odoo: operate every installed module and run the invoice "
            "lifecycle from any AI client."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    serve_parser = commands.add_parser(
        "serve",
        help="run the MCP server (stdio or streamable-http)",
        description=(
            "Run the MCP server over stdio or Streamable-HTTP for an AI client. "
            "For stdio, the Odoo server and API key come from ODOO_URL and ODOO_MCP_KEY. "
            "For streamable-http, multi-tenant configuration comes from ODOO_TENANTS, "
            "ODOO_TENANTS_FILE, or ODOO_URL. Exit codes: 0 when the server stops, 2 when "
            "the configuration is missing or invalid, 3 when the health check fails."
        ),
    )
    serve_parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="transport of the MCP server (stdio or streamable-http; default: stdio)",
    )
    serve_parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="host to bind the streamable-http server (default: 127.0.0.1)",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="port to bind the streamable-http server (default: 8000)",
    )
    serve_parser.add_argument(
        "--oauth",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="enable OAuth 2.1 authentication on streamable-http gateway (default: True)",
    )
    serve_parser.add_argument(
        "--health-check",
        action="store_true",
        help="call the health endpoint of the Odoo module first and exit 3 when it fails",
    )
    validate = commands.add_parser(
        "validate-description",
        help="validate Odoo module description files (static/description/mcp.json)",
        description="Validate module description files against the module description schema.",
    )
    validate.add_argument("paths", nargs="+", type=Path, metavar="MCP_JSON")
    check = commands.add_parser(
        "check-odoo-module",
        help="check the structure of Odoo module directories",
        description=(
            "Check the structure of Odoo module directories: the manifest parses and "
            "declares its required keys, __init__.py exists, XML files are well-formed, "
            "an optional static/description/mcp.json validates, and no Python, XML or "
            "JSON file contains forbidden content."
        ),
    )
    check.add_argument("paths", nargs="+", type=Path, metavar="PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "serve":
        return serve(
            args.transport,
            host=args.host,
            port=args.port,
            oauth=args.oauth,
            health_check=args.health_check,
        )
    if args.command == "validate-description":
        return validate_descriptions(args.paths)
    if args.command == "check-odoo-module":
        return check_modules(args.paths)
    parser.error(f"unknown command {args.command!r}")


def run_server(server: MCPServer, transport: str) -> None:
    """Run ``server`` until the client disconnects (blocking); replaced by the tests."""
    if transport == "stdio":
        server.run("stdio")


def run_http_server(app: Starlette, host: str, port: int) -> None:
    """Run the ASGI gateway app via uvicorn (blocking); replaced by the tests."""
    import uvicorn

    uvicorn.run(app, host=host, port=port)


def serve_http(host: str = "127.0.0.1", port: int = 8000, oauth: bool = True) -> int:
    """Run the MCP server over Streamable-HTTP ASGI gateway."""
    try:
        registry = TenantRegistry.from_env()
    except TenantError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2

    app = create_gateway_app(registry, oauth_enabled=oauth)
    run_http_server(app, host=host, port=port)
    return 0


def serve(
    transport: str = "stdio",
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    oauth: bool = True,
    health_check: bool = False,
) -> int:
    """Run the MCP server; return the exit code (see the module docstring).

    The Odoo client is closed on every exit path.
    """
    if transport == "streamable-http":
        return serve_http(host=host, port=port, oauth=oauth)

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2

    client = OdooMcpClient(settings)
    try:
        if health_check:
            try:
                client.health()
            except OdooMcpError as exc:
                print(f"{PROG}: the health check failed: {exc}", file=sys.stderr)
                return 3
        server = build_server(settings, client)
        run_server(server, transport)
    finally:
        # Every exit path: a failed health check, a server that cannot be built or that
        # fails to run, and a normal stop (the lifespan of the server closes it too;
        # closing twice is harmless).
        client.close()
    return 0


def validate_descriptions(paths: list[Path]) -> int:
    """Validate every path and print one ``OK``/``ERROR`` block per file."""
    all_valid = True
    for path in paths:
        try:
            module_description.load_description(path)
        except module_description.DescriptionError as exc:
            all_valid = False
            print(f"ERROR {path}")
            for error in exc.errors:
                print(f"  - {error}")
        else:
            print(f"OK {path}")
    return 0 if all_valid else 1


def check_modules(paths: list[Path]) -> int:
    """Check every module directory and print one ``OK``/``ERROR`` block per module."""
    all_valid = True
    for path in paths:
        problems = odoo_structure.check_module(path)
        if problems:
            all_valid = False
            print(f"ERROR {path}")
            for problem in problems:
                print(f"  - {problem}")
        else:
            print(f"OK {path}")
    return 0 if all_valid else 1
