#!/usr/bin/env python3
"""Check data/office_catalog.json against the USDA subset, and report claimed vs computed.

Two jobs, both about keeping the catalog honest:

1. **Referential integrity.** Every component must name an ``fdc_id`` that actually exists
   in ``data/usda_sr_legacy/subset.json``, and ``serving_g`` must equal the sum of its
   component grams. A catalog that references a food the subset does not carry would fail
   at call time, in the middle of a demo, for a reason that looks like a tool bug.

2. **Showing what CLAIMED_VS_COMPUTED_DELTA will see.** Macros are never stored, so this
   script recomputes them from component grams exactly the way the tool will, and prints
   the delta against the caterer's published line. That delta is data, not a defect: it is
   the sole input to one warning, and seeing it here is how we know the warning has
   something real to fire on.

Usage
-----
    uv run python data/validate_catalog.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUBSET = HERE / "usda_sr_legacy" / "subset.json"
CATALOG = HERE / "office_catalog.json"

MACRO_KEYS = {"kcal": "kcal", "protein_g": "protein_g", "fat_g": "fat_g", "carb_g": "carb_g"}
DELTA_THRESHOLD_PCT = 15.0


def main() -> int:
    subset = json.loads(SUBSET.read_text(encoding="utf-8"))
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    foods = {f["fdc_id"]: f for f in subset["foods"]}

    problems: list[str] = []
    rows: list[tuple] = []

    for dish in catalog["dishes"]:
        computed = {k: 0.0 for k in MACRO_KEYS}
        for component in dish["components"]:
            food = foods.get(component["usda_fdc_id"])
            if food is None:
                problems.append(f"{dish['id']}: fdc_id {component['usda_fdc_id']} not in the subset")
                continue
            factor = component["grams"] / 100.0
            for key, nutrient_key in MACRO_KEYS.items():
                entry = food["nutrients"].get(nutrient_key)
                # Absent stays absent: a missing macro is not silently treated as zero,
                # it just does not contribute, and coverage reflects that.
                if entry is not None:
                    computed[key] += entry["amount_per_100g"] * factor

        declared = sum(c["grams"] for c in dish["components"])
        if dish["serving_g"] != declared:
            problems.append(f"{dish['id']}: serving_g {dish['serving_g']} != sum of components {declared}")

        # Provenance is per dish, not per file. It used to be stated once in meta — "weighed on a
        # kitchen scale" — which quietly became false as soon as a dish arrived by estimation
        # instead. A reader cannot tell the two apart from the numbers, so the file has to say.
        if not dish.get("grams_source"):
            problems.append(f"{dish['id']}: no grams_source — how were these grams obtained?")

        claimed = dish.get("macros_claimed")
        delta = None
        if claimed and claimed.get("kcal"):
            delta = (computed["kcal"] - claimed["kcal"]) / claimed["kcal"] * 100.0
        rows.append((dish["id"], dish["name"], dish["serving_g"], computed, claimed, delta))

    print(f"{'id':14} {'serving':>8} {'kcal calc':>10} {'kcal claim':>11} {'delta':>8}  dish")
    fires = 0
    for dish_id, name, serving, computed, claimed, delta in rows:
        claim_text = str(int(claimed["kcal"])) if claimed and claimed.get("kcal") else "—"
        delta_text = f"{delta:+.1f}%" if delta is not None else "—"
        flag = ""
        if delta is not None and abs(delta) > DELTA_THRESHOLD_PCT:
            flag = "  <- CLAIMED_VS_COMPUTED_DELTA"
            fires += 1
        print(f"{dish_id:14} {serving:>8.0f} {computed['kcal']:>10.0f} {claim_text:>11} {delta_text:>8}  {name}{flag}")

    print()
    print(f"dishes: {len(rows)}  with a published claim: {sum(1 for r in rows if r[4])}  "
          f"exceeding the {DELTA_THRESHOLD_PCT:.0f}% threshold: {fires}")

    # Matched on the opening word, not a substring: "not weighed" contains "weighed", and the
    # first version of this line duly reported all sixteen dishes as weighed.
    weighed = sum(1 for d in catalog["dishes"] if (d.get("grams_source") or "").startswith("weighed"))
    estimated = sum(1 for d in catalog["dishes"] if (d.get("grams_source") or "").startswith("estimated"))
    if weighed + estimated != len(catalog["dishes"]):
        problems.append(
            f"grams_source on {len(catalog['dishes']) - weighed - estimated} dish(es) opens with neither "
            "'weighed' nor 'estimated' — the two provenances this catalog knows about"
        )
    substituted = sum(1 for d in catalog["dishes"] if d.get("substitutions"))
    print(f"grams weighed: {weighed}  estimated: {estimated}  "
          f"dishes carrying a declared substitution: {substituted}")

    if fires == 0:
        problems.append(
            "no dish exceeds the delta threshold — CLAIMED_VS_COMPUTED_DELTA would never "
            "fire on this catalog, so that warning cannot be demonstrated"
        )

    if problems:
        print("\nPROBLEMS:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print("catalog is internally consistent and every component resolves")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
