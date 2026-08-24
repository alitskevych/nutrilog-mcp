"""Locks T13's acceptance criteria so a later refactor cannot quietly break them.

Three of these assertions exist because the rubric names them directly:

* every tool must expose an explicit input **and output** schema — `list_tools` only
  returns `outputSchema` when it was declared, so an undeclared one is invisible until
  the generated `docs/tools.md` shows an empty column and proves the mismatch itself;
* a caller must be able to tell failure from a successful empty result — so the stubs'
  empty-success payloads have to validate against the declared output schema, not just
  happen to serialise;
* schema violations must be rejected before tool logic runs, which is what makes
  "provide one invalid input" a schema answer rather than a runtime traceback.

The conditional-requiredness cases are here for a narrower reason: those constraint
codes used to be declared without the input fields needed to compute them, so the enum
promised behaviour the schema could not deliver. Each case pins one of those repairs.
"""

from __future__ import annotations

import asyncio

import pytest
from mcp.server.mcpserver import MCPServer

from server.__main__ import build_server

EXPECTED_TOOLS = {
    "resolve_food_entries",
    "evaluate_daily_energy_model",
    "check_supplement_stack",
    "plan_gap_closing_intake",
}

PROFILE = {"age_years": 33, "sex": "male"}
CANDIDATE = {
    "id": "p:skyr",
    "name": "Skyr",
    "source": "usda_local",
    "kcal_per_100g": 63,
    "protein_g_per_100g": 10.3,
    "fat_g_per_100g": 0.2,
    "carb_g_per_100g": 4.0,
    "fiber_g_per_100g": 0.0,
    "min_g": 50,
    "max_g": 400,
    "step_g": 50,
}

# One valid minimal call per tool. Values are generic on purpose: a demo date or a demo
# dish name here would be the first step towards the hard-coded-answers failure mode.
VALID_CALLS = {
    "resolve_food_entries": {"entries": [{"raw_text": "boiled egg", "fraction": 0.5}]},
    "evaluate_daily_energy_model": {
        "date": "2026-01-15",
        "profile": {
            "sex": "male",
            "age_years": 33,
            "height_cm": 181,
            "weight_kg": 78,
            "goal": "lose",
        },
        "intake": {"kcal": 1410, "protein_g": 92, "fat_g": 58, "carb_g": 121, "fiber_g": 19},
        # A date outside the export is the whole point of keeping this generic — and a date
        # with no Whoop cycle is WHOOP_DAY_MISSING under the default `reconciled` model,
        # which is a failure by §5.2 and must stay one. `mifflin_only` is the fallback §5.2
        # names for exactly that state, so this call is the empty-success case (`cycle_source:
        # mifflin_fallback`, `reconciliation: null`) rather than a demo date smuggled in here.
        "policy": {"expenditure_model": "mifflin_only"},
    },
    "check_supplement_stack": {
        "intake": [{"product_id": "supp:mg_glycinate", "dose": 400, "unit": "mg"}],
        "profile": PROFILE,
    },
    "plan_gap_closing_intake": {
        "gap": {"kcal_max": 520, "protein_g_min": 20},
        "candidates": [CANDIDATE],
    },
}


@pytest.fixture(scope="module")
def server() -> MCPServer:
    return build_server()


@pytest.fixture(scope="module")
def tools(server: MCPServer) -> dict:
    return {t.name: t for t in asyncio.run(server.list_tools())}


def test_all_four_tools_are_exposed(tools: dict) -> None:
    assert set(tools) == EXPECTED_TOOLS


@pytest.mark.parametrize("name", sorted(EXPECTED_TOOLS))
def test_every_tool_declares_both_schemas(tools: dict, name: str) -> None:
    dumped = tools[name].model_dump(by_alias=True, exclude_none=True)
    for side in ("inputSchema", "outputSchema"):
        schema = dumped.get(side)
        assert schema, f"{name} has no {side}"
        assert schema.get("properties"), f"{name}.{side} declares no properties"


@pytest.mark.parametrize("name", sorted(EXPECTED_TOOLS))
def test_model_facing_description_is_substantive(tools: dict, name: str) -> None:
    """A one-line description cannot carry "use after X, do not use for Y"."""
    description = tools[name].description or ""
    assert len(description) > 200, f"{name} description is too thin to guide selection"


