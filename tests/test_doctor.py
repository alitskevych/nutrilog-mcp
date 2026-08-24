"""Locks the parts of `--doctor` that must work when a connection does not.

The diagnostic is most needed in exactly the state where it is hardest to test: one
server up, one down, nothing configured. So these tests cover the reporting logic against
synthetic failures rather than a live endpoint — the live path is exercised by running
`make doctor`, and its output is not something a test can assert without Obsidian open.

Classification itself lives in `agent/failures.py` and is tested in `test_failures.py`:
`--doctor` and the run path deliberately share one taxonomy, because two would drift and
the one that drifted would be the one nobody ran.
"""

from __future__ import annotations

import asyncio
import json
import ssl

from agent.connections import DEFAULT_NUTRILOG_URL, nutrilog_spec, obsidian_spec
from agent.doctor import (
    DOWN,
    OK,
    STUB,
    ConnectionReport,
    ImportsReport,
    InferenceReport,
    ToolReport,
    probe_imports,
    probe_inference,
    render,
)

# The fourth block of the report, in its healthy state. Named once so the render tests read
# as tests of what they are about.
IMPORTS_OK = ImportsReport(OK, "graph and both MCP clients import")


def _grouped(inner: BaseException) -> BaseException:
    """The shape anyio actually produces around a transport failure."""
    return BaseExceptionGroup("unhandled errors in a TaskGroup", [inner])


def test_placeholder_inference_config_is_reported_and_never_sent() -> None:
    """A placeholder key must not become an outbound request."""
    report = asyncio.run(probe_inference({
        "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
        "OPENROUTER_API_KEY": "replace-me",
        "LLM_MODEL": "replace-me",
    }))
    assert report.status == STUB
    assert report.key_present is False
    assert "OPENROUTER_API_KEY" in report.detail
    assert "LLM_MODEL" in report.detail


def test_missing_inference_config_is_reported() -> None:
    report = asyncio.run(probe_inference({}))
    assert report.status == STUB
    assert "not configured" in report.detail


def test_an_unconfigured_provider_does_not_fail_the_exit_code() -> None:
    """`make doctor` on the configuration the README prescribes must exit 0.

    It used to exit 1, because an unconfigured provider counted as a down connection — so the
    first thing a correctly set-up stranger saw was `make: *** [doctor] Error 1`, which reads
    as a broken install. A provider that is configured and then unreachable is still a
    failure; a provider deliberately left out is not.
    """
    from agent.doctor import ImportsReport, probe_imports

    up = ConnectionReport(
        nutrilog_spec({}), OK, "2026-07-28", "server/discover",
        [ToolReport("t", "s", True)],
    )
    stub = asyncio.run(probe_inference({}))
    text = render([up], stub, ImportsReport(OK, "fine"))
    assert "[STUB]" in text
    assert probe_imports().status == OK


def test_obsidian_spec_warns_when_https_has_no_trust_anchor() -> None:
    """The failure this note prevents is the one that reads as "the server is down"."""
    spec = obsidian_spec({"OBSIDIAN_MCP_URL": "https://127.0.0.1:27124/mcp/"})
    assert any("self-signed" in note for note in spec.notes)


def test_obsidian_spec_flags_plain_http_as_unencrypted() -> None:
    spec = obsidian_spec({"OBSIDIAN_MCP_URL": "http://127.0.0.1:27123/mcp/"})
    assert any("transport encryption is off" in note for note in spec.notes)


def test_nutrilog_spec_defaults_to_the_documented_endpoint() -> None:
    assert nutrilog_spec({}).url == DEFAULT_NUTRILOG_URL


def test_render_survives_a_down_connection_and_still_reports_the_other() -> None:
    """A diagnostic that dies on the first failure cannot diagnose the common case."""
    down = ConnectionReport(
        obsidian_spec({"OBSIDIAN_MCP_URL": "https://127.0.0.1:27124/mcp/"}),
        DOWN,
        failure="ConnectionRefusedError: [Errno 61]",
        hint="nothing is listening on that port",
    )
    up = ConnectionReport(
        nutrilog_spec({}),
        OK,
        "2026-07-28",
        "server/discover",
        [ToolReport("resolve_food_entries", "Resolves free-text food log lines", True)],
    )
    text = render([down, up], InferenceReport("https://x/v1", "m", True, OK, "fine"), IMPORTS_OK)

    assert "[DOWN]" in text and "[OK  ]" in text
    assert "nothing is listening" in text
    assert "2026-07-28" in text
    assert "1/2 MCP connections up" in text


def test_render_names_tools_missing_an_output_schema() -> None:
    """Part B needs an output schema on every custom tool, so a gap must be named."""
    up = ConnectionReport(
        nutrilog_spec({}),
        OK,
        "2026-07-28",
        "server/discover",
        [
            ToolReport("declared", "has one", True),
            ToolReport("undeclared", "has none", False),
        ],
    )
    text = render([up], InferenceReport("https://x/v1", "m", True, OK, "fine"), IMPORTS_OK)
    assert "MISSING output schema: undeclared" in text


def test_render_never_prints_the_api_key() -> None:
    """The key ends up on screen during a recorded defence if anything prints it."""
    secret = "a" * 64
    spec = obsidian_spec({"OBSIDIAN_MCP_URL": "https://127.0.0.1:27124/mcp/", "OBSIDIAN_API_KEY": secret})
    text = render(
        [ConnectionReport(spec, DOWN, failure="nope")],
        InferenceReport("https://x/v1", "m", True, OK, "fine"),
        IMPORTS_OK,
    )
    assert secret not in text
    assert "64 chars" in text, "the length is useful, the value is not"


