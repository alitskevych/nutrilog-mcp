"""`agent --doctor` — one screenful that closes three required demo points at once.

The defence has to show that the agent discovers both MCP connections, that the custom
server exposes at least three tools, and that every custom tool declares an output schema.
Those are three separate boxes to tick and one command that ticks them, which is why this
output is shaped for reading aloud rather than for grepping.

Two things it deliberately does the harder way:

* **A down connection is reported, not raised.** The most likely state during setup is one
  server up and one down, and a diagnostic that dies on the first failure cannot diagnose
  that. Each connection is probed independently and failures are classified, because
  "certificate rejected" and "nothing is listening" need different fixes and look
  identical if you only print the exception.
* **The inference provider is a third connection.** It is the only live network dependency
  with no offline mode — Open Food Facts has fixtures, the model does not. Leaving it out
  of the diagnostic means "the provider is down" presents as "the agent is broken".
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import textwrap
from dataclasses import dataclass

import httpx2

from agent.connections import (
    ConnectionSpec,
    HttpTrace,
    negotiated_revision,
    obsidian_spec,
    nutrilog_spec,
    open_session,
)
from agent.failures import classify, describe

OK = "ok"
DOWN = "down"
# A provider left at its placeholder is not a failure: `from_env` returns the StubModel and
# the graph runs. Reporting that as DOWN made `make doctor` exit 1 on the configuration the
# README prescribes, so the first thing a stranger saw after a correct setup was
# `make: *** [doctor] Error 1`. Three states, and only one of them is a problem.
STUB = "stub"

# Failure classification lives in agent/failures.py, which is also what the run path uses.
# Two tables would drift, and the one that drifted would be the one nobody ran.
@dataclass
class ToolReport:
    name: str
    summary: str
    has_output_schema: bool


@dataclass
class ConnectionReport:
    spec: ConnectionSpec
    status: str
    revision: str = "—"
    revision_via: str = "—"
    tools: list[ToolReport] | None = None
    failure: str | None = None
    hint: str | None = None
    vault: str | None = None

    @property
    def tool_count(self) -> int:
        return len(self.tools or [])


def _summarise(description: str | None) -> str:
    """First sentence of the model-facing description, which is what guides selection."""
    if not description:
        return "(no description)"
    first = description.strip().split(". ")[0].rstrip(".")
    return first if len(first) <= 96 else first[:93] + "..."


async def _probe_vault(session) -> str:
    """Is the RIGHT vault open? An authenticated connection to the wrong one looks identical.

    The plugin serves whichever vault Obsidian happens to have open, and every path the agent
    uses is vault-root-relative. So a stranger who installs the plugin while some other vault
    is open gets a green connection, a valid key, sixteen tools — and then a 404 on the first
    read, reported as «the requested note does not exist». That message is true and useless:
    the note exists, in a directory this Obsidian is not serving.

    Listing the root and naming which of the notes the agent needs are visible turns that into
    a one-line answer. The names come from `read_day`, so there is one place where they live,
    and no demo date appears here — the daily directory is checked, not any day inside it.
    """
    from agent.read_day import DAILY_DIR, PANTRY_NOTE, PROFILE_NOTE, SUPPLEMENTS_NOTE

    # The whole body is guarded: this is a diagnostic, and a diagnostic that turns a healthy
    # connection into a reported failure because its own parsing broke is worse than no
    # diagnostic. `vault_list` returns {"files": ["daily/", "profile.md", …]} — plain strings
    # with a trailing slash on directories — but that shape is the plugin's, not ours.
    try:
        result = await session.call_tool("vault_list", {"path": ""})
        payload = "".join(getattr(block, "text", "") for block in (result.content or []))
        listing = json.loads(payload)
        raw = listing if isinstance(listing, list) else listing.get("files") or []
        entries = {str(entry).rstrip("/") for entry in raw}
        wanted = (PROFILE_NOTE, PANTRY_NOTE, SUPPLEMENTS_NOTE, DAILY_DIR)
        missing = [name for name in wanted if name not in entries]
    except BaseException as error:  # noqa: BLE001 — a probe that fails is still a finding
        return f"could not list the vault root: {type(error).__name__}: {error}"[:150]

    if not missing:
        return await _same_copy(session, len(entries))
    return (
        f"MISSING from the vault root: {', '.join(missing)} — Obsidian is serving a vault "
        f"that is not this repository's demo-vault/ ({len(entries)} entries found). Open "
        "demo-vault/ as the vault, or the first read fails as a missing note."
    )


async def _served_note(session, path: str) -> str | None:
    """Read one note through the connection, or None if that did not work."""
    try:
        result = await session.call_tool("vault_read", {"path": path})
        payload = "".join(getattr(block, "text", "") for block in (result.content or []))
        return json.loads(payload).get("content")
    except BaseException:  # noqa: BLE001 — a probe that cannot read is not a failure to report
        return None


def _local_notes() -> list[tuple[str, str]]:
    """Every note this checkout's vault holds, as (vault-relative path, content).

    Discovered from the filesystem rather than listed: a literal `daily/2026-08-23.md` here
    would put a demo date into a condition, which is the one thing the repo forbids outright.
    `pristine/` is skipped — it is the reset source, not part of the served vault.
    """
    from agent.reset_state import PRISTINE, VAULT

    out: list[tuple[str, str]] = []
    for path in sorted(VAULT.rglob("*.md")):
        if PRISTINE in path.parents or path == PRISTINE:
            continue
        out.append((path.relative_to(VAULT).as_posix(), path.read_text(encoding="utf-8")))
    return out


async def _same_copy(session, entry_count: int) -> str:
    """Is the vault Obsidian serves the same DIRECTORY as this checkout, or just a twin?

    Matching paths are not enough. Two clones of this repository have byte-identical vaults,
    so a run started in checkout B writes through Obsidian into checkout A, and
    `make reset-state` in B then reports «restored 0 notes, already identical» and clears
    nothing — a no-op that reads as success. That is how a rehearsal survives the reset that
    was supposed to undo it, which is the single thing `make reset-state` exists to prevent.

    Content is the only discriminator: the plugin exposes no vault path. So every note is
    compared, not just one — the notes a run actually mutates are the daily ones, and a check
    that only looked at `profile.md` would stay silent through exactly the divergence it is
    meant to catch. Identical content is inconclusive and stays silent, correctly: while the
    copies agree, writing to either is the same act.
    """
    fine = f"all four paths the agent reads are at the vault root ({entry_count} entries)"
    local = _local_notes()
    if not local:
        return fine

    compared = 0
    for rel, content in local:
        served = await _served_note(session, rel)
        if served is None:
            continue
        compared += 1
        if served.strip() != content.strip():
            return (
                f"{fine}, but {rel} as served differs from this checkout's copy — Obsidian "
                "has a DIFFERENT copy of demo-vault open. Runs write there while "
                "`make reset-state` clears here, so the reset is a no-op. Work from one "
                "checkout, or open this one's demo-vault/ as the vault."
            )
    return f"{fine}; {compared} note(s) match this checkout byte for byte"


async def probe(spec: ConnectionSpec) -> ConnectionReport:
    """Probe one connection. Never raises: a failed probe is the finding."""
    trace = HttpTrace()
    try:
        async with open_session(spec, trace) as (session, _):
            revision, via = negotiated_revision(session)
            listing = await session.list_tools()
            tools = [
                ToolReport(
                    name=tool.name,
                    summary=_summarise(tool.description),
                    has_output_schema=bool(
                        getattr(tool, "outputSchema", None) or getattr(tool, "output_schema", None)
                    ),
                )
                for tool in listing.tools
            ]
            vault = await _probe_vault(session) if spec.key == "obsidian" else None
            return ConnectionReport(
                spec, OK, revision, via, sorted(tools, key=lambda t: t.name), vault=vault
            )
    except BaseException as error:  # noqa: BLE001 — the whole point is to report anything
        spec_hit = classify(error, hint=trace.hint(), connection=spec.key)
        return ConnectionReport(
            spec, DOWN, failure=describe(error), hint=spec_hit.remediation
        )


@dataclass
class InferenceReport:
    base_url: str
    model: str
    key_present: bool
    status: str
    detail: str


async def probe_inference(env: dict[str, str]) -> InferenceReport:
    """Check the model path without spending a completion.

    A models-list request is enough to tell a wrong key from an unreachable host, and it
    costs nothing. A placeholder is never sent anywhere: an unconfigured provider is a
    finding to print, not a request to make.
    """
    base_url = env.get("OPENROUTER_BASE_URL", "").rstrip("/")
    model = env.get("LLM_MODEL", "")
    key = env.get("OPENROUTER_API_KEY", "")
    placeholder = {"", "replace-me"}
    key_present = key not in placeholder

    if not key_present or model in placeholder:
        missing = [
            name
            for name, value in (("OPENROUTER_API_KEY", key), ("LLM_MODEL", model))
            if value in placeholder
        ]
        return InferenceReport(
            base_url or "(unset)", model or "(unset)", key_present, STUB,
            f"not configured: {', '.join(missing)} still placeholder — "
            "`from_env` falls back to the deterministic StubModel, so the whole flow still "
            "runs and every branch still fires; what you lose is real free-text "
            "interpretation and model-written verdict prose",
        )

    try:
        async with httpx2.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"{base_url}/models", headers={"Authorization": f"Bearer {key}"}
            )
        if response.status_code == 200:
            return InferenceReport(base_url, model, True, OK, "models endpoint answered 200")
        return InferenceReport(
            base_url, model, True, DOWN,
            f"models endpoint answered {response.status_code}"
            + (" — the key was refused" if response.status_code in (401, 403) else ""),
        )
    except BaseException as error:  # noqa: BLE001
        return InferenceReport(base_url, model, True, DOWN, f"{type(error).__name__}: {error}"[:160])


@dataclass
class ImportsReport:
    status: str
    detail: str


def probe_imports(module: str = "agent.graph") -> ImportsReport:
    """Can the graph even be imported — i.e. did the install include the agent extras?

    Worth a block of its own because the failure it catches is the first one a stranger
    following the README hits, and it arrives as a raw traceback rather than as anything
    this project's failure taxonomy covers: `langgraph` and `langchain-openai` live under
    `[project.optional-dependencies] agent`, so a bare `uv sync` installs the server and
    not the agent, and `make agent` then dies in an import three frames deep.

    Deliberately not a `FailureClass`: the taxonomy describes states of a running system,
    and an incomplete install is a state of the checkout.

    The module name is a parameter so the unhappy path is testable. Importing the real graph
    to check that the real graph imports is not a check that can be exercised.
    """
    try:
        importlib.import_module(module)
    except ModuleNotFoundError as error:
        return ImportsReport(
            DOWN,
            f"{error.name} is not installed — the agent half of the project lives behind an "
            "optional extra. Run `uv sync --all-extras`; a bare `uv sync` gives you the "
            "custom server only.",
        )
    return ImportsReport(OK, "graph and both MCP clients import")


# The report is read aloud from a screen, so its value column is fixed and long values wrap
# under it instead of running off the edge. Remediations are whole sentences by design —
# «check OBSIDIAN_API_KEY against Settings → Local REST API» is the useful form — and a
# sentence that wraps at the terminal edge loses its alignment and with it its scannability.
_VALUE_COLUMN = 20
_WIDTH = 98


def _field(label: str, text: str) -> list[str]:
    """One `label  value` row, wrapped under the value column."""
    body = textwrap.wrap(str(text), width=_WIDTH - _VALUE_COLUMN) or [""]
    head = f"{'':9}{label:<11}{body[0]}"
    return [head, *(f"{'':{_VALUE_COLUMN}}{line}" for line in body[1:])]


def render(
    reports: list[ConnectionReport], inference: InferenceReport, imports: ImportsReport
) -> str:
    lines: list[str] = []
    mark = lambda status: {OK: "OK  ", STUB: "STUB"}.get(status, "DOWN")  # noqa: E731

    for report in reports:
        spec = report.spec
        lines.append(f"[{mark(report.status)}] {spec.display_name}")
        lines += _field("role", spec.role)
        lines += _field("transport", f"{spec.transport} ({spec.scheme})")
        lines += _field("endpoint", spec.url)
        lines += _field("revision", f"{report.revision}  via {report.revision_via}")
        if spec.api_key is not None:
            lines += _field("auth", f"Authorization: Bearer <{len(spec.api_key)} chars from OBSIDIAN_API_KEY>")
        for note in spec.notes:
            lines += _field("note", note)
        if report.status == OK:
            declared = sum(1 for t in report.tools or [] if t.has_output_schema)
            lines += _field("tools", f"{report.tool_count}, {declared} with an output schema")
            if report.vault:
                lines += _field("vault", report.vault)
            for tool in report.tools or []:
                flag = "out" if tool.has_output_schema else " — "
                lines.append(f"           [{flag}] {tool.name:32} {tool.summary}")
        else:
            lines += _field("failure", report.failure)
            if report.hint:
                lines += _field("fix", report.hint)
        lines.append("")

    lines.append(f"[{mark(inference.status)}] inference provider")
    lines += _field(
        "role",
        "the agent loop's model. The second live network dependency, and the only one with "
        "no offline mode.",
    )
    lines += _field("base_url", inference.base_url)
    lines += _field("model", inference.model)
    lines += _field("api key", "present" if inference.key_present else "missing or placeholder")
    lines += _field("detail", inference.detail)
    lines.append("")

    lines.append(f"[{mark(imports.status)}] agent dependencies")
    lines += _field("role", "LangGraph plus the MCP client, installed by an optional extra")
    lines += _field("detail", imports.detail)
    lines.append("")

    up = sum(1 for r in reports if r.status == OK)
    total_tools = sum(r.tool_count for r in reports if r.status == OK)
    custom = next((r for r in reports if r.spec.key == "nutrilog"), None)
    lines.append(f"summary  {up}/{len(reports)} MCP connections up, {total_tools} tools discovered")
    if custom and custom.status == OK:
        missing = [t.name for t in custom.tools or [] if not t.has_output_schema]
        lines.append(
            f"         custom server exposes {custom.tool_count} tools; "
            + ("every one declares an output schema" if not missing else f"MISSING output schema: {', '.join(missing)}")
        )
    return "\n".join(lines)


async def run(env: dict[str, str] | None = None) -> tuple[str, int]:
    """Return (rendered report, exit code). Non-zero when anything is down."""
    env = env or dict(os.environ)
    specs = [obsidian_spec(env), nutrilog_spec(env)]
    reports = await asyncio.gather(*(probe(spec) for spec in specs))
    inference = await probe_inference(env)
    imports = probe_imports()
    text = render(list(reports), inference, imports)
    # STUB is a healthy state: it is what the README's own default `.env` produces.
    healthy = (
        all(r.status == OK for r in reports)
        and inference.status in (OK, STUB)
        and imports.status == OK
    )
    return text, 0 if healthy else 1
