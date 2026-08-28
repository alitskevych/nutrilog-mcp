"""Exercises the flow's decisions without a model, a network or a running server.

The graph's shape is the interesting part, and none of it needs a provider: the branches read
tool output, the iteration limits are counted by the graph, and the model's two jobs are
behind an interface. So a fake tool caller plus the deterministic stand-in drive the whole
thing, and the branch a given day takes becomes an assertion rather than something you watch
scroll past.

The test that matters most is `test_upper_intake_level_is_never_relaxed`. Everything else here
could be wrong and the project would still be defensible; that one going wrong would make the
tool advise exceeding a published limit.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from agent.graph import (
    MAX_PLAN_PASSES,
    MAX_RESOLVE_PASSES,
    PLANNABLE_KCAL_MIN,
    _food_micronutrients,
    _macro_totals,
    _nutrient_ceilings,
    _policy_args,
    _profile_args,
    build_graph,
)
from agent.model import Correction, StubModel, first_json_object

PROFILE = {"sex": "male", "age_years": 33, "height_cm": 181, "weight_kg": 78, "goal": "lose"}
PANTRY = [{
    "id": "usda:1", "name": "Cottage cheese", "source": "usda_local",
    "kcal_per_100g": 81, "protein_g_per_100g": 10.45, "fat_g_per_100g": 2.27,
    "carb_g_per_100g": 4.76, "fiber_g_per_100g": 0.0,
    "min_g": 50, "max_g": 400, "step_g": 25,
}]


def _entry(index: int, kcal: float, protein: float, micros: dict | None = None) -> dict:
    return {
        "index": index, "resolved_id": f"x:{index}", "name": f"dish {index}",
        "source": "office_catalog", "provenance": "estimated_from_components",
        "grams": 100.0, "fraction_applied": 1.0,
        "macros": {"kcal": kcal, "protein_g": protein, "fat_g": 1.0, "carb_g": 1.0, "fiber_g": 1.0},
        "micros": micros, "confidence": 0.9, "components_used": [],
    }


def _resolved(entries: list[dict], unresolved: list[dict] | None = None) -> dict:
    return {
        "entries": entries, "unresolved": unresolved or [], "warnings": [],
        "coverage": 1.0, "degraded": False, "errors": [], "persisted": False,
        "catalog_version": "test", "reference_dates": {},
    }


def _energy(remaining_kcal: float, remaining_protein: float, *, reason: str = "default") -> dict:
    return {
        "date": "2026-01-01", "cycle_key": "2026-01-01", "cycle_source": "whoop_cycle",
        "expenditure": {"model": "reconciled", "bmr_kcal": 1700.0, "whoop_total_kcal": 2180.0,
                        "activity_residual_kcal": 480.0, "tdee_kcal": 2180.0,
                        "unit_detected": "kcal", "cycle_hours": 24.0, "bmr_basis": {}},
        "reconciliation": None,
        "target": {"deficit_kcal_applied": 500, "reason": reason, "recovery_pct": 62},
        "remaining": {"kcal": remaining_kcal, "protein_g": remaining_protein, "fiber_g": 0.0},
        "flags": [], "policy_effective": {},
    }


def _plan(feasible: bool, *, relaxations: list[dict] | None = None) -> dict:
    if feasible:
        return {"feasible": True,
                "options": [{"items": [{"id": "usda:1", "name": "Cottage cheese", "grams": 300}],
                             "totals": {"kcal": 243.0, "protein_g": 31.4, "fat_g": 6.8,
                                        "carb_g": 14.3, "fiber_g": 0.0},
                             "satisfies": {"kcal": True, "protein": True, "fiber": True},
                             "constraint_notes": [], "score": 500.0}],
                "infeasibility": None,
                "search": {"candidates_considered": 1, "combinations_evaluated": 15,
                           "method": "exhaustive"}}
    return {"feasible": False, "options": [],
            "infeasibility": {"binding_constraint": "PROTEIN_FLOOR_VS_KCAL_CEILING",
                              "explanation": "not enough headroom",
                              "slack_needed": {"kcal": 200.0, "protein_g": 0.0},
                              "relaxation_suggestions": relaxations if relaxations is not None
                              else [{"constraint": "gap.fiber_g_min", "minimal_change": "11 → 0 g"}]},
            "search": {"candidates_considered": 1, "combinations_evaluated": 15,
                       "method": "exhaustive"}}


@dataclass
class FakeCaller:
    """Replays canned tool output and records every call, in order."""

    responses: dict
    calls: list[tuple[str, dict]] = field(default_factory=list)

    async def __call__(self, name: str, arguments: dict) -> dict:
        self.calls.append((name, arguments))
        value = self.responses[name]
        if isinstance(value, list):
            index = min(sum(1 for call in self.calls if call[0] == name) - 1, len(value) - 1)
            return value[index]
        return value

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def _run(responses: dict, entries: list[dict], *, model=None, inputs: dict | None = None,
         confirmations: list[dict] | None = None):
    caller = FakeCaller(responses)
    stub = model or StubModel()
    graph = build_graph(caller, stub, PANTRY, confirmations)
    state = asyncio.run(graph.ainvoke({
        "date": "2026-01-01",
        "inputs": inputs if inputs is not None else {"profile": PROFILE, "supplement_stack": []},
        "entries": entries,
    }))
    return state, caller, stub


# ─── what the note actually reaches the tool with ────────────────────────────

# The policy table as `demo-vault/profile.md` publishes it, after `read_day` has typed it.
NOTE_POLICY = {
    "expenditure_model": "reconciled", "target_deficit_kcal": 500,
    "low_recovery_deficit_kcal": 250, "recovery_threshold_pct": 45,
    "protein_floor_g_per_kg": 1.8, "underlog_ratio": 0.9, "trend_window_days": 14,
    "energy_density_kcal_per_kg": 7700, "strict_cycles": False,
}
NOTE_WEIGHTS = [{"date": "2026-08-22", "weight_kg": 78.1}, {"date": "2026-08-23", "weight_kg": 78.0}]


def test_the_declared_policy_reaches_the_energy_tool() -> None:
    """The regression that hid behind agreeing defaults.

    Every policy field is optional and defaulted, and the defaults were chosen to match
    this profile note — so a run that forwarded none of them produced the same numbers as
    a run that forwarded all of them. The note looked load-bearing and was decorative, and
    «change one line in profile.md» changed nothing. Only the argument proves the wiring.
    """
    _, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 2000, 150)]),
         "evaluate_daily_energy_model": _energy(-316, -3.3)},
        [{"raw_text": "порція"}],
        inputs={"profile": PROFILE, "policy": NOTE_POLICY,
                "weight_series": NOTE_WEIGHTS, "supplement_stack": []},
    )
    sent = dict(caller.calls)["evaluate_daily_energy_model"]
    assert sent["policy"] == NOTE_POLICY
    assert sent["weight_series"] == NOTE_WEIGHTS


def test_a_note_without_a_policy_table_still_runs() -> None:
    """Omission is not a failure: the tool's documented defaults are the fallback."""
    _, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 2000, 150)]),
         "evaluate_daily_energy_model": _energy(-316, -3.3)},
        [{"raw_text": "порція"}],
    )
    sent = dict(caller.calls)["evaluate_daily_energy_model"]
    assert sent["policy"] == {}
    assert sent["weight_series"] == []


