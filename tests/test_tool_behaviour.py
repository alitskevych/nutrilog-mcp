"""Locks what the three implemented tools actually do, on the committed data.

`test_tool_contracts.py` checks the shape of the contracts. This file checks the
behaviour, and it exists because the expensive failures in this project are all numbers
that look plausible:

* an expenditure model that adds a Whoop total to its own basal estimate — off by 1.7x,
  and every downstream target is wrong with it;
* a limit compared against an accumulator in a different basis — a confident false
  violation on the most ordinary supplement stack there is;
* a missing nutrient read as zero — a total that is quietly too low, with nothing to show
  that anything was missing.

So the assertions here are mostly exact numbers traced back to their sources, plus one
test per result class per tool. A class that cannot be produced on demand is a class that
cannot be demonstrated at the defence.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from server.__main__ import build_server

DATA = Path(__file__).resolve().parent.parent / "data"

PROFILE = {"sex": "male", "age_years": 33, "height_cm": 181, "weight_kg": 78, "goal": "lose"}
SUPPLEMENT_PROFILE = {"age_years": 33, "sex": "male"}
INTAKE = {"kcal": 1410, "protein_g": 92, "fat_g": 58, "carb_g": 121, "fiber_g": 19}

# The dirty demo day. Named once, here, as data — never inside a condition in tool code.
DIRTY_DAY = "2026-08-23"


@pytest.fixture(scope="module")
def server():
    return build_server()


def call(server, name: str, args: dict):
    """Invoke a tool, returning (is_error, structured_content)."""
    try:
        result = asyncio.run(server.call_tool(name, args))
    except Exception:
        return True, None
    return result.is_error, result.structured_content


# ─── resolve_food_entries ────────────────────────────────────────────────────


def test_catalog_dish_macros_come_from_components(server) -> None:
    """The contract example in SPEC 5.1, recomputed end to end through the tool."""
    err, out = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "рибні котлетки зі спагеті", "fraction": 0.5}],
        "sources": ["office_catalog"],
    })
    assert not err
    entry = out["entries"][0]
    assert entry["resolved_id"] == "office:0142"
    assert entry["grams"] == pytest.approx(110.5)
    assert entry["provenance"] == "estimated_from_components"
    assert round(entry["macros"]["kcal"]) == 202
    assert entry["components_used"], "macros without components would be a stored total"


def test_claimed_versus_computed_delta_fires(server) -> None:
    """The one check `macros_claimed` feeds. It must never be an answer path."""
    _, out = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "рибні котлетки зі спагеті"}],
        "sources": ["office_catalog"],
    })
    codes = {w["code"] for w in out["warnings"]}
    assert "CLAIMED_VS_COMPUTED_DELTA" in codes


def test_implausible_portion_is_flagged_not_rejected(server) -> None:
    """300 g of olive oil resolves; it is the warning that carries the judgement."""
    _, out = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "оливкова олія 300 г"}],
        "sources": ["usda_local"],
    })
    assert out["entries"], "a suspicious portion is still resolvable"
    assert "IMPLAUSIBLE_PORTION" in {w["code"] for w in out["warnings"]}


def test_generic_portion_layer_resolves_a_handful(server) -> None:
    """Ukrainian portion word, generic layer, declared estimate — all three in one line."""
    _, out = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "жменя кешʼю"}],
        "sources": ["usda_local"],
    })
    assert out["entries"][0]["grams"] == pytest.approx(30.0)


def test_unknown_unit_is_one_entry_not_the_whole_call(server) -> None:
    """`1 авокадо` names the food unambiguously; what is unknown is what "1" weighs."""
    _, out = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "авокадо 1"}, {"raw_text": "оливкова олія 50 г"}],
        "sources": ["usda_local"],
    })
    assert len(out["entries"]) == 1, "the other entry must still resolve"
    unresolved = out["unresolved"][0]
    assert unresolved["reason"] == "PORTION_UNKNOWN"
    assert unresolved["candidates"], "a miss still offers what it did recognise"


def test_micros_carry_basis_and_the_food_pool(server) -> None:
    """This output is the supplement tool's `food_micronutrients` input.

    Without a correct basis on every amount, the whole ul_scope construction collapses:
    a food contribution in RAE cannot be added to a limit written in preformed retinol.
    """
    _, out = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "морква 100 г"}],
        "sources": ["usda_local"],
    })
    micros = out["entries"][0]["micros"]
    assert micros, "a USDA-resolved food must report micronutrients"
    for amount in micros.values():
        assert amount["basis"], "an amount without a basis cannot be compared to a limit"
        assert amount["pool"] == "food"


def test_absent_nutrient_degrades_rather_than_counting_zero(server) -> None:
    """The local carrier of the partial-degradation class — it survives dropping T29."""
    _, out = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "рибні котлетки зі спагеті"}],
        "sources": ["office_catalog"],
    })
    assert out["degraded"] is True
    assert "COMPONENT_MISSING" in {e["code"] for e in out["errors"]}
    assert out["coverage"] < 1.0, "coverage must show that something was missing"


def test_persist_without_a_date_is_a_failure(server) -> None:
    err, _ = call(server, "resolve_food_entries", {
        "entries": [{"raw_text": "boiled egg"}], "persist": True,
    })
    assert err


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
    vault = Path(__file__).resolve().parent.parent / "demo-vault" / "daily"
    entries = []
    for note in sorted(vault.glob("*.md")):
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


# ─── evaluate_daily_energy_model ─────────────────────────────────────────────


def test_reconciled_is_the_default_and_reproduces_the_contract_example(server) -> None:
    """No policy passed, so this exercises the default path on a day that has a cycle.

    Every number here traces to a source: weight to the profile argument, duration and
    total to the Whoop CSV, the deficit to the recovery threshold.
    """
    err, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
    })
    assert not err
    assert out["policy_effective"]["expenditure_model"] == "reconciled"
    assert out["cycle_source"] == "whoop_cycle"

    spend = out["expenditure"]
    assert spend["cycle_hours"] == pytest.approx(23.33, abs=0.01)
    assert round(spend["bmr_kcal"]) == 1703
    assert round(spend["whoop_total_kcal"]) == 2180
    assert round(spend["activity_residual_kcal"]) == 477
    assert round(spend["tdee_kcal"]) == 2180, "the Whoop total is the TDEE, not an addend"
    assert spend["bmr_basis"]["prorated_to_cycle"] is True
    assert spend["bmr_basis"]["weight_source"] == "profile_arg"

    assert out["target"]["deficit_kcal_applied"] == 250
    assert out["target"]["reason"] == "low_recovery"
    assert out["target"]["recovery_pct"] == 38
    assert out["remaining"]["kcal"] == pytest.approx(520)
    assert "PROTEIN_FLOOR_BREACH" in {f["code"] for f in out["flags"]}


def test_whoop_total_is_never_added_to_a_basal_estimate(server) -> None:
    """The 1.7x error, asserted directly rather than trusted.

    If TDEE ever exceeds the Whoop total under `reconciled`, a basal estimate has been
    added on top of a figure that already includes one.
    """
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
    })
    spend = out["expenditure"]
    assert spend["tdee_kcal"] <= spend["whoop_total_kcal"] + 1e-6
    assert spend["bmr_kcal"] + spend["activity_residual_kcal"] == pytest.approx(spend["tdee_kcal"], abs=1.0)


def test_high_recovery_day_keeps_the_default_deficit(server) -> None:
    """The clean day, and the reason the threshold is visible in data rather than code."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": "2026-08-22", "profile": PROFILE, "intake": INTAKE,
    })
    assert out["target"]["recovery_pct"] >= 45
    assert out["target"]["deficit_kcal_applied"] == 500
    assert out["target"]["reason"] == "default"


