#!/usr/bin/env python3
"""Build a committable subset of USDA SR Legacy from the official bulk download.

Why a subset and not the whole thing
------------------------------------
The bulk zip is ~5.8 MiB but expands to ~40 MiB, of which ``food_nutrient.csv`` alone is
36 MiB and 644k rows. Committing that would bury the repository in data nobody reads,
while committing nothing would make the demo unreproducible. So: the zip is fetched from
USDA, a declared seed list selects the foods this project actually composes dishes from,
and the result is a small JSON keyed by ``fdc_id``. Re-running this script regenerates
the subset from scratch, which is the property that makes the derived file trustworthy.

Why SR Legacy specifically
--------------------------
Foundation Foods has only 394 products and USDA says plainly that not every nutrient is
present for every food, so a micronutrient matrix built on it is mostly holes. SR Legacy
is dense enough to compose real meals, at the cost of being frozen in April 2018 — a
limitation that belongs in the write-up rather than being hidden. No API key is involved
anywhere: the bulk download is public domain and unauthenticated.

The basis separation is USDA's, not ours
----------------------------------------
The one design decision this file exists to support: for folate, vitamin A and niacin the
upper limit is expressed in a different basis than a tracker naturally sums in. SR Legacy
already models those separately, so the subset keeps them separate too rather than
collapsing them into a single number that could not be compared to a limit:

* retinol (1105) apart from RAE (1106) apart from the provitamin carotenoids (1107/1108);
* food folate (1187) apart from total folate (1177) apart from DFE (1190);
* niacin (1167) apart from niacin equivalents (1169).

Absent is not zero
------------------
A nutrient missing for a food is omitted from that food's map, never written as ``0``.
Collapsing "not analysed" into "zero" is the quietest possible error in a nutrient table:
it turns an unknown into a confident claim, and it silently deflates every total computed
from that row.

Usage
-----
    uv run --group scrape python data/usda_sr_legacy/build_subset.py
    uv run --group scrape python data/usda_sr_legacy/build_subset.py --refetch
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx

BUILDER_VERSION = "1.0.0"
SOURCE_URL = "https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip"
DATASET_LABEL = "USDA FoodData Central, SR Legacy (April 2018 release)"
USER_AGENT = "nutrilog-mcp/0.1 (KSE AI Agentic School coursework)"

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache"
OUT_PATH = HERE / "subset.json"
NOTICE_PATH = HERE / "NOTICE"

# USDA nutrient_id -> the identifier and basis this project accumulates it in.
# Each entry that differs from the obvious name is the reason this mapping is explicit.
NUTRIENTS = {
    1008: ("kcal", "kcal", None),
    1003: ("protein_g", "g", None),
    1004: ("fat_g", "g", None),
    1005: ("carb_g", "g", None),
    1079: ("fiber_g", "g", None),
    # minerals — limits for these are TOTAL scope, so a single accumulator is correct
    1087: ("calcium_mg", "mg", "calcium"),
    1089: ("iron_mg", "mg", "iron"),
    1090: ("magnesium_mg", "mg", "magnesium"),
    1092: ("potassium_mg", "mg", "potassium"),
    1093: ("sodium_mg", "mg", "sodium"),
    1095: ("zinc_mg", "mg", "zinc"),
    1098: ("copper_mg", "mg", "copper"),
    1103: ("selenium_ug", "mcg", "selenium"),
    # vitamin A — three separate accumulators, because the UL excludes carotenoids
    1105: ("preformed_retinol_ug", "mcg", "preformed_retinol"),
    1106: ("rae_ug", "mcg", "rae"),
    1107: ("beta_carotene_ug", "mcg", "carotenoid"),
    1108: ("alpha_carotene_ug", "mcg", "carotenoid"),
    # folate — three separate accumulators, because the UL is written in folic acid
    1177: ("folate_total_ug", "mcg", "total"),
    1187: ("food_folate_ug", "mcg", "food_folate"),
    1190: ("dfe_ug", "mcg", "dfe"),
    # niacin — two, because the UL excludes niacin from tryptophan
    1167: ("niacin_mg", "mg", "niacin"),
    1169: ("ne_mg", "mg", "ne"),
    # the rest
    1109: ("vitamin_e_mg", "mg", "vitamin_e"),
    1114: ("vitamin_d_ug", "mcg", "vitamin_d"),
    1162: ("vitamin_c_mg", "mg", "vitamin_c"),
}

# Declared seed list. This is the documented selection method: whole-food components that
# the office catalog composes dishes from, plus the pantry staples the planner draws on.
# Terms are matched case-insensitively against the start of SR Legacy descriptions, which
# are written "Ingredient, qualifier, qualifier" — anchoring keeps "Cheese, cheddar" in
# and "Soup, cheese, canned" out.
SEED_TERMS = [
    # protein
    "chicken, broilers or fryers, breast, meat and skin, raw",
    "beef, round, top round, steak, separable lean only, trimmed to 1/8\" fat, choice, raw",
    "pork, fresh, loin, center loin (chops), boneless, separable lean only, raw",
    "fish, pollock, alaska, raw",
    "fish, cod, atlantic, raw",
    "fish, salmon, atlantic, farmed, raw",
    "egg, whole, raw, fresh",
    "lentils, raw",
    "beans, black, mature seeds, raw",
    "chickpeas (garbanzo beans, bengal gram), mature seeds, raw",
    # dairy
    "cheese, cheddar",
    "yogurt, greek, plain, nonfat",
    "cheese, cottage, lowfat, 2% milkfat",
    "milk, reduced fat, fluid, 2% milkfat",
    "sour cream, reduced fat",
    "butter, salted",
    # grains and starch
    "pasta, dry, enriched",
    "rice, white, long-grain, regular, raw, unenriched",
    "buckwheat groats, roasted, dry",
    "oats",
    "potatoes, raw, skin",
    "bread, whole-wheat, commercially prepared",
    # vegetables
    "carrots, raw",
    "cabbage, raw",
    "beets, raw",
    "onions, raw",
    "tomatoes, red, ripe, raw, year round average",
    "cucumber, with peel, raw",
    "peppers, sweet, red, raw",
    "spinach, raw",
    "broccoli, raw",
    "cauliflower, raw",
    "squash, summer, all varieties, raw",
    "mushrooms, white, raw",
    "garlic, raw",
    # fats, nuts, fruit
    "oil, olive, salad or cooking",
    "avocados, raw, all commercial varieties",
    "nuts, walnuts, english",
    "nuts, almonds",
    "nuts, cashew nuts, raw",
    "seeds, pumpkin and squash seed kernels, dried",
    "bananas, raw",
    "apples, raw, with skin",
    "honey",
]


def fetch_zip(*, refetch: bool) -> bytes:
    """Return the bulk zip, cached locally so re-runs do not re-hit USDA."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / "sr_legacy.zip"
    if cached.exists() and not refetch:
        return cached.read_bytes()
    response = httpx.get(SOURCE_URL, headers={"User-Agent": USER_AGENT}, timeout=180.0, follow_redirects=True)
    response.raise_for_status()
    cached.write_bytes(response.content)
    return response.content


