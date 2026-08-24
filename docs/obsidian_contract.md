# The approved existing server: Obsidian «Local REST API with MCP»

Everything below was read off the live connection, not out of the plugin's documentation.
The raw evidence sits beside this file:

| Artifact | What it proves |
|---|---|
| `obsidian_raw_tools_list.json` | discovery — 16 tools, and **0 of them declare an `outputSchema`** |
| `obsidian_raw_call_read.json` | the read tool was **actually called**: full JSON-RPC request and response |
| `obsidian_raw_call_write.json` | the same for the write tool |

Regenerate all three with `make capture-obsidian`. The `Authorization` header and any
occurrence of the API key are replaced with `<redacted>` before anything is written, and
the writer refuses to emit a file where either survived.

## Why this server, in this project

The agent's whole input is text a person wrote by hand: the journal lines, the
anthropometry, the declared deficit policy, the pantry, the supplement stack. None of it
exists anywhere else, so the vault is not a convenience — it is the only source. And the
output belongs back in the same note, next to what the person wrote, which is why the write
half matters as much as the read half.

Two properties made it the right pick rather than merely an allowed one:

* **The approved repository is itself the MCP server.** Since 4.0.0 the plugin serves
  `/mcp/` over Streamable HTTP from inside Obsidian, so no third-party wrapper is involved
  and there is no "unverifiable substitute" question to answer. Installed here: **5.1.0**.
* **Its lifecycle is genuinely independent of the agent.** The server runs inside a
  long-lived desktop application that was already open before the agent existed. Under
  stdio a client spawns its server as a child process, which is precisely why both
  connections in this project are HTTP.

### The protocol epoch, stated rather than smoothed over

The two connections in this project sit on **opposite sides of a protocol revision**, and
that is worth saying out loud:

| Connection | Negotiated | How |
|---|---|---|
| Obsidian plugin | `2025-11-25` | `initialize` handshake (legacy) |
| our custom server | `2026-07-28` | `server/discover` |

The plugin still mints session ids via `StreamableHTTPServerTransport({sessionIdGenerator})`;
revision 2026-07-28 removed protocol sessions entirely. One client library talks to both
because `negotiate_auto` probes the modern path and falls back. **Calling
`session.initialize()` directly negotiates `2025-11-25` even against a modern server** —
which reads as "the server is old" when the truth is "the client did not ask".

### No structured output, verified

Not one of the 16 tools declares an `outputSchema`. Every result is a JSON *string* inside
a text block, which the caller has to parse. Part B's structured-output requirement is
therefore met by our own server, where all four tools declare one and return
`structuredContent`. Saying that with the dump to hand costs less than claiming a capability
that is not there.

---

## Tool 1 — `vault_read`

| Contract element | Content |
|---|---|
| **Name** | `vault_read` |
| **Purpose** | Reads one note. The agent calls it five times per run — the day's journal, the profile, the pantry, the supplement stack, and then once more with `targetType: heading` to read the verdict section it is about to replace — and every number in the verdict traces back to one of them. It is called first, before any tool on the custom server, because a failure here must abort the run rather than produce a verdict from nothing. |

**Model-facing description** (verbatim from `tools/list`):

> Read a vault file's content and metadata. Returns a JSON object with: content (full
> markdown text), path, tags (array of tag strings), frontmatter (parsed YAML front-matter
> as an object), stat ({ctime, mtime, size}), links (array of vault-relative paths this file
> links to), backlinks (array of vault-relative paths of files that link here), and
> unresolvedLinks (array of link text in this file that does not resolve to an existing
> vault file). Throws if the file does not exist.
>
> When targetType and target are both provided, returns only the matched section as a plain
> string (markdown) or JSON value (frontmatter) instead of the full object. To save context,
> call vault_get_document_map first to identify headings, block IDs, or frontmatter keys,
> and prefer targeted reads over full reads for anything but short files.

**Input schema**

| Field | Type | Required | Constraint |
|---|---|---|---|
| `path` | string | **yes** | vault-relative |
| `targetType` | string | no | `heading` \| `block` \| `frontmatter` |
| `target` | any | no | for a heading: an **array** of heading texts from the top level down. A bare string is rejected even for a top-level heading |
| `scope` | string | no | `content` \| `marker` \| `markerAndContent`, default `content` |

**Output schema** — **none declared.** The response carries a text block holding a JSON
string. Parsed, it has `content`, `path`, `tags`, `frontmatter`, `stat{ctime,mtime,size}`,
`links`, `backlinks`, `unresolvedLinks`. With `targetType` and `target` supplied it returns
only the matched section instead of the object.

**Error conditions** — observed, not assumed. Full taxonomy in `errors.md`.

| Provoked by | Surfaces as | Exit |
|---|---|---:|
| a wrong API key | HTTP 401, flattened by the MCP client into a generic `-32603`; classified from the status captured at the transport | 10 |
| a note that does not exist | a tool result with `is_error` and `File not found: daily/2026-01-15.md` — **not** an exception | 11 |
| Obsidian closed or plugin disabled | `ConnectionRefusedError: [Errno 61] Connect call failed ('127.0.0.1', 27124)` | 12 |
| `SSL_CERT_FILE` unset over HTTPS | `SSLCertVerificationError: ('"Obsidian Local REST API" certificate is not trusted',)` | 13 |

The missing-note case is the one worth noting: the plugin reports it **inside a successful
response**, so a caller that only catches exceptions reads it as an empty note. That is the
difference between "the vault is unreachable" and "today has nothing logged", and it has to
survive to the output.

