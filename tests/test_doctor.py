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
import ssl

from agent.connections import DEFAULT_NUTRILOG_URL, nutrilog_spec, obsidian_spec
from agent.doctor import (
    DOWN,
    OK,
    ConnectionReport,
    InferenceReport,
    ToolReport,
    probe_inference,
    render,
)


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
    assert report.status == DOWN
    assert report.key_present is False
    assert "OPENROUTER_API_KEY" in report.detail
    assert "LLM_MODEL" in report.detail


def test_missing_inference_config_is_reported() -> None:
    report = asyncio.run(probe_inference({}))
    assert report.status == DOWN
    assert "not configured" in report.detail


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
    text = render([down, up], InferenceReport("https://x/v1", "m", True, OK, "fine"))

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
    text = render([up], InferenceReport("https://x/v1", "m", True, OK, "fine"))
    assert "MISSING output schema: undeclared" in text


def test_render_never_prints_the_api_key() -> None:
    """The key ends up on screen during a recorded defence if anything prints it."""
    secret = "a" * 64
    spec = obsidian_spec({"OBSIDIAN_MCP_URL": "https://127.0.0.1:27124/mcp/", "OBSIDIAN_API_KEY": secret})
    text = render(
        [ConnectionReport(spec, DOWN, failure="nope")],
        InferenceReport("https://x/v1", "m", True, OK, "fine"),
    )
    assert secret not in text
    assert "64 chars" in text, "the length is useful, the value is not"
