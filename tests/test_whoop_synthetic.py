"""Keeps the synthetic export faithful to the real one and useful to the demo.

Two claims are under test, and both are the kind that quietly stop being true.

**Faithful.** "Byte-identical schema" is only meaningful if something checks it. Column
names and order come from a manifest captured off a real export, and the formats here were
measured rather than assumed — including one that was guessed wrong on the first attempt
(the files are LF, not CRLF) and one that is genuinely inconsistent in the source
(`Energy burned (cal)` is integral in the cycles file and one-decimal in the workouts
file, under the same column name).

**Useful.** Every branch the demo needs has to be reachable from this data alone, because
a branch that depends on the model choosing to take it is a branch that may not appear on
the day. So the low-recovery threshold, the non-24-hour cycle, and the incomplete final
cycle are all asserted to exist.

The reproducibility test is the one that matters most for the defence: the numbers printed
in the energy-model contract example are recomputed here from the generated file, so
"trace this value to its source" has an answer that runs.
"""

from __future__ import annotations

import csv
import hashlib
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
WHOOP = REPO / "data" / "whoop"
MANIFEST = WHOOP / "schema_manifest.json"
FILES = ("physiological_cycles", "sleeps", "workouts", "journal_entries")

pytestmark = pytest.mark.skipif(
    not (WHOOP / "synthetic_physiological_cycles.csv").exists(),
    reason="run `uv run python data/whoop/generate_synthetic.py` first",
)

TIMESTAMP = "%Y-%m-%d %H:%M:%S"

# The demo persona. Duplicated from profile.md on purpose: if the two drift, the contract
# example stops reproducing, and this test is where that surfaces.
PROFILE = {"sex": "male", "age_years": 33, "height_cm": 181, "weight_kg": 78}


def parse(value: str) -> datetime | None:
    return datetime.strptime(value, TIMESTAMP) if value.strip() else None


@pytest.fixture(scope="module")
def cycles() -> list[dict]:
    path = WHOOP / "synthetic_physiological_cycles.csv"
    return list(csv.DictReader(path.open(encoding="utf-8")))


@pytest.fixture(scope="module")
def by_day(cycles: list[dict]) -> dict:
    """Keyed by the local date of Wake onset, which is how a day key is defined."""
    result = {}
    for row in cycles:
        wake = parse(row["Wake onset"])
        if wake:
            result[wake.date().isoformat()] = row
    return result


@pytest.mark.parametrize("name", FILES)
def test_header_matches_the_captured_manifest(name: str) -> None:
    import json

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    expected = manifest["files"][name]["column_order"]
    with (WHOOP / f"synthetic_{name}.csv").open(encoding="utf-8") as handle:
        actual = next(csv.reader(handle))
    assert actual == expected, f"{name} header drifted from the real export"


@pytest.mark.parametrize("name", FILES)
def test_byte_level_conventions(name: str) -> None:
    """LF, no BOM, trailing newline, no quoting — measured, not assumed."""
    raw = (WHOOP / f"synthetic_{name}.csv").read_bytes()
    assert raw.count(b"\r\n") == 0, "the real export uses LF, not CRLF"
    assert raw[:3] != b"\xef\xbb\xbf", "the real export has no BOM"
    assert raw.endswith(b"\n")
    assert raw.count(b'"') == 0, "no field in the real export is quoted, so none may need to be"


def test_energy_column_has_a_different_precision_in_each_file() -> None:
    """Same column name, two formats. Normalising them would not match the source."""
    cycles_rows = list(csv.DictReader((WHOOP / "synthetic_physiological_cycles.csv").open(encoding="utf-8")))
    workout_rows = list(csv.DictReader((WHOOP / "synthetic_workouts.csv").open(encoding="utf-8")))

    cycle_values = [r["Energy burned (cal)"] for r in cycles_rows if r["Energy burned (cal)"].strip()]
    workout_values = [r["Energy burned (cal)"] for r in workout_rows if r["Energy burned (cal)"].strip()]

    assert all("." not in v for v in cycle_values), "cycles file is integral"
    assert all(v.split(".")[1] == v.split(".")[1][:1] and "." in v for v in workout_values), "workouts file is one decimal"


def test_exactly_one_incomplete_final_cycle(cycles: list[dict]) -> None:
    """A real export always has one open cycle, and averaging it in is wrong."""
    open_cycles = [r for r in cycles if not r["Cycle end time"].strip()]
    assert len(open_cycles) == 1
    row = open_cycles[0]
    assert row["Day Strain"].strip() == ""
    assert row["Energy burned (cal)"].strip() == "", "an open cycle has no total yet"


