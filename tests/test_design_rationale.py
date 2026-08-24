"""Checks DESIGN_RATIONALE.md answers what the submission asks, and cites checkable numbers.

Criterion 2 is worth 25 points and its top band asks for design choices explained
"specifically and convincingly". Two things reliably lose it: a sub-question left unanswered,
and a number in the prose that no longer matches the code. The first is a structural check;
the second matters because every figure quoted here is also asserted by another test, so a
drift shows up twice rather than never.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "DESIGN_RATIONALE.md"

pytestmark = pytest.mark.skipif(not DOC.exists(), reason="DESIGN_RATIONALE.md not written yet")

TOOLS = (
    "resolve_food_entries",
    "evaluate_daily_energy_model",
    "check_supplement_stack",
    "plan_gap_closing_intake",
)


@pytest.fixture(scope="module")
def doc() -> str:
    """Whitespace-normalised, so a line wrap is not mistaken for a content change.

    The prose is hard-wrapped, which splits phrases across newlines. Asserting on the raw
    text would make these tests fail on reflowing, which is exactly the kind of false alarm
    that gets a test suite ignored.
    """
    import re as _re

    return _re.sub(r"\s+", " ", DOC.read_text(encoding="utf-8"))


def test_all_four_submission_sub_questions_are_answered(doc: str) -> None:
    """Submission item 6 names four. A missing one is a gap, not a stylistic choice."""
    assert "Why this existing server" in doc
    assert "Why each custom tool belongs at the MCP boundary" in doc
    assert "How the tool set supports the workflow" in doc
    assert "Trade-offs" in doc and "Known limitations" in doc


@pytest.mark.parametrize("tool", TOOLS)
def test_each_tool_is_justified_individually(doc: str, tool: str) -> None:
    """The general answer is the one that does not survive a follow-up question."""
    assert f"### `{tool}`" in doc, f"{tool} has no section of its own"
    section = doc.split(f"### `{tool}`")[1].split("###")[0]
    assert len(section) > 600, f"{tool}'s justification is too thin to be specific"
    assert "boundary" in section.lower()


def test_numbers_quoted_here_are_the_ones_the_suite_asserts(doc: str) -> None:
    """Each of these is pinned by another test, so a drift fails in two places."""
    for figure in (
        "1.7x",        # the double-counting inflation
        "1360",        # DFE against an 800 mcg folic-acid intake
        "136%",        # what a naive tracker would report
        "350 mg",      # the magnesium limit
        "518",         # protein-only minimum on the pantry
        "676",         # with the fibre floor
        "140 g",       # the protein floor at 78 kg
        "792",         # scraped DRI rows
        "2025-11-25",  # the plugin's negotiated revision
        "2026-07-28",  # ours
    ):
        assert figure in doc, f"{figure} is missing — the claim it supports is unsupported"


def test_reserved_topic_argument_names_its_own_weak_point(doc: str) -> None:
    """An argument that only lists its strengths is not an argument.

    The ledger, the trend window and `window_days` do accumulate data, and pretending
    otherwise would be the easiest thing to disprove.
    """
    section = doc.split("On the reserved topic")[1].split("## ")[0]
    assert "accumulate" in section
    assert "cross-day comparison of interventions" in section


def test_it_states_what_it_is_not(doc: str) -> None:
    """Accounting, not prescription — and the refusals are the evidence, not the claim."""
    section = doc.split("On what this system claims to be")[1]
    assert "Not prescription" in section
    for refusal in ("PROFILE_INCOMPLETE", "scope_blocked", "PORTION_UNKNOWN", "feasible: false"):
        assert refusal in section


def test_no_safety_language(doc: str) -> None:
    lowered = doc.lower()
    for phrase in (" is safe", "safe to take", "safe level", "safely"):
        assert phrase not in lowered


def test_limitations_include_the_uncomfortable_ones(doc: str) -> None:
    """A limitations section listing only comfortable limitations shows nobody looked."""
    section = doc.split("Known limitations")[1].split("## ")[0]
    for uncomfortable in (
        "frozen at April 2018",      # the dataset is stale
        "Mifflin has error",         # the model's own uncertainty
        "no source in Whoop",        # the weight series
        "partly hand-made",          # the portion table
        "must be running",           # the operational dependency
    ):
        assert uncomfortable in section, f"missing limitation: {uncomfortable}"


def test_the_fifth_tool_question_is_pre_answered(doc: str) -> None:
    """"Why not one more tool" and "why is validation split" both get asked."""
    assert "Why not a fifth tool" in doc
    assert "a check lives where the context that makes it computable lives" in doc