**Side effects** — **none.** A read mutates nothing. It does touch the network (localhost
HTTPS) and the API key travels in `Authorization`.

**Example** — the full pair is in `obsidian_raw_call_read.json`. Request:

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call",
 "params":{"name":"vault_read","arguments":{"path":"daily/2026-08-23.md"},"_meta":{}}}
```

Response: HTTP 200, `content-type: text/event-stream`, one `data:` frame whose `result`
carries a text block containing `{"content":"# 2026-08-23\n\n## Їжа\n\n- 08:15 …", …}`.

---

## Tool 2 — `vault_patch`

| Contract element | Content |
|---|---|
| **Name** | `vault_patch` |
| **Purpose** | Writes the verdict into the day's note, and nothing else. The agent calls it last, once, targeting the heading path that ends in `Вердикт`. The design originally assumed the plugin could only replace a whole note and built comment markers plus a length heuristic around that; the live contract showed the assumption was wrong, so the boundary is now structural instead of guarded. |

**Model-facing description** (verbatim, abridged to the first three paragraphs; the full
text is in the dump):

> Edit a vault file with a single structured instruction: an operation applied to a scope of
> a target node.
>
> - operation: 'replace', 'prepend', 'append', or 'delete'.
> - scope (default 'content'): 'content' = the node's body; 'marker' = its label (heading
>   line / block '^id' / frontmatter key); 'markerAndContent' = the whole node/subtree;
>   'parent' = the node's place in the tree (heading move only).
> - The payload rides in exactly one field, chosen by what it is: 'content' (a markdown/text
>   string), 'value' (arbitrary JSON …), or 'destination' (where a moved heading lands).

**Input schema**

| Field | Type | Required | Constraint |
|---|---|---|---|
| `path` | string | **yes** | vault-relative |
| `targetType` | string | **yes** | `heading` \| `block` \| `frontmatter` |
| `target` | any | **yes** | heading path array, or `null`/`[]` for the document root |
| `operation` | string | **yes** | `replace` \| `prepend` \| `append` \| `delete` |
| `scope` | string | no | `content` \| `marker` \| `markerAndContent` \| `parent`, default `content` |
| `content` | string | no | exactly one of `content` / `value` / `destination` |
| `value` | any | no | structured payload |
| `destination` | object | no | heading move only |
| `within` | integer | no | picks one top-level body block inside a heading section |
| `ifMatch` | string | no | the `version` from a prior document map |
| `createTargetIfMissing` | boolean | no | default `false` |
| `rejectIfContentPreexists` | boolean | no | default `false`; makes `prepend`/`append` idempotent on retry |

What this project sends: `targetType: heading`, `target: [<the note's H1>, "Вердикт"]`,
`operation: replace`, `scope: content`, plus `ifMatch`. The heading path is **discovered
from the document map**, never built from the date — otherwise a demo date would appear in
a code path, which a separate AST test forbids.

**Output schema** — none declared, same as every other tool here.

**Error conditions**

| Provoked by | Surfaces as |
|---|---|
| a stale `ifMatch` | `ifMatch precondition failed: expected version ee0f8c, document is at bcc8c4` — and **the file is not modified** |
| a heading path that does not exist, without `createTargetIfMissing` | a tool error naming the unresolved target |
| more than one of `content` / `value` / `destination` | rejected before the edit |
| the four connection failures above | identical to `vault_read`; same exit codes |

**Side effects** — **this is the one tool in the project that mutates something a human
owns**, so precisely:

* it edits **one addressed node** — the body of the heading named `Вердикт`. Verified on a
  live vault: after the patch, the food list and the human notes came back byte-identical
  while the verdict section changed. Nothing outside that section is reachable by this code
  path;
* the write is **conditional**. `ifMatch` carries the version read moments earlier, so if
  the note changed in between — someone typing in Obsidian while the agent runs — the patch
  fails without touching the file;
* `replace` is **idempotent**. Three consecutive writes of the same verdict produced
  byte-identical content. Compare content, not the `vault_read` object: that carries
  `stat.mtime`, which changes every time;
* `--dry-run` prints the diff of exactly that section instead of applying it.

**Example** — the full pair is in `obsidian_raw_call_write.json`, captured against a
throwaway note so the committed demo days stay verdict-free. Request:

```json
{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"vault_patch","arguments":{
  "path":"_contract-capture-scratch.md",
  "targetType":"heading","target":["Scratch","Вердикт"],
  "operation":"replace","scope":"content",
  "content":"- remaining 260 kcal\n- PROTEIN_FLOOR_BREACH: 1.09 g/kg against 1.8\n",
  "ifMatch":"<version from the document map>"}}}
```

---

## The sixty-second version

The approved repository is the MCP server itself — installed 5.1.0, serving `/mcp/` over
Streamable HTTP from inside Obsidian, which is what makes "started independently of the
agent" literally true. Sixteen tools, none declaring an output schema, so structured output
is our server's job and we can point at the dump instead of claiming otherwise. The agent
uses three of them: `vault_read` five times, `vault_get_document_map` once to find the
`Вердикт` heading and the version token that makes the write conditional, and `vault_patch`
once to put the verdict back beside everything the person wrote by hand. That write is the only thing in the
project that changes a human's file, so it is scoped to one heading, made conditional on the
version we read, and idempotent on repeat — and `--dry-run` shows the diff rather than
applying it. Four failures of this connection are handled with distinct exit codes, and each
one says in its own output that no verdict was written.