def test_policy_effective_echoes_every_field(server) -> None:
    """"Change one config value" is only answerable if every default is visible."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
    })
    effective = out["policy_effective"]
    for field in (
        "expenditure_model", "target_deficit_kcal", "low_recovery_deficit_kcal",
        "recovery_threshold_pct", "protein_floor_g_per_kg", "underlog_ratio",
        "trend_window_days", "energy_density_kcal_per_kg", "strict_cycles",
    ):
        assert field in effective, field
    assert effective["energy_density_kcal_per_kg"] == 7700
    assert effective["strict_cycles"] is False


def test_lowering_the_threshold_changes_the_deficit(server) -> None:
    """The rehearsed configuration variation: one field, and the numbers move."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "policy": {"recovery_threshold_pct": 30},
    })
    assert out["target"]["deficit_kcal_applied"] == 500
    assert out["target"]["reason"] == "default"


def test_incomplete_profile_refuses_rather_than_averaging(server) -> None:
    err, _ = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY,
        "profile": {k: v for k, v in PROFILE.items() if k != "height_cm"},
        "intake": INTAKE,
    })
    assert err, "a missing profile field must not be filled with a population mean"


def test_a_day_without_a_cycle_is_a_failure_not_a_zero(server) -> None:
    """SPEC 5.2 lists WHOOP_DAY_MISSING under error conditions, with mifflin_only as the fallback."""
    err, _ = call(server, "evaluate_daily_energy_model", {
        "date": "2026-01-15", "profile": PROFILE, "intake": INTAKE,
    })
    assert err

    err, out = call(server, "evaluate_daily_energy_model", {
        "date": "2026-01-15", "profile": PROFILE, "intake": INTAKE,
        "policy": {"expenditure_model": "mifflin_only"},
    })
    assert not err, "the fallback the contract names must actually work"
    assert out["cycle_source"] == "mifflin_fallback"
    assert out["reconciliation"] is None, "no history is an empty success, not a failure"


