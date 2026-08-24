"""Read-only access to the committed datasets, shared by all four tools.

Why one module
--------------
Three tools read overlapping data, and the interesting failures are all about two
datasets disagreeing: a limit compared against the wrong basis, a food contribution
summed into the wrong pool, a portion weight taken from a generic table when a measured
one existed. Loading each dataset in one place, with one accessor per question the tools
actually ask, is what keeps those answers consistent.

Everything here is cached and immutable in effect. Nothing writes; nothing reaches the
network; nothing knows about demo dates. `absent` is preserved as `None` throughout —
collapsing it into zero is the quietest way to turn an unknown into a confident claim.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent.parent / "data"

DRI_PATH = DATA / "nih_dri_ul.json"
USDA_PATH = DATA / "usda_sr_legacy" / "subset.json"
CATALOG_PATH = DATA / "office_catalog.json"
PORTIONS_PATH = DATA / "portion_table.json"
SUPPLEMENTS_PATH = DATA / "supplements.json"
WHOOP_DIR = DATA / "whoop"

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"

# Header tokens that identify the energy column's unit. Matched case-insensitively.
# An unrecognised token must fail loudly: reading kilojoules as kilocalories inflates
# every downstream number by 4.184x, and a silent default is how that happens.
ENERGY_KCAL_TOKENS = {"cal", "kcal", "kilocalories"}
ENERGY_KJ_TOKENS = {"kj", "kilojoules"}
KJ_PER_KCAL = 4.184


class DatasetUnavailable(RuntimeError):
    """A committed dataset is missing or unreadable. Distinct from an empty result."""


class EnergyUnitUnrecognised(RuntimeError):
    """The Whoop energy column carries a unit token we do not know how to convert."""


def _load_json(path: Path) -> dict:
    if not path.exists():
        raise DatasetUnavailable(f"{path.name} is missing — run `make data`")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DatasetUnavailable(f"{path.name} is not valid JSON: {exc}") from exc


# ─── DRI / upper intake levels ───────────────────────────────────────────────


@dataclass(frozen=True)
class UpperLimit:
    """One published limit, carrying everything needed to compare or refuse to.

    `basis` and `scope` are separate on purpose. `basis` is the unit system the number is
    written in; `scope` says which pool of intake it applies to. Magnesium is the case that
    proves they are different: its basis is plain elemental magnesium, while its scope
    restricts comparison to supplemental intake only.
    """

    nutrient: str
    value: float
    unit: str
    basis: str
    scope: str
    report: str | None
    year: int | None
    footnote_verbatim: tuple[str, ...]
    exclusion_clause: str
    reference_id: str


@lru_cache(maxsize=1)
def _dri() -> dict:
    return _load_json(DRI_PATH)


@lru_cache(maxsize=1)
def dri_reference_version() -> str:
    """Identifies the *source*, not when we scraped it.

    A version string carrying the capture year would change every time the scraper ran,
    which makes it useless for the one question it exists to answer: which published
    edition produced these numbers.
    """
    import re

    consolidating = _dri()["meta"]["consolidating_report"]
    year = re.search(r"\((\d{4})\)", consolidating)
    return f"nasem-appJ-{year.group(1) if year else 'unknown'}"


@lru_cache(maxsize=1)
def dri_exclusion_clause() -> str:
    """Appended verbatim to every limit message. This is why warn-never-block holds."""
    return _dri()["meta"]["exclusion_clause_verbatim"]


@lru_cache(maxsize=1)
def unit_conversions() -> dict:
    return _dri()["unit_conversions"]


def _age_matches(row: dict, age_years: int) -> bool:
    age = row["age"]
    months = age_years * 12
    low, high = age["min_months"], age["max_months"]
    if low is None:
        return False
    if high is None:
        return months >= low
    return low <= months <= high


@lru_cache(maxsize=64)
def upper_limits(sex: str, age_years: int, life_stage: str = "none") -> dict[str, UpperLimit]:
    """Every limit applicable to one person, keyed by nutrient.

    Rows whose value is `None` (the source's "not determinable") are omitted rather than
    returned as zero — a nutrient with no determinable limit has no limit, which is a
    different statement from a limit of nothing.
    """
    limits: dict[str, UpperLimit] = {}
    for row in _dri()["rows"]:
        if row["ul_value"] is None:
            continue
        if row["life_stage"] != life_stage:
            continue
        if row["sex"] not in (sex, "any"):
            continue
        if not _age_matches(row, age_years):
            continue
        limits[row["nutrient"]] = UpperLimit(
            nutrient=row["nutrient"],
            value=row["ul_value"],
            unit=row["ul_unit"],
            basis=row["basis"],
            scope=row["ul_scope"],
            report=row["report"],
            year=row["year"],
            footnote_verbatim=tuple(row["footnote_verbatim"]),
            exclusion_clause=dri_exclusion_clause(),
            reference_id=f"{row['source_table']}:{row['nutrient']}:{row['age']['label_normalized']}",
        )
    return limits


# ─── USDA subset ─────────────────────────────────────────────────────────────


@lru_cache(maxsize=1)
def _usda() -> dict:
    return _load_json(USDA_PATH)


@lru_cache(maxsize=1)
def usda_foods() -> dict[int, dict]:
    return {food["fdc_id"]: food for food in _usda()["foods"]}


@lru_cache(maxsize=1)
def usda_dataset_date() -> str:
    return _usda()["meta"]["data_frozen"]


def usda_nutrient(fdc_id: int, key: str) -> float | None:
    """Amount per 100 g, or None when the nutrient was not analysed for this food.

    Returning None rather than 0.0 is the whole contract of this function.
    """
    food = usda_foods().get(fdc_id)
    if food is None:
        return None
    entry = food["nutrients"].get(key)
    return None if entry is None else entry["amount_per_100g"]


def usda_search(query: str, limit: int = 5) -> list[tuple[int, str, float]]:
    """Token-overlap search over descriptions, returning (fdc_id, description, score).

    Deliberately crude and deliberately not fuzzy: a confident wrong match is worse here
    than an honest miss, because a miss surfaces as `unresolved` with candidates the user
    can confirm, while a wrong match silently poisons the day's totals.
    """
    tokens = {t for t in _normalise(query).split() if len(t) > 2}
    if not tokens:
        return []
    scored = []
    for fdc_id, food in usda_foods().items():
        words = set(_normalise(food["description"]).split())
        overlap = tokens & words
        if not overlap:
            continue
        # Precision over recall: shorter descriptions are the plain ingredient, and a
        # recipe component means the plain ingredient rather than a prepared variant.
        score = len(overlap) / len(tokens) * (1.0 - min(len(words), 20) / 60)
        scored.append((fdc_id, food["description"], round(score, 3)))
    scored.sort(key=lambda row: -row[2])
    return scored[:limit]


def _normalise(text: str) -> str:
    return "".join(c.lower() if c.isalnum() else " " for c in text)


# ─── office catalog and portions ─────────────────────────────────────────────


@lru_cache(maxsize=1)
def _catalog() -> dict:
    return _load_json(CATALOG_PATH)


@lru_cache(maxsize=1)
def catalog_version() -> str:
    return _catalog()["catalog_version"]


@lru_cache(maxsize=1)
def catalog_dishes() -> dict[str, dict]:
    return {dish["id"]: dish for dish in _catalog()["dishes"]}


@lru_cache(maxsize=1)
def catalog_alias_index() -> dict[str, str]:
    """Menu aliases to dish id.

    These are the caterer's own names for a dish, not learned phrases. The learned store
    is the ledger, which ships empty — keeping the two apart is the difference between
    "the menu calls it this" and "I pre-loaded my demo inputs".
    """
    index: dict[str, str] = {}
    for dish in _catalog()["dishes"]:
        index[_normalise(dish["name"]).strip()] = dish["id"]
        for alias in dish["aliases"]:
            index[_normalise(alias).strip()] = dish["id"]
    return index


@lru_cache(maxsize=1)
def _portions() -> dict:
    return _load_json(PORTIONS_PATH)


@lru_cache(maxsize=1)
def portion_aliases() -> dict[str, str]:
    """Ukrainian portion words to canonical units — the journal is not in English."""
    return _portions()["aliases"]


def portion_grams(unit: str, fdc_id: int | None = None) -> tuple[float, str] | None:
    """Grams for one portion of `unit`, preferring the measured food-specific layer.

    Returns (grams, layer) or None. None is a real answer: it becomes PORTION_UNKNOWN for
    that entry rather than a guessed weight, because USDA's own measures put one cup
    between 28 g and 339 g depending on the food.
    """
    table = _portions()
    if fdc_id is not None:
        for entry in table["food_specific"].get(str(fdc_id), []):
            if entry["unit"] == unit:
                return entry["grams"], "food_specific"
    generic = table["generic"].get(unit)
    if generic is not None:
        return generic["grams"], "generic"
    return None


# ─── supplements ─────────────────────────────────────────────────────────────


@lru_cache(maxsize=1)
def _supplements() -> dict:
    return _load_json(SUPPLEMENTS_PATH)


@lru_cache(maxsize=1)
def supplement_products() -> dict[str, dict]:
    return {product["product_id"]: product for product in _supplements()["products"]}


@lru_cache(maxsize=1)
def interaction_rules() -> list[dict]:
    return list(_supplements()["interaction_rules"])


@lru_cache(maxsize=1)
def supplements_catalog_version() -> str:
    return _supplements()["catalog_version"]


# ─── Whoop ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class WhoopCycle:
    """One sleep-onset-to-sleep-onset cycle, keyed by the local date of waking.

    `energy_kcal` is the *whole* cycle's expenditure — basal plus the heart-rate
    contribution, sleep included. There is no activity-only column, so adding this to a
    separately computed BMR double-counts the basal component and inflates expenditure by
    roughly 1.7x.
    """

    day_key: date
    cycle_start: datetime
    cycle_end: datetime | None
    wake_onset: datetime
    timezone_offset: str
    recovery_pct: int | None
    energy_kcal: float | None
    day_strain: float | None
    complete: bool

    @property
    def cycle_hours(self) -> float | None:
        if self.cycle_end is None:
            return None
        return (self.cycle_end - self.cycle_start).total_seconds() / 3600


def _energy_column(header: list[str]) -> tuple[str, float]:
    """Find the energy column and the factor converting it to kcal.

    Falls over loudly on an unknown unit token. That is deliberate: the header is
    locale-dependent, and a silent assumption of kilocalories on a kilojoule export
    multiplies every number by 4.184.
    """
    for column in header:
        if "energy" not in column.lower():
            continue
        token = column.lower().split("(")[-1].rstrip(")").strip() if "(" in column else ""
        if token in ENERGY_KCAL_TOKENS:
            return column, 1.0
        if token in ENERGY_KJ_TOKENS:
            return column, 1.0 / KJ_PER_KCAL
        raise EnergyUnitUnrecognised(
            f"energy column {column!r} carries unit token {token!r}, which is not one of "
            f"{sorted(ENERGY_KCAL_TOKENS | ENERGY_KJ_TOKENS)}"
        )
    raise DatasetUnavailable("no energy column found in the Whoop cycles file")


def _parse_ts(value: str) -> datetime | None:
    value = value.strip()
    return datetime.strptime(value, TIMESTAMP_FORMAT) if value else None


@lru_cache(maxsize=4)
def whoop_cycles(export_dir: str | None = None) -> dict[date, list[WhoopCycle]]:
    """Cycles grouped by day key, which is the local date of `Wake onset`.

    Grouping rather than mapping is not pedantry: a calendar date can carry two cycles
    (a flight, a shifted schedule) or none, so the caller has to decide what to do rather
    than silently receiving one of them.
    """
    directory = Path(export_dir) if export_dir else WHOOP_DIR
    path = directory / "synthetic_physiological_cycles.csv"
    if not path.exists():
        path = directory / "physiological_cycles.csv"
    if not path.exists():
        raise DatasetUnavailable(
            f"no Whoop cycles file in {directory} — run generate_synthetic.py"
        )

    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = list(reader.fieldnames or [])
        energy_column, factor = _energy_column(header)
        grouped: dict[date, list[WhoopCycle]] = {}
        for row in reader:
            wake = _parse_ts(row["Wake onset"])
            start = _parse_ts(row["Cycle start time"])
            if wake is None or start is None:
                continue
            end = _parse_ts(row["Cycle end time"])
            raw_energy = row.get(energy_column, "").strip()
            cycle = WhoopCycle(
                day_key=wake.date(),
                cycle_start=start,
                cycle_end=end,
                wake_onset=wake,
                timezone_offset=row["Cycle timezone"].strip(),
                recovery_pct=int(row["Recovery score %"]) if row["Recovery score %"].strip() else None,
                energy_kcal=float(raw_energy) * factor if raw_energy else None,
                day_strain=float(row["Day Strain"]) if row["Day Strain"].strip() else None,
                # An open cycle has no end, no strain and no total. Averaging it in is wrong.
                complete=bool(end and raw_energy and row["Day Strain"].strip()),
            )
            grouped.setdefault(cycle.day_key, []).append(cycle)
    return grouped


def whoop_energy_unit(export_dir: str | None = None) -> str:
    directory = Path(export_dir) if export_dir else WHOOP_DIR
    path = directory / "synthetic_physiological_cycles.csv"
    if not path.exists():
        path = directory / "physiological_cycles.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        header = list(csv.DictReader(handle).fieldnames or [])
    _, factor = _energy_column(header)
    return "kcal" if factor == 1.0 else "kj"


def whoop_window(day_key: date, days: int, export_dir: str | None = None) -> list[WhoopCycle]:
    """Complete cycles in the `days` ending on `day_key`, oldest first."""
    grouped = whoop_cycles(export_dir)
    out: list[WhoopCycle] = []
    for offset in range(days - 1, -1, -1):
        for cycle in grouped.get(day_key - timedelta(days=offset), []):
            if cycle.complete:
                out.append(cycle)
    return out


def reset_caches() -> None:
    """Drop every cache. Tests use this; the running server never needs it."""
    for fn in (
        _dri, dri_reference_version, dri_exclusion_clause, unit_conversions, upper_limits,
        _usda, usda_foods, usda_dataset_date, _catalog, catalog_version, catalog_dishes,
        catalog_alias_index, _portions, portion_aliases, _supplements,
        supplement_products, interaction_rules, supplements_catalog_version, whoop_cycles,
    ):
        fn.cache_clear()
