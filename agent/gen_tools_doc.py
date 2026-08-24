#!/usr/bin/env python3
"""Generate `docs/tools.md` from the live custom server plus a prose sidecar.

Why generated rather than written
---------------------------------
Part C wants eight rows per tool, four of which are machine-readable: the name, the
model-facing description, and both schemas. Typing those by hand guarantees they drift from
the code, and documentation that contradicts behaviour is the rubric's lowest band. So they
are pulled from a running server over MCP — not introspected from the module, because what
matters is what is actually served.

Why the prose lives in a sidecar
--------------------------------
The other four rows — purpose, error conditions, side effects, example — cannot be
generated. If they lived in `tools.md` the generator would have to parse its own output to
preserve them, and the first regeneration that got the parsing slightly wrong would silently
delete somebody's writing. After that nobody runs the generator again, and the drift the
generator existed to prevent happens anyway.

So `docs/tools_prose.toml` holds the prose, keyed by tool name, and this script only ever
writes `docs/tools.md`. A tool with no prose yet renders as an explicit TODO, so gaps are
visible in the output instead of being absent from it.

Usage
-----
    make server                      # in another terminal
    uv run python -m agent.gen_tools_doc
"""

from __future__ import annotations

import asyncio
import json
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from agent.connections import negotiated_revision, nutrilog_spec, open_session

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
PROSE_PATH = DOCS / "tools_prose.toml"
OUT_PATH = DOCS / "tools.md"

PROSE_ROWS = ("purpose", "error_conditions", "side_effects", "example")
SCHEMAS_PATH = DOCS / "tools_schemas.json"
TODO = "**TODO** — not written yet. Add it under this tool's key in `docs/tools_prose.toml`."


def _load_prose() -> dict:
    if not PROSE_PATH.exists():
        return {}
    return tomllib.loads(PROSE_PATH.read_text(encoding="utf-8"))


def _ref_name(spec: dict) -> str | None:
    """The `$defs` entry a property points at, if it points at one."""
    for candidate in (spec, *(spec.get("anyOf") or []), spec.get("items") or {}):
        ref = candidate.get("$ref") if isinstance(candidate, dict) else None
        if ref and ref.startswith("#/$defs/"):
            return ref.split("/")[-1]
    return None


def _field_rows(schema: dict, *, defs: dict | None = None) -> list[str]:
    """One schema level as a table, naming any nested model it points at.

    Nested models are rendered as their own tables rather than dumped as JSON: the earlier
    version inlined the full schema and produced a 3700-line document that was mostly
    braces, while the tables that were supposed to be read showed only the top level. The
    machine-readable form still ships, in `tools_schemas.json`.
    """
    required = set(schema.get("required") or [])
    rows = ["| Field | Type | Required | Constraints / default |", "|---|---|---|---|"]
    referenced: list[str] = []
    for name, spec in (schema.get("properties") or {}).items():
        kind = spec.get("type") or ("$ref" if "$ref" in spec else "")
        if "anyOf" in spec:
            kind = " \\| ".join(
                option.get("type", "$ref") for option in spec["anyOf"]
            )
        if kind == "array" and isinstance(spec.get("items"), dict):
            inner = spec["items"].get("type") or "$ref"
            kind = f"array[{inner}]"
        limits = []
        for key in ("enum", "minimum", "maximum", "exclusiveMinimum", "minItems", "maxItems",
                    "minLength", "maxLength", "pattern", "default"):
            if key in spec:
                value = spec[key]
                limits.append(f"`{key}`: {json.dumps(value, ensure_ascii=False)}"
                              if not isinstance(value, str) else f"`{key}`: `{value}`")
        nested = _ref_name(spec)
        if nested:
            referenced.append(nested)
            if kind.startswith("array"):
                kind = f"{kind}[{nested}]"
            else:
                # Keep the nullability. `anyOf: [{$ref: Reconciliation}, {type: null}]` was
                # rendered as plain `Reconciliation`, so four fields that are required AND
                # nullable — the whole empty-success class of this server — read as "always
                # a value". Which is the opposite of what the schema promises, in the
                # document written to prove the schemas say what the tools do.
                nullable = any(
                    option.get("type") == "null" for option in (spec.get("anyOf") or [])
                )
                kind = f"{nested} \\| null" if nullable else nested
        rows.append(
            f"| `{name}` | {kind or '—'} | {'**yes**' if name in required else 'no'} "
            f"| {', '.join(limits) or '—'} |"
        )
    if defs is not None:
        defs.setdefault("_referenced", []).extend(referenced)
    return rows


def _nested_tables(schema: dict) -> list[str]:
    """Every `$defs` entry, in the order first referenced, each as its own table.

    Enums are listed inline: a table with one column of values is noise, and the values are
    the whole content.
    """
    definitions = schema.get("$defs") or {}
    if not definitions:
        return []
    lines = ["", "**Nested models**", ""]
    for name, definition in definitions.items():
        if "enum" in definition:
            values = ", ".join(f"`{value}`" for value in definition["enum"])
            lines += [f"`{name}` — enum: {values}", ""]
            continue
        lines += [f"`{name}`", ""]
        lines += _field_rows(definition)
        lines += [""]
    return lines