# ─── evaluate_daily_energy_model: калібрування трендом ваги ──────────────────

# The series as `demo-vault/profile.md` publishes it. Copied rather than read from the
# note: the tool is not allowed to know that the vault exists, and a test that reads the
# note to build the argument would hide exactly the boundary it should be proving.
WEIGHT_SERIES = [
    {"date": "2026-08-10", "weight_kg": 78.9},
    {"date": "2026-08-13", "weight_kg": 78.7},
    {"date": "2026-08-16", "weight_kg": 78.5},
    {"date": "2026-08-19", "weight_kg": 78.3},
    {"date": "2026-08-22", "weight_kg": 78.1},
    {"date": "2026-08-23", "weight_kg": 78.0},
]


def test_a_weight_series_fills_the_calibration_block(server) -> None:
    """Reconciliation is a computed block, not a documented one.

    It was `null` for every input the tool accepted until the series became an argument,
    which made `TrendConfidence`, `WeightSource.PROFILE_SERIES` and the whole
    `Reconciliation` model unreachable while SPEC 5.2 printed a filled example of them.
    """
    err, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": WEIGHT_SERIES,
    })
    assert not err
    trend = out["reconciliation"]
    assert trend is not None
    assert trend["observed_trend_kg_per_week"] == pytest.approx(-0.48, abs=0.01)
    assert trend["days_used"] == 13, "span from the first to the last weigh-in, not the count"
    assert trend["confidence"] == "medium"
    assert "TREND_WINDOW_TOO_SHORT" not in {f["code"] for f in out["flags"]}


def test_every_calibration_number_is_derivable_from_the_output(server) -> None:
    """The rehearsed trace in SPEC 5.2, asserted rather than trusted.

    Both trends and the residual have to close against the rest of the payload, because
    the defence answer to «where did that number come from» is arithmetic on numbers that
    are on screen.
    """
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": WEIGHT_SERIES,
    })
    trend = out["reconciliation"]
    effective = out["policy_effective"]
    density = effective["energy_density_kcal_per_kg"]
    plan = effective["target_deficit_kcal"]
    assert trend["predicted_trend_kg_per_week"] == pytest.approx(-plan * 7 / density, abs=0.01)
    expected = (trend["observed_trend_kg_per_week"] - trend["predicted_trend_kg_per_week"]) * density / 7
    assert trend["residual_kcal_per_day"] == pytest.approx(round(expected), abs=1.0)


def test_the_plan_is_the_standing_target_not_this_day_s_applied_deficit(server) -> None:
    """A low-recovery day cuts the deficit; it does not rewrite the plan.

    The applied deficit is a per-day adjustment, so extrapolating it across a fortnight
    would report a plan nobody declared — and on a surplus day it produces a confident
    absurdity (a predicted *gain* of 0.68 kg/week and a residual near −1300 kcal/day).
    """
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": WEIGHT_SERIES,
    })
    assert out["target"]["deficit_kcal_applied"] == 250, "the low-recovery branch did fire"
    assert out["policy_effective"]["target_deficit_kcal"] == 500
    assert out["reconciliation"]["predicted_trend_kg_per_week"] == pytest.approx(-0.45, abs=0.01)