def _is_boundary(rest: str) -> bool:
    """True when `rest` continues a description rather than starting a different food."""
    stripped = rest.lstrip()
    return stripped == "" or stripped[0] in ",(["


def _reader(zf: zipfile.ZipFile, name: str):
    match = next(n for n in zf.namelist() if n.endswith(f"/{name}"))
    return csv.DictReader(io.TextIOWrapper(zf.open(match), encoding="utf-8-sig"))


def build(*, refetch: bool) -> dict:
    payload_bytes = fetch_zip(refetch=refetch)
    zf = zipfile.ZipFile(io.BytesIO(payload_bytes))

    seeds = [t.lower() for t in SEED_TERMS]
    selected: dict[str, dict] = {}
    unmatched = set(seeds)

    for row in _reader(zf, "food.csv"):
        description = row["description"].strip()
        low = description.lower()
        for seed in seeds:
            # Anchored AND boundary-checked. Anchoring alone is not enough: the seed
            # "honey" prefix-matches "Honey roll sausage, beef", which is a different food
            # entirely. SR Legacy descriptions read "Ingredient, qualifier, qualifier", so a
            # legitimate continuation starts with a comma or a parenthetical — never with
            # another word.
            if low.startswith(seed) and _is_boundary(low[len(seed) :]):
                fdc_id = row["fdc_id"]
                # Keep the shortest matching description: SR Legacy lists the plain
                # ingredient before its many prepared variants, and the plain one is what
                # a recipe component means.
                existing = selected.get(fdc_id)
                if existing is None:
                    selected[fdc_id] = {
                        "fdc_id": int(fdc_id),
                        "description": description,
                        "matched_seed": seed,
                        "nutrients": {},
                    }
                unmatched.discard(seed)
                break

    # One pass over the 644k-row nutrient table; anything not selected is skipped.
    wanted_ids = set(NUTRIENTS)
    for row in _reader(zf, "food_nutrient.csv"):
        food = selected.get(row["fdc_id"])
        if food is None:
            continue
        try:
            nutrient_id = int(row["nutrient_id"])
        except ValueError:
            continue
        if nutrient_id not in wanted_ids:
            continue
        raw = row["amount"].strip()
        if raw == "":
            continue  # absent, and absent is not zero
        key, unit, basis = NUTRIENTS[nutrient_id]
        food["nutrients"][key] = {
            "amount_per_100g": float(raw),
            "unit": unit,
            "basis": basis,
            "usda_nutrient_id": nutrient_id,
        }

    # Household measures, so the portion table can cite USDA where USDA has an opinion.
    units = {r["id"]: r["name"] for r in _reader(zf, "measure_unit.csv")}
    for row in _reader(zf, "food_portion.csv"):
        food = selected.get(row["fdc_id"])
        if food is None or not row["gram_weight"].strip():
            continue
        food.setdefault("portions", []).append(
            {
                "amount": float(row["amount"]) if row["amount"].strip() else None,
                "unit": units.get(row["measure_unit_id"], row["measure_unit_id"]),
                "modifier": row["modifier"].strip() or None,
                "gram_weight": float(row["gram_weight"]),
            }
        )

    foods = sorted(selected.values(), key=lambda f: f["description"])

    # Several seeds legitimately match a family of variants (almonds raw / blanched /
    # roasted, four cheddars, five 2% milks). Those stay in: they are real rows, and they
    # are what makes AMBIGUOUS_MULTI_MATCH demonstrable on real data instead of a
    # contrived fixture. Counted here so the expansion is visible rather than silent.
    variants: dict[str, int] = {}
    for food in foods:
        variants[food["matched_seed"]] = variants.get(food["matched_seed"], 0) + 1
    coverage = {}
    for key, _, _ in NUTRIENTS.values():
        present = sum(1 for f in foods if key in f["nutrients"])
        coverage[key] = round(present / len(foods), 3) if foods else 0.0

    return {
        "meta": {
            "builder": Path(__file__).name,
            "builder_version": BUILDER_VERSION,
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source_url": SOURCE_URL,
            "dataset": DATASET_LABEL,
            "licence": "public domain (US Government work)",
            "data_frozen": "2018-04",
            "selection_method": (
                "anchored case-insensitive prefix match of a declared seed list against "
                "SR Legacy food descriptions; see SEED_TERMS in this script"
            ),
            "seed_terms": SEED_TERMS,
            "seed_terms_unmatched": sorted(unmatched),
            "seeds_matching_multiple_foods": {k: v for k, v in sorted(variants.items()) if v > 1},
            "food_count": len(foods),
            "absent_is_not_zero": (
                "a nutrient missing for a food is omitted from that food's map and must "
                "never be read as 0"
            ),
            "nutrient_coverage": coverage,
        },
        "foods": foods,
    }


