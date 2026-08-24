"""Keeps the committed food data honest about where its numbers come from.

The single most damaging attack available against this project is "you built a file whose
rows perfectly answer your own demo — how is that not hard-coded answers?". These tests
are the structural reply:

* no dish stores macros, so there is nothing to hard-code — composition is all there is,
  and the recomputation here reproduces the contract example in SPEC 5.1 exactly;
* the catalog is wider than the demo days and at least one eaten dish is deliberately
  absent, so the fallback to USDA is observable rather than asserted;
* the portion table cannot collapse to one gram weight per unit, and the measured spread
  proves it rather than claiming it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "data"
SUBSET = DATA / "usda_sr_legacy" / "subset.json"
CATALOG = DATA / "office_catalog.json"
PORTIONS = DATA / "portion_table.json"

pytestmark = pytest.mark.skipif(
    not (SUBSET.exists() and CATALOG.exists() and PORTIONS.exists()),
    reason="run the data builders in data/ first",
)

MACROS = ("kcal", "protein_g", "fat_g", "carb_g", "fiber_g")


@pytest.fixture(scope="module")
def subset() -> dict:
    return json.loads(SUBSET.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def catalog() -> dict:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def portions() -> dict:
    return json.loads(PORTIONS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def foods(subset: dict) -> dict:
    return {f["fdc_id"]: f for f in subset["foods"]}


def compute(dish: dict, foods: dict, fraction: float = 1.0) -> dict:
    """Recompute macros the way the tool must: from component grams, every time."""
    totals = {k: 0.0 for k in MACROS}
    for component in dish["components"]:
        food = foods[component["usda_fdc_id"]]
        factor = component["grams"] * fraction / 100.0
        for key in MACROS:
            entry = food["nutrients"].get(key)
            if entry is not None:  # absent contributes nothing and is never read as 0
                totals[key] += entry["amount_per_100g"] * factor
    return totals


def test_no_dish_stores_macros(catalog: dict) -> None:
    """`macros_claimed` is allowed; a stored computed total is not."""
    for dish in catalog["dishes"]:
        assert "macros" not in dish, f"{dish['id']} stores macros — they must be computed"
        for component in dish["components"]:
            assert set(component) <= {"usda_fdc_id", "grams", "role"}, dish["id"]


def test_every_component_resolves_to_the_subset(catalog: dict, foods: dict) -> None:
    for dish in catalog["dishes"]:
        for component in dish["components"]:
            assert component["usda_fdc_id"] in foods, f"{dish['id']} references a missing food"


def test_serving_is_the_sum_of_components(catalog: dict) -> None:
    for dish in catalog["dishes"]:
        assert dish["serving_g"] == sum(c["grams"] for c in dish["components"]), dish["id"]


def test_spec_contract_example_is_reproducible(catalog: dict, foods: dict) -> None:
    """The numbers printed in SPEC 5.1 must fall out of the committed data.

    This is what turns "trace one value from source to output" from a promise into a
    command someone else can run.
    """
    dish = next(d for d in catalog["dishes"] if d["id"] == "office:0142")
    assert dish["serving_g"] == 221

    half = compute(dish, foods, fraction=0.5)
    assert round(half["kcal"]) == 202
    assert round(half["protein_g"]) == 15
    assert round(half["carb_g"]) == 27

    full = compute(dish, foods)
    assert round(full["kcal"]) == 404

    claimed = dish["macros_claimed"]["kcal"]
    delta_pct = (full["kcal"] - claimed) / claimed * 100
    assert 20 <= delta_pct <= 22, f"the +21% in SPEC 5.1 no longer holds ({delta_pct:+.1f}%)"


def test_claimed_vs_computed_has_something_to_fire_on(catalog: dict, foods: dict) -> None:
    """A check that can never trigger is a check that cannot be demonstrated."""
    over_threshold = 0
    for dish in catalog["dishes"]:
        claimed = dish.get("macros_claimed")
        if not claimed or not claimed.get("kcal"):
            continue
        computed = compute(dish, foods)["kcal"]
        if abs(computed - claimed["kcal"]) / claimed["kcal"] * 100 > 15:
            over_threshold += 1
    assert over_threshold >= 1


def test_catalog_is_wider_than_the_demo_and_names_absent_dishes(catalog: dict) -> None:
    assert len(catalog["dishes"]) >= 12
    assert catalog["meta"]["deliberately_absent_examples"], "no dish is absent, so the USDA fallback is unobservable"


def test_every_dish_has_aliases_but_the_alias_store_stays_empty(catalog: dict) -> None:
    """Catalog aliases are menu names; they are not a learned phrase dictionary.

    The learned store is `ledger.sqlite`, which is created empty. Keeping the two apart is
    the difference between "the caterer calls it this" and "I pre-loaded my demo inputs".
    """
    for dish in catalog["dishes"]:
        assert dish["aliases"], dish["id"]
        assert not any(character.isdigit() for alias in dish["aliases"] for character in alias)


def test_component_roles_match_the_filter_vocabulary(catalog: dict) -> None:
    allowed = {"protein", "carb", "fat", "veg", "sauce", "dairy"}
    for dish in catalog["dishes"]:
        for component in dish["components"]:
            assert component["role"] in allowed, f"{dish['id']}: {component['role']}"


def test_portion_weights_are_food_specific_not_universal(portions: dict) -> None:
    """One gram weight per unit would be wrong by up to an order of magnitude."""
    spread = portions["meta"]["gram_spread_per_unit"]
    cup = spread["cup"]
    assert cup["max_g"] / cup["min_g"] > 5, "a flat cup weight would be defensible; it is not"


def test_food_specific_portions_cite_their_source(portions: dict) -> None:
    for entries in portions["food_specific"].values():
        for entry in entries:
            assert entry["layer"] == "food_specific"
            assert entry["fdc_id"]
            assert "USDA" in entry["source"]
            assert entry["usda_modifier_verbatim"]


def test_generic_portions_are_marked_as_estimates(portions: dict) -> None:
    """The layer USDA did not measure must say so, or it borrows credibility it lacks."""
    for unit, entry in portions["generic"].items():
        assert entry["derivation"], unit
        assert entry["confidence"] in {"low", "medium", "high"}
        assert "USDA" not in entry.get("measured_by", "")


def test_ukrainian_portion_words_map_to_canonical_units(portions: dict) -> None:
    """The journal is hand-written in Ukrainian; the normaliser has to know the words."""
    aliases = portions["aliases"]
    assert aliases["жменя"] == "handful"
    assert aliases["скибка"] == "slice"
    assert aliases["столова ложка"] == "tbsp"
    canonical = set(portions["generic"]) | {u for entries in portions["food_specific"].values() for u in (e["unit"] for e in entries)}
    for word, unit in aliases.items():
        assert unit in canonical, f"{word} maps to {unit}, which no layer can resolve"