def test_a_slower_than_planned_loss_gives_a_positive_residual(server) -> None:
    """The sign convention, stated in exactly one place and asserted here.

    Both trends are negative while losing, so «losing slower than the plan promises» is
    the observed trend sitting *above* the predicted one — the positive case: expenditure
    overstated, log understated, or the plan not followed.
    """
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        # Half the loss the declared 500 kcal deficit promises.
        "weight_series": [
            {"date": "2026-08-10", "weight_kg": 78.4},
            {"date": "2026-08-16", "weight_kg": 78.2},
            {"date": "2026-08-23", "weight_kg": 78.0},
        ],
    })
    trend = out["reconciliation"]
    assert trend["observed_trend_kg_per_week"] > trend["predicted_trend_kg_per_week"]
    assert trend["residual_kcal_per_day"] > 0


def test_a_faster_than_planned_loss_gives_a_negative_residual(server) -> None:
    """The mirror image, so the sign is a computed direction and not a fixed sentence."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": [
            {"date": "2026-08-10", "weight_kg": 80.0},
            {"date": "2026-08-16", "weight_kg": 79.1},
            {"date": "2026-08-23", "weight_kg": 78.0},
        ],
    })
    trend = out["reconciliation"]
    assert trend["observed_trend_kg_per_week"] < trend["predicted_trend_kg_per_week"]
    assert trend["residual_kcal_per_day"] < 0


def test_a_short_span_is_an_empty_success_with_a_named_reason(server) -> None:
    """Two weigh-ins three days apart: the arithmetic works, the physiology does not."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": [
            {"date": "2026-08-20", "weight_kg": 78.6},
            {"date": "2026-08-23", "weight_kg": 78.0},
        ],
    })
    assert out["reconciliation"] is None
    short = [f for f in out["flags"] if f["code"] == "TREND_WINDOW_TOO_SHORT"]
    assert short and "2 вимірювань" in short[0]["detail"]


def test_measurements_outside_the_window_are_ignored_not_rejected(server) -> None:
    """A note carries the whole series; the window is the tool's business, not the note's."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": [
            {"date": "2026-01-01", "weight_kg": 95.0},   # before the window
            {"date": "2026-12-31", "weight_kg": 60.0},   # after the evaluated day
            *WEIGHT_SERIES,
        ],
    })
    trend = out["reconciliation"]
    assert trend["observed_trend_kg_per_week"] == pytest.approx(-0.48, abs=0.01)
    assert out["expenditure"]["bmr_basis"]["weight_kg_used"] == 78.0, "no looking ahead"


def test_the_trend_is_not_the_difference_between_the_endpoints(server) -> None:
    """Least squares over the window, so one noisy weigh-in cannot carry the estimate.

    The last point here is 1.5 kg of water above the trend the other five describe.
    Endpoint arithmetic would report gaining; the slope still reports losing.
    """
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": [*WEIGHT_SERIES[:-1], {"date": "2026-08-23", "weight_kg": 79.5}],
    })
    assert out["reconciliation"]["observed_trend_kg_per_week"] < 0


def test_a_dated_measurement_outranks_the_undated_profile_field(server) -> None:
    """And the disagreement is announced, not absorbed."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": [
            {"date": "2026-08-16", "weight_kg": 84.0},
            {"date": "2026-08-23", "weight_kg": 83.0},
        ],
    })
    basis = out["expenditure"]["bmr_basis"]
    assert basis["weight_source"] == "profile_series"
    assert basis["weight_kg_used"] == 83.0
    assert "WEIGHT_SOURCE_DISAGREEMENT" in {f["code"] for f in out["flags"]}


def test_a_series_that_agrees_with_the_profile_raises_no_flag(server) -> None:
    """Within 2 kg is weight noise, and a flag on noise trains the reader to ignore flags."""
    _, out = call(server, "evaluate_daily_energy_model", {
        "date": DIRTY_DAY, "profile": PROFILE, "intake": INTAKE,
        "weight_series": WEIGHT_SERIES,
    })
    assert "WEIGHT_SOURCE_DISAGREEMENT" not in {f["code"] for f in out["flags"]}


# ─── check_supplement_stack ──────────────────────────────────────────────────


@pytest.fixture(scope="module")
def demo_stack() -> list[dict]:
    return json.loads((DATA / "supplements.json").read_text(encoding="utf-8"))["demo_stack"]["entries"]