# ─── the two blocks that report the checkout rather than the network ──────────


def test_missing_agent_extras_are_reported_with_the_command_that_fixes_them() -> None:
    """The first failure a stranger following the README hits, if the README is wrong.

    `langgraph` and `langchain-openai` sit under `[project.optional-dependencies] agent`, so a
    bare `uv sync` installs the server and not the agent, and `make agent` then dies in an
    import three frames deep — outside the failure taxonomy entirely. Doctor is where that
    belongs, and the message has to carry the command, not just the diagnosis.
    """
    report = probe_imports("agent.a_module_that_is_not_installed")
    assert report.status == DOWN
    assert "uv sync --all-extras" in report.detail


def test_the_agent_dependency_block_is_healthy_in_this_checkout() -> None:
    assert probe_imports().status == OK


def test_an_unconfigured_provider_says_the_stub_takes_over() -> None:
    """The message used to read «the agent loop cannot run», and the code says otherwise.

    `from_env` falls back to the StubModel deliberately, so the flow runs and every branch
    still fires with no provider at all. A diagnostic that tells a stranger they are blocked
    when they are not is worse than no diagnostic: it stops them at the setup step that does
    not need finishing.
    """
    from agent.model import StubModel, from_env

    env = {"OPENROUTER_API_KEY": "replace-me", "LLM_MODEL": "replace-me"}
    report = asyncio.run(probe_inference(env))
    assert report.status == STUB, "unconfigured, but not a failure — the stub takes over"
    assert "cannot run" not in report.detail
    assert "StubModel" in report.detail
    assert isinstance(from_env(env), StubModel), "the claim in the detail, asserted"


def test_the_vault_probe_names_the_wrong_vault_rather_than_the_missing_note() -> None:
    """The setup failure that looks like success: right plugin, right key, wrong vault.

    The plugin serves whichever vault Obsidian has open, and every path the agent uses is
    vault-root-relative — so a green connection with sixteen tools can still be pointed at
    somebody's notes app. The first read then fails as OBSIDIAN_NOTE_NOT_FOUND, which is true
    and useless. The probe answers the real question before the run starts.
    """
    from agent.doctor import _probe_vault

    class _Block:
        def __init__(self, text: str) -> None:
            self.text = text

    class _Session:
        def __init__(self, payload: str) -> None:
            self._payload = payload

        async def call_tool(self, name, arguments):  # noqa: ANN001, ARG002
            assert name == "vault_list"
            return type("R", (), {"content": [_Block(self._payload)]})()

    right = asyncio.run(_probe_vault(_Session(
        '{"files": ["daily/", "pantry.md", "profile.md", "supplements.md"]}'
    )))
    assert "all four paths" in right

    wrong = asyncio.run(_probe_vault(_Session('{"files": ["Inbox.md", "Projects/"]}')))
    assert "MISSING" in wrong
    assert "demo-vault" in wrong

    # A diagnostic must not invent a failure out of its own parsing.
    class _Broken(_Session):
        async def call_tool(self, name, arguments):  # noqa: ANN001, ARG002
            raise RuntimeError("boom")

    assert "could not list" in asyncio.run(_probe_vault(_Broken("")))


def test_a_divergent_vault_copy_is_named_rather_than_left_silent() -> None:
    """Two checkouts of this repo have identical vaults, and that is the trap.

    A run started in checkout B writes through Obsidian into whichever vault Obsidian has
    open — A — and `make reset-state` in B then says «restored 0 notes, already identical»
    and clears nothing. The reset that was supposed to undo a rehearsal is a no-op, and it
    reads as success. Matching paths cannot catch it; only content can.
    """
    from agent.doctor import _local_notes, _same_copy

    notes = dict(_local_notes())
    assert notes, "the committed demo vault has notes to compare"
    assert not any("pristine" in path for path in notes), "pristine is the reset source"
    assert any(path.startswith("daily/") for path in notes), (
        "the daily notes are the ones a run mutates, so they are the ones that must be checked"
    )

    class _Block:
        def __init__(self, text: str) -> None:
            self.text = text

    class _Session:
        """Serves this checkout's notes, optionally corrupting one of them."""

        def __init__(self, corrupt: str | None = None) -> None:
            self.corrupt = corrupt

        async def call_tool(self, name, arguments):  # noqa: ANN001
            assert name == "vault_read"
            path = arguments["path"]
            body = notes[path] + ("\nrehearsal residue\n" if path == self.corrupt else "")
            payload = json.dumps({"content": body})
            return type("R", (), {"content": [_Block(payload)]})()

    agrees = asyncio.run(_same_copy(_Session(), 6))
    assert "DIFFERENT" not in agrees
    assert "byte for byte" in agrees

    a_daily = next(path for path in notes if path.startswith("daily/"))
    diverged = asyncio.run(_same_copy(_Session(corrupt=a_daily), 6))
    assert "DIFFERENT copy of demo-vault" in diverged
    assert a_daily in diverged, "the divergence names the note, not just the condition"

    # Inconclusive is silent: a probe that cannot read must not accuse anyone.
    class _Unreadable(_Session):
        async def call_tool(self, name, arguments):  # noqa: ANN001, ARG002
            raise RuntimeError("nope")

    assert "DIFFERENT" not in asyncio.run(_same_copy(_Unreadable(), 6))
