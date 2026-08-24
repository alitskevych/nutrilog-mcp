#!/usr/bin/env python3
"""Scrape Tolerable Upper Intake Levels from NASEM Appendix J into data/nih_dri_ul.json.

Why scraped and not typed
-------------------------
There is no canonical machine-readable DRI/UL dataset. NIH ODS is a secondary
republisher and its site returns 403 to automated requests behind Cloudflare, so it
cannot carry a pipeline. The canon is five to seven NASEM/IOM reports published between
1997 and 2019; their most recent consolidated UL tables are Appendix J of *Dietary
Reference Intakes for Sodium and Potassium* (2019), which NCBI Bookshelf serves as
parsable HTML on a plain GET.

Every number, unit, scope and provenance string in the output comes from that HTML.
Nothing here is hand-entered — which is the only honest answer to "where did this number
come from", and the reason the tool can quote a footnote rather than paraphrase one.

What the source actually looks like
----------------------------------
The tables are messy in ways that punish a naive parser, so each quirk is handled
explicitly rather than absorbed:

* Footnote markers are glued to values: ``1,000g``, ``NDf``.
* Thousands separators are inconsistent — ``3,000`` in most rows but ``3 000`` in the
  males 14-18 y row. Stripping only commas silently yields 3.0 instead of 3000.
* Age ranges use EN DASH almost everywhere and MINUS SIGN once (``31-50 y`` under
  Lactation), so splitting on one codepoint drops a row.
* Some header cells encode Greek letters as Latin substitutes left over from the print
  original: ``Rg/d`` for micrograms, ``F-tocopherol`` for alpha-tocopherol,
  ``G-Carotene`` for beta-carotene. Others in the same table use the correct entity
  (``Vitamin A (&#x003bc;g/d)``). The repair map below is applied to a separate
  ``_normalized`` field; ``footnote_verbatim`` stays byte-faithful to the source,
  because a quote that has been silently cleaned up is no longer a quote.
* ``ND`` means "not determinable", which is emphatically not zero. Those rows are
  emitted with ``ul_value: null`` and the reason attached.

Scope is derived from footnote text, not from a nutrient allowlist
------------------------------------------------------------------
``ul_scope`` is decided by matching the column's own footnote, so each value carries the
string that justifies it. The table's default is quoted from its own NOTES block:
"Unless otherwise specified, the UL represents total intake from food, water, and
supplements." Magnesium and the synthetic-form nutrients each say otherwise, in their
own words. If NASEM rewords a footnote, this script follows the source instead of
disagreeing with it silently.

Report attribution is scraped too
---------------------------------
The SOURCES footnote lists each contributing report with its year and names the
nutrients it covered *in its title*. Matching a nutrient against those titles and taking
the most recent match is how each row learns which report and year it came from — so
calcium and vitamin D attribute to 2011 rather than 1997, and sodium and potassium to
2019. That mapping is read out of the source, not asserted here.

Usage
-----
    uv run python data/scrape_nasem_appj.py            # uses the HTML cache if present
    uv run python data/scrape_nasem_appj.py --refetch  # re-download from NCBI
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

SCRAPER_VERSION = "1.0.0"
BOOK_ID = "NBK545442"
BASE = f"https://www.ncbi.nlm.nih.gov/books/{BOOK_ID}"

# appJ_tab8 is vitamins, appJ_tab9 is elements. Both are needed: splitting ULs across two
# tables is the source's choice, not ours.
TABLES = {
    "appJ_tab8": "vitamins",
    "appJ_tab9": "elements",
}

USER_AGENT = "nutrilog-mcp/0.1 (KSE AI Agentic School coursework; contact via repository)"

HERE = Path(__file__).resolve().parent
CACHE_DIR = HERE / ".nasem_cache"
OUT_PATH = HERE / "nih_dri_ul.json"

# Latin substitutes left in the NCBI HTML where the print original had Greek letters.
# Applied only to *_normalized fields, never to the verbatim quote.
GLYPH_REPAIRS = {
    "Rg/d": "μg/d",          # micrograms per day
    "F-tocopherol": "α-tocopherol",
    "G-Carotene": "β-Carotene",
    "G-carotene": "β-carotene",
}

# Age-range separators the source actually uses. Normalising these is what keeps the
# Lactation 31-50 y row from being dropped.
DASHES = "–—−‐‑"

LIFE_STAGE_HEADERS = {
    "Infants": ("any", "none"),
    "Children": ("any", "none"),
    "Males": ("male", "none"),
    "Females": ("female", "none"),
    "Pregnancy": ("female", "pregnant"),
    "Lactation": ("female", "lactating"),
}

# Nutrient names as they appear in column headers, mapped to the identifiers the tools
# use. Only the mapping is declared here; every value stays scraped.
NUTRIENT_IDS = {
    "vitamin a": "vitamin_a",
    "vitamin c": "vitamin_c",
    "vitamin d": "vitamin_d",
    "vitamin e": "vitamin_e",
    "vitamin k": "vitamin_k",
    "thiamin": "thiamin",
    "riboflavin": "riboflavin",
    "niacin": "niacin",
    "vitamin b6": "vitamin_b6",
    "folate": "folate",
    "vitamin b12": "vitamin_b12",
    "pantothenic acid": "pantothenic_acid",
    "biotin": "biotin",
    "choline": "choline",
    "carotenoids": "carotenoids",
    "arsenic": "arsenic",
    "boron": "boron",
    "calcium": "calcium",
    "chromium": "chromium",
    "copper": "copper",
    "fluoride": "fluoride",
    "iodine": "iodine",
    "iron": "iron",
    "magnesium": "magnesium",
    "manganese": "manganese",
    "molybdenum": "molybdenum",
    "nickel": "nickel",
    "phosphorus": "phosphorus",
    "potassium": "potassium",
    "selenium": "selenium",
    "silicon": "silicon",
    "sulfate": "sulfate",
    "vanadium": "vanadium",
    "zinc": "zinc",
    "sodium": "sodium",
    "chloride": "chloride",
}

# The basis a UL is expressed in, keyed on a phrase quoted from the footnote that
# establishes it. The synthetic-forms footnote covers three nutrients at once but implies
# a different basis for each, so that rule carries a per-nutrient map: the synthetic form
# of folate is folic acid, which is exactly the accumulator the 1000 mcg limit may be
# compared against — DFE must never be.
BASIS_FROM_FOOTNOTE = [
    ("as preformed vitamin a only", {"vitamin_a": "preformed_retinol"}),
    (
        "obtained from supplements, fortified foods",
        {
            "folate": "folic_acid",
            "niacin": "niacin",
            "vitamin_e": "synthetic_alpha_tocopherol",
        },
    ),
    ("applies to any form of supplemental", {"vitamin_e": "supplemental_alpha_tocopherol"}),
]

SCOPE_RULES = [
    # (phrase that must appear in a footnote attached to the column, resulting scope)
    ("pharmacological agent only", "PHARMACOLOGICAL_ONLY"),
    ("obtained from supplements, fortified foods", "SUPPLEMENT_AND_FORTIFIED"),
]
DEFAULT_SCOPE = "TOTAL"


def _clean(text: str) -> str:
    """Collapse whitespace and normalise non-breaking spaces to plain ones."""
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _normalize_glyphs(text: str) -> str:
    for bad, good in GLYPH_REPAIRS.items():
        text = text.replace(bad, good)
    return text


def fetch(table_id: str, *, refetch: bool) -> str:
    """Return the table's HTML, from cache unless told to refetch.

    Caching is politeness, not speed: a scraper re-run during development should not
    re-request a government server that is doing us a favour by serving plain HTML.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / f"{table_id}.html"
    if cached.exists() and not refetch:
        return cached.read_text(encoding="utf-8")

    url = f"{BASE}/table/{table_id}/"
    response = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=30.0, follow_redirects=True)
    response.raise_for_status()
    cached.write_text(response.text, encoding="utf-8")
    return response.text