@pytest.fixture(scope="module")
def stack_result(server, demo_stack) -> dict:
    err, out = call(server, "check_supplement_stack", {
        "intake": demo_stack, "profile": SUPPLEMENT_PROFILE, "window_days": 1,
    })
    assert not err
    return out


def test_all_six_violation_codes_have_input(stack_result: dict) -> None:
    """T23 designed the stack for this; here the tool has to agree."""
    codes = {v["code"] for v in stack_result["violations"]}
    assert {
        "UL_EXCEEDED", "NUTRIENT_OVERLAP", "ABSORPTION_CONFLICT",
        "ABSORPTION_SYNERGY", "FAT_SOLUBLE_NO_FAT", "TIMING_CONFLICT",
    } <= codes


def test_magnesium_violation_quotes_its_own_footnote(stack_result: dict) -> None:
    """The answer to "where did 350 come from" is a string, not a citation-shaped gesture."""
    violation = next(
        v for v in stack_result["violations"]
        if v["code"] == "UL_EXCEEDED" and v["nutrient"] == "magnesium"
    )
    assert violation["observed"] == 400
    assert violation["limit"] == 350
    assert violation["ul_scope"] == "PHARMACOLOGICAL_ONLY"
    assert "pharmacological agent only" in violation["footnote_verbatim"]
    assert "not meant to apply to individuals" in violation["exclusion_clause"]


def test_folate_is_within_limits_on_the_basis_the_limit_uses(stack_result: dict) -> None:
    """The trap, closed. 800 mcg folic acid is fine; 1360 mcg DFE would look like 136%."""
    folate = next(w for w in stack_result["within_limits"] if w["nutrient"] == "folate")
    assert round(folate["headroom_pct"]) == 20

    accumulators = {
        (a["nutrient"], a["basis"]): a["amount"] for a in stack_result["accumulators"]
    }
    assert accumulators[("folate", "folic_acid")] == 800
    assert accumulators[("folate", "dfe")] == pytest.approx(1360)
    assert not [
        v for v in stack_result["violations"]
        if v["code"] == "UL_EXCEEDED" and v["nutrient"] == "folate"
    ], "comparing DFE to the limit would produce this violation"


def test_carotenoids_accumulate_separately_and_are_never_scored(stack_result: dict) -> None:
    accumulators = {
        (a["nutrient"], a["basis"]): a["amount"] for a in stack_result["accumulators"]
    }
    assert accumulators[("vitamin_a", "preformed_retinol")] == 750
    assert accumulators[("vitamin_a", "carotenoid")] == 1800
    assert accumulators[("vitamin_a", "rae")] == pytest.approx(1650)
    assert not [
        v for v in stack_result["violations"]
        if v["code"] == "UL_EXCEEDED" and v["nutrient"] == "vitamin_a"
    ]


def test_total_scope_limits_block_without_a_food_contribution(stack_result: dict) -> None:
    """Refusing beats comparing a supplemental total against a whole-diet limit."""
    blocked = {s["nutrient"]: s["reason"] for s in stack_result["scope_blocked"]}
    assert blocked["zinc"] == "TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION"
    assert not [
        v for v in stack_result["violations"]
        if v["code"] == "UL_EXCEEDED" and v["nutrient"] == "zinc"
    ], "supplemental zinc alone exceeds 40 mg, and scoring it anyway would be wrong"


def test_food_contribution_unblocks_the_total_scope_limit(server, demo_stack) -> None:
    """The other half of the previous test: with the contribution, the rule evaluates."""
    err, out = call(server, "check_supplement_stack", {
        "intake": demo_stack,
        "profile": SUPPLEMENT_PROFILE,
        "food_micronutrients": {
            "zinc": {"amount": 8.0, "unit": "mg", "basis": "as_nutrient", "pool": "food"}
        },
        "window_days": 1,
    })
    assert not err
    assert "zinc" not in {s["nutrient"] for s in out["scope_blocked"]}
    zinc = next(v for v in out["violations"] if v["code"] == "UL_EXCEEDED" and v["nutrient"] == "zinc")
    assert zinc["observed"] == pytest.approx(53.0), "45 supplemental + 8 from food"


def test_epa_dha_has_no_reference_rather_than_a_violation(stack_result: dict) -> None:
    assert "epa_dha" in stack_result["no_reference"]