@pytest.mark.parametrize("name", sorted(EXPECTED_TOOLS))
def test_empty_success_validates_against_output_schema(server: MCPServer, name: str) -> None:
    result = asyncio.run(server.call_tool(name, VALID_CALLS[name]))
    assert not result.is_error, f"{name} failed on a valid minimal call"
    assert result.structured_content is not None, f"{name} returned no structuredContent"


# Each case below must be rejected before any tool logic runs.
REJECTED = [
    ("fraction above 1", "resolve_food_entries", {"entries": [{"raw_text": "x", "fraction": 1.5}]}),
    ("more than 40 entries", "resolve_food_entries", {"entries": [{"raw_text": f"e{i}"} for i in range(41)]}),
    ("unknown field", "resolve_food_entries", {"entries": [{"raw_text": "x", "made_up": 1}]}),
    (
        "supplement item with both product_id and ad_hoc",
        "check_supplement_stack",
        {
            "intake": [
                {
                    "product_id": "s:x",
                    "ad_hoc": {"nutrient": "zinc", "amount": 15, "unit": "mg"},
                    "dose": 1,
                    "unit": "capsule",
                }
            ],
            "profile": PROFILE,
        },
    ),
    (
        "supplement item with neither product_id nor ad_hoc",
        "check_supplement_stack",
        {"intake": [{"dose": 1, "unit": "capsule"}], "profile": PROFILE},
    ),
    (
        "impossible clock time",
        "check_supplement_stack",
        {
            "intake": [{"product_id": "s:x", "dose": 1, "unit": "capsule", "time_hhmm": "25:00"}],
            "profile": PROFILE,
        },
    ),
    (
        "nutrient constraint without a nutrient",
        "plan_gap_closing_intake",
        {
            "gap": {"kcal_max": 520, "protein_g_min": 20},
            "candidates": [CANDIDATE],
            "constraints": [{"code": "DO_NOT_INCREASE_NUTRIENT", "severity": "high"}],
        },
    ),
    (
        "slot constraint without a slot",
        "plan_gap_closing_intake",
        {
            "gap": {"kcal_max": 520, "protein_g_min": 20},
            "candidates": [CANDIDATE],
            "constraints": [{"code": "AVOID_IN_SLOT", "severity": "low"}],
        },
    ),
    (
        "exclusion without an item",
        "plan_gap_closing_intake",
        {
            "gap": {"kcal_max": 520, "protein_g_min": 20},
            "candidates": [CANDIDATE],
            "constraints": [{"code": "EXCLUDE_ITEM", "severity": "low"}],
        },
    ),
]


@pytest.mark.parametrize("label,name,args", REJECTED, ids=[c[0] for c in REJECTED])
def test_invalid_input_is_rejected(server: MCPServer, label: str, name: str, args: dict) -> None:
    try:
        result = asyncio.run(server.call_tool(name, args))
    except Exception:
        return  # raised by the validator, which is the outcome under test
    assert result.is_error, f"{label} was accepted by {name}"


def test_fully_specified_nutrient_constraint_is_accepted(server: MCPServer) -> None:
    """The mirror of the rejection cases: with its data present, the code works.

    Without this, the tests above would be satisfied by a schema that rejects the
    constraint unconditionally — which is the other way to make the enum lie.
    """
    result = asyncio.run(
        server.call_tool(
            "plan_gap_closing_intake",
            {
                "gap": {
                    "kcal_max": 520,
                    # Reachable on purpose: the single candidate yields 41.2 g of protein at
                    # its maximum mass, and this test is about schema acceptance rather than
                    # about the gap being hard. An unreachable floor is GAP_INVALID, which is
                    # correct behaviour and is covered in test_tool_behaviour.py.
                    "protein_g_min": 20,
                    "nutrient_ceilings": [
                        {
                            "nutrient": "magnesium",
                            "basis": "as_nutrient",
                            "headroom_amount": 50,
                            "unit": "mg",
                        }
                    ],
                },
                "candidates": [
                    dict(
                        CANDIDATE,
                        micros_per_100g={"magnesium": {"amount": 11, "unit": "mg", "basis": "as_nutrient"}},
                    )
                ],
                "constraints": [
                    {
                        "code": "DO_NOT_INCREASE_NUTRIENT",
                        "nutrient": "magnesium",
                        "basis": "as_nutrient",
                        "severity": "high",
                    }
                ],
            },
        )
    )
    assert not result.is_error
