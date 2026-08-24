#!/usr/bin/env python3
"""Capture the Obsidian tool contract from the live connection, as raw JSON-RPC.

Why raw pairs and not a summary
-------------------------------
`tools/list` proves discovery. It does not prove the connection was *called*, and a
configured-but-never-called connection explicitly fails Part A. So the artifacts this
writes include a full request/response pair for the read tool and one for the write tool —
the only evidence that closes the gap between "the agent found 16 tools" and "the agent
used them".

The MCP client does not hand back the wire format, so the capture happens at the transport
via httpx event hooks. Streamable HTTP answers can arrive as `text/event-stream`, so the
`data:` frames are unwrapped back into the JSON-RPC objects they carry.

The write pair is captured against a throwaway note, never a demo day. A capture that
leaves a verdict in a committed note would make the vault's committed state depend on when
this last ran.

Nothing reaches the artifacts without passing the scrubber: the API key travels in an
`Authorization` header, and `.gitignore` cannot help with files that must be committed.

Usage
-----
    uv run python -m agent.capture_contract
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client._probe import negotiate_auto
from mcp.client.streamable_http import streamable_http_client

from agent.connections import negotiated_revision, obsidian_spec

DOCS = Path(__file__).resolve().parent.parent / "docs"
READ_TOOL = "vault_read"
WRITE_TOOL = "vault_patch"
SAMPLE_NOTE = "daily/2026-08-23.md"
SCRATCH_NOTE = "_contract-capture-scratch.md"
SCRATCH_BODY = "# Scratch\n\n## Notes\n\nHuman text that must survive the patch.\n\n## Вердикт\n"

REDACT_HEADERS = {"authorization", "x-api-key", "cookie", "set-cookie"}


class Recorder:
    """Records JSON-RPC frames off the wire, keyed by the method they carry."""

    def __init__(self, secret: str) -> None:
        self.secret = secret
        self.exchanges: list[dict] = []
        self._pending: dict | None = None

    def scrub(self, value):
        if isinstance(value, dict):
            return {
                key: ("<redacted>" if key.lower() in REDACT_HEADERS else self.scrub(item))
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self.scrub(item) for item in value]
        if isinstance(value, str) and self.secret and self.secret in value:
            return value.replace(self.secret, "<redacted>")
        return value

    @staticmethod
    def _frames(raw: bytes) -> list:
        """Parse a body that may be plain JSON or an SSE stream of `data:` frames."""
        text = raw.decode("utf-8", "replace").strip()
        if not text:
            return []
        if text.startswith("{") or text.startswith("["):
            try:
                return [json.loads(text)]
            except json.JSONDecodeError:
                return [{"_unparsed": text[:400]}]
        frames = []
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                try:
                    frames.append(json.loads(payload))
                except json.JSONDecodeError:
                    frames.append({"_unparsed": payload[:400]})
        return frames

    async def on_request(self, request) -> None:
        body = await request.aread()
        self._pending = {
            "http": {
                "method": request.method,
                "url": str(request.url),
                "headers": self.scrub(dict(request.headers)),
            },
            "jsonrpc": self.scrub(self._frames(body)),
        }

    async def on_response(self, response) -> None:
        body = await response.aread()
        exchange = {
            "request": self._pending or {},
            "response": {
                "http": {
                    "status": response.status_code,
                    "content_type": response.headers.get("content-type", ""),
                    "headers": self.scrub(dict(response.headers)),
                },
                "jsonrpc": self.scrub(self._frames(body)),
            },
        }
        self.exchanges.append(exchange)
        self._pending = None

    def find(self, tool_name: str) -> dict | None:
        """The exchange whose request called `tool_name`."""
        for exchange in self.exchanges:
            for frame in exchange["request"].get("jsonrpc") or []:
                if not isinstance(frame, dict):
                    continue
                params = frame.get("params") or {}
                if frame.get("method") == "tools/call" and params.get("name") == tool_name:
                    return exchange
        return None


def _write(path: Path, payload: dict, secret: str) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if secret and secret in text:
        raise SystemExit(f"refusing to write {path.name}: the API key survived scrubbing")
    if "Bearer " in text and "<redacted>" not in text:
        raise SystemExit(f"refusing to write {path.name}: an unredacted bearer token is present")
    path.write_text(text, encoding="utf-8")
    print(f"wrote {path.relative_to(DOCS.parent)}", file=sys.stderr)


async def capture() -> int:
    from dotenv import dotenv_values

    env = {k: v for k, v in dotenv_values(".env").items() if v}
    spec = obsidian_spec(env)
    secret = spec.api_key or ""

    recorder = Recorder(secret)
    headers = {"Authorization": f"Bearer {secret}"} if secret else {}
    verify: bool | str = True
    if spec.ca_bundle and Path(spec.ca_bundle).exists():
        verify = spec.ca_bundle

    client = httpx2.AsyncClient(
        headers=headers,
        verify=verify,
        timeout=15.0,
        event_hooks={"request": [recorder.on_request], "response": [recorder.on_response]},
    )

    async with streamable_http_client(spec.url, http_client=client) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await negotiate_auto(session)
            # Via the shared helper: this SDK exposes the field in snake_case, and reading
            # the camelCase name silently yields "unknown".
            revision, revision_via = negotiated_revision(session)

            # Read: a real demo note, so the response shows the shape the agent consumes.
            await session.call_tool(READ_TOOL, {"path": SAMPLE_NOTE})

            # Write: a throwaway note. Capturing this against a demo day would leave a
            # verdict in a committed file and make its state depend on when this last ran.
            await session.call_tool("vault_write", {"path": SCRATCH_NOTE, "content": SCRATCH_BODY})
            document_map = await session.call_tool("vault_get_document_map", {"path": SCRATCH_NOTE})
            version = json.loads(
                "".join(getattr(b, "text", "") for b in (document_map.content or []))
            )["version"]
            await session.call_tool(
                WRITE_TOOL,
                {
                    "path": SCRATCH_NOTE,
                    "targetType": "heading",
                    "target": ["Scratch", "Вердикт"],
                    "operation": "replace",
                    "scope": "content",
                    "content": "- remaining 260 kcal\n- PROTEIN_FLOOR_BREACH: 1.09 g/kg against 1.8\n",
                    "ifMatch": version,
                },
            )
            await session.call_tool("vault_delete", {"path": SCRATCH_NOTE})

    meta = {
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "endpoint": spec.url,
        "negotiated_protocol_revision": revision,
        "negotiated_via": revision_via,
        "server": "Obsidian plugin 'Local REST API with MCP'",
        "redaction": "Authorization and any occurrence of the API key are replaced with <redacted>",
    }

    for tool_name, filename in ((READ_TOOL, "obsidian_raw_call_read.json"), (WRITE_TOOL, "obsidian_raw_call_write.json")):
        exchange = recorder.find(tool_name)
        if exchange is None:
            print(f"no exchange captured for {tool_name}", file=sys.stderr)
            return 1
        _write(DOCS / filename, {"meta": {**meta, "tool": tool_name}, "exchange": exchange}, secret)

    print(f"{len(recorder.exchanges)} HTTP exchanges seen", file=sys.stderr)
    return 0


def main() -> int:
    return asyncio.run(capture())


if __name__ == "__main__":
    raise SystemExit(main())
