"""The curated description shipped inside the Odoo module must not drift from the example."""

from __future__ import annotations

import json
from pathlib import Path

from odoo_mcp_multiplat import module_description as md

REPO = Path(__file__).resolve().parent.parent
CURATED = REPO / "mcp_server_multiplataform" / "data" / "module_descriptions"
EXAMPLES = REPO / "examples"


def test_curated_descriptions_are_byte_identical_to_their_examples() -> None:
    curated = sorted(path.name for path in CURATED.glob("*.mcp.json"))
    assert curated, "the Odoo module ships at least one curated description"
    for name in curated:
        assert (CURATED / name).read_bytes() == (EXAMPLES / name).read_bytes(), (
            f"{name} differs between the Odoo module and examples/; copy it again and re-validate"
        )


def test_curated_descriptions_validate() -> None:
    for path in CURATED.glob("*.mcp.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert md.validate_description(data) == [], path
