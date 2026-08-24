"""T43: three consecutive writes of the same verdict give byte-identical note content.

`agent/verdict_writer.py` names this file directly: its own docstring claims "three
consecutive writes of the same verdict produced byte-identical content, which is what
`test_idempotent_write.py` asserts" — a claim that was true, verified by hand against a
live vault, and untested by anything that runs with `make test`.

`tests/test_verdict_writer.py` already exercises `plan_write`/`apply_write` against a fake
session, but each of its fakes replays one canned response per tool name — it cannot answer
"what does the note look like after the patch actually applies", because nothing in it
applies a patch. This file's fake vault does: it holds real note content, and a `vault_patch`
call actually mutates it, so a second `plan_write` sees what the first `apply_write` left
behind. That is the only way to test the round trip rather than the two halves separately.

Comparing raw `vault_read` output between runs would be the wrong test: it carries the
document's `stat.mtime`, which changes on every write regardless of content. This compares
the rendered note text instead — the thing a human actually reads.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from agent.verdict_writer import VERDICT_HEADING, apply_write, plan_write

PATH = "daily/2026-08-23.md"
# A realistic note: an H1 whose text is the date, human-authored sections, and the verdict
# heading last — the same shape demo-vault/daily/*.md ships. No demo date decides anything
# below; it only appears as vault content, which the AST scan in test_no_demo_branches.py
# does not and should not flag.
PREAMBLE = (
    "# 2026-08-23\n\n"
    "## Їжа\n- 08:15 вівсянка на молоці з бананом\n\n"
    "## Нотатки\nСпав погано.\n\n"
    f"## {VERDICT_HEADING}\n"
)


@dataclass
class _Block:
    text: str


@dataclass
class _Result:
    is_error: bool
    content: list


@dataclass
class _MutableVault:
    """A fake session whose `vault_patch` actually changes what later calls see.

    Behaviourally faithful to the three calls `verdict_writer` makes, and to nothing else:
    `vault_get_document_map` reports a version that changes on every successful patch,
    `vault_read` with `scope: content` returns exactly the verdict section's body, and
    `vault_patch` refuses when `ifMatch` is stale — the same contract `docs/obsidian_contract.md`
    records from the live plugin.
    """

    preamble: str
    verdict_body: str = ""
    version: int = 0
    calls: list = field(default_factory=list)

    def full_note(self) -> str:
        return self.preamble + self.verdict_body

    async def call_tool(self, name: str, args: dict):
        self.calls.append((name, dict(args)))
        if name == "vault_get_document_map":
            payload = {
                "version": str(self.version),
                "headings": {"2026-08-23": {"Їжа": {}, "Нотатки": {}, VERDICT_HEADING: {}}},
            }
            return _Result(False, [_Block(json.dumps(payload))])
        if name == "vault_read":
            return _Result(False, [_Block(json.dumps({"content": self.verdict_body}))])
        if name == "vault_patch":
            if args["ifMatch"] != str(self.version):
                return _Result(True, [_Block(f"stale version: expected {self.version}")])
            self.verdict_body = args["content"]
            self.version += 1
            return _Result(False, [_Block("ok")])
        raise AssertionError(f"unstubbed tool: {name}")


async def _write(vault: _MutableVault, verdict: str) -> None:
    plan = await plan_write(vault, PATH, verdict)
    await apply_write(vault, plan)


def test_three_writes_of_the_same_verdict_are_byte_identical() -> None:
    import asyncio

    verdict = "- Залишок 378 ккал при дефіциті 250 ккал\n- PROTEIN_FLOOR_BREACH: 69.4 г\n"
    vault = _MutableVault(preamble=PREAMBLE)

    async def run() -> list[str]:
        snapshots = []
        for _ in range(3):
            await _write(vault, verdict)
            snapshots.append(vault.full_note())
        return snapshots

    snapshots = asyncio.run(run())

    assert snapshots[0] == snapshots[1] == snapshots[2], "content diverged across repeats"
    assert snapshots[0].startswith(PREAMBLE.split(f"## {VERDICT_HEADING}")[0]), (
        "everything outside the verdict heading must be untouched"
    )
    assert vault.version == 3, "each write must actually be applied, not silently skipped"


def test_a_changed_verdict_still_leaves_everything_else_untouched() -> None:
    """Idempotent on repeat, and scoped on change: two different guarantees, one test each."""
    import asyncio

    vault = _MutableVault(preamble=PREAMBLE)

    async def run() -> tuple[str, str]:
        await _write(vault, "- перший вердикт\n")
        first = vault.full_note()
        await _write(vault, "- другий, інший вердикт\n")
        second = vault.full_note()
        return first, second

    first, second = asyncio.run(run())
    before_heading = PREAMBLE.split(f"## {VERDICT_HEADING}")[0]
    assert first.startswith(before_heading)
    assert second.startswith(before_heading)
    assert first != second, "a changed verdict must actually change the note"