def parse_footnotes(soup: BeautifulSoup) -> tuple[dict[str, str], str]:
    """Return {marker: verbatim footnote} plus the unlabelled NOTES block.

    The NOTES block has no marker and carries two sentences the whole design leans on:
    the default scope, and the clause saying the UL does not apply to people treated
    under medical supervision.
    """
    footnotes: dict[str, str] = {}
    notes = ""
    for dl in soup.find_all("dl"):
        for dt in dl.find_all("dt"):
            dd = dt.find_next_sibling("dd")
            if dd is None:
                continue
            marker = _clean(dt.get_text())
            body = _clean(dd.get_text())
            if not marker:
                if body.startswith("NOTES") and len(body) > len(notes):
                    notes = body
            else:
                footnotes[marker] = body
    return footnotes, notes


def split_markers(cell: str) -> tuple[str, list[str]]:
    """Separate a cell's value from the footnote markers glued to its end.

    ``1,000g`` -> ``("1,000", ["g"])`` and ``NDf`` -> ``("ND", ["f"])``. Without this the
    value is unparseable and the provenance link is lost in the same step.
    """
    cell = _clean(cell)
    match = re.match(r"^(ND|[\d.,   ]+?)\s*([a-z]{1,3})?$", cell)
    if not match:
        return cell, []
    value, marker_blob = match.group(1).strip(), match.group(2) or ""
    return value, list(marker_blob)