def test_adherence_is_null_for_a_single_day(stack_result: dict) -> None:
    assert stack_result["adherence"] is None


def test_evidence_tier_filter_reads_by_tier_number(server, demo_stack) -> None:
    """Pins the specified reading, and documents that the name points the other way.

    `evidence_tier_min` filters arithmetically on the tier *number*, so raising it keeps
    the weaker tiers and drops the stronger ones. That is the only reading consistent with
    the schema's own "default 1 reports every tier" — the opposite reading would make the
    default emit tier 1 alone and silence four of the six codes.

    The consequence is a genuine wart: a caller who wants "only the rules worth acting on"
    would reach for a high value and lose the one tier-1 clinical-outcome rule. The
    behaviour matches the declared contract, so it is pinned here rather than quietly
    changed; whether the contract should be reworded is a separate decision.
    """
    _, everything = call(server, "check_supplement_stack", {
        "intake": demo_stack, "profile": SUPPLEMENT_PROFILE, "evidence_tier_min": 1,
    })
    _, raised = call(server, "check_supplement_stack", {
        "intake": demo_stack, "profile": SUPPLEMENT_PROFILE, "evidence_tier_min": 2,
    })
    assert len(raised["violations"]) < len(everything["violations"])
    assert {v["evidence_tier"] for v in everything["violations"]} >= {1, 2, 3}, (
        "the default must report every tier, each labelled with its endpoint"
    )

    # Interaction rules are what the filter applies to. Limit comparisons and overlaps are
    # not evidence-tiered claims — a published upper limit is not a rule about an
    # interaction — so they report regardless, and dropping them because the caller asked
    # for weaker evidence would be the wrong behaviour.
    interaction_codes = {"ABSORPTION_CONFLICT", "ABSORPTION_SYNERGY", "FAT_SOLUBLE_NO_FAT", "TIMING_CONFLICT"}
    filtered = [v for v in raised["violations"] if v["code"] in interaction_codes]
    assert filtered, "the interaction rules should not all have been filtered away"
    assert all(v["evidence_tier"] >= 2 for v in filtered)
    assert [v for v in raised["violations"] if v["code"] == "UL_EXCEEDED"], (
        "a limit comparison must survive any tier filter"
    )


def test_clinician_override_removes_a_nutrient_from_scoring(server, demo_stack) -> None:
    """Upper limits do not apply under medical supervision; the schema says so out loud."""
    _, out = call(server, "check_supplement_stack", {
        "intake": demo_stack, "profile": SUPPLEMENT_PROFILE,
        "clinician_override": ["magnesium"],
    })
    assert not [
        v for v in out["violations"]
        if v["code"] == "UL_EXCEEDED" and v["nutrient"] == "magnesium"
    ]


def test_vitamin_e_in_iu_without_a_form_is_unconvertible(server) -> None:
    """0.67 vs 0.45 mg per IU is not one constant, so the form cannot be optional."""
    err, _ = call(server, "check_supplement_stack", {
        "intake": [{
            "ad_hoc": {"nutrient": "vitamin_e", "amount": 400, "unit": "iu"},
            "dose": 1, "unit": "capsule",
        }],
        "profile": SUPPLEMENT_PROFILE,
    })
    assert err


# ─── plan_gap_closing_intake ─────────────────────────────────────────────────


def _pantry_candidate(prefix: str, min_g: float, max_g: float, step_g: float, **extra) -> dict:
    """Build a planner candidate from the committed USDA subset.

    Candidates are constructed from real rows rather than invented numbers so that an
    infeasibility result is a fact about the data, not about a fixture tuned to produce it.
    """
    from server.sources import loaders

    matches = [
        (fdc_id, food["description"])
        for fdc_id, food in loaders.usda_foods().items()
        if food["description"].startswith(prefix)
    ]
    fdc_id, description = sorted(matches, key=lambda row: len(row[1]))[0]
    amount = lambda key: loaders.usda_nutrient(fdc_id, key) or 0.0  # noqa: E731
    return {
        "id": f"usda:{fdc_id}",
        "name": description[:40],
        "source": "usda_local",
        "kcal_per_100g": amount("kcal"),
        "protein_g_per_100g": amount("protein_g"),
        "fat_g_per_100g": amount("fat_g"),
        "carb_g_per_100g": amount("carb_g"),
        "fiber_g_per_100g": amount("fiber_g"),
        "min_g": min_g,
        "max_g": max_g,
        "step_g": step_g,
        **extra,
    }