def test_an_unknown_policy_key_in_the_note_is_dropped_not_forwarded() -> None:
    """The note is hand-written, so a typo there is a typo — not a failed run.

    The tool's schema is strict, so forwarding wholesale would turn one mistyped table row
    into an exit-21 refusal for a day that is otherwise perfectly evaluable.
    """
    args = _policy_args({"policy": {"target_deficit_kcal": 400, "target_defecit_kcal": 400}})
    assert args == {"target_deficit_kcal": 400}


def test_policy_values_are_coerced_to_the_declared_types() -> None:
    """A markdown table yields strings; the schema declares integers."""
    args = _policy_args({"policy": {"recovery_threshold_pct": "30", "strict_cycles": True}})
    assert args["recovery_threshold_pct"] == 30
    assert args["strict_cycles"] is True


def test_an_uncoercible_policy_value_is_passed_through_for_the_schema_to_reject() -> None:
    """Same rule as the profile: the tool owns the refusal, and it has a documented code."""
    args = _policy_args({"policy": {"trend_window_days": "fourteen"}})
    assert args == {"trend_window_days": "fourteen"}


# ─── branch selection ────────────────────────────────────────────────────────


def test_clean_day_short_circuits_before_the_planner() -> None:
    """The proof the flow is not a fixed sequence: nothing left, so nothing is planned."""
    state, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 2000, 150)]),
         "evaluate_daily_energy_model": _energy(-316, -3.3)},
        [{"raw_text": "порція"}],
    )
    assert caller.names() == ["resolve_food_entries", "evaluate_daily_energy_model"]
    assert state["verdict"]
    assert "plan_gap_closing_intake" not in caller.names()