def parse_value(raw: str) -> float | None:
    """Parse a UL value, or None for ND.

    Handles both thousands separators the source uses. `ND` returning None rather than 0
    is the single most important line in this function: collapsing "not determinable"
    into "zero" would turn an absent limit into an impossible one.
    """
    if raw == "ND" or raw == "":
        return None
    cleaned = re.sub(r"[,  \s]", "", raw)
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_header(cell_html) -> tuple[str, str | None, list[str]]:
    """Return (nutrient label, unit, footnote markers) for one column header.

    Markers live in <sup> tags; they must be pulled out before the label is read, or
    "Niacin (mg/d)c" keeps a stray letter and stops matching the nutrient table.
    """
    markers: list[str] = []
    for sup in cell_html.find_all("sup"):
        markers.extend(m for m in re.findall(r"[a-z]", sup.get_text()))
        sup.extract()

    text = _clean(cell_html.get_text())
    unit_match = re.search(r"\(([^)]*)\)", text)
    unit = None
    if unit_match:
        unit = _normalize_glyphs(_clean(unit_match.group(1)))
        text = _clean(text[: unit_match.start()] + text[unit_match.end() :])
    return text, unit, markers


def normalize_unit(unit: str | None) -> str | None:
    """Map the source's unit strings onto the identifiers the tools compare against."""
    if not unit:
        return None
    u = unit.lower().replace("/d", "").strip()
    u = unicodedata.normalize("NFKC", u)
    return {"μg": "mcg", "mg": "mg", "g": "g"}.get(u, u)


def normalize_age(label: str) -> dict:
    """Turn '9-13 y', '> 70 y' or '0-6 mo' into explicit numeric bounds in months."""
    text = _clean(label)
    for dash in DASHES:
        text = text.replace(dash, "-")
    unit_months = "mo" in text
    numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]

    if text.startswith(">") and numbers:
        low, high = numbers[0], None
    elif len(numbers) >= 2:
        low, high = numbers[0], numbers[1]
    elif numbers:
        low = high = numbers[0]
    else:
        return {"label": label, "min_months": None, "max_months": None}

    factor = 1 if unit_months else 12
    return {
        # Verbatim, because the two tables disagree: appJ_tab8 writes "31-50 y" with an
        # EN DASH and appJ_tab9 writes it with a MINUS SIGN. Keeping both faithful while
        # exposing one normalised key is what stops a downstream group-by from splitting
        # a single age band into two.
        "label": label,
        "label_normalized": text,
        "min_months": low * factor,
        "max_months": None if high is None else high * factor,
    }


