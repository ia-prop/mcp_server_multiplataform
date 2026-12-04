"""Tests for the ``odoo-mcp-multiplat`` command-line entry point."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odoo_mcp_multiplat import __version__
from odoo_mcp_multiplat.__main__ import main

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"
ACCOUNT = EXAMPLES_DIR / "account.mcp.json"


def test_version_flag_prints_version_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])

    assert excinfo.value.code == 0
    assert f"odoo-mcp-multiplat {__version__}" in capsys.readouterr().out


def test_help_lists_the_validate_description_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "validate-description" in capsys.readouterr().out


def test_help_lists_the_check_odoo_module_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "check-odoo-module" in out
    assert "check the structure of Odoo module directories" in out

    with pytest.raises(SystemExit) as excinfo:
        main(["check-odoo-module", "--help"])

    assert excinfo.value.code == 0
    assert "PATH [PATH ...]" in capsys.readouterr().out


# --- validate-description ------------------------------------------------------


def test_validate_description_accepts_a_valid_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate-description", str(ACCOUNT)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK")
    assert str(ACCOUNT) in out


def test_validate_description_reports_errors_and_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads(ACCOUNT.read_text(encoding="utf-8"))
    data["min_odoo_version"] = "17.0"
    data["actions"][0]["method"] = "not a method"
    bad = tmp_path / "mcp.json"
    bad.write_text(json.dumps(data), encoding="utf-8")

    assert main(["validate-description", str(bad)]) == 1
    out = capsys.readouterr().out
    assert str(bad) in out
    assert "ERROR" in out
    assert "min_odoo_version" in out
    assert "method" in out


def test_validate_description_missing_file_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "nope" / "mcp.json"
    assert main(["validate-description", str(missing)]) == 1
    assert str(missing) in capsys.readouterr().out


def test_validate_description_requires_at_least_one_path(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["validate-description"])

    assert excinfo.value.code == 2
    assert "arguments" in capsys.readouterr().err


# --- check-odoo-module ---------------------------------------------------------


def write_module(path: Path, *, init: bool = True) -> Path:
    """Create a minimal module directory (manifest with the four required keys)."""
    path.mkdir()
    (path / "__manifest__.py").write_text(
        '{"name": "Demo", "version": "1.0", "license": "LGPL-3", "depends": ["base"]}\n',
        encoding="utf-8",
    )
    if init:
        (path / "__init__.py").write_text("", encoding="utf-8")
    return path


def test_check_odoo_module_accepts_a_valid_module(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = write_module(tmp_path / "demo_module")
    assert main(["check-odoo-module", str(module)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK")
    assert str(module) in out


def test_check_odoo_module_reports_problems_and_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    valid = write_module(tmp_path / "valid_module")
    broken = write_module(tmp_path / "broken_module", init=False)

    assert main(["check-odoo-module", str(valid), str(broken)]) == 1

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"OK {valid}"
    assert lines[1] == f"ERROR {broken}"
    assert lines[2:] == ["  - __init__.py: file not found"]
