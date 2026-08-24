"""Keeps `docs/tools.md` a generated artifact rather than a hand-edited one.

Part C's four machine-readable rows exist to be impossible to contradict, which only holds
while they are actually generated. The failure mode is mundane: somebody fixes a wording in
`tools.md`, the generator overwrites it, they stop running the generator, and six weeks later
the document describes a server that no longer exists.

So these tests check the two properties that keep that from happening — the prose survives
regeneration because it lives elsewhere, and every tool the server serves appears in the
document — plus the claims the document makes about itself.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "tools.md"
PROSE = ROOT / "docs" / "tools_prose.toml"
SCHEMAS = ROOT / "docs" / "tools_schemas.json"

EXPECTED_TOOLS = {
    "resolve_food_entries",
    "evaluate_daily_energy_model",
    "check_supplement_stack",
    "plan_gap_closing_intake",
}
PROSE_ROWS = ("purpose", "error_conditions", "side_effects", "example")

pytestmark = pytest.mark.skipif(
    not DOC.exists(), reason="run `make gen-docs` against a running server first"
)


@pytest.fixture(scope="module")
def doc() -> str:
    return DOC.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def prose() -> dict:
    return tomllib.loads(PROSE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def schemas() -> dict:
    return json.loads(SCHEMAS.read_text(encoding="utf-8"))["tools"]


def test_every_tool_has_a_section(doc: str) -> None:
    for name in EXPECTED_TOOLS:
        assert f"## `{name}`" in doc


def test_all_eight_rows_appear_for_every_tool(doc: str) -> None:
    """Part C names eight rows. A missing one is a gap in the submission, not a style choice."""
    sections = doc.split("## `")
    for name in EXPECTED_TOOLS:
        body = next(part for part in sections if part.startswith(name + "`"))
        for heading in (
            "### Purpose",
            "### Model-facing description",
            "### Input schema",
            "### Output schema",
            "### Error conditions",
            "### Side effects",
            "### Example",
        ):
            assert heading in body, f"{name} is missing {heading}"


def test_no_prose_row_is_still_a_placeholder(doc: str, prose: dict) -> None:
    """An unwritten row renders as TODO on purpose, so a leftover is visible here too."""
    assert "**TODO**" not in doc
    assert "Prose rows still to write: **0**" in doc
    for name in EXPECTED_TOOLS:
        for row in PROSE_ROWS:
            assert (prose.get(name, {}).get(row) or "").strip(), f"{name}.{row} is empty"


def test_prose_lives_outside_the_generated_document(prose: dict) -> None:
    """The property that makes regeneration safe, and therefore repeatable."""
    assert set(prose) >= EXPECTED_TOOLS
    assert "tools_prose.toml" in DOC.read_text(encoding="utf-8")


def test_descriptions_match_the_captured_schemas(doc: str, schemas: dict) -> None:
    """The quoted description has to be the served one, or the row is decorative."""
    for name, entry in schemas.items():
        first_line = (entry["description"] or "").split("\n")[0].strip()
        assert first_line[:70] in doc, f"{name}: quoted description drifted"


def test_every_tool_declares_an_output_schema(doc: str, schemas: dict) -> None:
    """Part B requires one per tool, and the document reports the count it found."""
    missing = [name for name, entry in schemas.items() if not entry.get("outputSchema")]
    assert missing == []
    assert f"| Declaring an output schema | {len(schemas)} of {len(schemas)} |" in doc


def test_nested_models_are_rendered_rather_than_dumped(doc: str) -> None:
    """The first version inlined full JSON Schemas and buried the tables in braces."""
    assert "**Nested models**" in doc
    assert "```json" not in doc.split("### Input schema")[1].split("### Output schema")[0]


def test_raw_schemas_are_still_committed(schemas: dict) -> None:
    """Readable and checkable are different jobs; the machine form keeps the second one."""
    assert set(schemas) == EXPECTED_TOOLS
    for entry in schemas.values():
        assert entry["inputSchema"]["properties"]
        assert entry["outputSchema"]["properties"]


def test_examples_cite_numbers_the_test_suite_asserts(prose: dict) -> None:
    """Each example is a run that happened, so its headline numbers are pinned elsewhere."""
    assert "202" in prose["resolve_food_entries"]["example"]
    assert "1703" in prose["evaluate_daily_energy_model"]["example"]
    assert "477" in prose["evaluate_daily_energy_model"]["example"]
    assert "1360" in prose["check_supplement_stack"]["example"]
    assert "156.5" in prose["plan_gap_closing_intake"]["example"]


def test_side_effects_are_stated_for_every_tool(prose: dict) -> None:
    """Three of four are pure; saying so is the point, and the fourth has to be specific."""
    pure = [
        name for name in EXPECTED_TOOLS
        if "**None.**" in prose[name]["side_effects"]
    ]
    assert len(pure) == 3, "exactly one tool mutates anything"
    assert "ledger.sqlite" in prose["resolve_food_entries"]["side_effects"]


def test_no_safety_language_in_the_prose(prose: dict) -> None:
    """Upper limits are population values; nothing here may be described as safe."""
    blob = json.dumps(prose, ensure_ascii=False).lower()
    for phrase in (" is safe", "safe to take", "safe level"):
        assert phrase not in blob


PANTRY_NOTE = Path(__file__).resolve().parent.parent / "demo-vault" / "pantry.md"


def test_the_worked_examples_still_produce_the_numbers_they_print(prose) -> None:
    """The examples are the document's evidence, and two of them had drifted.

    `coverage: 0.738` and `carb_g: 27.4` sat in the resolve example while the tool returned
    0.95 and 27.3 — because "the numbers are asserted in tests" was true of the macro
    arithmetic and of nothing else in the block. A worked example nobody re-runs is a
    screenshot.
    """
    import asyncio

    from server.__main__ import build_server

    server = build_server()
    result = asyncio.run(server.call_tool("resolve_food_entries", {
        "entries": [{"raw_text": "рибні котлетки зі спагеті", "fraction": 0.5}],
        "sources": ["office_catalog"],
    }))
    out = result.structured_content
    printed = prose["resolve_food_entries"]["example"]

    assert f'"coverage": {out["coverage"]}' in printed
    for key, value in out["entries"][0]["macros"].items():
        assert f'"{key}": {value}' in printed, f"{key} in the example is not what the tool returns"

    # The example elides the candidate list as "six items from pantry.md", so it is rebuilt
    # the way the agent builds it — from the committed note and the committed USDA subset.
    from types import SimpleNamespace

    from agent.run import _pantry_candidates

    pantry = _pantry_candidates(SimpleNamespace(pantry_raw=PANTRY_NOTE.read_text(encoding="utf-8")))
    assert len(pantry) == 6, "the example says six items"
    plan = asyncio.run(server.call_tool("plan_gap_closing_intake", {
        "gap": {"kcal_max": 520, "protein_g_min": 48, "fiber_g_min": 11},
        "candidates": pantry,
        "max_items": 3,
    })).structured_content
    planner_example = prose["plan_gap_closing_intake"]["example"]
    assert plan["feasible"] is False
    assert f'"slack_needed": {{"kcal": {plan["infeasibility"]["slack_needed"]["kcal"]}' in planner_example
    assert f'"combinations_evaluated": {plan["search"]["combinations_evaluated"]}' in planner_example
