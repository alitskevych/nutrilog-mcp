"""Checks the evidence table stays a description of this repository rather than of its past.

`make verify` regenerates `docs/EVIDENCE.md` by running each claim's command. That protects
the *outputs*. What it cannot protect is the case nobody re-runs it: someone edits a claim,
commits, and the committed document still shows the previous wording beside the previous
output. So the generator stamps a digest of the claims file into its output and this test
compares the two — the check costs nothing, needs no connection, and fails in `make test`
rather than at a defence.

The rest is the same idea one level down: a claim that points at a command or a document
which no longer exists is a claim nobody can check.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CLAIMS_PATH = ROOT / "docs" / "evidence_claims.toml"
EVIDENCE_PATH = ROOT / "docs" / "EVIDENCE.md"


@pytest.fixture(scope="module")
def claims() -> list[dict]:
    from agent.verify import _load_claims

    return _load_claims()


def test_the_claims_file_is_well_formed(claims: list[dict]) -> None:
    """`_load_claims` raises on a missing field, a duplicate id or an unknown connection."""
    assert claims, "no claims defined"


@pytest.fixture(scope="module")
def evidence() -> str:
    assert EVIDENCE_PATH.exists(), "docs/EVIDENCE.md is missing — run `make verify`"
    return EVIDENCE_PATH.read_text(encoding="utf-8")


def test_the_committed_evidence_was_generated_from_the_committed_claims(evidence: str) -> None:
    """The one failure mode `make verify` cannot catch: not having been run.

    Editing a claim without regenerating leaves a document that quotes yesterday's wording
    beside yesterday's output, which is worse than having no document — it reads as checked.
    """
    stamped = re.search(r"\| Claims file digest \| `([0-9a-f]+)` \|", evidence)
    assert stamped, "docs/EVIDENCE.md has no claims digest; regenerate it with `make verify`"
    current = hashlib.sha256(CLAIMS_PATH.read_bytes()).hexdigest()[: len(stamped.group(1))]
    assert stamped.group(1) == current, (
        "docs/evidence_claims.toml changed after docs/EVIDENCE.md was generated — run `make verify`"
    )


def test_every_claim_appears_in_the_generated_document(claims: list[dict], evidence: str) -> None:
    """Guards a partial regeneration: `--only` refuses to write, and this is the backstop."""
    for claim in claims:
        assert claim["claim"] in evidence, f"{claim['id']} is not in docs/EVIDENCE.md"


def test_every_claim_asserts_something_about_its_output(claims: list[dict]) -> None:
    """A row with no expectation captures output without checking it, which is decoration.

    Exit code alone is not enough for the commands here: `pytest -q` and the validators both
    exit 0 while printing the very lines that would show the claim failing.
    """
    for claim in claims:
        assert claim.get("must_match"), f"{claim['id']} checks nothing about what it printed"


def test_every_make_target_a_claim_invokes_exists(claims: list[dict]) -> None:
    targets = set(re.findall(r"^([a-z-]+):", (ROOT / "Makefile").read_text(encoding="utf-8"), re.M))
    for claim in claims:
        for target in re.findall(r"\bmake ([a-z-]+)", claim["command"]):
            assert target in targets, f"{claim['id']} runs `make {target}`, which is not a target"


def test_every_path_a_claim_names_exists(claims: list[dict]) -> None:
    """Covers both columns: the test file a command runs, and the document it cites.

    Renaming a document is the ordinary way this table goes stale — the command keeps
    passing while `source` points at a file that no longer exists, so the reader cannot find
    the prose the row is evidence for.
    """
    pattern = re.compile(r"(?:tests|docs|data|agent|server)/[\w./-]+|\b[A-Z_]+\.md\b")
    for claim in claims:
        for text in (claim["command"], claim["source"]):
            for path in pattern.findall(text):
                assert (ROOT / path).exists(), f"{claim['id']} names {path}, which does not exist"


def test_claims_needing_a_connection_are_tagged_with_it(claims: list[dict]) -> None:
    """An untagged live row fails in a clean clone instead of reporting itself uncapturable."""
    for claim in claims:
        command = claim["command"]
        needs_agent = re.search(r"\bmake (agent|doctor|demo)|python -m agent\b", command)
        if needs_agent:
            assert claim["requires"], f"{claim['id']} drives the agent but declares no connection"


def test_the_readme_quotes_the_count_the_captured_run_reports(evidence: str) -> None:
    """README states a test count, and that number drifts every time a test is added.

    The figure compared against comes from the `pytest -q` that `make verify` actually ran,
    so this holds the prose against a measurement rather than against somebody's memory. It
    was worth writing: README claimed 283 while the suite reported 291.

    What it catches is README drifting from the last captured run. What it cannot catch is
    nobody running `make verify` at all — that leaves both numbers stale together, which is
    the standing reason `make verify` belongs in the pre-submission pass rather than in one
    person's shell history.
    """
    sections = re.split(r'\n<a id="\d+"></a>\n', evidence)
    section = next((part for part in sections if "```bash\nuv run pytest -q\n```" in part), None)
    assert section, "docs/EVIDENCE.md has no captured full-suite run; regenerate with `make verify`"

    summary = next(
        (line for line in section.splitlines() if re.search(r"\d+ (?:passed|failed)", line)), None
    )
    assert summary, "the captured full-suite run reports no summary line"

    # Collected tests, not passing ones. Reading only `N passed` would freeze the number at
    # the moment this check first failed: the run that captures the fix reports `1 failed,
    # N passed`, and a total short by one can never agree with README again.
    counted = re.findall(r"(\d+) (passed|failed|skipped|xfailed|xpassed|errors?)", summary)
    total = sum(int(number) for number, _ in counted)

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    quoted = set(re.findall(r"(\d+) (?:тест\w*|passed)", readme))
    assert quoted, "README no longer quotes a test count"
    assert quoted == {str(total)}, f"README quotes {sorted(quoted)}; the captured run collected {total}"