def render(tools: list[dict], prose: dict, meta: dict) -> str:
    lines = [
        "# Custom MCP server — tool contracts",
        "",
        "Eight rows per tool, as Part C requires. **Four of them are generated** from a "
        "running server, so they cannot disagree with what it serves:",
        "",
        "| Row | Source |",
        "|---|---|",
        "| Name | `tools/list` |",
        "| Model-facing description | `tools/list`, verbatim |",
        "| Input schema | `tools/list`, verbatim |",
        "| Output schema | `tools/list`, verbatim |",
        "| Purpose | `docs/tools_prose.toml`, hand-written |",
        "| Error conditions | `docs/tools_prose.toml`, hand-written |",
        "| Side effects | `docs/tools_prose.toml`, hand-written |",
        "| Example | `docs/tools_prose.toml`, hand-written |",
        "",
        "Regenerate with `make gen-docs`. Do not edit the generated rows here — edit the "
        "server, re-run, and they follow. The raw JSON Schemas, exactly as `tools/list` "
        "returns them, are committed beside this file in `tools_schemas.json`.",
        "",
        "| | |",
        "|---|---|",
        f"| Generated at | {meta['generated_at']} |",
        f"| Endpoint | `{meta['endpoint']}` |",
        f"| Negotiated revision | `{meta['revision']}` via `{meta['revision_via']}` |",
        f"| Tools | {len(tools)} |",
        f"| Declaring an output schema | {meta['with_output_schema']} of {len(tools)} |",
        "",
        "---",
        "",
    ]

    for tool in tools:
        name = tool["name"]
        entry = prose.get(name, {})
        input_schema = tool.get("inputSchema") or tool.get("input_schema") or {}
        output_schema = tool.get("outputSchema") or tool.get("output_schema") or {}

        lines += [f"## `{name}`", ""]

        lines += ["### Purpose", "", entry.get("purpose", TODO).strip(), ""]

        lines += [
            "### Model-facing description",
            "",
            "*Verbatim, as exposed through MCP.*",
            "",
            "> " + (tool.get("description") or "(none)").replace("\n", "\n> "),
            "",
        ]

        lines += ["### Input schema", ""]
        lines += _field_rows(input_schema)
        lines += _nested_tables(input_schema)

        lines += ["### Output schema", ""]
        if output_schema:
            lines += _field_rows(output_schema)
            lines += _nested_tables(output_schema)
        else:
            lines += [
                "**None declared.** Part B requires an explicit output schema for every "
                "tool, so this is a defect, not a note.",
                "",
            ]

        lines += ["### Error conditions", "", entry.get("error_conditions", TODO).strip(), ""]
        lines += ["### Side effects", "", entry.get("side_effects", TODO).strip(), ""]
        lines += ["### Example", "", entry.get("example", TODO).strip(), "", "---", ""]

    missing = [
        f"`{tool['name']}`.{row}"
        for tool in tools
        for row in PROSE_ROWS
        if not (prose.get(tool["name"], {}).get(row) or "").strip()
    ]
    lines += [
        "## Generation status",
        "",
        f"Prose rows still to write: **{len(missing)}**"
        + (f" — {', '.join(missing)}" if missing else " — none."),
        "",
    ]
    return "\n".join(lines)


async def generate() -> int:
    spec = nutrilog_spec()
    try:
        async with open_session(spec) as (session, _):
            revision, revision_via = negotiated_revision(session)
            listing = await session.list_tools()
            tools = [
                tool.model_dump(by_alias=True, exclude_none=True) for tool in listing.tools
            ]
    except BaseException as error:  # noqa: BLE001
        print(
            f"cannot reach {spec.url}: {type(error).__name__}. Start the server first: make server",
            file=sys.stderr,
        )
        return 1

    tools.sort(key=lambda tool: tool["name"])
    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "endpoint": spec.url,
        "revision": revision,
        "revision_via": revision_via,
        "with_output_schema": sum(
            1 for tool in tools if tool.get("outputSchema") or tool.get("output_schema")
        ),
    }

    prose = _load_prose()
    OUT_PATH.write_text(render(tools, prose, meta) + "\n", encoding="utf-8")

    # The machine-readable form, kept out of the prose document so the document stays
    # readable — and committed, so a claim about a schema can still be checked against it.
    SCHEMAS_PATH.write_text(
        json.dumps(
            {
                "meta": meta,
                "tools": {
                    tool["name"]: {
                        "description": tool.get("description"),
                        "inputSchema": tool.get("inputSchema") or tool.get("input_schema"),
                        "outputSchema": tool.get("outputSchema") or tool.get("output_schema"),
                    }
                    for tool in tools
                },
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    todo = sum(
        1
        for tool in tools
        for row in PROSE_ROWS
        if not (prose.get(tool["name"], {}).get(row) or "").strip()
    )
    print(
        f"wrote {OUT_PATH.relative_to(ROOT)} — {len(tools)} tools, "
        f"{meta['with_output_schema']} with an output schema, {todo} prose rows outstanding",
        file=sys.stderr,
    )
    return 0


def main() -> int:
    return asyncio.run(generate())


if __name__ == "__main__":
    raise SystemExit(main())
