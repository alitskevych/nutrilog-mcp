"""The failure taxonomy for the approved existing server, and how each one is surfaced.

Why a taxonomy and not a `try/except` per call site
---------------------------------------------------
Four failures of the Obsidian connection are realistic, and on screen they look almost
identical — a stack trace ending in some transport error. They need different fixes, so
collapsing them into "the vault is unavailable" throws away the only useful information.
Worse, two of them are easy to confuse with a *result*: an unreachable vault and a day with
nothing logged are not the same answer, and a partial verdict written after a failed read
would present the second while the first is what happened.

So each class carries its own code, its own exit status, and its own remediation, and the
renderer prints that instead of a traceback. A traceback is a fine thing for a developer
and a poor thing to read aloud during a defence.

The abort rule
--------------
Every class here is fatal to the run. The agent stops before it calls the custom server,
because a verdict computed from a failed read is worse than no verdict: it looks complete.
`exit_code` differs per class so a wrapper script can tell them apart without parsing text.
"""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from enum import Enum


class FailureClass(str, Enum):
    """One member per realistic failure of the approved server, plus the two others."""

    OBSIDIAN_UNAUTHORISED = "OBSIDIAN_UNAUTHORISED"
    OBSIDIAN_NOTE_NOT_FOUND = "OBSIDIAN_NOTE_NOT_FOUND"
    OBSIDIAN_UNREACHABLE = "OBSIDIAN_UNREACHABLE"
    OBSIDIAN_TLS_UNTRUSTED = "OBSIDIAN_TLS_UNTRUSTED"
    NUTRILOG_TOOL_REFUSED = "NUTRILOG_TOOL_REFUSED"
    NUTRILOG_UNREACHABLE = "NUTRILOG_UNREACHABLE"
    INFERENCE_UNAVAILABLE = "INFERENCE_UNAVAILABLE"
    UNCLASSIFIED = "UNCLASSIFIED"


@dataclass(frozen=True)
class FailureSpec:
    """What one failure means, how it is provoked, and what to do about it."""

    code: FailureClass
    exit_code: int
    summary: str
    remediation: str
    how_to_provoke: str
    # Substrings matched, case-insensitively, anywhere in the exception tree.
    signatures: tuple[str, ...] = ()


TAXONOMY: tuple[FailureSpec, ...] = (
    FailureSpec(
        FailureClass.OBSIDIAN_UNAUTHORISED,
        exit_code=10,
        summary="the Obsidian connection refused the API key",
        remediation=(
            "check OBSIDIAN_API_KEY against Settings -> Local REST API. The key is per "
            "vault, so a key from a different vault authenticates against nothing."
        ),
        how_to_provoke="change one character of OBSIDIAN_API_KEY in .env",
        signatures=("401", "unauthorized", "unauthorised"),
    ),
    FailureSpec(
        FailureClass.OBSIDIAN_NOTE_NOT_FOUND,
        exit_code=11,
        summary="the requested note does not exist in the vault",
        remediation=(
            "check the path and the date. This is not the same as a day with nothing "
            "logged: an absent note is a missing input, an empty note is a real answer."
        ),
        how_to_provoke="run the agent for a date with no note in demo-vault/daily/",
        # Not "does not exist": the custom server's CATALOG_VERSION_MISMATCH message says an
        # alias points at an id that no longer exists, and that phrase dragged a tool refusal
        # into the Obsidian class. The plugin's own wording is "File not found", so 404 and
        # "not found" cover the real cases without reaching into somebody else's messages.
        signatures=("404", "not found"),
    ),
    FailureSpec(
        FailureClass.OBSIDIAN_UNREACHABLE,
        exit_code=12,
        summary="nothing is listening on the Obsidian MCP endpoint",
        remediation=(
            "the plugin's server runs inside Obsidian, so the app must be open with "
            "demo-vault loaded and the plugin enabled. Reload the plugin if the app is "
            "open but the port is dead."
        ),
        how_to_provoke="quit Obsidian, or toggle the plugin off",
        signatures=(
            "connection refused",
            "all connection attempts failed",
            "connect call failed",
        ),
    ),
    FailureSpec(
        FailureClass.OBSIDIAN_TLS_UNTRUSTED,
        exit_code=13,
        summary="the plugin's self-signed certificate was rejected",
        remediation=(
            "point SSL_CERT_FILE at the certificate exported from the plugin's settings, "
            "or switch to plain HTTP on 27123 and say so in the README. Never disable "
            "verification: that turns a fixable configuration error into a silent one."
        ),
        how_to_provoke="unset SSL_CERT_FILE while the endpoint is HTTPS",
        signatures=("certificate verify failed", "self signed", "self-signed", "sslcertverification"),
    ),
    FailureSpec(
        FailureClass.NUTRILOG_TOOL_REFUSED,
        exit_code=21,
        summary="a tool on the custom server refused the call",
        remediation=(
            "the refusal names its own code — PROFILE_INCOMPLETE, WHOOP_DAY_MISSING, "
            "UNIT_UNCONVERTIBLE, CONSTRAINT_NOT_EVALUABLE and the rest are documented in "
            "docs/errors.md. A refusal is an answer: the tool declined rather than guessing."
        ),
        how_to_provoke="run with --profile-note profile-incomplete.md",
        signatures=(
            "profile_incomplete", "whoop_day_missing", "whoop_unit_unrecognised",
            "whoop_cycle_ambiguous", "unit_unconvertible", "constraint_not_evaluable",
            "contradictory_constraints", "gap_invalid", "persist_without_date",
            "catalog_version_mismatch", "reference_table_unavailable", "ledger",
            # Two call-level refusals that are not domain codes but are still the custom
            # server saying no. Without them a missing dataset was classified by whichever
            # generic signature matched first, and a malformed date was unclassified.
            "dataset_unavailable", "date_not_a_calendar_date",
            # A schema violation is the same refusal caught one layer earlier. The class is
            # about what went wrong, not about which layer noticed — a caller who omitted
            # `height_cm` needs the same answer whether Pydantic or the tool body said no.
            "validation error", "field required",
        ),
    ),
    FailureSpec(
        FailureClass.NUTRILOG_UNREACHABLE,
        exit_code=20,
        summary="the custom MCP server is not answering",
        remediation="start it in its own terminal: make server",
        how_to_provoke="do not start the custom server",
        signatures=("8931",),
    ),
    FailureSpec(
        FailureClass.INFERENCE_UNAVAILABLE,
        exit_code=30,
        summary="the model provider did not answer",
        remediation=(
            "check OPENROUTER_API_KEY, LLM_MODEL and OPENROUTER_BASE_URL, then re-run "
            "make doctor, which probes the provider without spending a completion. Leaving "
            "both key and model at `replace-me` is also a valid configuration: the graph "
            "then runs on the deterministic stub and never reaches this failure."
        ),
        how_to_provoke="point OPENROUTER_BASE_URL at a port nothing is listening on",
        signatures=("openrouter", "still placeholder"),
    ),
)

