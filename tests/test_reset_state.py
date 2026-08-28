"""Pins the two ways `make reset-state` used to mishandle notes the repository does not own.

Step zero of the defence script is `make reset-state`. Both bugs below were found by it
failing on the day it mattered, with Obsidian having created its own note in the same folder
minutes earlier:

* the verdict check ran over every `.md` in `daily/`, so an empty note Obsidian created
  failed the reset outright;
* `_restore` globbed all of `pristine/`, so a stray `Untitled.md` in the reference folder was
  copied into the vault on every reset — the reset creating the mess it exists to clear.

The distinction these tests hold is problem versus notice: a reset that did not do its job
exits non-zero, and a file the script does not manage is named and left alone.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent import reset_state

DAY = "2026-08-22"
NOTE = "# {name}\n\n## Їжа\n\n- 08:15 вівсянка\n\n## Вердикт\n"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A miniature repository: pristine reference set, live vault, ledger."""
    root = tmp_path
    pristine = root / "demo-vault" / "pristine"
    (pristine / "daily").mkdir(parents=True)
    (pristine / "daily" / f"{DAY}.md").write_text(NOTE.format(name=DAY), encoding="utf-8")
    for name in reset_state.ROOT_NOTES:
        (pristine / name).write_text(f"# {name}\n", encoding="utf-8")

    monkeypatch.setattr(reset_state, "ROOT", root)
    monkeypatch.setattr(reset_state, "VAULT", root / "demo-vault")
    monkeypatch.setattr(reset_state, "PRISTINE", pristine)
    monkeypatch.setattr(reset_state, "LEDGER", root / "data" / "ledger.sqlite")
    return root / "demo-vault"


def test_a_clean_reset_succeeds(vault: Path) -> None:
    assert reset_state.main(["--quiet"]) == 0
    assert (vault / "daily" / f"{DAY}.md").exists()


def test_a_note_obsidian_created_does_not_fail_the_reset(vault: Path) -> None:
    """The regression. An empty note in `daily/` is not a broken reset."""
    (vault / "daily").mkdir(parents=True, exist_ok=True)
    (vault / "daily" / "2026-08-28.md").write_text("", encoding="utf-8")

    assert reset_state.main(["--quiet"]) == 0

    problems, notices = reset_state._verify()
    assert not problems
    assert any("2026-08-28.md" in notice for notice in notices), "the extra note must be named"


def test_an_unmanaged_note_is_left_exactly_as_it_was(vault: Path) -> None:
    """Named, not deleted. Removing someone's note is not this script's business."""
    (vault / "daily").mkdir(parents=True, exist_ok=True)
    stray = vault / "daily" / "2026-08-28.md"
    stray.write_text("мої власні нотатки", encoding="utf-8")

    reset_state.main(["--quiet"])

    assert stray.read_text(encoding="utf-8") == "мої власні нотатки"


def test_a_stray_file_in_pristine_is_not_copied_into_the_vault(vault: Path) -> None:
    """The second regression: the reset was propagating an accident in its own reference set."""
    (reset_state.PRISTINE / "Untitled.md").write_text("", encoding="utf-8")

    assert reset_state.main(["--quiet"]) == 0

    assert not (vault / "Untitled.md").exists(), "an unmanaged pristine file must not be restored"
    _, notices = reset_state._verify()
    assert any("Untitled.md" in notice for notice in notices)


def test_a_managed_note_without_a_verdict_section_is_still_a_failure(vault: Path) -> None:
    """The check has to keep working, or the fix traded one silent failure for another."""
    (reset_state.PRISTINE / "daily" / f"{DAY}.md").write_text("# no heading here\n", encoding="utf-8")

    assert reset_state.main(["--quiet"]) == 1

    problems, _ = reset_state._verify()
    assert any(VERDICT in problem for problem in problems for VERDICT in ("Вердикт",))


def test_a_managed_note_carrying_a_verdict_is_a_failure(vault: Path) -> None:
    (reset_state.PRISTINE / "daily" / f"{DAY}.md").write_text(
        NOTE.format(name=DAY) + "- залишок 378 ккал\n", encoding="utf-8"
    )

    assert reset_state.main(["--quiet"]) == 1

    problems, _ = reset_state._verify()
    assert any("still carries a verdict" in problem for problem in problems)


def test_the_ledger_is_deleted(vault: Path) -> None:
    reset_state.LEDGER.parent.mkdir(parents=True, exist_ok=True)
    reset_state.LEDGER.write_bytes(b"not really sqlite")

    assert reset_state.main(["--quiet"]) == 0
    assert not reset_state.LEDGER.exists()