def test_cycle_start_equals_sleep_onset(cycles: list[dict]) -> None:
    """True in the real export to the second — a cycle runs from one sleep onset to the next."""
    for row in cycles:
        assert row["Cycle start time"] == row["Sleep onset"]


def test_cycles_chain_end_to_start(cycles: list[dict]) -> None:
    ordered = sorted(cycles, key=lambda r: r["Cycle start time"])
    for earlier, later in zip(ordered, ordered[1:]):
        if earlier["Cycle end time"].strip():
            assert earlier["Cycle end time"] == later["Cycle start time"]


def test_cycles_are_not_all_24_hours(cycles: list[dict]) -> None:
    """If every cycle were 24 h, the BMR prorate would be a no-op and prove nothing."""
    durations = {
        round((parse(r["Cycle end time"]) - parse(r["Cycle start time"])).total_seconds() / 3600, 2)
        for r in cycles
        if r["Cycle end time"].strip()
    }
    assert len(durations) > 5
    assert not all(d == 24.0 for d in durations)


def test_history_is_long_enough_for_the_trend_window(cycles: list[dict]) -> None:
    """`trend_window_days` defaults to 14; a shorter history yields reconciliation: null."""
    assert len([r for r in cycles if r["Cycle end time"].strip()]) >= 30


def test_low_recovery_branch_is_reachable(by_day: dict) -> None:
    assert int(by_day["2026-08-23"]["Recovery score %"]) < 45, "the dirty day must cut the deficit"
    assert int(by_day["2026-08-22"]["Recovery score %"]) >= 45, "the clean day must not"


def test_energy_model_contract_example_reproduces(by_day: dict) -> None:
    """Recompute the numbers printed in SPEC 5.2 from the generated file.

    This is the "trace one value from its source to the final output" requirement made
    executable: weight comes from the profile, duration and total come from this CSV, and
    every intermediate is arithmetic over the two.
    """
    row = by_day["2026-08-23"]
    start, end = parse(row["Cycle start time"]), parse(row["Cycle end time"])
    cycle_hours = (end - start).total_seconds() / 3600
    assert round(cycle_hours, 2) == 23.33

    mifflin = (
        10 * PROFILE["weight_kg"]
        + 6.25 * PROFILE["height_cm"]
        - 5 * PROFILE["age_years"]
        + 5
    )
    assert round(mifflin) == 1751

    bmr = mifflin * cycle_hours / 24
    assert round(bmr) == 1703, "SPEC 5.2 prints bmr_kcal 1703"

    whoop_total = float(row["Energy burned (cal)"])
    assert whoop_total == 2180
    assert round(whoop_total - bmr) == 477, "SPEC 5.2 prints activity_residual_kcal 477"

    # The remainder is independent of how expenditure was split, which is the point of
    # reporting the split separately from the total.
    intake_kcal, deficit = 1410, 250
    assert whoop_total - intake_kcal - deficit == 520


def test_no_weight_column_is_invented(cycles: list[dict]) -> None:
    """Whoop publishes none, so the generator must not either."""
    for name in FILES:
        with (WHOOP / f"synthetic_{name}.csv").open(encoding="utf-8") as handle:
            header = next(csv.reader(handle))
        assert not [c for c in header if "weight" in c.lower()], f"{name} invented a weight column"


def test_journal_has_exactly_the_four_real_questions() -> None:
    rows = list(csv.DictReader((WHOOP / "synthetic_journal_entries.csv").open(encoding="utf-8")))
    questions = {r["Question text"] for r in rows}
    assert len(questions) == 4
    assert "Consumed caffeine?" in questions, "the caffeine flag is a yes/no with no time"


def test_generation_is_deterministic() -> None:
    """A seeded generator that drifts makes every committed number unverifiable."""
    before = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(WHOOP.glob("synthetic_*.csv"))
    }
    subprocess.run(
        [sys.executable, str(WHOOP / "generate_synthetic.py")],
        cwd=REPO,
        capture_output=True,
        check=True,
    )
    after = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(WHOOP.glob("synthetic_*.csv"))
    }
    assert before == after


def test_generator_has_no_demo_date_in_a_condition() -> None:
    """Demo days are a lookup table, not a branch — the distinction T43 formalises."""
    import ast

    source = (WHOOP / "generate_synthetic.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.If, ast.While, ast.IfExp)):
            continue
        for inner in ast.walk(node.test):
            if isinstance(inner, ast.Constant) and isinstance(inner.value, str) and "2026-08-2" in inner.value:
                offenders.append(inner.value)
    assert not offenders, f"demo dates appear inside conditions: {offenders}"