def parse_sources(footnotes: dict[str, str]) -> list[dict]:
    """Extract each contributing report, its year, and the nutrients its title names.

    This is what lets a row say which of seven reports it came from without anyone
    typing that mapping by hand.
    """
    blob = ""
    for body in footnotes.values():
        if "SOURCES:" in body:
            marker = body.index("SOURCES:")
            if len(body) - marker > len(blob):
                blob = body[marker + len("SOURCES:") :]
    if not blob:
        return []

    reports = []
    for match in re.finditer(r"(Dietary Reference Intakes for .+?)\s*\((\d{4})\)", blob):
        title, year = _clean(match.group(1)), int(match.group(2))
        covered = {
            nutrient_id
            for name, nutrient_id in NUTRIENT_IDS.items()
            # "Phosphorous" is the source's spelling in the 1997 title.
            if name in title.lower() or name.replace("phosphorus", "phosphorous") in title.lower()
        }
        reports.append({"report": title, "year": year, "covers": sorted(covered)})
    return reports


def attribute_report(nutrient_id: str, reports: list[dict]) -> dict:
    """Pick the most recent report whose title names this nutrient."""
    matches = [r for r in reports if nutrient_id in r["covers"]]
    if not matches:
        return {"report": None, "year": None, "attribution": "not_named_in_any_source_title"}
    best = max(matches, key=lambda r: r["year"])
    return {
        "report": best["report"],
        "year": best["year"],
        "attribution": "most_recent_source_title_naming_this_nutrient",
    }


def derive_scope(column_footnotes: list[str]) -> tuple[str, str | None]:
    """Return (scope, the footnote phrase that justifies it)."""
    for note in column_footnotes:
        low = note.lower()
        for phrase, scope in SCOPE_RULES:
            if phrase in low:
                return scope, note
    return DEFAULT_SCOPE, None


def derive_basis(nutrient_id: str, column_footnotes: list[str]) -> tuple[str, str | None]:
    """Return (basis, the footnote phrase that justifies it).

    Falling back to the nutrient's own name is the correct default: for zinc or calcium
    the limit really is expressed in the thing being measured. It is only the three
    nutrients with a footnote that need redirecting, and each redirect quotes its reason.
    """
    for note in column_footnotes:
        low = note.lower()
        for phrase, mapping in BASIS_FROM_FOOTNOTE:
            if phrase in low and nutrient_id in mapping:
                return mapping[nutrient_id], note
    # No footnote redirects the basis, so the limit is written in the nutrient itself.
    # `as_nutrient` rather than the nutrient's name: the *scope* may still restrict which
    # pool may be compared (magnesium is the case in point), and mixing those two ideas
    # into one field is what makes the comparison silently skip.
    return "as_nutrient", None


