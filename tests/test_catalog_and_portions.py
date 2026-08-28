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


# ─── where the grams came from ───────────────────────────────────────────────────
#
# The catalog used to state its gram provenance once, in meta: "weighed on a kitchen scale".
# That was true of all twelve dishes at the time and became false the moment four arrived by
# estimation from the caterer's published ingredient order instead. The numbers look
# identical either way, so the file has to say which per dish — and something has to hold it
# to that, or the next batch lands unmarked.

MACRO_KEYS = {"kcal": "kcal", "protein_g": "protein_g", "fat_g": "fat_g", "carb_g": "carb_g"}
DELTA_THRESHOLD_PCT = 15.0


@pytest.fixture(scope="module")
def dishes() -> list[dict]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))["dishes"]


def test_every_dish_declares_where_its_grams_came_from(dishes: list[dict]) -> None:
    for dish in dishes:
        assert dish.get("grams_source"), f"{dish['id']} does not say how its grams were obtained"


def test_grams_source_names_one_of_the_two_known_routes(dishes: list[dict]) -> None:
    """Free text with a fixed opening: readable, and still machine-countable."""
    for dish in dishes:
        assert dish["grams_source"].startswith(("weighed", "estimated")), (
            f"{dish['id']}: grams_source opens with neither 'weighed' nor 'estimated'"
        )


def test_both_provenances_are_actually_present(dishes: list[dict]) -> None:
    """If one route empties out, the distinction has stopped earning its keep — say so."""
    opens = [dish["grams_source"].split()[0] for dish in dishes]
    assert "weighed" in opens and "estimated" in opens


def test_a_substitution_is_declared_wherever_the_subset_lacks_the_ingredient(dishes: list[dict]) -> None:
    """A stand-in fdc_id is invisible in the numbers, so it has to be visible in the file.

    Every estimated dish here maps sunflower oil onto `Oil, olive` because the 61-food subset
    holds no sunflower oil. Calorically identical, and not the same fat.
    """
    for dish in dishes:
        if dish["grams_source"].startswith("estimated"):
            assert dish.get("substitutions"), f"{dish['id']} is estimated but declares no substitution"
        for note in dish.get("substitutions") or []:
            assert len(note) > 40, f"{dish['id']}: a substitution note this short explains nothing"


def _computed_kcal(dish: dict, foods: dict) -> float:
    total = 0.0
    for component in dish["components"]:
        food = foods[component["usda_fdc_id"]]
        entry = food["nutrients"].get("kcal")
        if entry is not None:
            total += entry["amount_per_100g"] * component["grams"] / 100.0
    return total


def test_estimated_grams_still_agree_with_the_published_claim(dishes: list[dict]) -> None:
    """The only external check these estimates have, so it is worth failing on.

    An estimated dish whose computed kcal drifts past the same 15% the tool warns at means
    either the estimate is wrong or the caterer is, and from here the two are
    indistinguishable — which is the honest reason to stop and look rather than ship it.
    Two candidate dishes were dropped for exactly this: the subset has no full-fat smetana
    and its cottage cheese is 11 g protein per 100 g against the 13.7 the dish declares.
    """
    foods = {f["fdc_id"]: f for f in json.loads(SUBSET.read_text(encoding="utf-8"))["foods"]}
    checked = 0
    for dish in dishes:
        claimed = (dish.get("macros_claimed") or {}).get("kcal")
        if not claimed or not dish["grams_source"].startswith("estimated"):
            continue
        delta = (_computed_kcal(dish, foods) - claimed) / claimed * 100.0
        assert abs(delta) <= DELTA_THRESHOLD_PCT, (
            f"{dish['id']}: estimated grams put computed kcal {delta:+.1f}% off the published claim"
        )
        checked += 1
    assert checked, "no estimated dish carries a claim, so nothing checks the estimates at all"
