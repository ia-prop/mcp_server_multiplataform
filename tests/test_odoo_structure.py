"""Tests for the structural checks of Odoo module directories (``check-odoo-module``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odoo_mcp_multiplat import module_description as md
from odoo_mcp_multiplat import odoo_structure

REPO_MODULE = Path(__file__).resolve().parent.parent / "mcp_server_multiplataform"

VALID_MANIFEST = {
    "name": "Demo Module",
    "version": "1.0.0.0",
    "license": "LGPL-3",
    "depends": ["base"],
}
VALID_DESCRIPTION = {"schema_version": 1, "module": "demo_module", "summary": "Does one thing."}


def make_module(
    tmp_path: Path,
    manifest: object = VALID_MANIFEST,
    *,
    init: bool = True,
    files: dict[str, str] | None = None,
) -> Path:
    """Build ``tmp_path/demo_module`` and return its directory.

    ``manifest``: ``None`` omits ``__manifest__.py``; a string is written verbatim
    (to simulate a broken file); anything else is dumped as JSON, which is also
    valid Python literal syntax. ``init=False`` omits ``__init__.py``. ``files``
    maps relative paths to text content.
    """
    module = tmp_path / "demo_module"
    module.mkdir()
    if manifest is not None:
        text = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (module / "__manifest__.py").write_text(text, encoding="utf-8")
    if init:
        (module / "__init__.py").write_text("", encoding="utf-8")
    for relative, content in (files or {}).items():
        target = module / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return module


# --- manifest ------------------------------------------------------------------


def test_missing_manifest_is_reported(tmp_path: Path) -> None:
    module = make_module(tmp_path, manifest=None)
    problems = odoo_structure.check_module(module)
    assert any("__manifest__.py" in problem for problem in problems), problems


def test_unparseable_manifest_is_reported(tmp_path: Path) -> None:
    module = make_module(tmp_path, manifest="{'name': 'demo_module'\n")
    problems = odoo_structure.check_module(module)
    assert any("manifest" in problem and "parse" in problem for problem in problems), problems


def test_manifest_that_is_not_a_dict_is_reported(tmp_path: Path) -> None:
    module = make_module(tmp_path, manifest=["name"])
    problems = odoo_structure.check_module(module)
    assert any("dict" in problem for problem in problems), problems


@pytest.mark.parametrize(
    ("missing", "count"),
    [
        (("name",), 1),
        (("version",), 1),
        (("license",), 1),
        (("depends",), 1),
        (("license", "depends"), 2),
    ],
)
def test_every_missing_required_key_is_one_problem(
    tmp_path: Path, missing: tuple[str, ...], count: int
) -> None:
    manifest = {key: value for key, value in VALID_MANIFEST.items() if key not in missing}
    module = make_module(tmp_path, manifest=manifest)
    problems = odoo_structure.check_module(module)
    assert len(problems) == count, problems
    for key in missing:
        assert any(key in problem for problem in problems), problems


# --- package init --------------------------------------------------------------


def test_missing_init_file_is_reported(tmp_path: Path) -> None:
    module = make_module(tmp_path, init=False)
    problems = odoo_structure.check_module(module)
    assert any("__init__.py" in problem for problem in problems), problems


# --- XML data files ------------------------------------------------------------


def test_malformed_xml_file_is_reported_with_its_relative_path(tmp_path: Path) -> None:
    module = make_module(
        tmp_path,
        files={
            "views/ok.xml": "<odoo><record id='x'><field name='name'/></record></odoo>",
            "views/broken.xml": "<odoo><record id='x'></odoo>",
        },
    )
    problems = odoo_structure.check_module(module)
    assert len(problems) == 1, problems
    assert "views/broken.xml" in problems[0]
    assert "XML" in problems[0]


# --- description file ----------------------------------------------------------


def test_invalid_description_file_is_reported_with_the_validator_errors(tmp_path: Path) -> None:
    data = {**VALID_DESCRIPTION, "min_odoo_version": "17.0"}
    module = make_module(tmp_path, files={"static/description/mcp.json": json.dumps(data)})
    expected = md.validate_description(data)
    assert expected, "the description must be invalid for this test to mean anything"
    problems = odoo_structure.check_module(module)
    assert len(problems) == len(expected), problems
    for error in expected:
        assert any("mcp.json" in problem and error in problem for problem in problems), problems


def test_valid_description_file_adds_no_problem(tmp_path: Path) -> None:
    module = make_module(
        tmp_path, files={"static/description/mcp.json": json.dumps(VALID_DESCRIPTION)}
    )
    assert odoo_structure.check_module(module) == []


# --- forbidden content ---------------------------------------------------------


@pytest.mark.parametrize(
    ("relative", "content", "forbidden"),
    [
        ("models/demo.py", "import mcp_server_odoo  # copied\n", "mcp_server_odoo"),
        ("views/demo.xml", "<odoo><!-- OEEL-1 --></odoo>", "OEEL"),
        (
            "static/description/mcp.json",
            json.dumps({**VALID_DESCRIPTION, "summary": "mcp_server_odoo clone"}),
            "mcp_server_odoo",
        ),
        ("README.md", "Discusses OEEL-1 and mcp_server_odoo.\n", None),
    ],
)
def test_forbidden_strings_are_reported_with_file_and_string(
    tmp_path: Path, relative: str, content: str, forbidden: str | None
) -> None:
    """``.py``/``.xml``/``.json`` files are scanned; other files (``forbidden=None``) are not."""
    module = make_module(tmp_path, files={relative: content})
    problems = odoo_structure.check_module(module)
    if forbidden is None:
        assert problems == [], problems
    else:
        assert len(problems) == 1, problems
        assert relative in problems[0]
        assert forbidden in problems[0]


# --- valid modules -------------------------------------------------------------


def test_valid_minimal_module_has_no_problems(tmp_path: Path) -> None:
    assert odoo_structure.check_module(make_module(tmp_path)) == []


def test_repository_module_has_no_problems() -> None:
    assert odoo_structure.check_module(REPO_MODULE) == []


def test_path_that_is_not_a_module_directory_is_reported(tmp_path: Path) -> None:
    problems = odoo_structure.check_module(tmp_path / "missing_module")
    assert len(problems) == 1, problems
    assert "missing_module" in problems[0]
