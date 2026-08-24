#!/usr/bin/env python3
"""Generate a synthetic Whoop export with the same schema as a real one.

Why synthetic at all
--------------------
A real export is a medical record: cycles, resting heart rate, HRV, blood oxygen, sleep
staging, journal answers about alcohol. The assignment requires a demonstration vault with
no sensitive notes, so the real thing stays in `data/private/` and only this generator is
committed. That is not a downgrade — a real personal week almost certainly fails to contain
a sub-45 recovery on the exact day the demo needs one, whereas this file puts every branch
where the demo can reach it.

Byte-identical schema, and how that is enforced
----------------------------------------------
Column names and their order are read from `schema_manifest.json`, which was captured from
a real export. They are not typed here. If Whoop renames a column, the manifest changes,
this generator follows, and `capture_schema.py --verify` is what notices. Formats were
measured from the same export rather than assumed:

* LF line endings, no BOM, trailing newline — the first guess was CRLF, and it was wrong;
* `Energy burned (cal)` is integral in `physiological_cycles.csv` but carries one decimal
  in `workouts.csv` — the same column name, two formats;
* `Day Strain` and `Respiratory rate (rpm)` one decimal, `Skin temp` and `Blood oxygen`
  two, everything else integral;
* booleans render lowercase `true`/`false`;
* rows are newest-first;
* `Cycle start time` equals `Sleep onset` exactly, and consecutive cycles chain
  end-to-start, because a cycle runs from one sleep onset to the next.

No weight column
----------------
Verified against a real export: Whoop publishes no body-weight column in any of the four
files, and the journal carries exactly four yes/no questions, none about weight. So this
generator does not invent one. The weight series for trend calibration lives in
`profile.md` and reaches the server as a typed argument.

Demo days are data, not branches
--------------------------------
`DEMO_CYCLES` is a lookup table keyed by wake date. Nothing in this file — and nothing in
the parser it feeds — contains a condition on a demo date. That distinction is what
`test_no_demo_branches.py` exists to keep true.

Usage
-----
    uv run python data/whoop/generate_synthetic.py
    uv run python data/whoop/generate_synthetic.py --out /tmp/whoop --days 60
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

GENERATOR_VERSION = "1.0.0"
SEED = 20260824
TIMEZONE = "UTC+03:00"

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "schema_manifest.json"

# The window the demo runs over. The last cycle is deliberately one day past it so the
# incomplete-cycle case exists without landing on a day the demo interprets.
ANCHOR_WAKE_DATE = "2026-08-25"
DEFAULT_DAYS = 35

# Formats measured from a real export. The two `Energy burned (cal)` entries differ on
# purpose: same column name, different precision, in different files.
DECIMALS = {
    "Skin temp (celsius)": 2,
    "Blood oxygen %": 2,
    "Day Strain": 1,
    "Respiratory rate (rpm)": 1,
    "Activity Strain": 1,
}
DECIMALS_BY_FILE = {
    "workouts": {"Energy burned (cal)": 1},
    "physiological_cycles": {"Energy burned (cal)": 0},
}

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"

JOURNAL_QUESTIONS = (
    "Ate food close to bedtime?",
    "Read (non-screened device) while in bed?",
    "Have any alcoholic drinks?",
    "Consumed caffeine?",
)

ACTIVITIES = ("Weightlifting", "Running", "Walking", "Cycling", "Functional Fitness")

# Journal notes are sparse in a real export (24 of 444 rows) and never contain a comma,
# because the real file has no quoted fields anywhere. Generating them always-empty made
# `capture_schema.py --verify` report the column as a type change, which is the check
# working: a column that is present but never populated is not the same schema.
JOURNAL_NOTES = (
    "long drive home",
    "hotel bed",
    "late flight",
    "slept with window open",
    "noisy street",
    "travel day",
)
NOTE_PROBABILITY = 0.055

# Demo days, keyed by the local date of Wake onset — which is how a day key is defined.
# Every value here exists so one branch downstream becomes reachable, and the comment says
# which. These are overrides on generated cycles, not special-cased code paths.
DEMO_CYCLES = {
    # Clean day: nothing to warn about. Recovery comfortably over the 45% threshold, so the
    # deficit stays at its default and the run can short-circuit after the energy model.
    "2026-08-22": {
        "cycle_start": "2026-08-21 23:12:00",
        "cycle_end": "2026-08-22 23:05:00",
        "wake_onset": "2026-08-22 07:02:00",
        "Recovery score %": 62,
        "Energy burned (cal)": 2410,
        "Day Strain": 11.4,
    },
    # Dirty day, the main run. Recovery below 45 cuts the deficit from 500 to 250, and the
    # cycle is 23h20m rather than 24h so the BMR prorate is visible rather than a no-op.
    # These are the numbers the contract example in SPEC 5.2 is written against.
    "2026-08-23": {
        "cycle_start": "2026-08-22 23:05:00",
        "cycle_end": "2026-08-23 22:25:00",
        "wake_onset": "2026-08-23 07:14:00",
        "Recovery score %": 38,
        "Energy burned (cal)": 2180,
        "Day Strain": 8.7,
    },
    # Invalid day. Its Whoop cycle is deliberately ordinary: the failure being demonstrated
    # is a missing profile field, and letting a second problem ride along here would make
    # the demo prove two things badly instead of one thing cleanly.
    "2026-08-24": {
        "cycle_start": "2026-08-23 22:25:00",
        "cycle_end": "2026-08-24 23:40:00",
        "wake_onset": "2026-08-24 06:58:00",
        "Recovery score %": 55,
        "Energy burned (cal)": 2520,
        "Day Strain": 12.1,
    },
}


def load_column_order() -> dict[str, list[str]]:
    """Read column names and order from the captured manifest, never from memory."""
    if not MANIFEST.exists():
        raise SystemExit(
            "missing schema_manifest.json — run capture_schema.py against a real export first"
        )
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    return {name: spec["column_order"] for name, spec in manifest["files"].items()}


def fmt(value, column: str, file_name: str) -> str:
    """Render one value the way the real export renders it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.strftime(TIMESTAMP_FORMAT)
    if isinstance(value, (int, float)):
        places = DECIMALS_BY_FILE.get(file_name, {}).get(column, DECIMALS.get(column, 0))
        return f"{value:.{places}f}"
    return str(value)


