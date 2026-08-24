"""Stage one of the run: gather the day's inputs from the vault, or abort.

Everything the custom server later computes traces back to text only Obsidian can supply —
the journal lines, the anthropometry, the declared deficit policy, the pantry, the
supplement stack. That makes this stage the place where the abort rule lives: if the read
fails, the run stops here, before a single call to the custom server.

The rule is not politeness. A verdict computed from a failed read looks complete, and it
would be written into the same note a human is keeping by hand. "The vault is unreachable"
and "today has nothing logged" have to stay distinguishable in the output, and the only way
to guarantee that is to never produce the second while the first is true.

This module reads. It does not interpret: turning "рибні котлетки зі спагеті" into grams is
the custom server's job, and the boundary is the point — the server never touches the vault.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mcp import ClientSession

from agent.failures import AgentAborted, classify, classify_text, describe

DAILY_DIR = "daily"
PROFILE_NOTE = "profile.md"
PANTRY_NOTE = "pantry.md"
SUPPLEMENTS_NOTE = "supplements.md"

# A journal line: "- 13:10 рибні котлетки зі спагеті, зʼїв половину".
JOURNAL_LINE = re.compile(r"^-\s*(?P<time>[01]\d:[0-5]\d|2[0-3]:[0-5]\d)\s+(?P<text>.+?)\s*$")

# "| `weight_kg` | 78 |" and "| 2026-08-22 | 78.1 |" — the profile note is a human table.
TABLE_ROW = re.compile(r"^\|\s*`?(?P<key>[^|`]+?)`?\s*\|\s*(?P<value>[^|]+?)\s*\|")


@dataclass
class DayInputs:
    """Everything the run needs from the vault, and nothing it does not."""

    date: str
    note_path: str
    journal: list[dict] = field(default_factory=list)
    profile: dict = field(default_factory=dict)
    policy: dict = field(default_factory=dict)
    weight_series: list[dict] = field(default_factory=list)
    pantry_raw: str = ""
    supplements_raw: str = ""
    supplement_stack: list[dict] = field(default_factory=list)

    @property
    def empty_journal(self) -> bool:
        """A real answer, and emphatically not the same as a failed read."""
        return not self.journal


def _payload(result) -> str:
    """The plugin returns a JSON string in a text block; it declares no output schema."""
    return "".join(getattr(block, "text", "") for block in (result.content or []))


async def _read(session: ClientSession, path: str, *, stage: str, trace=None) -> str:
    """Read one note, translating any failure into a typed abort.

    Both failure shapes are handled: the transport raising, and the tool reporting an error
    inside a successful response. The plugin does the second for a missing note, and a
    caller that only catches exceptions would read that as an empty note.
    """
    try:
        result = await session.call_tool("vault_read", {"path": path})
    except BaseException as error:  # noqa: BLE001 — re-raised as a typed abort below
        hint = f"{trace.hint()} {path}" if trace is not None else path
        raise AgentAborted(classify(error, hint=hint), describe(error)) from error

    body = _payload(result)
    if result.is_error:
        raise AgentAborted(classify_text(f"{body} {path}"), f"{path}: {body[:180]}")

    import json

    try:
        return json.loads(body).get("content", body)
    except json.JSONDecodeError:
        return body


# "| Vitamin D3 2000 IU | 1 капсула |" under a "## Ранок, 08:30, без жиру" heading.
SLOT_HEADING = re.compile(r"(?P<time>[01]\d:[0-5]\d|2[0-3]:[0-5]\d)")
DOSE_CELL = re.compile(r"^(?P<dose>\d+(?:[.,]\d+)?)\s*(?P<unit>\S+)")
DOSE_UNITS = {
    "капсула": "capsule", "капсули": "capsule", "капсул": "capsule",
    "таблетка": "tablet", "таблетки": "tablet", "таблеток": "tablet",
    "мг": "mg", "мкг": "mcg", "мл": "ml", "г": "g", "мо": "iu",
}


def _parse_supplements(note: str, catalogue: dict[str, str]) -> list[dict]:
    """Turn the supplements note into intake items the tool will accept.

    The note is a human table of label names; `catalogue` maps those names to product ids,
    so a product the note mentions but the catalogue does not carry is simply not sent —
    the tool would report it as `unmatched_products`, and inventing an id to avoid that
    would be inventing a composition too.
    """
    items: list[dict] = []
    slot_time: str | None = None
    with_fat = False

    for line in note.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            heading = stripped[3:]
            found = SLOT_HEADING.search(heading)
            slot_time = found.group("time") if found else None
            with_fat = "з їжею" in heading or "з жиром" in heading
            continue
        match = TABLE_ROW.match(stripped)
        if not match or slot_time is None:
            continue
        label = match.group("key").strip()
        product_id = catalogue.get(label)
        if product_id is None:
            continue
        dose = DOSE_CELL.match(match.group("value").strip())
        if dose is None:
            continue
        unit = DOSE_UNITS.get(dose.group("unit").lower().rstrip("."))
        if unit is None:
            continue
        items.append({
            "product_id": product_id,
            "dose": float(dose.group("dose").replace(",", ".")),
            "unit": unit,
            "time_hhmm": slot_time,
            "with_fat": with_fat,
        })
    return items


def _parse_journal(note: str) -> list[dict]:
    """Journal lines under the food heading, in the order written."""
    entries: list[dict] = []
    in_food = False
    for line in note.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_food = stripped[3:].strip().lower().startswith("їжа")
            continue
        if not in_food:
            continue
        match = JOURNAL_LINE.match(stripped)
        if match:
            entries.append({"raw_text": match.group("text"), "logged_at": match.group("time")})
    return entries


def _parse_profile(note: str) -> tuple[dict, dict, list[dict]]:
    """Split the profile note into anthropometry, declared policy, and the weight series.

    The policy lives in the note rather than in code because it is the user's declaration,
    not the server's physiological claim — and because "change one config value" then means
    editing one table row instead of finding a constant.
    """
    numeric = re.compile(r"^-?\d+(\.\d+)?$")
    profile: dict = {}
    policy: dict = {}
    weights: list[dict] = []
    section = ""

    for line in note.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            section = stripped[3:].strip().lower()
            continue
        match = TABLE_ROW.match(stripped)
        if not match:
            continue
        key, value = match.group("key").strip(), match.group("value").strip()
        if key.lower() in {"поле", "дата", "---"} or set(key) <= {"-", ":"}:
            continue

        if section.startswith("вагова"):
            if re.match(r"^\d{4}-\d{2}-\d{2}$", key) and numeric.match(value):
                weights.append({"date": key, "weight_kg": float(value)})
            continue

        typed: object = value
        if numeric.match(value):
            typed = float(value) if "." in value else int(value)
        elif value.lower() in {"true", "false"}:
            typed = value.lower() == "true"

        if section.startswith("антропометрія"):
            profile[key] = typed
        elif section.startswith("політика"):
            policy[key] = typed
    return profile, policy, weights


async def read_day(
    session: ClientSession, date: str, *, profile_note: str = PROFILE_NOTE, trace=None
) -> DayInputs:
    """Gather the day's inputs. Raises `AgentAborted` on any read failure."""
    note_path = f"{DAILY_DIR}/{date}.md"

    daily = await _read(session, note_path, stage=f"reading the journal for {date}", trace=trace)
    profile_raw = await _read(session, profile_note, stage=f"reading {profile_note}", trace=trace)
    pantry = await _read(session, PANTRY_NOTE, stage=f"reading {PANTRY_NOTE}", trace=trace)
    supplements = await _read(session, SUPPLEMENTS_NOTE, stage=f"reading {SUPPLEMENTS_NOTE}", trace=trace)

    profile, policy, weights = _parse_profile(profile_raw)

    # Label name -> product id, read from the committed catalogue rather than hard-coded, so
    # a rename in the data cannot silently drop a product from the stack.
    from server.sources import loaders

    catalogue = {
        product["label_name"]: product_id
        for product_id, product in loaders.supplement_products().items()
    }

    return DayInputs(
        date=date,
        note_path=note_path,
        journal=_parse_journal(daily),
        profile=profile,
        policy=policy,
        weight_series=weights,
        pantry_raw=pantry,
        supplements_raw=supplements,
        supplement_stack=_parse_supplements(supplements, catalogue),
    )


def render(inputs: DayInputs) -> str:
    """Show what was gathered, and from which note each part came."""
    lines = [f"read {inputs.note_path} through the Obsidian connection", ""]
    lines.append(f"  journal        {len(inputs.journal)} lines")
    for entry in inputs.journal:
        lines.append(f"    {entry['logged_at']}  {entry['raw_text']}")
    if inputs.empty_journal:
        lines.append("    (none — an empty journal is a result, not a failed read)")
    lines.append(f"  profile        {inputs.profile}")
    lines.append(f"  policy         {len(inputs.policy)} declared fields from the note")
    for key, value in inputs.policy.items():
        lines.append(f"    {key} = {value}")
    lines.append(f"  weight series  {len(inputs.weight_series)} points")
    lines.append(f"  pantry         {len(inputs.pantry_raw)} chars")
    lines.append(f"  supplements    {len(inputs.supplements_raw)} chars, "
                 f"{len(inputs.supplement_stack)} products parsed")
    return "\n".join(lines)
