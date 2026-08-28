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

Notes the repository does not own
---------------------------------
Obsidian writes into the same folder. Its `daily-notes` core plugin creates today's note the
first time the vault is opened on a new day, and a stray click leaves an `Untitled.md`
behind. Two bugs came from treating those as ours:

* the verdict check ran over *every* `.md` in `daily/`, so an empty note Obsidian had just
  created failed the reset with "has no '## Вердикт' section" — on the day of a defence, with
  step zero being the first command run;
* `_restore` copied *every* `.md` under `pristine/`, so an `Untitled.md` that landed in the
  reference folder was faithfully propagated into the vault on every reset. The reset was
  creating the mess it exists to clear.

So the managed set is now explicit: the four root notes plus whatever `pristine/daily/`
holds. Anything else is **named and left alone** — not restored, not deleted, and not a
failure. Deleting someone's note is not this script's business, and failing on it makes the
demo hostage to whatever Obsidian did overnight.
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
ROOT_NOTES = ("profile.md", "profile-incomplete.md", "pantry.md", "supplements.md")


def _managed() -> list[Path]:
    """The pristine files this script restores from, and nothing else.

    Named explicitly rather than globbed: a glob over `pristine/` restores whatever happens
    to be sitting there, which is how an accidental `Untitled.md` got copied into the vault
    on every reset.
    """
    wanted = [PRISTINE / name for name in ROOT_NOTES]
    wanted += sorted((PRISTINE / "daily").glob("*.md"))
    return [path for path in wanted if path.exists()]


def _unexpected_pristine() -> list[str]:
    """Files in the reference folder that are not part of the managed set."""
    managed = {path.resolve() for path in _managed()}
    return sorted(
        str(path.relative_to(ROOT))
        for path in PRISTINE.rglob("*.md")
        if path.name != "README.md" and path.resolve() not in managed
    )


def _restore() -> list[str]:
    """Copy every managed pristine note over its live counterpart, returning what changed."""
    if not PRISTINE.exists():
        raise SystemExit(f"no pristine copies at {PRISTINE} — nothing to restore from")

    touched: list[str] = []
    for source in _managed():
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


def _verify() -> tuple[list[str], list[str]]:
    """Confirm the reset landed. Returns (problems, notices).

    A problem means the reset did not do its job and the exit code says so. A notice is
    something true about the vault that this script does not own — the distinction is the
    whole point: an empty note Obsidian created is not a failed reset.
    """
    problems: list[str] = []
    notices: list[str] = []
    if LEDGER.exists():
        problems.append(f"{LEDGER.relative_to(ROOT)} still exists")

    managed_days = {path.name for path in _managed() if path.parent.name == "daily"}
    if not managed_days:
        problems.append("no daily notes in pristine to restore from")

    for name in sorted(managed_days):
        note = VAULT / "daily" / name
        if not note.exists():
            problems.append(f"daily/{name} was not restored")
            continue
        text = note.read_text(encoding="utf-8")
        if VERDICT_HEADING not in text:
            problems.append(f"{name} has no '{VERDICT_HEADING}' section to write into")
            continue
        body = text.split(VERDICT_HEADING, 1)[1].strip()
        if body:
            problems.append(
                f"{name} still carries a verdict ({len(body)} chars) — "
                "the committed state must be an empty section"
            )

    for extra in sorted(path.name for path in (VAULT / "daily").glob("*.md")):
        if extra not in managed_days:
            notices.append(
                f"daily/{extra} is not managed by pristine — left untouched "
                "(Obsidian's daily-notes plugin creates today's note on its own)"
            )
    notices += [f"{path} is not part of the managed set — not restored" for path in _unexpected_pristine()]

    for required in ROOT_NOTES:
        if not (VAULT / required).exists():
            problems.append(f"{required} is missing from the vault")
    return problems, notices


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reset-state", description=__doc__)
    parser.add_argument("--quiet", action="store_true", help="only report problems")
    args = parser.parse_args(argv)

    touched = _restore()
    ledger_removed = _clear_ledger()
    problems, notices = _verify()

    if not args.quiet:
        print(f"restored {len(touched)} note(s) from pristine" + (f": {', '.join(touched)}" if touched else " (already identical)"))
        print("ledger deleted" if ledger_removed else "ledger was already absent")

    # Printed even under --quiet: a note the reset does not manage can still change what the
    # agent reads for that date, and finding out at a defence is the expensive way.
    for notice in notices:
        print(f"note: {notice}")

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