def write_notice(payload: dict) -> None:
    NOTICE_PATH.write_text(
        f"""{DATASET_LABEL}
{SOURCE_URL}

Licence
-------
Public domain. Works produced by the U.S. Department of Agriculture are not subject to
copyright protection in the United States. No API key is used or required: this subset is
built from the unauthenticated bulk download.

Suggested citation
------------------
U.S. Department of Agriculture, Agricultural Research Service. FoodData Central, SR
Legacy (April 2018). fdc.nal.usda.gov

What is in this directory
-------------------------
`subset.json` is a derived subset, not the source dataset. It contains {payload['meta']['food_count']}
foods selected by the seed list documented in `build_subset.py`, each carrying only the
nutrients this project accumulates. Regenerate it with:

    uv run --group scrape python data/usda_sr_legacy/build_subset.py

Known limitation, stated rather than hidden
-------------------------------------------
SR Legacy data is frozen at the April 2018 release. It was chosen over Foundation Foods
because Foundation covers only 394 products with substantial nutrient gaps, which is too
sparse to compose real meals from. FNDDS would give a denser matrix at the cost of some
values being calculated or imputed rather than measured.

Do not merge this data with Open Food Facts
-------------------------------------------
Open Food Facts is ODbL, which is share-alike: a combined database would inherit that
obligation on a half that never had it. OFF data lives in `data/off/` under its own
LICENSE and is never joined into the same table as this one.
""",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refetch", action="store_true", help="re-download the bulk zip")
    args = parser.parse_args()

    payload = build(refetch=args.refetch)
    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_notice(payload)

    meta = payload["meta"]
    print(f"foods: {meta['food_count']}  ({OUT_PATH.stat().st_size / 1024:.0f} KiB)", file=sys.stderr)
    if meta["seed_terms_unmatched"]:
        print(f"unmatched seeds ({len(meta['seed_terms_unmatched'])}):", file=sys.stderr)
        for seed in meta["seed_terms_unmatched"]:
            print(f"  - {seed}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
