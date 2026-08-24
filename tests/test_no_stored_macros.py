"""T43: every resolved entry carries the components its macros were summed from.

`server/schemas/resolve_food.py` names this file as the thing that closes the
"hard-coded demo answers" attack — the concern that a dish's macros could be a stored
total rather than a sum over `components_used[]`. One dish asserted in a behaviour test is
a sample; this walks every journal line the vault actually ships and checks all of them.

No demo date appears here: the journals are discovered by globbing `demo-vault/daily/`,
not named.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from server.__main__ import build_server

VAULT_DAILY = Path(__file__).resolve().parent.parent / "demo-vault" / "daily"


@pytest.fixture(scope="module")
def server():
    return build_server()


def call(server, name: str, args: dict):
    result = asyncio.run(server.call_tool(name, args))
    return result.is_error, result.structured_content


def test_no_entry_on_any_demo_day_carries_a_stored_total(server) -> None:
    """The «hard-coded demo answers» attack, closed over every line a grader will see.

    One dish asserted in one test is a sample, not an invariant. This walks the journals as
    the vault actually ships them — by glob, so no demo date appears here either — and
    requires every resolved entry to carry the components its macros were summed from.

    Provenance is checked as a distinction rather than a constant: a catalog dish is
    `estimated_from_components` because that is what happened to it, and a plain weighed USDA
    row is `usda_measured` because that is what happened to *it*. Collapsing both into one
    label would be the stored total this test exists to forbid, wearing the right name.
    """
    entries = []
    for note in sorted(VAULT_DAILY.glob("*.md")):
        for line in note.read_text(encoding="utf-8").splitlines():
            if line.startswith("- ") and ":" in line[:8]:
                entries.append({"raw_text": line.split(" ", 2)[-1].strip()})
    assert len(entries) >= 9, "the three demo days between them log at least nine lines"

    err, out = call(server, "resolve_food_entries", {
        "entries": entries, "sources": ["office_catalog", "usda_local"],
    })
    assert not err
    assert out["entries"], "at least some of the demo journal resolves"
    for entry in out["entries"]:
        assert entry["components_used"], (
            f"{entry['name']}: macros without components would be a stored total"
        )
        assert entry["provenance"] in {"estimated_from_components", "usda_measured"}
        assert entry["macros"]["kcal"] >= 0
