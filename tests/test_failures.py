"""Locks the failure taxonomy, which is the only thing standing between four distinct
problems and one useless message.

Every case here was provoked against a live Obsidian connection first; the exception
shapes below are the ones that actually came back. They are pinned as tests because both
wrappers involved — anyio's `ExceptionGroup` and the MCP client's generic `-32603` — are
easy to reintroduce, and when they are back all four failures look the same again.
"""

from __future__ import annotations

import ssl

import pytest

from agent.failures import (
    TAXONOMY,
    UNCLASSIFIED,
    AgentAborted,
    FailureClass,
    classify,
    classify_text,
    describe,
    leaves,
    render,
    spec_for,
)


def _grouped(inner: BaseException) -> BaseException:
    """anyio's wrapper, which is what a caller actually receives."""
    return BaseExceptionGroup("unhandled errors in a TaskGroup", [inner])


# (label, exception, hint, expected class) — hints stand in for what the transport recorded.
CASES = [
    (
        "refused key, status recovered from the transport",
        _grouped(RuntimeError("Server returned an error response")),
        "http 401",
        FailureClass.OBSIDIAN_UNAUTHORISED,
    ),
    (
        "missing note",
        _grouped(RuntimeError("File not found: daily/2026-01-15.md")),
        "",
        FailureClass.OBSIDIAN_NOTE_NOT_FOUND,
    ),
    (
        "nothing listening",
        _grouped(ConnectionRefusedError(61, "Connect call failed ('127.0.0.1', 27124)")),
        "",
        FailureClass.OBSIDIAN_UNREACHABLE,
    ),
    (
        "untrusted self-signed certificate",
        _grouped(ssl.SSLCertVerificationError('"Obsidian Local REST API" certificate is not trusted')),
        "",
        FailureClass.OBSIDIAN_TLS_UNTRUSTED,
    ),
]


@pytest.mark.parametrize("label,error,hint,expected", CASES, ids=[c[0] for c in CASES])
def test_each_failure_classifies_through_the_wrapper(label, error, hint, expected) -> None:
    assert classify(error, hint=hint).code is expected


def test_every_class_has_its_own_exit_code() -> None:
    """A shared exit code makes a wrapper script unable to tell two problems apart."""
    codes = [spec.exit_code for spec in TAXONOMY]
    assert len(codes) == len(set(codes))
    assert UNCLASSIFIED.exit_code not in codes


def test_the_401_needs_the_transport_hint() -> None:
    """Without the captured status this is indistinguishable from any other server error.

    The MCP client reports it as a generic JSON-RPC internal error, so the HTTP status has
    to be carried out of the transport or the class is unrecoverable.
    """
    bare = _grouped(RuntimeError("Server returned an error response"))
    assert classify(bare).code is FailureClass.UNCLASSIFIED
    assert classify(bare, hint="http 401").code is FailureClass.OBSIDIAN_UNAUTHORISED


def test_tls_falls_back_to_its_class_on_an_unfamiliar_message() -> None:
    assert classify(_grouped(ssl.SSLError("novel handshake failure"))).code is (
        FailureClass.OBSIDIAN_TLS_UNTRUSTED
    )


def test_unmatched_failure_is_not_silently_absorbed() -> None:
    """A class that matches everything explains nothing, so unknown stays unknown."""
    spec = classify(_grouped(RuntimeError("something entirely new")))
    assert spec.code is FailureClass.UNCLASSIFIED
    assert "add a signature" in spec.remediation.lower()


def test_group_wrapper_is_stripped_from_the_description() -> None:
    described = describe(_grouped(ConnectionRefusedError(61, "Connect call failed ('127.0.0.1', 27124)")))
    assert "unhandled errors in a TaskGroup" not in described
    assert "27124" in described


def test_cause_chains_are_followed_to_the_root() -> None:
    root = ConnectionRefusedError(61, "Connection refused")
    middle = OSError("All connection attempts failed")
    middle.__cause__ = root
    assert "ConnectionRefusedError" in describe(_grouped(middle))


def test_typed_abort_is_findable_among_the_leaves() -> None:
    """Raised inside a session, it arrives wrapped — so `except AgentAborted` misses it."""
    aborted = AgentAborted(spec_for(FailureClass.OBSIDIAN_NOTE_NOT_FOUND), "daily/x.md: File not found")
    found = [leaf for leaf in leaves(_grouped(aborted)) if isinstance(leaf, AgentAborted)]
    assert found and found[0].spec.exit_code == 11


def test_tool_reported_errors_classify_from_their_payload() -> None:
    """The plugin reports a missing note inside a successful response, not by raising."""
    assert classify_text("File not found: daily/x.md").code is FailureClass.OBSIDIAN_NOTE_NOT_FOUND


def test_rendered_message_is_not_a_traceback_and_states_that_nothing_was_written() -> None:
    spec = spec_for(FailureClass.OBSIDIAN_UNAUTHORISED)
    text = render(spec, "MCPError: Server returned an error response", stage="reading inputs")
    assert "Traceback" not in text
    assert "no verdict was written" in text, "the abort guarantee has to be visible, not implied"
    assert f"exit {spec.exit_code}" in text
    assert spec.remediation in text


def test_note_not_found_remediation_separates_it_from_an_empty_day() -> None:
    """The distinction this whole taxonomy exists to preserve."""
    spec = spec_for(FailureClass.OBSIDIAN_NOTE_NOT_FOUND)
    assert "nothing logged" in spec.remediation


