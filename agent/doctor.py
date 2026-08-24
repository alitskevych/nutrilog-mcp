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
import os
import ssl
from dataclasses import dataclass

import httpx2

from agent.connections import (
    ConnectionSpec,
    negotiated_revision,
    obsidian_spec,
    nutrilog_spec,
    open_session,
)

OK = "ok"
DOWN = "down"

# Failure classes worth telling apart, because each has a different fix and they are
# indistinguishable if you only print the traceback.
FAILURE_HINTS = (
    ("certificate verify failed", "self-signed certificate rejected — set SSL_CERT_FILE to the plugin's .crt, or enable plain HTTP on 27123"),
    ("connection refused", "nothing is listening — is the process started, and is the plugin loaded in the open vault?"),
    ("all connection attempts failed", "nothing is listening on that port — start the process, or reload the plugin so Obsidian loads it"),
    ("401", "the API key was refused — check OBSIDIAN_API_KEY against the plugin's settings"),
    ("403", "the request was rejected after authenticating — check the plugin's bindings"),
    ("404", "the endpoint path is wrong — the MCP endpoint is /mcp/, not /"),
    ("timed out", "the endpoint accepted the connection but never answered"),
)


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

    @property
    def tool_count(self) -> int:
        return len(self.tools or [])


def _leaves(error: BaseException) -> list[BaseException]:
    """Flatten an exception tree to the causes that actually say something.

    anyio wraps transport failures in an `ExceptionGroup`, whose own message is
    "unhandled errors in a TaskGroup" — which is exactly as useful as printing nothing.
    Unwrapping matters here more than anywhere else in this file: the whole reason
    `--doctor` exists is that "certificate rejected" and "nothing is listening" need
    different fixes, and they are indistinguishable while the wrapper is what gets shown.
    """
    if isinstance(error, BaseExceptionGroup):
        return [leaf for sub in error.exceptions for leaf in _leaves(sub)]
    nested = []
    for cause in (error.__cause__, error.__context__):
        if cause is not None and cause is not error:
            nested.extend(_leaves(cause))
    return [error, *nested]


def _describe(error: BaseException) -> str:
    """The innermost distinct causes, outermost first, as one line."""
    seen: list[str] = []
    for leaf in _leaves(error):
        text = f"{type(leaf).__name__}: {leaf}".strip()
        if text and text not in seen and "unhandled errors in a TaskGroup" not in text:
            seen.append(text)
    return " <- ".join(seen[:3])[:240] or f"{type(error).__name__}: {error}"[:240]


def _classify(error: BaseException) -> str | None:
    """Match the whole exception tree against known failure shapes, not just the top."""
    haystack = " ".join(
        f"{type(leaf).__name__}: {leaf}" for leaf in _leaves(error)
    ).lower()
    for needle, hint in FAILURE_HINTS:
        if needle in haystack:
            return hint
    if any(isinstance(leaf, ssl.SSLError) for leaf in _leaves(error)):
        return "TLS failed for a reason not matched above — inspect the certificate chain"
    return None


def _summarise(description: str | None) -> str:
    """First sentence of the model-facing description, which is what guides selection."""
    if not description:
        return "(no description)"
    first = description.strip().split(". ")[0].rstrip(".")
    return first if len(first) <= 96 else first[:93] + "..."


async def probe(spec: ConnectionSpec) -> ConnectionReport:
    """Probe one connection. Never raises: a failed probe is the finding."""
    try:
        async with open_session(spec) as session:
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
            return ConnectionReport(spec, OK, revision, via, sorted(tools, key=lambda t: t.name))
    except BaseException as error:  # noqa: BLE001 — the whole point is to report anything
        return ConnectionReport(spec, DOWN, failure=_describe(error), hint=_classify(error))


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
            base_url or "(unset)", model or "(unset)", key_present, DOWN,
            f"not configured: {', '.join(missing)} still placeholder — the agent loop cannot run",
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


def render(reports: list[ConnectionReport], inference: InferenceReport) -> str:
    lines: list[str] = []
    mark = lambda status: "OK  " if status == OK else "DOWN"  # noqa: E731

    for report in reports:
        spec = report.spec
        lines.append(f"[{mark(report.status)}] {spec.display_name}")
        lines.append(f"         role       {spec.role}")
        lines.append(f"         transport  {spec.transport} ({spec.scheme})")
        lines.append(f"         endpoint   {spec.url}")
        lines.append(f"         revision   {report.revision}  via {report.revision_via}")
        if spec.api_key is not None:
            lines.append(f"         auth       Authorization: Bearer <{len(spec.api_key)} chars from OBSIDIAN_API_KEY>")
        for note in spec.notes:
            lines.append(f"         note       {note}")
        if report.status == OK:
            declared = sum(1 for t in report.tools or [] if t.has_output_schema)
            lines.append(f"         tools      {report.tool_count}, {declared} with an output schema")
            for tool in report.tools or []:
                flag = "out" if tool.has_output_schema else " — "
                lines.append(f"           [{flag}] {tool.name:32} {tool.summary}")
        else:
            lines.append(f"         failure    {report.failure}")
            if report.hint:
                lines.append(f"         fix        {report.hint}")
        lines.append("")

    lines.append(f"[{mark(inference.status)}] inference provider")
    lines.append("         role       the agent loop's model. The second live network dependency,")
    lines.append("                    and the only one with no offline mode.")
    lines.append(f"         base_url   {inference.base_url}")
    lines.append(f"         model      {inference.model}")
    lines.append(f"         api key    {'present' if inference.key_present else 'missing or placeholder'}")
    lines.append(f"         detail     {inference.detail}")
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
    text = render(list(reports), inference)
    healthy = all(r.status == OK for r in reports) and inference.status == OK
    return text, 0 if healthy else 1
