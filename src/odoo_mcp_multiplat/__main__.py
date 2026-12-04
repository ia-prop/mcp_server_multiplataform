"""Command-line entry point of ``odoo-mcp-multiplat``.

Commands:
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
from pathlib import Path

from . import __version__, module_description, odoo_structure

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
    if args.command == "validate-description":
        return validate_descriptions(args.paths)
    if args.command == "check-odoo-module":
        return check_modules(args.paths)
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