def test_a_remainder_too_small_to_plan_is_not_planned() -> None:
    """Asking a planner to close 20 kcal is asking a pointless question."""
    state, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 1900, 100)]),
         "evaluate_daily_energy_model": _energy(PLANNABLE_KCAL_MIN - 1, 40)},
        [{"raw_text": "порція"}],
    )
    assert "plan_gap_closing_intake" not in caller.names()


def test_a_real_remainder_reaches_the_planner() -> None:
    state, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 1500, 70)]),
         "evaluate_daily_energy_model": _energy(378, 71),
         "plan_gap_closing_intake": _plan(True)},
        [{"raw_text": "порція"}],
    )
    assert "plan_gap_closing_intake" in caller.names()
    assert state["plan"]["feasible"] is True


def test_unresolved_entries_trigger_one_reinterpretation_pass() -> None:
    unresolved = [{"index": 0, "raw_text": "авокадо 1", "reason": "PORTION_UNKNOWN", "candidates": []}]
    state, caller, stub = _run(
        {"resolve_food_entries": [_resolved([], unresolved), _resolved([_entry(0, 320, 4)])],
         "evaluate_daily_energy_model": _energy(-100, -5)},
        [{"raw_text": "авокадо 1"}],
    )
    assert caller.names().count("resolve_food_entries") == 2
    assert ("interpret", "авокадо 1") in stub.calls
    assert state["corrections"] and "200" in state["corrections"][0]["as"]


def test_the_reinterpretation_loop_is_capped_by_the_graph() -> None:
    """The cap is counted, not requested. A prompt asking nicely is not a limit."""
    unresolved = [{"index": 0, "raw_text": "борщ", "reason": "NO_MATCH", "candidates": []}]
    _, caller, _ = _run(
        {"resolve_food_entries": _resolved([], unresolved),
         "evaluate_daily_energy_model": _energy(-100, -5)},
        [{"raw_text": "борщ"}],
    )
    assert caller.names().count("resolve_food_entries") <= MAX_RESOLVE_PASSES


def test_an_infeasible_plan_is_retried_once_and_then_accepted() -> None:
    _, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 1500, 70)]),
         "evaluate_daily_energy_model": _energy(378, 71),
         "plan_gap_closing_intake": _plan(False)},
        [{"raw_text": "порція"}],
    )
    assert caller.names().count("plan_gap_closing_intake") == MAX_PLAN_PASSES


def test_an_infeasible_result_still_produces_a_verdict() -> None:
    """`feasible: false` is a success, so it has to reach the note rather than stop the run."""
    state, _, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 1500, 70)]),
         "evaluate_daily_energy_model": _energy(378, 71),
         "plan_gap_closing_intake": _plan(False)},
        [{"raw_text": "порція"}],
    )
    assert state["verdict"]
    assert "PROTEIN_FLOOR_VS_KCAL_CEILING" in state["verdict"]


