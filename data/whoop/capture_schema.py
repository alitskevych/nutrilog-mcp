#!/usr/bin/env python3
"""Capture the structure of a real Whoop export into a values-free schema manifest.

Why this exists
---------------
The synthetic generator claims to produce a byte-identical schema to a real export. That
claim needs an artifact, and the real export deliberately cannot be one: it is personal
health data and never enters this repository. So the manifest is the artifact — column
names in order, inferred types, observed value formats, and per-column emptiness counts,
with **no personal values in it**.

That makes the claim checkable by anyone with their own export (`--verify` diffs a fresh
export against the committed manifest) without publishing a medical record.

What is deliberately not captured
---------------------------------
No cell values, no dates, no heart rates, no journal note text. Format is described by a
regex-shaped pattern and a character-class signature, never by an example. Numeric columns
report only whether they are integral and their decimal-place count — not their range,
because a min/max over a 115-day window is itself disclosive.

Usage
-----
    uv run python data/whoop/capture_schema.py --from data/private/whoop
    uv run python data/whoop/capture_schema.py --verify --from /path/to/fresh/export
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

CAPTURE_VERSION = "1.0.0"
HERE = Path(__file__).resolve().parent
MANIFEST_PATH = HERE / "schema_manifest.json"

EXPECTED_FILES = ("physiological_cycles", "sleeps", "workouts", "journal_entries")

# Unit tokens the header may carry. The parser must match case-insensitively against these
# and fail loudly on an unknown one: silently defaulting to kcal inflates every downstream
# number by 4.184x on a kilojoule export.
ENERGY_UNIT_TOKENS = ("cal", "kcal", "kilocalories", "kj", "kilojoules")


def classify(values: list[str]) -> dict:
    """Describe a column's shape without retaining any of its values."""
    non_empty = [v for v in values if v.strip() != ""]
    empty_count = len(values) - len(non_empty)

    if not non_empty:
        return {"type": "unknown", "all_empty": True, "empty_count": empty_count}

    timestamp = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
    offset = re.compile(r"^UTC[+-]\d{2}:\d{2}$")
    number = re.compile(r"^-?\d+(\.\d+)?$")

    if all(timestamp.match(v) for v in non_empty):
        shape = {"type": "timestamp", "format": "%Y-%m-%d %H:%M:%S", "timezone_aware": False}
    elif all(offset.match(v) for v in non_empty):
        shape = {"type": "utc_offset", "format": "UTC±HH:MM"}
    elif all(number.match(v) for v in non_empty):
        decimals = max(len(v.split(".")[1]) if "." in v else 0 for v in non_empty)
        shape = {"type": "number", "integral": decimals == 0, "max_decimal_places": decimals}
    elif set(v.lower() for v in non_empty) <= {"true", "false"}:
        shape = {"type": "boolean", "literals": ["true", "false"]}
    else:
        # Free text: record only a character-class signature and length bounds.
        shape = {
            "type": "text",
            "distinct_value_count": len(set(non_empty)),
            "min_length": min(len(v) for v in non_empty),
            "max_length": max(len(v) for v in non_empty),
        }

    shape["empty_count"] = empty_count
    return shape


def capture(source: Path) -> dict:
    files: dict[str, dict] = {}
    notes: list[str] = []

    for name in EXPECTED_FILES:
        path = source / f"{name}.csv"
        if not path.exists():
            notes.append(f"{name}.csv absent from the export directory")
            continue

        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader)
            rows = list(reader)

        columns = {}
        for index, column in enumerate(header):
            values = [row[index] if index < len(row) else "" for row in rows]
            columns[column] = {"position": index, **classify(values)}

        energy_columns = [c for c in header if "energy" in c.lower()]
        for column in energy_columns:
            token = re.search(r"\(([^)]*)\)", column)
            unit = (token.group(1) if token else "").strip().lower()
            columns[column]["energy_unit_token"] = unit
            columns[column]["energy_unit_recognised"] = unit in ENERGY_UNIT_TOKENS

        files[name] = {
            "column_order": header,
            "column_count": len(header),
            "row_count": len(rows),
            "columns": columns,
        }

    return {
        "meta": {
            "capture_script": Path(__file__).name,
            "capture_version": CAPTURE_VERSION,
            "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "contains_personal_values": False,
            "what_is_captured": (
                "column names in order, inferred types, format patterns, emptiness counts"
            ),
            "what_is_not_captured": (
                "no cell values, no dates, no biometrics, no journal note text, no ranges"
            ),
            "energy_unit_tokens_recognised": list(ENERGY_UNIT_TOKENS),
            "notes": notes,
        },
        "files": files,
    }


def compare(committed: dict, fresh: dict) -> list[str]:
    """Return the differences that would break the parser, ignoring row counts."""
    problems = []
    for name, expected in committed["files"].items():
        actual = fresh["files"].get(name)
        if actual is None:
            problems.append(f"{name}.csv missing from this export")
            continue
        if expected["column_order"] != actual["column_order"]:
            missing = [c for c in expected["column_order"] if c not in actual["column_order"]]
            added = [c for c in actual["column_order"] if c not in expected["column_order"]]
            if missing:
                problems.append(f"{name}.csv lost columns: {missing}")
            if added:
                problems.append(f"{name}.csv gained columns: {added}")
            if not missing and not added:
                problems.append(f"{name}.csv column ORDER changed")
        for column, spec in expected["columns"].items():
            other = actual["columns"].get(column)
            if other and spec.get("type") != other.get("type"):
                problems.append(f"{name}.csv:{column} type {spec['type']} -> {other['type']}")
            if other and spec.get("energy_unit_token") != other.get("energy_unit_token"):
                problems.append(
                    f"{name}.csv:{column} energy unit token "
                    f"{spec.get('energy_unit_token')!r} -> {other.get('energy_unit_token')!r} "
                    "— this is the 4.184x error, fix the parser before running anything"
                )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="source", default="data/private/whoop", help="export directory")
    parser.add_argument("--verify", action="store_true", help="diff against the committed manifest instead of rewriting it")
    args = parser.parse_args()

    source = Path(args.source)
    if not source.exists():
        print(f"no export at {source} — Whoop delivers one export per 24 hours, by email", file=sys.stderr)
        return 1

    fresh = capture(source)

    if args.verify:
        if not MANIFEST_PATH.exists():
            print("no committed manifest to verify against", file=sys.stderr)
            return 1
        committed = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        problems = compare(committed, fresh)
        if problems:
            print("schema drift:", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1
        print("this export matches the committed schema manifest")
        return 0

    MANIFEST_PATH.write_text(json.dumps(fresh, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, spec in fresh["files"].items():
        print(f"{name:22} {spec['column_count']:>3} columns, {spec['row_count']:>4} rows", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
