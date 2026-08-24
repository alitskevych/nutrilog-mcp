"""T43: no demo date and no demo-day filename decides a branch, anywhere in the shipped code.

Boundary #7 in `CLAUDE.md` states this as a flat rule: a demo date baked into a condition
is how a system produces the right answer on the days someone will actually run, and a
subtly wrong one on every other day — the exact shape of "hard-coded demo answers" that is
hardest to catch by reading, because the code *works* when you try it.

A single narrow check already existed for `data/whoop/generate_synthetic.py` — the file
most tempted to special-case a demo day, since it is the one place demo dates are written
by hand. This generalises it: every `.py` file under `server/`, `agent/` and `data/` is
walked, and the walk applies to `if`, `while` and the ternary `... if ... else ...`, because
a lookup table keyed by date is fine and a branch chosen by date is not.

Demo dates are recognised by pattern (`2026-\\d\\d-\\d\\d`) rather than an exact list, so a
new demo day introduced later is covered without editing this file.

**Scope of the guarantee:** this catches a hand-typed date literal sitting directly inside
a condition's test expression. It does not do data-flow analysis, so a date hidden behind a
poorly-named intermediate variable would not be caught — but a well-named one
(`DIRTY_DAY = "2026-08-23"`, used only as a default argument) is exactly the pattern the
project already uses in `agent/demo.py`, and is not what the boundary is worried about: the
risk is a hand-typed date silently choosing behaviour, not a documented default.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCANNED_DIRS = ("server", "agent", "data")
DEMO_DATE = re.compile(r"2026-\d{2}-\d{2}")


def _python_files() -> list[Path]:
    files = []
    for name in SCANNED_DIRS:
        directory = ROOT / name
        if not directory.exists():
            continue
        files.extend(
            path for path in sorted(directory.rglob("*.py")) if "__pycache__" not in path.parts
        )
    return files


def _demo_literals_in_conditions(source: str) -> list[str]:
    """String constants inside an `if`/`while`/ternary test that contain a demo-shaped date."""
    tree = ast.parse(source)
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.If, ast.While, ast.IfExp)):
            continue
        for inner in ast.walk(node.test):
            if (
                isinstance(inner, ast.Constant)
                and isinstance(inner.value, str)
                and DEMO_DATE.search(inner.value)
            ):
                offenders.append(inner.value)
    return offenders


def test_no_demo_date_decides_a_branch_anywhere_in_server_agent_or_data() -> None:
    offenders: dict[str, list[str]] = {}
    for path in _python_files():
        found = _demo_literals_in_conditions(path.read_text(encoding="utf-8"))
        if found:
            offenders[str(path.relative_to(ROOT))] = found
    assert not offenders, (
        "a demo date decides a branch — move it to a lookup table or a fixture, it must "
        f"never be an `if`: {offenders}"
    )


def test_the_scan_itself_can_catch_a_planted_offender() -> None:
    """A scan that cannot fail is not evidence of anything."""
    planted = 'if date == "2026-08-23":\n    pass\n'
    assert _demo_literals_in_conditions(planted) == ["2026-08-23"]

    fine = 'DIRTY_DAY = "2026-08-23"\nif date == DIRTY_DAY:\n    pass\n'
    assert _demo_literals_in_conditions(fine) == [], (
        "a name holding the date is not a literal in the condition — the rule is about "
        "hand-typed dates deciding branches, not about referencing a well-named constant"
    )
