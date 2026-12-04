"""Command-line entry point of ``odoo-mcp-multiplat``.

Options:
    --version    print the package version and exit
"""

from __future__ import annotations

import argparse

from . import __version__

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
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return the process exit code."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