# ─── the rule with no exception ──────────────────────────────────────────────


def test_upper_intake_level_is_never_relaxed() -> None:
    """The one thing in this file that must not be wrong.

    When the only relaxation on offer is a nutrient ceiling, the graph declines to relax
    anything and keeps the infeasible result. Raising a published limit to make a plan fit
    would be advising someone to exceed it.
    """
    state, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 1500, 70)]),
         "evaluate_daily_energy_model": _energy(378, 71),
         "plan_gap_closing_intake": _plan(
             False, relaxations=[{"constraint": "gap.nutrient_ceilings", "minimal_change": "raise it"}]
         )},
        [{"raw_text": "порція"}],
    )
    assert state.get("relaxations") in (None, [])
    assert state["plan"]["feasible"] is False
    assert any("no relaxation is permitted" in line for line in state["trace"])
    # Only the first attempt calls the planner; there is nothing legitimate to retry with.
    assert caller.names().count("plan_gap_closing_intake") == 1


def test_a_permitted_relaxation_is_named_in_the_verdict() -> None:
    """Relaxing silently is the failure mode; the verdict has to say which and why."""
    state, _, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 1500, 70)]),
         "evaluate_daily_energy_model": _energy(378, 71),
         "plan_gap_closing_intake": [_plan(False), _plan(True)]},
        [{"raw_text": "порція"}],
    )
    assert state["relaxations"]
    assert "Послаблено констрейнт" in state["verdict"]
    assert "не послаблюється ніколи" in state["verdict"]


# ─── the tool-to-tool dependency ─────────────────────────────────────────────


def test_food_micronutrients_reach_the_supplement_check_with_their_basis() -> None:
    """Dropping the basis here is the one change that collapses the whole ul_scope design."""
    micros = {"zinc": {"amount": 5.6, "unit": "mg", "basis": "as_nutrient", "pool": "food"}}
    _, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 1500, 70, micros), _entry(1, 200, 5, micros)]),
         "evaluate_daily_energy_model": _energy(-100, -5),
         "check_supplement_stack": {"accumulators": [], "violations": [], "within_limits": [],
                                    "no_reference": [], "scope_blocked": [], "unmatched_products": [],
                                    "adherence": None, "micro_coverage": 1.0,
                                    "reference_version": "test"}},
        [{"raw_text": "порція"}],
        inputs={"profile": PROFILE,
                "supplement_stack": [{"product_id": "supp:x", "dose": 1, "unit": "capsule"}]},
    )
    call = next(args for name, args in caller.calls if name == "check_supplement_stack")
    passed = call["food_micronutrients"]["zinc"]
    assert passed["basis"] == "as_nutrient", "a basis-less amount cannot be compared to a limit"
    assert passed["pool"] == "food"
    assert passed["amount"] == pytest.approx(11.2), "both entries summed, not just the first"


def test_nutrient_ceilings_are_derived_from_measured_headroom() -> None:
    ceilings = _nutrient_ceilings({
        "within_limits": [
            {"nutrient": "magnesium", "basis": "as_nutrient", "observed": 300.0,
             "limit": 350.0, "unit": "mg", "headroom_pct": 14},
            {"nutrient": "zinc", "basis": "as_nutrient", "observed": 40.0,
             "limit": 40.0, "unit": "mg", "headroom_pct": 0},
        ]
    })
    assert len(ceilings) == 1, "a nutrient with no headroom is not a ceiling to plan under"
    assert ceilings[0] == {"nutrient": "magnesium", "basis": "as_nutrient",
                          "headroom_amount": 50.0, "unit": "mg"}


