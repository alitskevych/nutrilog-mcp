"""Writes the verdict back into the day's note through the Obsidian connection.

Why a scoped patch and not a whole-file write
---------------------------------------------
The design originally assumed the plugin could only replace a whole note, and built a
guard around that: comment markers plus a refusal if the note looked suspiciously short.
Checking the live contract showed the assumption was wrong — `vault_patch` edits one
addressed node — so the guard is gone and the boundary is now structural:

* the patch targets the heading path ending in `Вердикт`, so nothing outside that section
  is reachable by this code path at all. Verified on a live vault: the food list and the
  human notes came back byte-identical while the verdict section changed;
* `ifMatch` carries the document version from the map read moments earlier. If the note
  changed in between — the user typing in Obsidian while the agent runs — the patch fails
  **without modifying the file**, and the error says which version it expected;
* `replace` is naturally idempotent. Three consecutive writes of the same verdict produced
  byte-identical content, which is what `test_idempotent_write.py` asserts.

"It is a scoped patch, and here is the concurrency token" is a stronger answer to
"identify a side effect" than "it is a full replacement, and here is my heuristic".

Nothing here decides *what* the verdict says. It only puts it where it belongs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from mcp import ClientSession

# The section the agent owns. Everything else in the note is the human's, and this is the
# only name this module knows — no date and no filename appears in any condition here.
VERDICT_HEADING = "Вердикт"


class VerdictWriteRefused(RuntimeError):
    """The write was not attempted, or was rejected before it changed anything."""


@dataclass(frozen=True)
class WritePlan:
    """What a write would do, resolved against the note as it currently stands."""

    path: str
    heading_path: list[str]
    version: str
    previous: str
    proposed: str

    @property
    def unchanged(self) -> bool:
        return self.previous.strip() == self.proposed.strip()

    def diff(self) -> str:
        """A minimal before/after for `--dry-run`, which is the honest side-effect answer."""
        lines = [f"--- {self.path} :: {' > '.join(self.heading_path)} (version {self.version})"]
        if self.unchanged:
            lines.append("    (no change)")
            return "\n".join(lines)
        for line in self.previous.splitlines() or [""]:
            lines.append(f"  - {line}")
        for line in self.proposed.splitlines():
            lines.append(f"  + {line}")
        return "\n".join(lines)


def _payload(result) -> str:
    """The plugin returns a JSON string inside a text block — it declares no outputSchema."""
    return "".join(getattr(block, "text", "") for block in (result.content or []))


def _find_heading_path(headings: dict, wanted: str) -> list[str] | None:
    """Depth-first search for the wanted heading, returning its full path from the top.

    The path is discovered rather than assumed because it depends on the note's own
    structure: the verdict heading sits under the note's H1, whose text is the date. Hard
    boundary: that date must never appear in a condition, so it is read, not written.
    """
    for name, children in headings.items():
        if name == wanted:
            return [name]
        if isinstance(children, dict):
            below = _find_heading_path(children, wanted)
            if below is not None:
                return [name, *below]
    return None


async def plan_write(session: ClientSession, path: str, verdict: str) -> WritePlan:
    """Resolve where the verdict goes and what it would replace. Writes nothing."""
    map_result = await session.call_tool("vault_get_document_map", {"path": path})
    if map_result.is_error:
        raise VerdictWriteRefused(f"cannot read the document map for {path}: {_payload(map_result)}")
    try:
        document = json.loads(_payload(map_result))
    except json.JSONDecodeError as error:
        raise VerdictWriteRefused(f"document map for {path} was not JSON: {error}") from error

    version = document.get("version")
    if not version:
        raise VerdictWriteRefused(
            f"{path} has no version token, so the write cannot be made conditional — "
            "refusing rather than risking a blind overwrite"
        )

    heading_path = _find_heading_path(document.get("headings") or {}, VERDICT_HEADING)
    if heading_path is None:
        raise VerdictWriteRefused(
            f"{path} has no '{VERDICT_HEADING}' heading. The agent writes only into that "
            "section, so a note without it is left alone rather than appended to."
        )

    previous = ""
    read = await session.call_tool(
        "vault_read",
        {"path": path, "targetType": "heading", "target": heading_path, "scope": "content"},
    )
    if not read.is_error:
        body = _payload(read)
        try:
            previous = json.loads(body).get("content", body)
        except json.JSONDecodeError:
            previous = body

    return WritePlan(path, heading_path, version, previous, verdict)


async def apply_write(session: ClientSession, plan: WritePlan) -> str:
    """Apply the patch, conditional on the version the plan was built against."""
    result = await session.call_tool(
        "vault_patch",
        {
            "path": plan.path,
            "targetType": "heading",
            "target": plan.heading_path,
            "operation": "replace",
            "scope": "content",
            "content": plan.proposed,
            # If the note moved under us, fail without touching it. The message names both
            # versions, which is what makes the failure actionable rather than mysterious.
            "ifMatch": plan.version,
        },
    )
    if result.is_error:
        raise VerdictWriteRefused(f"patch rejected: {_payload(result)}")
    return f"{plan.path} :: {' > '.join(plan.heading_path)} updated at version {plan.version}"
