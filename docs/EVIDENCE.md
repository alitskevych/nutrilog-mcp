# EVIDENCE — every checkable claim, and the command that checks it

**Generated. Do not edit by hand.** The claims live in `docs/evidence_claims.toml`;
`make verify` runs each command, captures what it printed, and rewrites this file.
Editing a row here changes nothing about the repository and is overwritten on the next run.

Every command below is meant to be pasted. Rows marked ⚪ need a connection that was not
up when this was generated — they are listed rather than dropped, because a row that
disappears when it cannot run looks exactly like a row that passed.

`make verify` exits non-zero if any row fails, so a documented claim that stops being
true surfaces as a failing command rather than as prose nobody re-read.

Editing `evidence_claims.toml` makes the full-suite row fail exactly once: the suite
checks this document against the claims file, and on that run this document is still
the previous one. Run `make verify` a second time and it converges.

| | |
|---|---|
| Generated at | 2026-08-28T12:21:16+00:00 |
| Claims | 18 |
| Passed | 18 |
| Failed | 0 |
| Not captured | 0 |
| Claims file digest | `e1f4ae460135` |

- `obsidian` — Obsidian with the plugin enabled, at `https://127.0.0.1:27124/mcp/`: **up**
- `nutrilog` — the custom server (`make server`), at `http://127.0.0.1:8931/mcp`: **up**

---

## Summary