def test_a_ceiling_carries_the_unit_and_basis_the_limit_was_written_in() -> None:
    """The thousandfold bug, asserted so it cannot come back.

    `within_limits[]` published neither unit nor basis, so the agent defaulted to mg and
    as_nutrient. Folate's limit is 1000 **mcg** written in **folic acid**, so 200 mcg of
    headroom went to the planner as 200 mg — in the one project whose central lesson is that
    the unit a limit is written in is not the unit a tracker sums.
    """
    ceilings = _nutrient_ceilings({
        "within_limits": [
            {"nutrient": "folate", "basis": "folic_acid", "observed": 800.0,
             "limit": 1000.0, "unit": "mcg", "headroom_pct": 20},
        ]
    })
    assert ceilings == [{"nutrient": "folate", "basis": "folic_acid",
                        "headroom_amount": 200.0, "unit": "mcg"}]


def test_a_headroom_without_a_unit_is_not_published_as_a_ceiling() -> None:
    """An older server, or a hand-built payload: a number with no unit is not a ceiling."""
    assert _nutrient_ceilings({
        "within_limits": [{"nutrient": "iron", "observed": 35.0, "limit": 45.0, "headroom_pct": 22}]
    }) == []


# ─── the arithmetic the graph does itself ────────────────────────────────────


def test_unresolved_entries_contribute_nothing_to_the_totals() -> None:
    """An entry with an unknown portion has unknown calories; inventing some would be worse."""
    totals = _macro_totals(_resolved([_entry(0, 400, 20)], [{"index": 1, "raw_text": "борщ",
                                                             "reason": "NO_MATCH", "candidates": []}]))
    assert totals["kcal"] == 400


def test_profile_is_passed_through_for_the_tool_to_judge() -> None:
    """A missing field must reach the tool as a refusal, not die here as a KeyError."""
    partial = _profile_args({"profile": {k: v for k, v in PROFILE.items() if k != "height_cm"}})
    assert "height_cm" not in partial
    assert partial["weight_kg"] == 78.0
    assert isinstance(partial["age_years"], int)


def test_absent_micros_do_not_become_zero(caplog) -> None:
    assert _food_micronutrients(_resolved([_entry(0, 100, 5, None)])) == {}


# ─── the model's own boundaries ──────────────────────────────────────────────


def test_the_model_declines_to_choose_between_near_equal_candidates() -> None:
    """Guessing between near-equals is what produces a silently wrong day."""
    stub = StubModel()
    close = stub.interpret("мигдаль", "AMBIGUOUS_MULTI_MATCH",
                           [{"id": "a", "score": 0.967}, {"id": "b", "score": 0.95}])
    clear = stub.interpret("мигдаль", "AMBIGUOUS_MULTI_MATCH",
                           [{"id": "a", "score": 0.96}, {"id": "b", "score": 0.70}])
    assert close.give_up is True
    assert clear.resolved_id == "a"


def test_a_confirmation_is_not_offered_for_an_unknown_portion() -> None:
    """`PORTION_UNKNOWN` means the food is known. Confirming it again changes nothing."""
    stub = StubModel()
    proposal = stub.interpret("щось невідоме", "PORTION_UNKNOWN", [{"id": "a", "score": 0.99}])
    assert proposal.resolved_id is None
    assert proposal.give_up is True


def test_the_verdict_renders_only_what_the_tools_returned() -> None:
    stub = StubModel()
    verdict = stub.render_verdict({"date": "2026-01-01", "energy": _energy(260, 55)})
    assert "260" in verdict
    assert "500" in verdict
    assert "invent" not in verdict.lower()


def test_an_empty_day_says_so_rather_than_returning_nothing() -> None:
    assert "Нічого не залоговано" in StubModel().render_verdict({"date": "2026-01-01"})


# ─── the user's half of the resolution loop ──────────────────────────────────