_BY_CODE = {spec.code: spec for spec in TAXONOMY}

UNCLASSIFIED = FailureSpec(
    FailureClass.UNCLASSIFIED,
    exit_code=1,
    summary="an unrecognised failure",
    remediation=(
        "the cause below was not matched by the taxonomy. Add a signature for it rather "
        "than widening an existing class — a class that matches everything explains nothing."
    ),
    how_to_provoke="n/a",
)


class AgentAborted(RuntimeError):
    """Raised to stop a run. Carries the class so the caller need not re-classify."""

    def __init__(self, spec: FailureSpec, detail: str) -> None:
        super().__init__(f"{spec.code.value}: {detail}")
        self.spec = spec
        self.detail = detail


def leaves(error: BaseException) -> list[BaseException]:
    """Flatten an exception tree, including `ExceptionGroup` members and `__cause__` chains.

    anyio wraps transport errors in a group whose own message is "unhandled errors in a
    TaskGroup", so classifying the outermost exception classifies the wrapper. Everything
    useful is underneath it.
    """
    if isinstance(error, BaseExceptionGroup):
        return [leaf for sub in error.exceptions for leaf in leaves(sub)]
    nested: list[BaseException] = []
    for cause in (error.__cause__, error.__context__):
        if cause is not None and cause is not error:
            nested.extend(leaves(cause))
    return [error, *nested]


def describe(error: BaseException) -> str:
    """The distinct causes, outermost first, as one line worth reading."""
    seen: list[str] = []
    for leaf in leaves(error):
        text = f"{type(leaf).__name__}: {leaf}".strip()
        if text and text not in seen and "unhandled errors in a TaskGroup" not in text:
            seen.append(text)
    return " <- ".join(seen[:3])[:240] or f"{type(error).__name__}: {error}"[:240]


def classify(error: BaseException, *, hint: str = "") -> FailureSpec:
    """Match an exception tree against the taxonomy, hint first.

    `hint` lets a caller add context the exception itself lacks — a 404 body says nothing
    about what was missing, and a refused TCP connection says nothing about *which* server
    refused it.

    That second one is why the hint is matched first rather than merged into one haystack.
    "Connection refused" is a signature of `OBSIDIAN_UNREACHABLE` and it is also exactly what
    a stopped custom server produces, so with one flat pass the first matching class won and
    "start Obsidian" was the advice printed when the thing to start was `make server`. A
    signature found in the caller's own description of what it was dialling outranks the same
    signature found in a transport error, because the caller is the one that knows.
    """
    text = " ".join(f"{type(leaf).__name__}: {leaf}" for leaf in leaves(error)).lower()
    hint = hint.lower()
    for haystack in (hint, f"{hint} {text}"):
        if not haystack.strip():
            continue
        for spec in TAXONOMY:
            if any(signature in haystack for signature in spec.signatures):
                return spec
    if any(isinstance(leaf, ssl.SSLError) for leaf in leaves(error)):
        return _BY_CODE[FailureClass.OBSIDIAN_TLS_UNTRUSTED]
    return UNCLASSIFIED


def classify_text(text: str) -> FailureSpec:
    """Classify a tool result that reported an error in its payload rather than raising."""
    haystack = text.lower()
    for spec in TAXONOMY:
        if any(signature in haystack for signature in spec.signatures):
            return spec
    return UNCLASSIFIED


def render(spec: FailureSpec, detail: str, *, stage: str = "") -> str:
    """A typed message, deliberately not a traceback.

    Shaped to be read aloud: what class of failure, where it happened, what the transport
    actually said, what to do, and the explicit statement that nothing was written. That
    last line is the one that matters — the difference between "the vault is unreachable"
    and "today has nothing logged" has to be visible in the output, not inferred.
    """
    lines = [
        f"FAILED  {spec.code.value}  (exit {spec.exit_code})",
        f"  what   {spec.summary}",
    ]
    if stage:
        lines.append(f"  when   {stage}")
    lines.append(f"  cause  {detail}")
    lines.append(f"  fix    {spec.remediation}")
    lines.append("  state  the run was aborted; no verdict was written to any note")
    return "\n".join(lines)


def spec_for(code: FailureClass) -> FailureSpec:
    return _BY_CODE.get(code, UNCLASSIFIED)