MAGNESIUM = lambda mg: {  # noqa: E731
    "magnesium": {"amount": mg, "unit": "mg", "basis": "as_nutrient", "pool": "food"}
}


@pytest.fixture(scope="module")
def pantry() -> list[dict]:
    """The demo pantry, deliberately thin — see demo-vault/pantry.md."""
    return [
        _pantry_candidate("Cheese, cottage, lowfat, 2% milkfat", 50, 400, 25),
        _pantry_candidate("Oats", 25, 200, 25),
        _pantry_candidate("Nuts, almonds", 25, 100, 25),
        _pantry_candidate("Bananas, raw", 50, 200, 25),
        _pantry_candidate("Oil, olive", 5, 30, 5),
        _pantry_candidate("Honey", 10, 60, 10),
    ]


def test_infeasible_is_a_success_with_a_derived_binding_constraint(server, pantry) -> None:
    """The demo day's gap, and the reason `feasible: false` is not an error.

    The binding constraint has to come from what actually blocks the search, not from
    whichever check happens to run first — so the relaxation offered here is checked
    against reality in the next test.
    """
    err, out = call(server, "plan_gap_closing_intake", {
        "gap": {"kcal_max": 520, "protein_g_min": 48, "fiber_g_min": 11},
        "candidates": pantry,
    })
    assert not err, "an unsolvable problem is a computed answer, not a failure"
    assert out["feasible"] is False
    assert out["options"] == []

    infeasibility = out["infeasibility"]
    assert infeasibility["binding_constraint"] == "PROTEIN_FLOOR_VS_KCAL_CEILING"
    assert infeasibility["slack_needed"]["kcal"] > 0, "a shortfall of zero explains nothing"
    offered = {r["constraint"] for r in infeasibility["relaxation_suggestions"]}
    assert {"gap.fiber_g_min", "gap.kcal_max"} <= offered
    assert out["search"]["combinations_evaluated"] > 0, "nothing was actually searched"


def test_the_offered_relaxation_actually_admits_a_solution(server, pantry) -> None:
    """A suggestion nobody checked is a guess. This runs the search it promises."""
    _, blocked = call(server, "plan_gap_closing_intake", {
        "gap": {"kcal_max": 520, "protein_g_min": 48, "fiber_g_min": 11},
        "candidates": pantry,
    })
    assert blocked["feasible"] is False

    _, relaxed = call(server, "plan_gap_closing_intake", {
        "gap": {"kcal_max": 520, "protein_g_min": 48, "fiber_g_min": 0},
        "candidates": pantry,
    })
    assert relaxed["feasible"] is True
    best = relaxed["options"][0]
    assert best["totals"]["protein_g"] >= 48
    assert best["totals"]["kcal"] <= 520 * 1.05


def test_options_are_ranked_and_satisfy_what_they_claim(server, pantry) -> None:
    _, out = call(server, "plan_gap_closing_intake", {
        "gap": {"kcal_max": 700, "protein_g_min": 48, "fiber_g_min": 11},
        "candidates": pantry,
    })
    assert out["feasible"] is True
    scores = [option["score"] for option in out["options"]]
    assert scores == sorted(scores, reverse=True)
    for option in out["options"]:
        assert option["satisfies"] == {"kcal": True, "protein": True, "fiber": True}
        assert option["totals"]["protein_g"] >= 48
        assert option["totals"]["fiber_g"] >= 11
        assert 1 <= len(option["items"]) <= 3


