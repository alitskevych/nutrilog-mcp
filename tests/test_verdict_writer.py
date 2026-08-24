"""Locks the verdict write path, including the parts that only matter when it goes wrong.

The live behaviour was verified against a real vault: the heading path is discovered from
the document map, only the verdict section changes, a repeated write is byte-identical, and
a stale `ifMatch` is rejected without touching the file. What a test can hold onto without
Obsidian running is the logic around those calls — path discovery, the refusals, and the
diff — so that is what lives here.

The refusals are the interesting half. This module can only ever write into one named
section, and every way of not being sure about that has to end in a refusal rather than a
best guess, because the alternative is overwriting somebody's notes.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass

import pytest

from agent.verdict_writer import (
    VERDICT_HEADING,
    VerdictWriteRefused,
    WritePlan,
    _find_heading_path,
    apply_write,
    plan_write,
)


@dataclass
class _Block:
    text: str


@dataclass
class _Result:
    is_error: bool
    content: list


class _FakeSession:
    """Replays canned tool results and records what was sent."""

    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, args: dict):
        self.calls.append((name, args))
        payload = self.responses.get(name, _Result(True, [_Block("not stubbed")]))
        return payload(args) if callable(payload) else payload


def _ok(body) -> _Result:
    return _Result(False, [_Block(body if isinstance(body, str) else json.dumps(body))])


MAP = {
    "version": "abc123",
    "headings": {"2026-08-23": {"Їжа": {}, "Нотатки": {}, "Вердикт": {}}},
}


def test_heading_path_is_discovered_not_constructed() -> None:
    """The verdict heading sits under an H1 whose text is the date.

    Building the path from the date would put a demo date in a code path; reading it from
    the map keeps that out, which is a hard boundary the AST test enforces elsewhere.
    """
    assert _find_heading_path(MAP["headings"], VERDICT_HEADING) == ["2026-08-23", "Вердикт"]


def test_heading_path_search_returns_none_when_absent() -> None:
    assert _find_heading_path({"Day": {"Food": {}}}, VERDICT_HEADING) is None


def test_plan_carries_the_version_it_was_built_against() -> None:
    session = _FakeSession({
        "vault_get_document_map": _ok(MAP),
        "vault_read": _ok({"content": ""}),
    })
    plan = asyncio.run(plan_write(session, "daily/x.md", "verdict body\n"))
    assert plan.version == "abc123"
    assert plan.heading_path == ["2026-08-23", "Вердикт"]


def test_missing_verdict_heading_is_refused_not_appended() -> None:
    """A note without the section is left alone. Appending would invent a place to write."""
    session = _FakeSession({
        "vault_get_document_map": _ok({"version": "v1", "headings": {"Day": {"Food": {}}}}),
    })
    with pytest.raises(VerdictWriteRefused, match=VERDICT_HEADING):
        asyncio.run(plan_write(session, "daily/x.md", "body"))


def test_missing_version_token_is_refused() -> None:
    """Without a version there is no conditional write, so there is no safe write."""
    session = _FakeSession({"vault_get_document_map": _ok({"headings": MAP["headings"]})})
    with pytest.raises(VerdictWriteRefused, match="version"):
        asyncio.run(plan_write(session, "daily/x.md", "body"))


def test_unreadable_document_map_is_refused() -> None:
    session = _FakeSession({"vault_get_document_map": _Result(True, [_Block("404 not found")])})
    with pytest.raises(VerdictWriteRefused, match="document map"):
        asyncio.run(plan_write(session, "daily/missing.md", "body"))


def test_apply_sends_a_scoped_conditional_patch() -> None:
    """Everything in this call is load-bearing, so the whole shape is pinned."""
    session = _FakeSession({"vault_patch": _ok({"ok": True})})
    plan = WritePlan("daily/x.md", ["2026-08-23", "Вердикт"], "abc123", "", "body\n")
    asyncio.run(apply_write(session, plan))

    name, args = session.calls[0]
    assert name == "vault_patch"
    assert args["targetType"] == "heading"
    assert args["target"] == ["2026-08-23", "Вердикт"]
    assert args["operation"] == "replace"
    assert args["scope"] == "content", "a wider scope would reach the human's text"
    assert args["ifMatch"] == "abc123", "an unconditional patch can clobber a concurrent edit"


def test_rejected_patch_raises_rather_than_reporting_success() -> None:
    session = _FakeSession({
        "vault_patch": _Result(True, [_Block("ifMatch precondition failed: expected abc123")])
    })
    plan = WritePlan("daily/x.md", ["d", VERDICT_HEADING], "abc123", "", "body")
    with pytest.raises(VerdictWriteRefused, match="ifMatch"):
        asyncio.run(apply_write(session, plan))


def test_dry_run_diff_shows_both_sides() -> None:
    plan = WritePlan("daily/x.md", ["2026-08-23", "Вердикт"], "abc123", "old line", "new line")
    diff = plan.diff()
    assert "- old line" in diff
    assert "+ new line" in diff
    assert "abc123" in diff, "the version belongs in the diff: it is what the write is conditional on"


def test_dry_run_reports_no_change_when_the_verdict_is_identical() -> None:
    """The second run of an unchanged day should say so rather than show a fake diff."""
    plan = WritePlan("daily/x.md", ["d", VERDICT_HEADING], "v", "same\n", "same\n")
    assert plan.unchanged is True
    assert "(no change)" in plan.diff()


def test_a_write_refusal_reaches_the_caller_through_the_task_group() -> None:
    """Exit 14 was declared in the table and unreachable, and the reason was a wrapper.

    `plan_write` raises inside `async with open_session(...)`, so anyio delivers a
    BaseExceptionGroup and a bare `except VerdictWriteRefused` never matched. The generic
    handler took it, `classify()` had no signature for a refusal, and the run exited 1 as
    UNCLASSIFIED — the one row in the exit-code table that is not a FailureClass, silently
    reachable only in theory. The read path already unpicked groups this way; the write path
    did not.
    """
    from agent.failures import leaves
    from agent.run import render_write_refusal

    refusal = VerdictWriteRefused("pantry.md has no 'Вердикт' heading")
    wrapped = BaseExceptionGroup("unhandled errors in a TaskGroup", [refusal])

    assert not isinstance(wrapped, VerdictWriteRefused), "this is why the bare except missed"
    found = next((leaf for leaf in leaves(wrapped) if isinstance(leaf, VerdictWriteRefused)), None)
    assert found is refusal

    rendered = render_write_refusal(str(found))
    assert "exit 14" in rendered
    assert "no verdict was written to any note" in rendered
    assert "Вердикт" in rendered
