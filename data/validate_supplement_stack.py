#!/usr/bin/env python3
"""Prove which violation codes the demo stack fires, against the scraped limits.

T23 asks for a stack that triggers four specific codes in one run. "Designed it that way"
is not evidence, so this script decomposes the stack the same way the tool will —
products to nutrients, IU to mass, per basis — and reports which codes have something to
fire on. It fails if any required code has nothing.

It is deliberately a separate, dumb re-implementation rather than an import of the tool:
it can disagree with the tool, and if it ever does, one of them is wrong. Its only job is
to answer "does the demo data actually exercise the design".

Usage
-----
    uv run python data/validate_supplement_stack.py
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUPPLEMENTS = HERE / "supplements.json"
DRI = HERE / "nih_dri_ul.json"

PROFILE = {"sex": "male", "age_band": "19-30 y"}

# The IU conversions, kept here so a wrong one shows up as a wrong number rather than as
# an import that silently agrees with itself.
IU_TO_MASS = {
    ("vitamin_d", None): (0.025, "mcg"),
    ("vitamin_e", "natural"): (0.67, "mg"),
    ("vitamin_e", "synthetic"): (0.45, "mg"),
}

REQUIRED_CODES = ["UL_EXCEEDED", "NUTRIENT_OVERLAP", "ABSORPTION_CONFLICT", "FAT_SOLUBLE_NO_FAT"]
FAT_SOLUBLE = {"vitamin_a", "vitamin_d", "vitamin_e", "vitamin_k"}


def load_limits() -> dict:
    dri = json.loads(DRI.read_text(encoding="utf-8"))
    return {
        row["nutrient"]: row
        for row in dri["rows"]
        if row["sex"] == PROFILE["sex"] and row["age"]["label_normalized"] == PROFILE["age_band"]
    }


def to_mass(row: dict) -> tuple[float, str] | None:
    """Normalise one composition row to a mass, or None when it cannot be converted."""
    unit = row["unit"]
    if unit != "iu":
        return row["amount"], unit
    key = (row["nutrient"], row.get("form"))
    factor = IU_TO_MASS.get(key) or IU_TO_MASS.get((row["nutrient"], None))
    if factor is None:
        return None  # UNIT_UNCONVERTIBLE — a missing vitamin E form lands here
    multiplier, target = factor
    return row["amount"] * multiplier, target


def main() -> int:
    catalogue = json.loads(SUPPLEMENTS.read_text(encoding="utf-8"))
    limits = load_limits()
    products = {p["product_id"]: p for p in catalogue["products"]}
    stack = catalogue["demo_stack"]["entries"]

    # nutrient+basis -> total, and which products contributed
    accumulators: dict[tuple[str, str], float] = defaultdict(float)
    units: dict[tuple[str, str], str] = {}
    contributors: dict[str, set[str]] = defaultdict(set)
    slots: dict[str, list[str]] = defaultdict(list)
    unconvertible: list[str] = []

    for entry in stack:
        product = products[entry["product_id"]]
        multiplier = entry["dose"] / product["serving_size"]
        slots[entry["time_hhmm"]].append(entry["product_id"])

        for row in product["label_composition"]:
            converted = to_mass(row)
            if converted is None:
                unconvertible.append(f"{product['product_id']}:{row['nutrient']}")
                continue
            amount, unit = converted
            basis = row.get("basis") or row["nutrient"]
            key = (row["nutrient"], basis)
            accumulators[key] += amount * multiplier
            units[key] = unit
            contributors[row["nutrient"]].add(product["product_id"])

    findings: dict[str, list[str]] = defaultdict(list)

    # --- UL_EXCEEDED / scope_blocked / no_reference -------------------------------------
    # scope decides which pool may be compared. Everything in this stack is the
    # supplemental pool, so a TOTAL-scope limit has nothing comparable without food.
    COMPARABLE_AGAINST_SUPPLEMENTAL = {"PHARMACOLOGICAL_ONLY", "SUPPLEMENT_AND_FORTIFIED"}

    for (nutrient, basis), amount in sorted(accumulators.items()):
        limit = limits.get(nutrient)
        unit = units[(nutrient, basis)]
        if limit is None or limit["ul_value"] is None:
            findings["no_reference"].append(f"{nutrient} — no UL exists in the DRIs")
            continue
        if basis != limit["basis"]:
            # Different unit systems are not comparable — the whole point of carrying a
            # basis. Derived totals (dfe, rae, ne) land here and are reported, never scored.
            findings["not_compared_wrong_basis"].append(
                f"{nutrient} {amount:g} {unit} is in basis {basis!r}; the limit is written "
                f"in {limit['basis']!r}"
            )
            continue
        if limit["ul_scope"] not in COMPARABLE_AGAINST_SUPPLEMENTAL:
            findings["scope_blocked"].append(
                f"{nutrient} — limit {limit['ul_value']:g} {limit['ul_unit']} is {limit['ul_scope']} scope, "
                f"supplements alone contribute {amount:g} {unit}, food contribution not supplied"
            )
            continue
        if amount > limit["ul_value"]:
            findings["UL_EXCEEDED"].append(
                f"{nutrient} {amount:g} {unit} > {limit['ul_value']:g} {limit['ul_unit']} "
                f"({limit['ul_scope']}, basis {limit['basis']})"
            )
        else:
            headroom = (limit["ul_value"] - amount) / limit["ul_value"] * 100
            findings["within_limits"].append(
                f"{nutrient} {amount:g} {unit} of {limit['ul_value']:g} — {headroom:.0f}% headroom"
            )

    # --- NUTRIENT_OVERLAP ---------------------------------------------------------------
    for nutrient, sources in sorted(contributors.items()):
        if len(sources) > 1:
            findings["NUTRIENT_OVERLAP"].append(f"{nutrient} from {len(sources)} products: {sorted(sources)}")

    # --- interaction rules --------------------------------------------------------------
    zinc = accumulators.get(("zinc", "as_nutrient"), 0.0)
    copper = sum(v for (n, _), v in accumulators.items() if n == "copper")
    if zinc >= 40 and copper == 0:
        findings["ABSORPTION_CONFLICT"].append(
            f"zinc {zinc:g} mg with zero copper in the stack (tier 1, clinical_outcome)"
        )

    for slot, product_ids in sorted(slots.items()):
        present = {n for pid in product_ids for n in (r["nutrient"] for r in products[pid]["label_composition"])}
        iron_mg = sum(
            r["amount"]
            for pid in product_ids
            for r in products[pid]["label_composition"]
            if r["nutrient"] == "iron"
        )
        therapeutic = iron_mg >= 20
        if {"calcium", "iron"} <= present and therapeutic:
            findings["ABSORPTION_CONFLICT"].append(
                f"calcium and therapeutic iron ({iron_mg:g} mg) both at {slot} (tier 2, absorption)"
            )
            findings["TIMING_CONFLICT"].append(f"calcium and iron share the {slot} slot")
        if {"vitamin_c", "iron"} <= present:
            findings["ABSORPTION_SYNERGY"].append(f"vitamin C and iron both at {slot} (tier 3, informational)")

    for entry in stack:
        if entry["with_fat"]:
            continue
        product = products[entry["product_id"]]
        fat_soluble = sorted({r["nutrient"] for r in product["label_composition"] if r["nutrient"] in FAT_SOLUBLE})
        if fat_soluble:
            findings["FAT_SOLUBLE_NO_FAT"].append(
                f"{entry['product_id']} at {entry['time_hhmm']} without fat: {', '.join(fat_soluble)}"
            )

    # --- report -------------------------------------------------------------------------
    order = REQUIRED_CODES + [
        "ABSORPTION_SYNERGY", "TIMING_CONFLICT", "within_limits",
        "no_reference", "scope_blocked", "not_compared_wrong_basis",
    ]
    for code in order:
        entries = findings.get(code, [])
        marker = "REQUIRED" if code in REQUIRED_CODES else "        "
        print(f"\n{marker}  {code}  ({len(entries)})")
        for line in entries:
            print(f"    - {line}")

    if unconvertible:
        print(f"\n          UNIT_UNCONVERTIBLE ({len(unconvertible)})")
        for line in unconvertible:
            print(f"    - {line}")

    # The folate trap, spelled out: same intake, two bases, opposite verdicts.
    folic = accumulators.get(("folate", "folic_acid"), 0.0)
    if folic:
        folate_limit = limits["folate"]["ul_value"]
        dfe = folic * 1.7
        print(
            f"\n          the basis trap: folic acid {folic:g} mcg is "
            f"{(folate_limit - folic) / folate_limit * 100:.0f}% under the {folate_limit:g} mcg limit, "
            f"but the same intake as DFE is {dfe:g} mcg = {dfe / folate_limit * 100:.0f}% of it"
        )

    missing = [code for code in REQUIRED_CODES if not findings.get(code)]
    print()
    if missing:
        print(f"FAIL — the demo stack fires nothing for: {', '.join(missing)}", file=sys.stderr)
        return 1
    fired = [c for c in REQUIRED_CODES + ["ABSORPTION_SYNERGY", "TIMING_CONFLICT"] if findings.get(c)]
    print(f"all four required codes fire in one run; {len(fired)} of 6 violation codes have input")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
