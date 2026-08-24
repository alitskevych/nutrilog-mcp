#!/usr/bin/env python3
"""Restore the demo to the state the repository committed. Run before every rehearsal.

Why this exists at all
----------------------
Without it a rehearsal teaches the system the phrasings it is about to be asked about. The
alias store learns «мигдаль жменя» on the first run, and at the defence the branch that was
supposed to miss, offer candidates and wait for a confirmation silently resolves at
confidence 1.0 instead. The most convincing sixty seconds of the demo — a miss, a
confirmation, a re-run at full confidence — is exactly the part that stops working, and it
stops working *quietly*.

The same applies to the notes: once a verdict has been written into a day, the next run
patches an already-written section rather than an empty one. Those are different tests.

What it touches
---------------
Three things, all inside the repository, none of them a source file:

* `data/ledger.sqlite` — deleted. Aliases and day entries both live there, and the store is
  meant to ship empty.
* `demo-vault/daily/*.md` — restored from `demo-vault/pristine/daily/`.
* `demo-vault/profile.md`, `pantry.md`, `supplements.md`, `profile-incomplete.md` — same.

It verifies afterwards rather than assuming: every restored note must carry an empty verdict
section, and the ledger must be gone. A reset that half worked is worse than none, because
it looks done.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VAULT = ROOT / "demo-vault"
PRISTINE = VAULT / "pristine"
LEDGER = ROOT / "data" / "ledger.sqlite"
VERDICT_HEADING = "## Вердикт"


def _restore() -> list[str]:
    """Copy every pristine note over its live counterpart, returning what changed."""
    if not PRISTINE.exists():
        raise SystemExit(f"no pristine copies at {PRISTINE} — nothing to restore from")

    touched: list[str] = []
    for source in sorted(PRISTINE.rglob("*.md")):
        if source.name == "README.md":
            continue
        target = VAULT / source.relative_to(PRISTINE)
        target.parent.mkdir(parents=True, exist_ok=True)
        before = target.read_bytes() if target.exists() else None
        shutil.copyfile(source, target)
        if before != target.read_bytes():
            touched.append(str(target.relative_to(ROOT)))
    return touched


def _clear_ledger() -> bool:
    """Delete the ledger. The alias store ships empty, so absence is the clean state."""
    removed = False
    for path in (LEDGER, LEDGER.with_suffix(".sqlite-journal")):
        if path.exists():
            path.unlink()
            removed = True
    return removed


def _verify() -> list[str]:
    """Confirm the reset actually landed. A half-done reset looks done."""
    problems: list[str] = []
    if LEDGER.exists():
        problems.append(f"{LEDGER.relative_to(ROOT)} still exists")

    daily = sorted((VAULT / "daily").glob("*.md"))
    if not daily:
        problems.append("no daily notes in the vault")
    for note in daily:
        text = note.read_text(encoding="utf-8")
        if VERDICT_HEADING not in text:
            problems.append(f"{note.name} has no '{VERDICT_HEADING}' section to write into")
            continue
        body = text.split(VERDICT_HEADING, 1)[1].strip()
        if body:
            problems.append(
                f"{note.name} still carries a verdict ({len(body)} chars) — "
                "the committed state must be an empty section"
            )
    for required in ("profile.md", "profile-incomplete.md", "pantry.md", "supplements.md"):
        if not (VAULT / required).exists():
            problems.append(f"{required} is missing from the vault")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reset-state", description=__doc__)
    parser.add_argument("--quiet", action="store_true", help="only report problems")
    args = parser.parse_args(argv)

    touched = _restore()
    ledger_removed = _clear_ledger()
    problems = _verify()

    if not args.quiet:
        print(f"restored {len(touched)} note(s) from pristine" + (f": {', '.join(touched)}" if touched else " (already identical)"))
        print("ledger deleted" if ledger_removed else "ledger was already absent")

    if problems:
        print("\nreset did not land cleanly:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    if not args.quiet:
        print("verified: every daily note has an empty verdict section, ledger is gone")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
