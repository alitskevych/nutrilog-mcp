"""MCP client wiring for both connections, shared by `--doctor` and the agent loop.

Why the clients live here and not inside the graph
-------------------------------------------------
Both connections are opened the same way and differ only in what they need on the wire —
one carries an API key and a self-signed certificate, the other needs neither. Keeping
that difference in one place is what lets `--doctor` report exactly what the agent will
use, rather than a second implementation that might agree by accident.

The protocol revisions genuinely differ between the two servers, and that is worth stating
rather than smoothing over: our own server answers `server/discover` (revision 2026-07-28,
stateless), while the Obsidian plugin still mints session ids and expects the older
`initialize` handshake. `negotiate_auto` probes the modern path and falls back, so one
client library talks to both — and the negotiated revision is reported per connection
because a single number would be wrong for one of them.

Never call `session.initialize()` directly here. It forces the legacy handshake and
negotiates 2025-11-25 even against a modern server, which reads as "the server is old"
when the truth is "the client did not ask".
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client._probe import negotiate_auto
from mcp.client.streamable_http import streamable_http_client

DEFAULT_OBSIDIAN_URL = "https://127.0.0.1:27124/mcp/"
DEFAULT_NUTRILOG_URL = "http://127.0.0.1:8931/mcp"
CONNECT_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class ConnectionSpec:
    """Everything needed to open one MCP connection, and to describe it when it fails."""

    key: str
    display_name: str
    url: str
    role: str
    api_key: str | None = None
    ca_bundle: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def transport(self) -> str:
        return "Streamable HTTP"

    @property
    def scheme(self) -> str:
        return self.url.split("://", 1)[0]


def obsidian_spec(env: dict[str, str] | None = None) -> ConnectionSpec:
    """The approved existing server: the Obsidian plugin, which is itself the MCP server."""
    env = env or dict(os.environ)
    url = env.get("OBSIDIAN_MCP_URL") or DEFAULT_OBSIDIAN_URL
    ca = env.get("SSL_CERT_FILE")
    notes: list[str] = []
    if url.startswith("http://"):
        notes.append(
            "plain HTTP: transport encryption is off, the API key still travels in "
            "Authorization"
        )
    elif ca:
        # The plugin serves HTTPS with a self-signed certificate, which most clients
        # reject by default — and the rejection looks like the server being down.
        exists = Path(ca).exists()
        notes.append(f"trusting self-signed certificate from {ca}" if exists else f"SSL_CERT_FILE points at {ca}, which does not exist")
    else:
        notes.append(
            "HTTPS with no SSL_CERT_FILE set: a self-signed certificate will be rejected, "
            "and that failure is easy to misread as an unreachable server"
        )
    return ConnectionSpec(
        key="obsidian",
        display_name="Obsidian — Local REST API with MCP",
        url=url,
        role="approved existing server: reads the journal and profile, writes the verdict block",
        api_key=env.get("OBSIDIAN_API_KEY"),
        ca_bundle=ca,
        notes=tuple(notes),
    )


def nutrilog_spec(env: dict[str, str] | None = None) -> ConnectionSpec:
    """Our own server: a separate process, started independently of the agent."""
    env = env or dict(os.environ)
    return ConnectionSpec(
        key="nutrilog",
        display_name="nutrilog-mcp — custom server",
        url=env.get("NUTRILOG_MCP_URL") or DEFAULT_NUTRILOG_URL,
        role="custom server: four domain tools over the committed datasets",
        notes=("stateless_http: implements revision 2026-07-28, so server/discover answers",),
    )


@dataclass
class HttpTrace:
    """Records non-2xx HTTP responses so a failure can be classified by status.

    The MCP client reports a rejected request as a generic JSON-RPC internal error
    (`-32603`, "Server returned an error response") and drops the HTTP status on the way.
    That status is the difference between "the key was refused" and "the note is missing",
    so it is captured here at the transport and handed to the classifier as a hint.
    """

    statuses: list[int] = field(default_factory=list)

    @property
    def last(self) -> int | None:
        return self.statuses[-1] if self.statuses else None

    def hint(self) -> str:
        return f"http {self.last}" if self.last else ""


def _http_client(spec: ConnectionSpec, trace: HttpTrace) -> httpx2.AsyncClient:
    headers = {}
    if spec.api_key:
        headers["Authorization"] = f"Bearer {spec.api_key}"
    verify: bool | str = True
    if spec.ca_bundle and Path(spec.ca_bundle).exists():
        verify = spec.ca_bundle
    async def record(response) -> None:
        if response.status_code >= 400:
            trace.statuses.append(response.status_code)

    return httpx2.AsyncClient(
        headers=headers,
        verify=verify,
        timeout=CONNECT_TIMEOUT_S,
        event_hooks={"response": [record]},
    )


@asynccontextmanager
async def open_session(spec: ConnectionSpec, trace: HttpTrace | None = None):
    """Open an MCP session, yielding it with the transport trace beside it.

    The trace can be supplied by the caller, and for the failure paths it has to be: a
    rejected key fails during negotiation, inside this context manager, so a trace created
    here would be gone by the time the caller's `except` runs. Owning it outside is what
    keeps the HTTP status available where the classification happens.
    """
    trace = trace if trace is not None else HttpTrace()
    client = _http_client(spec, trace)
    async with streamable_http_client(spec.url, http_client=client) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await negotiate_auto(session)
            yield session, trace


def negotiated_revision(session: ClientSession) -> tuple[str, str]:
    """Return (revision, how it was reached).

    Reported per connection because the two servers really are on opposite sides of a
    protocol revision, and a single number would be a lie about one of them.
    """
    discover = getattr(session, "discover_result", None)
    if discover is not None:
        return "2026-07-28", "server/discover"
    initialize = getattr(session, "initialize_result", None)
    if initialize is not None:
        revision = getattr(initialize, "protocolVersion", None) or getattr(
            initialize, "protocol_version", "unknown"
        )
        return str(revision), "initialize handshake (legacy)"
    return "unknown", "not negotiated"
