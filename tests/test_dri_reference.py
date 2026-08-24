"""Guards the scraped UL table against the failure modes that make it dangerous.

The point of these tests is not that the numbers are pretty. It is that the three
distinctions the whole supplement tool rests on survive a re-scrape:

* ``ND`` never becomes ``0`` — an absent limit must not turn into an impossible one;
* the scope of each limit stays attached to a quotable footnote rather than a guess;
* the basis a limit is expressed in stays separate from the basis a tracker would
  naturally sum in, which is where folate, vitamin A and niacin produce confident false
  violations if conflated.

If NASEM republishes and a footnote changes wording, these fail loudly. That is the
intended behaviour: the correct response is to read the new source, not to loosen a test.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "data" / "nih_dri_ul.json"

pytestmark = pytest.mark.skipif(
    not DATA.exists(),
    reason="run `uv run --group scrape python data/scrape_nasem_appj.py` first",
)


@pytest.fixture(scope="module")
def table() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def adult_male(table: dict) -> dict:
    """One row per nutrient for the life stage the demo persona falls into."""
    return {
        r["nutrient"]: r
        for r in table["rows"]
        if r["sex"] == "male" and r["age"]["label_normalized"] == "19-30 y"
    }


# (nutrient, ul_value, unit, scope, basis) — every field read from the primary source.
EXPECTED = [
    ("magnesium", 350.0, "mg", "PHARMACOLOGICAL_ONLY", "as_nutrient"),
    ("folate", 1000.0, "mcg", "SUPPLEMENT_AND_FORTIFIED", "folic_acid"),
    ("niacin", 35.0, "mg", "SUPPLEMENT_AND_FORTIFIED", "niacin"),
    ("vitamin_a", 3000.0, "mcg", "TOTAL", "preformed_retinol"),
    ("vitamin_d", 100.0, "mcg", "TOTAL", "as_nutrient"),
    ("zinc", 40.0, "mg", "TOTAL", "as_nutrient"),
    ("calcium", 2500.0, "mg", "TOTAL", "as_nutrient"),
    ("iron", 45.0, "mg", "TOTAL", "as_nutrient"),
    ("copper", 10000.0, "mcg", "TOTAL", "as_nutrient"),
    ("selenium", 400.0, "mcg", "TOTAL", "as_nutrient"),
]


@pytest.mark.parametrize("nutrient,value,unit,scope,basis", EXPECTED, ids=[e[0] for e in EXPECTED])
def test_scraped_limits_match_the_primary_source(
    adult_male: dict, nutrient: str, value: float, unit: str, scope: str, basis: str
) -> None:
    row = adult_male[nutrient]
    assert (row["ul_value"], row["ul_unit"], row["ul_scope"], row["basis"]) == (value, unit, scope, basis)


def test_magnesium_scope_is_backed_by_its_own_footnote(adult_male: dict) -> None:
    """The single most load-bearing quote in the dataset.

    Whole-diet magnesium alone approaches 350 mg, so scoring it against this limit flags
    a healthy diet. The defence answer to "where did 350 come from" is this string.
    """
    row = adult_male["magnesium"]
    assert "pharmacological agent only" in row["scope_evidence_verbatim"]
    assert "do not include intake from food and water" in row["scope_evidence_verbatim"]


def test_not_determinable_never_becomes_zero(table: dict) -> None:
    nd_rows = [r for r in table["rows"] if r["not_determinable"]]
    assert nd_rows, "no ND rows parsed at all — the parser is probably dropping them"
    assert all(r["ul_value"] is None for r in nd_rows)
    assert not [r for r in table["rows"] if r["ul_value"] == 0], "a UL of exactly 0 is never a real limit"


def test_space_separated_thousands_are_parsed(table: dict) -> None:
    """appJ_tab9 writes 3 000 with a space in exactly one row; 3.0 would pass unnoticed."""
    row = next(
        r
        for r in table["rows"]
        if r["nutrient"] == "calcium" and r["sex"] == "male" and r["age"]["label_normalized"] == "14-18 y"
    )
    assert row["ul_value"] == 3000.0


def test_age_bands_normalise_across_both_tables(table: dict) -> None:
    """The two tables punctuate 31-50 y differently; grouping must not split it."""
    raw = {r["age"]["label"] for r in table["rows"] if r["age"]["label_normalized"] == "31-50 y"}
    assert len(raw) > 1, "expected the source's inconsistent dashes to still be visible verbatim"
    assert len({r["age"]["label_normalized"] for r in table["rows"] if "31" in r["age"]["label"]}) == 1


def test_every_row_carries_three_provenance_fields(table: dict) -> None:
    for row in table["rows"]:
        assert row["footnote_verbatim"] is not None
        if row["ul_value"] is not None:
            assert row["report"], f"{row['nutrient']} has a value but no report"
            assert row["year"], f"{row['nutrient']} has a value but no year"


def test_exclusion_clause_is_present_and_quoted(table: dict) -> None:
    """Appended to every UL message, which is why warn-never-block is defensible."""
    clause = table["meta"]["exclusion_clause_verbatim"]
    assert "not meant to apply to individuals who are treated with the nutrient" in clause


def test_default_scope_is_justified_by_the_source(table: dict) -> None:
    evidence = table["meta"]["default_scope_evidence_verbatim"]
    assert "total intake from food, water, and supplements" in evidence


def test_unit_conversions_keep_the_two_vitamin_e_forms_apart(table: dict) -> None:
    """One IU of natural and one IU of synthetic are different masses, not one constant."""
    conversions = table["unit_conversions"]
    assert conversions["vitamin_e_natural"]["iu_to_mg"] == 0.67
    assert conversions["vitamin_e_synthetic"]["iu_to_mg"] == 0.45


def test_vitamin_a_conversion_keeps_the_sixfold_gap(table: dict) -> None:
    """Supplemental and dietary beta-carotene differ by 6x; collapsing them is the classic error."""
    va = table["unit_conversions"]["vitamin_a"]
    assert va["dietary_beta_carotene_mcg_per_rae"] / va["supplemental_beta_carotene_mcg_per_rae"] == 6.0


def test_folate_has_two_multipliers_not_one(table: dict) -> None:
    folate = table["unit_conversions"]["folate"]
    assert folate["folic_acid_with_food_dfe_multiplier"] == 1.7
    assert folate["folic_acid_fasting_dfe_multiplier"] == 2.0
