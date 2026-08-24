"""The secret sweep, as a test rather than a checklist.

Committing a credential is on the assignment's list of things that disqualify a submission
outright, and the countermeasures were written down in the design long before anything
executed them. A sweep you run once before submitting is a sweep you can forget; a test
runs on every `make test`, which is the difference between a stated intention and a
property.

Four things are checked, and each has already caught something real:

* **`.gitignore` covers what holds credentials.** The Obsidian plugin persists its API key
  and its generated certificate under `demo-vault/.obsidian/`, and `demo-vault/` is
  otherwise committed whole. Before those lines existed, one `git add -A` would have
  committed a key with full read/write access to the vault.
* **`.gitignore` does not cover what must ship.** An over-broad rule is the quieter failure:
  the demo stops being reproducible and nothing complains.
* **Committed files carry no credential.** The raw MCP dumps in `docs/` must be committed,
  so ignore rules cannot protect them — the capture scrubs the `Authorization` header, and
  this checks that it worked.
* **History carries no credential.** A key removed from the working tree is still in the
  history, and the history is what gets cloned.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# Paths that must never be committed. Every one holds, or can hold, a credential.
MUST_BE_IGNORED = [
    ".env",
    "agent/mcp_config.local.json",
    "certs/obsidian-local-rest-api.crt",
    "demo-vault/.obsidian/plugins/obsidian-local-rest-api/data.json",
    "demo-vault/.obsidian/workspace.json",
    "data/private/whoop/physiological_cycles.csv",
    "data/whoop/physiological_cycles.csv",
    "data/ledger.sqlite",
]

# Paths that must stay committable. An over-broad ignore rule breaks reproducibility
# silently, which is worse than a noisy failure.
MUST_NOT_BE_IGNORED = [
    ".env.example",
    "Makefile",
    "docs/tools.md",
    "docs/tools_schemas.json",
    "docs/obsidian_raw_tools_list.json",
    "docs/obsidian_raw_call_read.json",
    "docs/obsidian_raw_call_write.json",
    "data/nih_dri_ul.json",
    "data/usda_sr_legacy/subset.json",
    "data/whoop/synthetic_physiological_cycles.csv",
    "data/whoop/schema_manifest.json",
    "data/off/fixtures/example.json",
    "demo-vault/profile.md",
    "demo-vault/daily/2026-08-23.md",
    "demo-vault/pristine/daily/2026-08-23.md",
]

# Shapes a credential actually takes in this project.
#
# Each pattern matches the *value*, not the variable name. An earlier version matched
# `OBSIDIAN_API_KEY=` followed by anything other than `replace-me`, which fired on this
# file, on TASKS.md, and on commit messages that merely quoted the pattern — three false
# positives and no true one. Tightening the shape was the fix; adding those files to an
# allowlist would have been the same check with a bigger blind spot.
SECRET_PATTERNS = [
    # The plugin mints a 64-char lowercase hex key.
    ("Obsidian API key value", re.compile(r"OBSIDIAN_API_KEY\s*[=:]\s*[\"']?[0-9a-f]{32,}")),
    ("bare 64-hex key", re.compile(r"apiKey[\"'\s:=]+[0-9a-f]{64}")),
    ("bearer token", re.compile(r"Bearer\s+(?!<redacted>)[A-Za-z0-9._~+/-]{16,}")),
    ("PEM private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("OpenRouter key", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{16,}")),
]

# `uv.lock` is full of 64-hex package digests, which is what a lockfile is. It is checked by
# the patterns above regardless — none of them match a bare hex string any more, precisely
# so that a legitimate hash cannot masquerade as a finding.
PATTERN_DECLARING_FILES: set[str] = {"tests/test_no_secrets.py"}


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
    )


@pytest.fixture(scope="module")
def tracked_files() -> list[str]:
    result = _git("ls-files")
    assert result.returncode == 0, "not a git repository"
    return [line for line in result.stdout.splitlines() if line]


@pytest.mark.parametrize("path", MUST_BE_IGNORED)
def test_credential_bearing_paths_are_ignored(path: str) -> None:
    assert _git("check-ignore", "-q", path).returncode == 0, (
        f"{path} is not ignored — one `git add -A` would commit it"
    )


@pytest.mark.parametrize("path", MUST_NOT_BE_IGNORED)
def test_required_artifacts_are_not_ignored(path: str) -> None:
    """An over-broad rule breaks the demo quietly, which is the harder failure to notice."""
    assert _git("check-ignore", "-q", path).returncode != 0, (
        f"{path} is ignored, but the demo needs it committed"
    )


@pytest.mark.parametrize("label,pattern", SECRET_PATTERNS, ids=[p[0] for p in SECRET_PATTERNS])
def test_no_secret_in_any_tracked_file(tracked_files: list[str], label: str, pattern: re.Pattern) -> None:
    offenders = []
    for path in tracked_files:
        if path in PATTERN_DECLARING_FILES:
            continue
        full = ROOT / path
        try:
            text = full.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        if pattern.search(text):
            offenders.append(path)
    assert offenders == [], f"{label} found in: {offenders}"


@pytest.mark.parametrize("label,pattern", SECRET_PATTERNS, ids=[p[0] for p in SECRET_PATTERNS])
def test_no_secret_anywhere_in_history(label: str, pattern: re.Pattern) -> None:
    """A key deleted from the working tree is still in the history, and history is cloned."""
    result = _git("log", "-p", "--all", "--no-color")
    if result.returncode != 0:
        pytest.skip("cannot read history")
    matches = [
        line[:120]
        for line in result.stdout.splitlines()
        if line.startswith("+") and pattern.search(line) and "test_no_secrets" not in line
    ]
    assert matches == [], f"{label} appears in history: {matches[:3]}"


def test_env_example_holds_only_placeholders() -> None:
    """The committed template is the one file guaranteed to be read by a stranger."""
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for line in text.splitlines():
        if "=" not in line or line.strip().startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key.strip().endswith(("_KEY", "_TOKEN", "_SECRET")):
            assert value.strip() in {"", "replace-me"}, f"{key.strip()} has a real-looking value"


def test_captured_dumps_have_their_authorization_scrubbed() -> None:
    """These must be committed, so `.gitignore` cannot help; the capture has to scrub."""
    import json

    for name in ("obsidian_raw_call_read.json", "obsidian_raw_call_write.json"):
        path = ROOT / "docs" / name
        if not path.exists():
            continue
        exchange = json.loads(path.read_text(encoding="utf-8"))["exchange"]
        headers = exchange["request"]["http"]["headers"]
        assert headers.get("authorization") == "<redacted>", name


def test_configuration_convention_is_documented() -> None:
    """The design warned about a config file committed because it looks like configuration.

    This project sidesteps that entirely: there is no MCP config file. Both connections are
    wired from environment variables in `agent/connections.py`, so the only thing holding a
    credential is `.env`, which is ignored, and the only committed template is
    `.env.example`, which holds placeholders. That is worth stating in the README, because
    the absence of a file is not something a reader can notice.
    """
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert ".env.example" in readme
    assert "no MCP config file" in readme or "немає конфіг-файла MCP" in readme
    assert not (ROOT / "agent" / "mcp_config.json").exists(), (
        "a committed MCP config file is exactly the trap this convention avoids"
    )


def test_key_rotation_is_scheduled_somewhere_readable() -> None:
    """The key will end up on screen during a recorded defence. Plan the rotation now."""
    text = (ROOT / "DEFENCE.md").read_text(encoding="utf-8") if (ROOT / "DEFENCE.md").exists() else ""
    text += (ROOT / "TASKS.md").read_text(encoding="utf-8")
    assert "ротаці" in text.lower() or "rotat" in text.lower()