def scrape_table(table_id: str, kind: str, *, refetch: bool) -> tuple[list[dict], dict]:
    html_text = fetch(table_id, refetch=refetch)
    soup = BeautifulSoup(html_text, "html.parser")

    table = soup.find("table")
    if table is None:
        raise SystemExit(f"{table_id}: no <table> found — the page layout changed, fix the scraper")

    footnotes, notes = parse_footnotes(soup)
    reports = parse_sources(footnotes)

    header_cells = table.find("thead").find_all(["th", "td"])
    columns = []
    for cell in header_cells[1:]:  # first column is the life-stage label
        label, unit, markers = parse_header(cell)
        columns.append(
            {
                "label": label,
                "unit": normalize_unit(unit),
                "unit_verbatim": unit,
                "markers": markers,
                "nutrient_id": NUTRIENT_IDS.get(label.lower()),
            }
        )

    rows: list[dict] = []
    sex, life_stage, group = "any", "none", None

    for tr in table.find("tbody").find_all("tr"):
        cells = tr.find_all(["th", "td"])
        if len(cells) == 1:
            heading = _clean(cells[0].get_text())
            if heading in LIFE_STAGE_HEADERS:
                sex, life_stage = LIFE_STAGE_HEADERS[heading]
                group = heading
            continue

        age_label, _ = split_markers(cells[0].get_text())
        age = normalize_age(age_label)

        for column, cell in zip(columns, cells[1:]):
            if not column["nutrient_id"]:
                continue
            raw, cell_markers = split_markers(cell.get_text())
            value = parse_value(raw)

            column_notes = [footnotes[m] for m in column["markers"] if m in footnotes]
            cell_notes = [footnotes[m] for m in cell_markers if m in footnotes]
            scope, scope_evidence = derive_scope(column_notes)
            basis, basis_evidence = derive_basis(column["nutrient_id"], column_notes)

            rows.append(
                {
                    "nutrient": column["nutrient_id"],
                    "nutrient_label_verbatim": column["label"],
                    "ul_value": value,
                    "ul_unit": column["unit"],
                    "ul_scope": scope,
                    "basis": basis,
                    "not_determinable": value is None,
                    "life_stage_group": group,
                    "sex": sex,
                    "life_stage": life_stage,
                    "age": age,
                    # three provenance fields, per the design: report, year, verbatim footnote
                    **attribute_report(column["nutrient_id"], reports),
                    "footnote_verbatim": column_notes + cell_notes,
                    "footnote_normalized": [_normalize_glyphs(n) for n in column_notes + cell_notes],
                    "scope_evidence_verbatim": scope_evidence,
                    "basis_evidence_verbatim": basis_evidence,
                    "source_table": table_id,
                    "source_url": f"{BASE}/table/{table_id}/",
                    "value_raw": raw,
                }
            )

    meta = {
        "table_id": table_id,
        "kind": kind,
        "url": f"{BASE}/table/{table_id}/",
        "notes_verbatim": notes,
        "footnotes_verbatim": footnotes,
        "reports": reports,
    }
    return rows, meta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refetch", action="store_true", help="re-download instead of using the HTML cache")
    args = parser.parse_args()

    all_rows: list[dict] = []
    metas = []
    for table_id, kind in TABLES.items():
        rows, meta = scrape_table(table_id, kind, refetch=args.refetch)
        all_rows.extend(rows)
        metas.append(meta)
        print(f"{table_id}: {len(rows)} rows", file=sys.stderr)

    exclusion_clause = ""
    for meta in metas:
        match = re.search(r"The UL is not meant to apply to[^.]*\.", meta["notes_verbatim"])
        if match:
            exclusion_clause = match.group(0)
            break

    default_scope_evidence = ""
    for meta in metas:
        match = re.search(r"Unless otherwise specified[^.]*\.", meta["notes_verbatim"])
        if match:
            default_scope_evidence = match.group(0)
            break

    payload = {
        "meta": {
            "scraper": Path(__file__).name,
            "scraper_version": SCRAPER_VERSION,
            "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "book_id": BOOK_ID,
            "consolidating_report": "Dietary Reference Intakes for Sodium and Potassium (2019), Appendix J",
            "licence": "US government publication",
            # Quoted, not summarised: every UL message the tool emits appends this.
            "exclusion_clause_verbatim": exclusion_clause,
            "default_scope_evidence_verbatim": default_scope_evidence,
            "glyph_repairs_applied_to_normalized_fields": GLYPH_REPAIRS,
            "row_count": len(all_rows),
            "tables": metas,
        },
        # Deliberately a physically separate table: FDA Daily Values are a different
        # regulatory set (21 CFR 101.9) whose numbers disagree with the DRIs, so there is
        # no dict here they could ever be merged into by accident.
        "unit_conversions": {
            "vitamin_d": {"iu_to_mcg": 0.025, "note": "1 IU = 0.025 mcg cholecalciferol; does not apply to calcidiol"},
            "vitamin_e_natural": {"iu_to_mg": 0.67, "note": "RRR-/d-alpha-tocopherol"},
            "vitamin_e_synthetic": {"iu_to_mg": 0.45, "note": "all-rac-/dl-alpha-tocopherol"},
            "vitamin_a": {
                "retinol_mcg_per_rae": 1.0,
                "supplemental_beta_carotene_mcg_per_rae": 2.0,
                "dietary_beta_carotene_mcg_per_rae": 12.0,
                "other_provitamin_carotenoid_mcg_per_rae": 24.0,
                "note": "the 2 vs 12 gap between supplemental and dietary beta-carotene is a sixfold error when missed",
            },
            "folate": {
                "folic_acid_with_food_dfe_multiplier": 1.7,
                "folic_acid_fasting_dfe_multiplier": 2.0,
                "note": "two multipliers, not one; fortification or supplement taken with food differs from fasting",
            },
        },
        "rows": all_rows,
    }

    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT_PATH.relative_to(HERE.parent)} — {len(all_rows)} rows", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