def test_every_spec_documents_how_to_provoke_it() -> None:
    """A failure nobody can reproduce cannot be demonstrated at a defence."""
    for spec in TAXONOMY:
        assert spec.how_to_provoke
        assert spec.remediation


# ─── the three exit codes that were declared and unreachable ─────────────────


def test_a_refused_custom_server_is_not_reported_as_a_missing_obsidian() -> None:
    """The same transport error, two servers, two completely different fixes.

    "Connection refused" is a signature of OBSIDIAN_UNREACHABLE, and it is exactly what a
    stopped `make server` produces — so with one flat pass the first matching class won and
    the advice printed was "open Obsidian" when the thing to start was the custom server.
    Exit 20 was declared in the table and unreachable in practice.
    """
    refused = _grouped(ConnectionRefusedError(61, "Connect call failed ('127.0.0.1', 8931)"))

    scoped = classify(refused, connection="nutrilog")
    assert scoped.code is FailureClass.NUTRILOG_UNREACHABLE
    assert scoped.exit_code == 20
    assert "make server" in scoped.remediation

    obsidian = _grouped(ConnectionRefusedError(61, "Connect call failed ('127.0.0.1', 27124)"))
    assert classify(obsidian, connection="obsidian").code is FailureClass.OBSIDIAN_UNREACHABLE


def test_scoping_removes_classes_rather_than_reordering_them() -> None:
    """Both directions have to stay right, which is why this is a filter and not an order.

    Reordering, or letting a hint outrank the message, fixes the transport case and breaks
    the other one: a tool refusal arriving at the custom server's stage would be captured by
    a transport class just because the caller named a URL. Scoping removes the classes that
    cannot apply and leaves the rest matching normally.
    """
    generic = _grouped(ConnectionRefusedError(61, "connection refused"))
    assert classify(generic).code is FailureClass.OBSIDIAN_UNREACHABLE, "unscoped, first match"
    assert classify(generic, connection="nutrilog").code is FailureClass.NUTRILOG_UNREACHABLE

    refusal = _grouped(RuntimeError(
        "evaluate_daily_energy_model failed: 1 validation error\nprofile.height_cm\nField required"
    ))
    assert classify(refusal, connection="nutrilog").code is FailureClass.NUTRILOG_TOOL_REFUSED, (
        "a tool saying no is not a connection failing"
    )

    # A transport error whose message does not carry the port still lands on the right one.
    quiet = _grouped(OSError("All connection attempts failed"))
    assert classify(quiet, connection="nutrilog").code is FailureClass.NUTRILOG_UNREACHABLE


def test_the_provider_raises_its_own_class_rather_than_being_pattern_matched() -> None:
    """A provider that will not answer produces the same ConnectError as everything else.

    Guessing at it from a URL in the message could not work — the whole hint would carry both
    the server URL and the provider URL, and whichever class sorted first would win. The only
    code that talks to the provider names the failure itself.
    """
    import agent.model as model_module

    provider = model_module.OpenRouterModel(
        model="m", api_key="k", base_url="http://127.0.0.1:9/v1"
    )

    class _Boom:
        def invoke(self, _messages):  # noqa: ANN001
            raise ConnectionRefusedError(61, "Connection refused")

    provider._chat = lambda: _Boom()  # noqa: SLF001
    try:
        provider.render_verdict({"date": "2026-01-01"})
    except AgentAborted as aborted:
        assert aborted.spec.code is FailureClass.INFERENCE_UNAVAILABLE
        assert aborted.spec.exit_code == 30
        assert "http://127.0.0.1:9/v1" in aborted.detail, "the endpoint that failed, named"
    else:
        raise AssertionError("a provider that refuses the connection must abort the run")


def test_a_custom_server_refusal_is_never_dressed_as_an_obsidian_failure() -> None:
    """Three refusals that used to land in the wrong class, and one that must not move.

    `CATALOG_VERSION_MISMATCH` says an alias points at an id that "does not exist" — which
    was a signature of OBSIDIAN_NOTE_NOT_FOUND, so a tool refusal printed "check the path and
    the date" about a note that was fine. `DATASET_UNAVAILABLE` and `DATE_NOT_A_CALENDAR_DATE`
    matched nothing and came out UNCLASSIFIED.
    """
    refusals = (
        "CATALOG_VERSION_MISMATCH: a confirmed alias points to office:9999, "
        "which does not exist in catalogue 2026-08-01",
        "DATASET_UNAVAILABLE: no Whoop cycles file in data/whoop (retryable: true)",
        "DATE_NOT_A_CALENDAR_DATE: date '2026-13-45' matches the pattern but is not a date",
    )
    for text in refusals:
        assert classify_text(text).code is FailureClass.NUTRILOG_TOOL_REFUSED, text[:40]

    # And the plugin's own wording still lands where it belongs.
    assert classify_text("daily/2026-01-15.md: File not found").code is (
        FailureClass.OBSIDIAN_NOTE_NOT_FOUND
    )


def test_every_taxonomy_signature_belongs_to_exactly_one_class() -> None:
    """A signature shared by two classes makes the order of the table load-bearing."""
    seen: dict[str, FailureClass] = {}
    for spec in TAXONOMY:
        for signature in spec.signatures:
            assert signature not in seen, f"{signature!r}: {seen.get(signature)} and {spec.code}"
            seen[signature] = spec.code
