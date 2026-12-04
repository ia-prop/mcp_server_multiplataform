"""Command-line entry point of ``odoo-mcp-multiplat``.

Commands:
    validate-description MCP_JSON [MCP_JSON ...]
        validate Odoo module description files (static/description/mcp.json);
        exit 0 when every file is valid, 1 otherwise
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import __version__, module_description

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
    validate = commands.add_parser(
        "validate-description",
        help="validate Odoo module description files (static/description/mcp.json)",
        description="Validate module description files against the module description schema.",
    )
    validate.add_argument("paths", nargs="+", type=Path, metavar="MCP_JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "validate-description":
        return validate_descriptions(args.paths)
    parser.error(f"unknown command {args.command!r}")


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
