"""Keeps the supplement catalogue able to demonstrate what the design claims.

Two failure modes are being guarded against, and they pull in opposite directions.

A stack that fires nothing proves nothing — four specific codes have to have real input,
or the defence has slides where it needs output. But a stack tuned until it fires is just
as bad if the numbers stop being label-plausible, because then it is a fixture dressed as
a product. So these tests check both ends: the codes fire, *and* every amount traces to a
declared label composition with a basis and a pool.

The folate case is the one to read first. A multivitamin plus a B-complex is the most
ordinary stack in existence, and the test pins the fact that it sits 20% under its limit
on the basis the limit is written in while looking like a 136% violation on the basis a
tracker would naturally sum. That single pair of numbers is the argument for the whole
separate-accumulator design.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "data"
SUPPLEMENTS = DATA / "supplements.json"
DRI = DATA / "nih_dri_ul.json"

pytestmark = pytest.mark.skipif(
    not (SUPPLEMENTS.exists() and DRI.exists()),
    reason="run the data builders in data/ first",
)

IU_TO_MASS = {
    ("vitamin_d", None): 0.025,
    ("vitamin_e", "natural"): 0.67,
    ("vitamin_e", "synthetic"): 0.45,
}
SUPPLEMENTAL_SCOPES = {"PHARMACOLOGICAL_ONLY", "SUPPLEMENT_AND_FORTIFIED"}


@pytest.fixture(scope="module")
def catalogue() -> dict:
    return json.loads(SUPPLEMENTS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def limits() -> dict:
    dri = json.loads(DRI.read_text(encoding="utf-8"))
    return {
        row["nutrient"]: row
        for row in dri["rows"]
        if row["sex"] == "male" and row["age"]["label_normalized"] == "19-30 y"
    }


@pytest.fixture(scope="module")
def accumulated(catalogue: dict) -> dict:
    """Decompose the demo stack into (nutrient, basis) totals, converting IU to mass."""
    products = {p["product_id"]: p for p in catalogue["products"]}
    totals: dict[tuple[str, str], float] = defaultdict(float)
    for entry in catalogue["demo_stack"]["entries"]:
        product = products[entry["product_id"]]
        multiplier = entry["dose"] / product["serving_size"]
        for row in product["label_composition"]:
            amount = row["amount"]
            if row["unit"] == "iu":
                factor = IU_TO_MASS.get((row["nutrient"], row.get("form"))) or IU_TO_MASS.get(
                    (row["nutrient"], None)
                )
                assert factor, f"{row['nutrient']} in IU with no conversion — the form is missing"
                amount *= factor
            totals[(row["nutrient"], row["basis"])] += amount * multiplier
    return dict(totals)


def test_every_composition_row_declares_basis_and_pool(catalogue: dict) -> None:
    for product in catalogue["products"]:
        for row in product["label_composition"]:
            assert row["basis"], f"{product['product_id']}:{row['nutrient']} has no basis"
            assert row["pool"] == "supplemental", "a Supplement Facts panel is the supplemental pool"


def test_iu_amounts_always_carry_a_form(catalogue: dict) -> None:
    """Vitamin E in IU without a form is unconvertible: 0.67 vs 0.45 mg is not one constant."""
    for product in catalogue["products"]:
        for row in product["label_composition"]:
            if row["unit"] == "iu" and row["nutrient"] == "vitamin_e":
                assert row.get("form") in {"natural", "synthetic"}, product["product_id"]


def test_magnesium_exceeds_its_limit_without_needing_food(accumulated: dict, limits: dict) -> None:
    """The headline violation, and the one a conflated basis/pool field silently skipped.

    Magnesium is comparable here precisely because its scope is PHARMACOLOGICAL_ONLY: the
    limit is about supplemental intake, so the supplemental pool is the right one and no
    food contribution is required.
    """
    magnesium = accumulated[("magnesium", "as_nutrient")]
    limit = limits["magnesium"]
    assert magnesium == 400
    assert limit["ul_scope"] == "PHARMACOLOGICAL_ONLY"
    assert limit["ul_scope"] in SUPPLEMENTAL_SCOPES
    assert magnesium > limit["ul_value"]


def test_niacin_exceeds_its_limit_from_two_ordinary_products(accumulated: dict, limits: dict) -> None:
    niacin = accumulated[("niacin", "niacin")]
    assert niacin == 50, "multivitamin 20 mg + B-complex 30 mg"
    assert niacin > limits["niacin"]["ul_value"]


def test_the_folate_basis_trap(accumulated: dict, limits: dict) -> None:
    """Same intake, two bases, opposite verdicts. The design exists for this row."""
    folic_acid = accumulated[("folate", "folic_acid")]
    limit = limits["folate"]["ul_value"]
    assert folic_acid == 800
    assert limits["folate"]["basis"] == "folic_acid"
    assert folic_acid < limit, "on the basis the limit is written in, this is within limits"

    dfe = folic_acid * 1.7
    assert dfe > limit, "on the basis a tracker would naturally sum, it looks like a violation"


def test_carotenoid_is_never_compared_to_the_vitamin_a_limit(accumulated: dict, limits: dict) -> None:
    """The limit excludes carotenoids in its own words, so they accumulate separately."""
    assert limits["vitamin_a"]["basis"] == "preformed_retinol"
    assert ("vitamin_a", "carotenoid") in accumulated
    assert ("vitamin_a", "preformed_retinol") in accumulated
    assert accumulated[("vitamin_a", "preformed_retinol")] < limits["vitamin_a"]["ul_value"]


def test_zinc_needs_a_food_contribution_before_it_can_be_scored(accumulated: dict, limits: dict) -> None:
    """Supplemental zinc alone already exceeds a TOTAL-scope limit — and still blocks.

    Reporting a violation here would be comparing a supplemental total against a limit
    written for the whole diet. Refusing is the correct answer, and it is a more useful one
    than a number that happens to be above the line for the wrong reason.
    """
    zinc = accumulated[("zinc", "as_nutrient")]
    assert zinc == 45
    assert limits["zinc"]["ul_scope"] == "TOTAL"
    assert limits["zinc"]["ul_scope"] not in SUPPLEMENTAL_SCOPES


def test_epa_dha_has_no_reference_rather_than_a_violation(limits: dict) -> None:
    assert limits.get("epa_dha") is None or limits["epa_dha"]["ul_value"] is None


def test_zinc_copper_rule_has_its_trigger_present(catalogue: dict, accumulated: dict) -> None:
    """Tier 1 is the one rule here that reaches a clinical outcome, so it must be live."""
    rule = next(r for r in catalogue["interaction_rules"] if r["rule_id"] == "rule:zinc_copper")
    assert rule["evidence_tier"] == 1
    assert rule["endpoint"] == "clinical_outcome"
    assert accumulated[("zinc", "as_nutrient")] >= 40
    assert not [key for key in accumulated if key[0] == "copper"], "no copper anywhere in the stack"


def test_fat_soluble_without_fat_is_present_and_stays_informational(catalogue: dict) -> None:
    rule = next(r for r in catalogue["interaction_rules"] if r["rule_id"] == "rule:fat_soluble_no_fat")
    assert rule["evidence_tier"] == 3
    assert rule["severity"] == "info", "absorption of a dose is not a status claim"
    morning = [e for e in catalogue["demo_stack"]["entries"] if not e["with_fat"]]
    assert morning, "nothing is taken without fat, so the rule cannot fire"


def test_every_rule_declares_tier_and_endpoint(catalogue: dict) -> None:
    for rule in catalogue["interaction_rules"]:
        assert rule["evidence_tier"] in {1, 2, 3}, rule["rule_id"]
        assert rule["endpoint"], rule["rule_id"]
        if rule["evidence_tier"] == 3:
            assert rule["action"] == "informational_no_status_claim", rule["rule_id"]


def test_no_safety_language_anywhere(catalogue: dict) -> None:
    """Upper limits are population values, blind to medication and comorbidity."""
    blob = json.dumps(catalogue, ensure_ascii=False).lower()
    for word in (" is safe", "safe to take", "safe level", "безпечно"):
        assert word not in blob, f"{word!r} appears in the catalogue"


def test_required_codes_all_have_input(catalogue: dict) -> None:
    """T23's acceptance criterion, restated as an assertion."""
    expected = set(catalogue["demo_stack"]["expected_codes_in_one_run"])
    assert {"UL_EXCEEDED", "NUTRIENT_OVERLAP", "ABSORPTION_CONFLICT", "FAT_SOLUBLE_NO_FAT"} <= expected