def test_a_confirmed_alias_is_seeded_into_the_first_pass_and_persisted() -> None:
    """Without an entry point for a confirmation the ledger could never be written.

    The model is deliberately not allowed to break a tie between candidates that score within
    a hair of each other — StubModel gives up, and that is the correct answer. So the only way
    an alias ever reaches the store is a person deciding, which needs a way in.
    """
    _, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 2000, 150)]),
         "evaluate_daily_energy_model": _energy(-316, -3.3)},
        [{"raw_text": "мигдаль жменя"}],
        confirmations=[{"raw_text": "мигдаль жменя", "resolved_id": "usda:170567"}],
    )
    sent = dict(caller.calls)["resolve_food_entries"]
    assert sent["confirmations"] == [{"raw_text": "мигдаль жменя", "resolved_id": "usda:170567"}]
    assert sent["persist"] is True, "a confirmation nobody keeps is a confirmation wasted"
    assert sent["ledger_date"] == "2026-01-01", "the day being run, not a date the graph knows"


def test_without_a_confirmation_nothing_is_persisted() -> None:
    """The store ships empty and stays empty until somebody decides something."""
    _, caller, _ = _run(
        {"resolve_food_entries": _resolved([_entry(0, 2000, 150)]),
         "evaluate_daily_energy_model": _energy(-316, -3.3)},
        [{"raw_text": "порція"}],
    )
    sent = dict(caller.calls)["resolve_food_entries"]
    assert "confirmations" not in sent
    assert "persist" not in sent


def test_confirmation_pairs_split_on_the_last_equals_sign() -> None:
    """A journal phrase can contain '='; a resolved id cannot."""
    from agent.__main__ import _confirmations

    assert _confirmations(["мигдаль жменя=usda:170567"]) == [
        {"raw_text": "мигдаль жменя", "resolved_id": "usda:170567"}
    ]
    assert _confirmations(["a=b=office:0142"])[0]["raw_text"] == "a=b"

    for bad in ("no-equals-sign", "=usda:1", "phrase="):
        try:
            _confirmations([bad])
        except SystemExit as exit_:
            assert "--confirm expects RAW=ID" in str(exit_)
        else:
            raise AssertionError(f"{bad!r} should not parse")


# ─── what a live model actually replies ──────────────────────────────────────────
#
# Every case below is a real reply shape observed against a configured provider, not an
# invented one. The parser these pin down replaced
# `strip().removeprefix("```json").removesuffix("```")`, which only handled a reply that was
# exactly a fenced block — and the stub returns a `Correction` directly, so nothing in the
# suite reached that line until a real model ran. The failure was silent in the worst way:
# every correction came back `give_up`, which reads as a cautious model rather than a
# parser discarding good answers.


def test_a_bare_json_object_parses() -> None:
    assert first_json_object('{"give_up": true}') == {"give_up": True}


def test_a_fenced_block_parses() -> None:
    assert first_json_object('```json\n{"grams": 200}\n```') == {"grams": 200}


def test_a_fenced_block_followed_by_prose_parses() -> None:
    """The one that was broken. Verbatim shape from `anthropic/claude-sonnet-4.5`."""
    reply = (
        '```json\n{"resolved_id": "usda:171705", "fraction": 1.0}\n```\n\n'
        "The line clearly indicates 1 whole avocado, and there is a perfect match candidate."
    )
    assert first_json_object(reply) == {"resolved_id": "usda:171705", "fraction": 1.0}


def test_prose_before_the_object_parses() -> None:
    assert first_json_object("Here is my answer:\n{\"fraction\": 0.5}") == {"fraction": 0.5}


def test_a_brace_inside_a_string_does_not_end_the_object() -> None:
    """Why `raw_decode` and not a brace scan: a manual counter stops at this `}`."""
    assert first_json_object('{"note": "a } brace", "give_up": false}') == {
        "note": "a } brace",
        "give_up": False,
    }


def test_a_reply_with_no_object_is_none_rather_than_an_exception() -> None:
    """`interpret` turns this into `give_up`, which leaves the entry unresolved with its reason."""
    assert first_json_object("I cannot help with that.") is None


def test_a_non_object_json_value_is_not_accepted() -> None:
    """A bare list or number is not a correction, and must not be treated as one."""
    assert first_json_object("[1, 2, 3]") is None