def test_nutrient_ceiling_is_named_but_never_offered_for_relaxation(server) -> None:
    """Hard boundary: the upper intake level is never the constraint that gets relaxed.

    It can be identified as what blocks the plan — that is useful — but offering to raise
    it would make the tool suggest exceeding a published limit.
    """
    candidates = [
        _pantry_candidate("Cheese, cottage, lowfat, 2% milkfat", 50, 400, 25, micros_per_100g=MAGNESIUM(8)),
        _pantry_candidate("Oats", 25, 200, 25, micros_per_100g=MAGNESIUM(177)),
        _pantry_candidate("Nuts, almonds", 25, 100, 25, micros_per_100g=MAGNESIUM(270)),
        _pantry_candidate("Bananas, raw", 50, 200, 25, micros_per_100g=MAGNESIUM(27)),
    ]
    constraint = {
        "code": "DO_NOT_INCREASE_NUTRIENT",
        "nutrient": "magnesium",
        "basis": "as_nutrient",
        "severity": "high",
    }
    gap = {
        "kcal_max": 700, "protein_g_min": 48, "fiber_g_min": 11,
        "nutrient_ceilings": [
            {"nutrient": "magnesium", "basis": "as_nutrient", "headroom_amount": 20, "unit": "mg"}
        ],
    }

    err, blocked = call(server, "plan_gap_closing_intake", {
        "gap": gap, "candidates": candidates, "constraints": [constraint],
    })
    assert not err
    assert blocked["feasible"] is False
    assert blocked["infeasibility"]["binding_constraint"] == "NUTRIENT_CEILING"
    offered = {r["constraint"] for r in blocked["infeasibility"]["relaxation_suggestions"]}
    assert not [c for c in offered if "ceiling" in c or "nutrient" in c], (
        "the upper intake level must never appear as something to relax"
    )

    # And the ceiling really is what blocks it: without the constraint, the same gap solves.
    _, unblocked = call(server, "plan_gap_closing_intake", {"gap": gap, "candidates": candidates})
    assert unblocked["feasible"] is True


def test_every_constraint_code_excludes_at_least_one_candidate(server, pantry) -> None:
    """T28's acceptance criterion: a code that can never bite is a code that lies."""
    slotted = [
        _pantry_candidate("Cheese, cottage, lowfat, 2% milkfat", 50, 400, 25, slot_hhmm="08:30"),
        _pantry_candidate("Oats", 25, 200, 25, slot_hhmm="13:00"),
    ]
    gap = {"kcal_max": 520, "protein_g_min": 48}

    _, baseline = call(server, "plan_gap_closing_intake", {"gap": gap, "candidates": slotted})
    _, avoided = call(server, "plan_gap_closing_intake", {
        "gap": gap, "candidates": slotted,
        "constraints": [{"code": "AVOID_IN_SLOT", "slot_hhmm": "08:30", "severity": "low"}],
    })
    assert avoided["search"]["candidates_considered"] < baseline["search"]["candidates_considered"]

    _, excluded = call(server, "plan_gap_closing_intake", {
        "gap": gap, "candidates": pantry,
        "constraints": [{"code": "EXCLUDE_ITEM", "item_id": pantry[0]["id"], "severity": "medium"}],
    })
    assert excluded["search"]["candidates_considered"] == len(pantry) - 1


def test_exclusions_removing_everything_is_computed_not_failed(server, pantry) -> None:
    err, out = call(server, "plan_gap_closing_intake", {
        "gap": {"kcal_max": 520, "protein_g_min": 48},
        "candidates": pantry,
        "exclusions": [c["id"] for c in pantry],
    })
    assert not err, "EMPTY_CANDIDATE_SET was removed from the error list for this reason"
    assert out["infeasibility"]["binding_constraint"] == "EXCLUSIONS_TOO_BROAD"


PLANNER_REFUSALS = [
    (
        "protein floor unreachable at any mass",
        {"gap": {"kcal_max": 2000, "protein_g_min": 500}},
    ),
    (
        "nutrient constraint with no matching ceiling row",
        {
            "gap": {"kcal_max": 700, "protein_g_min": 48},
            "constraints": [{
                "code": "DO_NOT_INCREASE_NUTRIENT", "nutrient": "magnesium",
                "basis": "as_nutrient", "severity": "high",
            }],
        },
    ),
    (
        "slot constraint with no slotted candidate",
        {
            "gap": {"kcal_max": 700, "protein_g_min": 48},
            "constraints": [{"code": "AVOID_IN_SLOT", "slot_hhmm": "08:30", "severity": "low"}],
        },
    ),
]


@pytest.mark.parametrize("label,extra", PLANNER_REFUSALS, ids=[c[0] for c in PLANNER_REFUSALS])
def test_planner_refuses_what_it_cannot_compute(server, pantry, label: str, extra: dict) -> None:
    """These are failures, not empty results: the caller asked for something unanswerable."""
    err, _ = call(server, "plan_gap_closing_intake", {"candidates": pantry, **extra})
    assert err, label
