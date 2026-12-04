"""Structural checks for Odoo module directories.

:func:`check_module` reads a module directory and returns every structural
problem it finds, without importing or executing anything from the module: the
manifest is evaluated with :func:`ast.literal_eval` (as Odoo itself does), XML
data files are only parsed, and source/data files are only scanned as text.

Checked rules:

1. ``__manifest__.py`` exists, parses, and is a ``dict``.
2. The manifest declares ``name``, ``version``, ``license`` and ``depends``.
3. ``__init__.py`` exists.
4. Every ``.xml`` file is well-formed.
5. An optional ``static/description/mcp.json`` validates against the module
   description schema (:mod:`odoo_mcp_multiplat.module_description`).
6. No ``.py``, ``.xml`` or ``.json`` file contains a forbidden string: the
   package name of the reference project (clean-room decision) or the Enterprise
   license code (no OEEL-1 code may be copied into the repository).
"""

from __future__ import annotations

import ast
from pathlib import Path
from xml.etree import ElementTree

from . import module_description

MANIFEST_FILE = "__manifest__.py"
INIT_FILE = "__init__.py"
REQUIRED_MANIFEST_KEYS: tuple[str, ...] = ("name", "version", "license", "depends")
XML_SUFFIX = ".xml"
SCANNED_SUFFIXES: frozenset[str] = frozenset({".py", ".xml", ".json"})
FORBIDDEN_STRINGS: tuple[str, ...] = ("mcp_server_odoo", "OEEL")


def check_module(path: Path | str) -> list[str]:
    """Return every structural problem of the Odoo module directory at ``path``.

    An empty list means the module is valid. Each problem is a single line that
    starts with the relative path of the file it refers to.
    """
    module = Path(path)
    if not module.is_dir():
        return [f"{module}: not a directory"]
    problems = _check_manifest(module)
    if not (module / INIT_FILE).is_file():
        problems.append(f"{INIT_FILE}: file not found")
    problems.extend(_check_description(module))
    problems.extend(_check_files(module))
    return problems


def _check_manifest(module: Path) -> list[str]:
    """Check the manifest file; later checks are skipped once an earlier one fails."""
    manifest_file = module / MANIFEST_FILE
    if not manifest_file.is_file():
        return [f"{MANIFEST_FILE}: file not found"]
    try:
        text = manifest_file.read_text(encoding="utf-8")
        manifest = ast.literal_eval(text)
    except (OSError, SyntaxError, ValueError, TypeError) as exc:
        return [f"{MANIFEST_FILE}: cannot parse the manifest: {exc}"]
    if not isinstance(manifest, dict):
        return [f"{MANIFEST_FILE}: manifest is not a dict (got {type(manifest).__name__})"]
    return [
        f'{MANIFEST_FILE}: missing required key "{key}"'
        for key in REQUIRED_MANIFEST_KEYS
        if key not in manifest
    ]


def _check_description(module: Path) -> list[str]:
    """Validate ``static/description/mcp.json`` when the module ships one."""
    description = module_description.find_description(module)
    if description is None:
        return []
    try:
        module_description.load_description(description)
    except module_description.DescriptionError as exc:
        relative = _relative(module, description)
        return [f"{relative}: {error}" for error in exc.errors]
    return []


def _check_files(module: Path) -> list[str]:
    """Parse every XML file and scan every source/data file for forbidden strings."""
    problems: list[str] = []
    for file in sorted(candidate for candidate in module.rglob("*") if candidate.is_file()):
        suffix = file.suffix.lower()
        if suffix not in SCANNED_SUFFIXES:
            continue
        relative = _relative(module, file)
        try:
            data = file.read_bytes()
        except OSError as exc:
            problems.append(f"{relative}: cannot read file: {exc}")
            continue
        if suffix == XML_SUFFIX:
            problems.extend(_check_xml(data, relative))
        text = data.decode("utf-8", errors="replace")
        problems.extend(
            f'{relative}: contains the forbidden string "{forbidden}"'
            for forbidden in FORBIDDEN_STRINGS
            if forbidden in text
        )
    return problems


def _check_xml(data: bytes, relative: str) -> list[str]:
    try:
        ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        return [f"{relative}: not well-formed XML: {exc}"]
    return []


def _relative(module: Path, file: Path) -> str:
    """Return ``file`` relative to ``module`` with ``/`` separators on every OS."""
    return file.relative_to(module).as_posix()