def write_csv(path: Path, columns: list[str], rows: list[dict], file_name: str) -> None:
    """Write with LF endings and a trailing newline, matching the real export's bytes."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([fmt(row.get(column), column, file_name) for column in columns])


def _sleep_block(rng: random.Random, cycle_start: datetime, wake_onset: datetime) -> dict:
    """Derive the sleep-staging columns from the span actually slept."""
    asleep = int((wake_onset - cycle_start).total_seconds() / 60) - rng.randint(15, 45)
    in_bed = asleep + rng.randint(18, 50)
    light = int(asleep * rng.uniform(0.48, 0.58))
    deep = int(asleep * rng.uniform(0.14, 0.21))
    need = asleep + rng.randint(-40, 120)
    return {
        "Asleep duration (min)": asleep,
        "In bed duration (min)": in_bed,
        "Light sleep duration (min)": light,
        "Deep (SWS) duration (min)": deep,
        "REM duration (min)": asleep - light - deep,
        "Awake duration (min)": in_bed - asleep,
        "Sleep need (min)": need,
        "Sleep debt (min)": max(0, need - asleep),
        "Sleep efficiency %": int(asleep / in_bed * 100),
    }


def _cycle(rng: random.Random, cycle_start: datetime, cycle_end: datetime | None,
           wake_onset: datetime, override: dict) -> dict:
    """Assemble one cycle row. Overrides win; everything else is drawn from the seed."""
    row = {
        "Cycle start time": cycle_start,
        "Cycle end time": cycle_end,
        "Cycle timezone": TIMEZONE,
        # Triangular, not uniform. The real export had 26 of 114 cycles under the 45%
        # threshold (23%); uniform(18, 92) would put 36% under it and make the low-recovery
        # branch look like the common case instead of the exception it is.
        # triangular(18, 92, mode 62) gives 22.4%, which is the observed rate.
        "Recovery score %": override.get("Recovery score %", int(rng.triangular(18, 92, 62))),
        "Resting heart rate (bpm)": rng.randint(48, 62),
        "Heart rate variability (ms)": rng.randint(28, 96),
        "Skin temp (celsius)": rng.uniform(33.2, 35.4),
        "Blood oxygen %": rng.uniform(94.0, 98.5),
        "Day Strain": override.get("Day Strain", rng.uniform(4.5, 17.5)),
        "Energy burned (cal)": override.get("Energy burned (cal)", rng.randint(2150, 3450)),
        "Max HR (bpm)": rng.randint(120, 182),
        "Average HR (bpm)": rng.randint(58, 84),
        # Equal by construction, because that is what the real export does.
        "Sleep onset": cycle_start,
        "Wake onset": wake_onset,
        "Sleep performance %": rng.randint(58, 99),
        "Respiratory rate (rpm)": rng.uniform(13.4, 16.8),
        "Sleep consistency %": rng.randint(42, 94),
        "Nap": False,
    }
    row.update(_sleep_block(rng, cycle_start, wake_onset))
    return row


def build_cycles(rng: random.Random, days: int) -> list[dict]:
    """Build chained sleep-onset-to-sleep-onset cycles, oldest first.

    History is generated **backwards** from the first demo cycle rather than forwards from
    an arbitrary date. Generating forwards and then snapping to the demo boundaries needed
    a repair pass, and that repair squeezed one cycle down to 9.2 hours — outside the 18.0
    to 31.7 hour range a real export actually showed. Walking backwards makes the chain
    hold by construction, with every duration drawn from the plausible range.
    """
    demo = sorted(DEMO_CYCLES.items())
    first_demo_start = datetime.strptime(demo[0][1]["cycle_start"], TIMESTAMP_FORMAT)

    # --- history, walked backwards so each cycle ends where the next one begins ---------
    history: list[dict] = []
    cursor = first_demo_start
    for _ in range(days):
        duration = timedelta(hours=rng.uniform(21.5, 26.5))
        cycle_start = cursor - duration
        wake_onset = cycle_start + timedelta(hours=rng.uniform(6.5, 8.8))
        history.append(_cycle(rng, cycle_start, cursor, wake_onset, {}))
        cursor = cycle_start
    history.reverse()

    # --- the demo window, whose boundaries are pinned by the table ----------------------
    demo_rows = []
    for _, override in demo:
        cycle_start = datetime.strptime(override["cycle_start"], TIMESTAMP_FORMAT)
        cycle_end = datetime.strptime(override["cycle_end"], TIMESTAMP_FORMAT)
        wake_onset = datetime.strptime(override["wake_onset"], TIMESTAMP_FORMAT)
        demo_rows.append(_cycle(rng, cycle_start, cycle_end, wake_onset, override))

    # --- the open cycle: no end time, no strain, no total, exactly as a real export -----
    open_start = demo_rows[-1]["Cycle end time"]
    open_wake = open_start + timedelta(hours=rng.uniform(6.5, 8.8))
    open_cycle = _cycle(rng, open_start, None, open_wake, {})
    open_cycle["Day Strain"] = None
    open_cycle["Energy burned (cal)"] = None

    cycles = history + demo_rows + [open_cycle]

    # Chain and ordering are guaranteed above; this asserts it rather than trusting it.
    for earlier, later in zip(cycles, cycles[1:]):
        if earlier["Cycle end time"] != later["Cycle start time"]:
            raise SystemExit(
                f"cycle chain broken at {later['Cycle start time']} — a demo override "
                "boundary does not meet its neighbour"
            )
    return cycles


def build_workouts(rng: random.Random, cycles: list[dict]) -> list[dict]:
    """Workouts inside cycles. Their energy already includes a basal share for their span.

    That is why nothing downstream may add these to the cycle total: the cycle figure
    already covers the same minutes.
    """
    rows = []
    for cycle in cycles:
        for _ in range(rng.choice([0, 0, 1, 1, 1, 2])):
            wake = cycle["Wake onset"]
            start = wake + timedelta(hours=rng.uniform(1.5, 11.0))
            duration = rng.randint(22, 95)
            end = start + timedelta(minutes=duration)
            zones = [rng.randint(4, 40) for _ in range(5)]
            total = sum(zones)
            zones = [int(z / total * 100) for z in zones]
            zones[0] += 100 - sum(zones)
            rows.append(
                {
                    "Cycle start time": cycle["Cycle start time"],
                    "Cycle end time": cycle["Cycle end time"],
                    "Cycle timezone": TIMEZONE,
                    "Workout start time": start,
                    "Workout end time": end,
                    "Duration (min)": duration,
                    "Activity name": rng.choice(ACTIVITIES),
                    "Activity Strain": rng.uniform(3.2, 15.8),
                    "Energy burned (cal)": rng.uniform(180.0, 780.0),
                    "Max HR (bpm)": rng.randint(140, 188),
                    "Average HR (bpm)": rng.randint(102, 156),
                    "HR Zone 1 %": zones[0],
                    "HR Zone 2 %": zones[1],
                    "HR Zone 3 %": zones[2],
                    "HR Zone 4 %": zones[3],
                    "HR Zone 5 %": zones[4],
                    "GPS enabled": False,
                }
            )
    return rows


def build_journal(rng: random.Random, cycles: list[dict]) -> list[dict]:
    """Four yes/no questions per cycle — exactly the set a real export carries."""
    rows = []
    for cycle in cycles:
        for question in JOURNAL_QUESTIONS:
            rows.append(
                {
                    "Cycle start time": cycle["Cycle start time"],
                    "Cycle end time": cycle["Cycle end time"],
                    "Cycle timezone": TIMEZONE,
                    "Question text": question,
                    "Answered yes": rng.random() < 0.4,
                    "Notes": rng.choice(JOURNAL_NOTES) if rng.random() < NOTE_PROBABILITY else None,
                }
            )
    return rows


def build_sleeps(cycles: list[dict]) -> list[dict]:
    """One sleep per cycle. Columns are a subset of the cycles file plus `Nap`."""
    return [dict(cycle) for cycle in cycles]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(HERE), help="output directory")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="days of history")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()

    columns = load_column_order()
    rng = random.Random(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    cycles = build_cycles(rng, args.days)
    workouts = build_workouts(rng, cycles)
    journal = build_journal(rng, cycles)
    sleeps = build_sleeps(cycles)

    # Newest first, matching the real export's ordering.
    payloads = {
        "physiological_cycles": list(reversed(cycles)),
        "sleeps": list(reversed(sleeps)),
        "workouts": list(reversed(workouts)),
        "journal_entries": list(reversed(journal)),
    }

    for name, rows in payloads.items():
        path = out / f"synthetic_{name}.csv"
        write_csv(path, columns[name], rows, name)
        print(f"{path.name:42} {len(rows):>4} rows, {path.stat().st_size:>6} bytes", file=sys.stderr)

    missing = sorted(set(DEMO_CYCLES) - {c["Wake onset"].date().isoformat() for c in cycles})
    if missing:
        print(f"demo days not generated: {missing} — widen --days", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
