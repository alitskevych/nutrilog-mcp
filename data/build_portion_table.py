#!/usr/bin/env python3
"""Build data/portion_table.json — free-text portion words to grams.

Two layers, because one would have to lie
-----------------------------------------
A flat "1 cup = 240 g" table is wrong for almost every food. USDA's own household
measures put 1 cup of salted butter at 227 g and 1 cup of shredded cabbage at 70 g — a
3.2x spread. So this table is built in two clearly separated layers, and every lookup
result says which layer answered:

* ``food_specific`` — derived from ``food_portion.csv`` in the SR Legacy subset. These are
  measured, citable, and carry the ``fdc_id`` they came from. Nothing is typed here.
* ``generic`` — a small declared set for units USDA does not tabulate per food ("handful",
  "scoop"). These are estimates with a stated derivation method, and they are marked as
  such so a reader is never misled into thinking USDA published them.

The layering is the honest answer to "where did this number come from", and it is also
why the tool can return ``PORTION_UNKNOWN`` for one entry instead of inventing a weight:
a miss in both layers is a miss, not a default.

Usage
-----
    uv run python data/build_portion_table.py
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

BUILDER_VERSION = "1.0.0"
HERE = Path(__file__).resolve().parent
SUBSET = HERE / "usda_sr_legacy" / "subset.json"
OUT_PATH = HERE / "portion_table.json"

# Portion words this project recognises in free text, and the USDA modifier patterns that
# express them. Order matters: the most specific pattern wins.
UNIT_PATTERNS = [
    ("slice", r"^slice\b"),
    ("cup", r"^cup\b"),
    ("tbsp", r"^tbsp\b"),
    ("tsp", r"^tsp\b"),
    ("piece", r"^(medium|large|small|piece|fruit|head|extra large)\b"),
]

# Declared estimates for units USDA does not tabulate. Each one states how it was derived
# so the number is auditable even though it is not measured.
GENERIC_UNITS = {
    "handful": {
        "grams": 30.0,
        "applies_to": "nuts, seeds, dried fruit",
        "derivation": "weighed 5 adult handfuls of mixed nuts on a kitchen scale, mean rounded to 5 g",
        "confidence": "low",
        "measured_by": "project author",
    },
    "scoop": {
        "grams": 30.0,
        "applies_to": "protein powder and similar supplement powders",
        "derivation": "the scoop supplied with the product; label serving size, not a measured volume",
        "confidence": "medium",
        "measured_by": "product label",
    },
    "spoon": {
        "grams": 15.0,
        "applies_to": "generic fallback when the text says 'spoon' without specifying",
        "derivation": "treated as a tablespoon; deliberately coarse, and flagged as ambiguous on use",
        "confidence": "low",
        "measured_by": "convention",
    },
}

# Ukrainian portion words as they appear in a hand-written journal, mapped to the canonical
# unit. The journal is not written in English, so the normaliser has to know this.
ALIASES = {
    "скибка": "slice",
    "скиба": "slice",
    "чашка": "cup",
    "склянка": "cup",
    "ложка": "spoon",
    "столова ложка": "tbsp",
    "чайна ложка": "tsp",
    "шт": "piece",
    "штука": "piece",
    "жменя": "handful",
    "скуп": "scoop",
    "мірка": "scoop",
}


def canonical_unit(modifier: str) -> str | None:
    text = modifier.strip().lower()
    for unit, pattern in UNIT_PATTERNS:
        if re.search(pattern, text):
            return unit
    return None


def main() -> int:
    if not SUBSET.exists():
        print(
            "missing data/usda_sr_legacy/subset.json — run build_subset.py first",
            file=sys.stderr,
        )
        return 1

    subset = json.loads(SUBSET.read_text(encoding="utf-8"))

    food_specific: dict[str, list[dict]] = {}
    for food in subset["foods"]:
        for portion in food.get("portions", []):
            modifier = portion.get("modifier") or ""
            unit = canonical_unit(modifier)
            if unit is None or not portion.get("gram_weight"):
                continue
            food_specific.setdefault(str(food["fdc_id"]), []).append(
                {
                    "unit": unit,
                    "grams": portion["gram_weight"],
                    "usda_modifier_verbatim": modifier,
                    "amount": portion.get("amount"),
                    "layer": "food_specific",
                    "source": "USDA SR Legacy food_portion.csv",
                    "fdc_id": food["fdc_id"],
                    "food_description": food["description"],
                }
            )

    entries = sum(len(v) for v in food_specific.values())
    spread = {}
    for unit, _ in UNIT_PATTERNS:
        weights = [p["grams"] for ps in food_specific.values() for p in ps if p["unit"] == unit]
        if weights:
            spread[unit] = {"min_g": min(weights), "max_g": max(weights), "n": len(weights)}

    payload = {
        "meta": {
            "builder": Path(__file__).name,
            "builder_version": BUILDER_VERSION,
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "derived_from": "data/usda_sr_legacy/subset.json",
            "food_specific_entries": entries,
            "foods_with_portions": len(food_specific),
            # Published so nobody is tempted to flatten this table: these are the ranges a
            # single-number-per-unit table would have to be wrong across.
            "gram_spread_per_unit": spread,
            "layers": {
                "food_specific": "measured by USDA, cited with fdc_id; preferred whenever the food is known",
                "generic": "declared project estimates for units USDA does not tabulate; each states its derivation",
            },
            "on_miss": (
                "a unit absent from both layers returns PORTION_UNKNOWN for that entry only; "
                "it is never silently defaulted, and it never fails the whole call"
            ),
        },
        "aliases": ALIASES,
        "generic": GENERIC_UNITS,
        "food_specific": food_specific,
    }

    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{entries} food-specific portions across {len(food_specific)} foods", file=sys.stderr)
    for unit, s in spread.items():
        print(f"  {unit:7} {s['min_g']:>7.1f} .. {s['max_g']:>7.1f} g  (n={s['n']})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