| # | Claim | Status |
|---|---|---|
| [1](#1) | The custom server exposes four tools — one more than the required three — and every one of them declares an output schema. | ✅ pass |
| [2](#2) | `docs/tools.md` cannot disagree with the server: its four machine-readable rows are generated from `tools/list`, and a test holds the committed document against the schemas actually served. | ✅ pass |
| [3](#3) | Catalog dishes store no macronutrients: every number is computed from components through the committed USDA subset, so a dish cannot carry a figure nothing derives. | ✅ pass |
| [4](#4) | No tool has a branch that exists only for the demonstration: the code path shown at the defence is the only code path there is. | ✅ pass |
| [5](#5) | Every component of every catalog dish resolves, and the dishes whose published claim differs from the computed value by more than 15% are named rather than quietly corrected. | ✅ pass |
| [6](#6) | All six violation codes of `check_supplement_stack` fire on the committed demo stack — including the basis trap, where 800 mcg of folic acid is under its own limit and over it once expressed as DFE. | ✅ pass |
| [7](#7) | The energy model's protein floor is a computation over the profile, not a stored number: the contract example in `docs/tools.md` reproduces exactly, and an intake below the floor raises `PROTEIN_FLOOR_BREACH`. | ✅ pass |
| [8](#8) | Every statement in `docs/obsidian_contract.md` is checked against the raw JSON-RPC captured from the live plugin, not against its documentation. | ✅ pass |
| [9](#9) | Writing the verdict twice changes the note once: the write replaces one section rather than the note, and the second pass is a no-op. | ✅ pass |
| [10](#10) | Every failure class carries its own exit code, every documented class states how to provoke it, and no class is silently absorbed by another. | ✅ pass |
| [11](#11) | The whole test suite runs green in a fresh clone with no server running, no vault open and no API key. | ✅ pass |
| [12](#12) | No credential is committed: 37 checks over the ignore rules, the tracked files and the entire git history, run as part of every `make test`. | ✅ pass |
| [13](#13) | The three paths that can carry a credential — `.env`, the plugin's self-signed certificate, and the plugin's own settings directory where it stores the API key — are all ignored. | ✅ pass |
| [14](#14) | The agent discovers both MCP connections — the approved Obsidian server at 16 tools, none declaring an output schema, and the custom server at 4, every one declaring one — and reports the protocol revision it negotiated with each. | ✅ pass |
| [15](#15) | A corrupted Obsidian API key aborts the run with a typed error and exit code 10 — not a traceback, and not a partial verdict. | ✅ pass |
| [16](#16) | Asking for a day whose note does not exist is exit 11, and the message separates a missing input from a day with nothing logged — the two are not the same answer. | ✅ pass |
| [17](#17) | A profile missing `height_cm` is refused at the schema boundary with exit 21: the tool declines the call rather than averaging a number it was never given. | ✅ pass |
| [18](#18) | One value, traced the whole way: `weight_kg: 78` in `profile.md` becomes the argument `profile.weight_kg`, then the floor 1.8 × 78 = 140 g, then the flag `PROTEIN_FLOOR_BREACH`, then one line of the verdict — and `--dry-run` shows the diff without writing it. | ✅ pass |

---

<a id="1"></a>

## 1. The custom server exposes four tools — one more than the required three — and every one of them declares an output schema.

*Asserted in `README.md`, `docs/tools.md`, `DESIGN_RATIONALE.md`.* ✅ pass

`--list-tools` introspects the exact tool set the running process would expose, without binding a port — so this row needs nothing running.

```bash
uv run python -m server --list-tools
```

Output — lines matching `^  "(name|outputSchema)"`, exit code `0`:

```
  "name": "resolve_food_entries",
  "outputSchema": {
  "name": "evaluate_daily_energy_model",
  "outputSchema": {
  "name": "check_supplement_stack",
  "outputSchema": {
  "name": "plan_gap_closing_intake",
  "outputSchema": {
```

<a id="2"></a>

## 2. `docs/tools.md` cannot disagree with the server: its four machine-readable rows are generated from `tools/list`, and a test holds the committed document against the schemas actually served.

*Asserted in `docs/tools.md` header, `TASKS.md` T14.* ✅ pass

```bash
uv run pytest tests/test_tools_doc.py -q
```

Output — in full, exit code `0`:

```
............                                                             [100%]
12 passed in <duration>
```

<a id="3"></a>

## 3. Catalog dishes store no macronutrients: every number is computed from components through the committed USDA subset, so a dish cannot carry a figure nothing derives.

*Asserted in `DESIGN_RATIONALE.md`, `docs/tools.md` — `resolve_food_entries`.* ✅ pass

```bash
uv run pytest tests/test_no_stored_macros.py -q
```

Output — in full, exit code `0`:

```
.                                                                        [100%]
1 passed in <duration>
```

<a id="4"></a>

## 4. No tool has a branch that exists only for the demonstration: the code path shown at the defence is the only code path there is.

*Asserted in `DESIGN_RATIONALE.md`, `agent/demo.py` docstring.* ✅ pass

```bash
uv run pytest tests/test_no_demo_branches.py -q
```

Output — in full, exit code `0`:

```
..                                                                       [100%]
2 passed in <duration>
```

<a id="5"></a>

## 5. Every component of every catalog dish resolves, and the dishes whose published claim differs from the computed value by more than 15% are named rather than quietly corrected.

*Asserted in `DESIGN_RATIONALE.md`, `docs/tools.md` — `CLAIMED_VS_COMPUTED_DELTA`.* ✅ pass

```bash
uv run python data/validate_catalog.py
```

Output — last 6 lines of 16, exit code `0`:

```
office:0151         212        338           —        —  Омлет зі шпинатом і сиром
office:0152         205        277           —        —  Грецький йогурт з горіхами й медом
office:0153         240        438           —        —  Салат з нутом і броколі

dishes: 12  with a published claim: 3  exceeding the 15% threshold: 1
catalog is internally consistent and every component resolves
```

<a id="6"></a>

## 6. All six violation codes of `check_supplement_stack` fire on the committed demo stack — including the basis trap, where 800 mcg of folic acid is under its own limit and over it once expressed as DFE.

*Asserted in `docs/tools.md` — `check_supplement_stack`, `DEFENCE.md` point 8.* ✅ pass

```bash
uv run python data/validate_supplement_stack.py
```

Output — last 8 lines of 49, exit code `0`:

```
    - zinc — limit 40 mg is TOTAL scope, supplements alone contribute 45 mg, food contribution not supplied

          not_compared_wrong_basis  (1)
    - vitamin_a 1800 mcg is in basis 'carotenoid'; the limit is written in 'preformed_retinol'

          the basis trap: folic acid 800 mcg is 20% under the 1000 mcg limit, but the same intake as DFE is 1360 mcg = 136% of it

all four required codes fire in one run; 6 of 6 violation codes have input
```

<a id="7"></a>

## 7. The energy model's protein floor is a computation over the profile, not a stored number: the contract example in `docs/tools.md` reproduces exactly, and an intake below the floor raises `PROTEIN_FLOOR_BREACH`.

*Asserted in `docs/tools.md` — `evaluate_daily_energy_model`.* ✅ pass

```bash
uv run pytest tests/test_tool_behaviour.py -k reproduces_the_contract_example -v
```

Output — last 6 lines of 11, exit code `0`:

```
plugins: langsmith-0.11.1, anyio-4.14.2
collecting ... collected 45 items / 44 deselected / 1 selected

tests/test_tool_behaviour.py::test_reconciled_is_the_default_and_reproduces_the_contract_example PASSED [100%]

======================= 1 passed, 44 deselected in <duration> =======================
```

<a id="8"></a>

## 8. Every statement in `docs/obsidian_contract.md` is checked against the raw JSON-RPC captured from the live plugin, not against its documentation.

*Asserted in `docs/obsidian_contract.md`, `TASKS.md` T10.* ✅ pass

```bash
uv run pytest tests/test_obsidian_contract.py -q
```

Output — in full, exit code `0`:

```
...................                                                      [100%]
19 passed in <duration>
```

<a id="9"></a>

## 9. Writing the verdict twice changes the note once: the write replaces one section rather than the note, and the second pass is a no-op.

*Asserted in `README.md`, `docs/obsidian_contract.md` — side effects.* ✅ pass

```bash
uv run pytest tests/test_idempotent_write.py -q
```

Output — in full, exit code `0`:

```
..                                                                       [100%]
2 passed in <duration>
```

<a id="10"></a>

## 10. Every failure class carries its own exit code, every documented class states how to provoke it, and no class is silently absorbed by another.

*Asserted in `docs/errors.md`, `TASKS.md` T11.* ✅ pass

```bash
uv run pytest tests/test_failures.py -q
```

Output — in full, exit code `0`:

```
....................                                                     [100%]
20 passed in <duration>
```

<a id="11"></a>

## 11. The whole test suite runs green in a fresh clone with no server running, no vault open and no API key.

*Asserted in `Makefile` (`make test`), `README.md`.* ✅ pass

```bash
uv run pytest -q
```

Output — in full, exit code `0`:

```
........................................................................ [ 23%]
........................................................................ [ 47%]
........................................................................ [ 70%]
........................................................................ [ 94%]
..................                                                       [100%]
306 passed in <duration>
```

<a id="12"></a>

## 12. No credential is committed: 37 checks over the ignore rules, the tracked files and the entire git history, run as part of every `make test`.

*Asserted in `README.md`, `TASKS.md` T47.* ✅ pass

```bash
uv run pytest tests/test_no_secrets.py -q
```

Output — in full, exit code `0`:

```
.....................................                                    [100%]
37 passed in <duration>
```

<a id="13"></a>

## 13. The three paths that can carry a credential — `.env`, the plugin's self-signed certificate, and the plugin's own settings directory where it stores the API key — are all ignored.

*Asserted in `.gitignore`, `README.md`, `TASKS.md` T47.* ✅ pass

`git check-ignore` exits 0 only when it has a rule for **every** path it was given, so the exit code is the assertion.

```bash
git check-ignore -v .env certs/obsidian-local-rest-api.crt demo-vault/.obsidian/app.json
```

Output — in full, exit code `0`:

```
.gitignore:2:.env	.env
.gitignore:11:certs/	certs/obsidian-local-rest-api.crt
.gitignore:10:**/.obsidian/	demo-vault/.obsidian/app.json
```

<a id="14"></a>

## 14. The agent discovers both MCP connections — the approved Obsidian server at 16 tools, none declaring an output schema, and the custom server at 4, every one declaring one — and reports the protocol revision it negotiated with each.

*Asserted in `README.md`, `DEFENCE.md` segment 1, `DESIGN_RATIONALE.md`.* ✅ pass

The custom server is already listening when this runs — it is started by `make server` in its own terminal, not spawned by the agent.

```bash
make doctor
```

Output — lines matching `^\[|^summary|^ {9}(tools|endpoint|revision|custom server)`, exit code `0`:

```
[OK  ] Obsidian — Local REST API with MCP
         endpoint   https://127.0.0.1:27124/mcp/
         revision   2025-11-25  via initialize handshake (legacy)
         tools      16, 0 with an output schema
[OK  ] nutrilog-mcp — custom server
         endpoint   http://127.0.0.1:8931/mcp
         revision   2026-07-28  via server/discover
         tools      4, 4 with an output schema
[OK  ] inference provider
[OK  ] agent dependencies
summary  2/2 MCP connections up, 20 tools discovered
         custom server exposes 4 tools; every one declares an output schema
```

<a id="15"></a>

## 15. A corrupted Obsidian API key aborts the run with a typed error and exit code 10 — not a traceback, and not a partial verdict.

*Asserted in `docs/errors.md`, `DEFENCE.md` segment 4.* ✅ pass

```bash
OBSIDIAN_API_KEY=deadbeef uv run python -m agent --date 2026-08-23
```

Output — in full, exit code `10`:

```
FAILED  OBSIDIAN_UNAUTHORISED  (exit 10)
  what   the Obsidian connection refused the API key
  when   reading inputs for 2026-08-23
  cause  MCPError: Server returned an error response
  fix    check OBSIDIAN_API_KEY against Settings -> Local REST API. The key is per vault, so a key from a different vault authenticates against nothing.
  state  the run was aborted; no verdict was written to any note
```

<a id="16"></a>

## 16. Asking for a day whose note does not exist is exit 11, and the message separates a missing input from a day with nothing logged — the two are not the same answer.

*Asserted in `docs/errors.md`, `DEFENCE.md` segment 5.* ✅ pass

```bash
uv run python -m agent --date 2026-01-15
```

Output — in full, exit code `11`:

```
FAILED  OBSIDIAN_NOTE_NOT_FOUND  (exit 11)
  what   the requested note does not exist in the vault
  when   reading inputs for 2026-01-15
  cause  daily/2026-01-15.md: File not found: daily/2026-01-15.md
  fix    check the path and the date. This is not the same as a day with nothing logged: an absent note is a missing input, an empty note is a real answer.
  state  the run was aborted; no verdict was written to any note
```

<a id="17"></a>

## 17. A profile missing `height_cm` is refused at the schema boundary with exit 21: the tool declines the call rather than averaging a number it was never given.

*Asserted in `docs/errors.md` — `PROFILE_INCOMPLETE`, `DEFENCE.md` segment 5.* ✅ pass

`profile-incomplete.md` exists so this can be forced without editing a note mid-demonstration.

```bash
uv run python -m agent --date 2026-08-24 --profile-note profile-incomplete.md --dry-run
```

Output — in full, exit code `21`:

```
read daily/2026-08-24.md: 3 journal lines, 9 policy fields, 9 supplements
model: anthropic/claude-sonnet-4.5

FAILED  NUTRILOG_TOOL_REFUSED  (exit 21)
  what   a tool on the custom server refused the call
  when   running the flow for 2026-08-24
  cause  RuntimeError: evaluate_daily_energy_model failed: Error executing tool evaluate_daily_energy_model: 1 validation error for evaluate_daily_energy_modelArguments
profile.height_cm
  Field required [type=missing, input_value={'sex': 'male', 'a
  fix    the refusal names its own code — PROFILE_INCOMPLETE, WHOOP_DAY_MISSING, UNIT_UNCONVERTIBLE, CONSTRAINT_NOT_EVALUABLE and the rest are documented in docs/errors.md. A refusal is an answer: the tool declined rather than guessing.
  state  the run was aborted; no verdict was written to any note
  note   the tool that refused is named above, with its own code
```

<a id="18"></a>

## 18. One value, traced the whole way: `weight_kg: 78` in `profile.md` becomes the argument `profile.weight_kg`, then the floor 1.8 × 78 = 140 g, then the flag `PROTEIN_FLOOR_BREACH`, then one line of the verdict — and `--dry-run` shows the diff without writing it.

*Asserted in `DEFENCE.md` — the 45-second trace, `TASKS.md` T46.* ✅ pass

```bash
LLM_MODEL=replace-me uv run python -m agent --date 2026-08-23 --dry-run
```

Output — lines matching `PROTEIN_FLOOR_BREACH|> Вердикт \(version|dry-run: nothing`, exit code `0`:

```
- PROTEIN_FLOOR_BREACH: 69.4 г = 0.89 г/кг, поріг 1.8 г/кг (140 г при 78 кг)
--- daily/2026-08-23.md :: 2026-08-23 > Вердикт (version 0d4409)
  + - PROTEIN_FLOOR_BREACH: 69.4 г = 0.89 г/кг, поріг 1.8 г/кг (140 г при 78 кг)
--dry-run: nothing was written
```

