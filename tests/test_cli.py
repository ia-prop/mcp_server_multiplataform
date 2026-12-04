"""Tests for the ``odoo-mcp-multiplat`` command-line entry point."""

from __future__ import annotations

import pytest

from odoo_mcp_multiplat import __version__
from odoo_mcp_multiplat.__main__ import main


def test_version_flag_prints_version_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])

    assert excinfo.value.code == 0
    assert f"odoo-mcp-multiplat {__version__}" in capsys.readouterr().out
