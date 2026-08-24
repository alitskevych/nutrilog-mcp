# Errors: three result classes, and one code per row

Every code this system can emit, and which of three classes it belongs to. The classes
matter more than the codes: Part B requires that a caller can tell a failure from a
successful empty result, and this domain produces an unusual number of cases that could
plausibly be read either way.

| Class | Shape on the wire | What it means |
|---|---|---|
| **Failure** | MCP tool error — the call raises. Never a successful payload full of zeros. | The question could not be answered. |
| **Partial degradation** | Success, `degraded: true`, non-empty `errors[]` naming the source. | Answered, but one source did not contribute and the output says which. |
| **Empty success** | Success with explicit emptiness markers and a reason. Never a bare zero. | Answered, and the answer is "nothing", with the reason attached. |

The distinction that costs the most if collapsed: **"the vault is unreachable" and "today
has nothing logged" are different answers.** A run that fails to read must never produce
the second while the first is true, which is why every failure below aborts before the
custom server is called.

---

## Approved existing server — the Obsidian connection

Four realistic failures. On screen they used to look almost identical, because the MCP
client flattens a rejected HTTP request into a generic JSON-RPC `-32603` and anyio wraps
transport errors in an `ExceptionGroup` whose own message is `unhandled errors in a
TaskGroup`. Both wrappers are unpicked before classification: the HTTP status is captured
at the transport, and the exception tree is walked to its leaves.

All four are **failures**. All four print a typed message rather than a traceback, and each
carries a distinct exit code so a wrapper script can tell them apart without parsing text.

| Code | Exit | Provoke it by | Observed cause |
|---|---:|---|---|
| `OBSIDIAN_UNAUTHORISED` | 10 | changing one character of `OBSIDIAN_API_KEY` | `MCPError: Server returned an error response` — classified by the captured HTTP 401, which the MCP layer discards |
| `OBSIDIAN_NOTE_NOT_FOUND` | 11 | running for a date with no note | `daily/2026-01-15.md: File not found: daily/2026-01-15.md` |
| `OBSIDIAN_UNREACHABLE` | 12 | quitting Obsidian, or toggling the plugin off | `ConnectError: All connection attempts failed <- OSError <- ConnectionRefusedError: [Errno 61] Connect call failed ('127.0.0.1', 27124)` |
| `OBSIDIAN_TLS_UNTRUSTED` | 13 | unsetting `SSL_CERT_FILE` while the endpoint is HTTPS | `SSLCertVerificationError: ('"Obsidian Local REST API" certificate is not trusted',)` |

Each message states, in its own line, that nothing was written to any note. That line is
the point: a partial verdict written after a failed read would look complete.

### Two of these are not what they appear

**`OBSIDIAN_NOTE_NOT_FOUND` is not `PROFILE_INCOMPLETE`.** An absent note aborts the run
here, before the custom server is reached, so it cannot demonstrate the custom server
refusing an incomplete profile. Those are separate demonstrations: this one is Part A's
"request a missing note", and `PROFILE_INCOMPLETE` is forced by `profile-incomplete.md`,
a note that exists and is missing `height_cm`.

**`OBSIDIAN_TLS_UNTRUSTED` is not `OBSIDIAN_UNREACHABLE`.** A rejected self-signed
certificate presents as a connection that will not open, and reads as a dead server. They
need different fixes — a trust anchor versus starting a process — so they are separate
classes with separate remediation.

### Other connections

| Code | Exit | Class | Notes |
|---|---:|---|---|
| `NUTRILOG_UNREACHABLE` | 20 | Failure | The custom server is a separate process; start it with `make server`. |
| `INFERENCE_UNAVAILABLE` | 30 | Failure | The model provider is the second live network dependency and the only one with no offline mode. `make doctor` reports it as a third block. |
| `UNCLASSIFIED` | 1 | Failure | Nothing matched. The fix is to add a signature, not to widen an existing class — a class that matches everything explains nothing. |

---

## Custom server — `resolve_food_entries`

| Code | Class | Meaning |
|---|---|---|
| `SOURCE_UNAVAILABLE` | Partial degradation | Open Food Facts timed out. `retryable: true`, `degraded: true`, remaining entries resolve normally. |
| `COMPONENT_MISSING` | Partial degradation | A USDA row does not report every macronutrient for a dish component. The affected values are left out rather than counted as zero, and `coverage` drops. This is the local carrier of the degradation class, so it survives dropping the live-network work. |
| `CATALOG_VERSION_MISMATCH` | Failure | The requested catalog version is not the installed one. |
| `PERSIST_WITHOUT_DATE` | Failure | `persist: true` with no `ledger_date`. |
| `LEDGER_WRITE_FAILED` | Failure | The ledger is not writable. |
| `NO_MATCH` | Empty success | `unresolved[]`, no candidates. Neither source has the dish. |
| `BELOW_MIN_CONFIDENCE` | Empty success | `unresolved[]` with ranked candidates below the threshold. |
| `AMBIGUOUS_MULTI_MATCH` | Empty success | `unresolved[]` with several plausible candidates — the case a confirmation resolves. |
| `PORTION_UNKNOWN` | Empty success | The food is identified; the unit is not. A property of **one entry**, never of the call: USDA's own measures put one cup between 28 g and 339 g depending on the food, so guessing would be worse than saying so. |

Schema violations — `fraction > 1`, a 41st entry, an unknown field — are rejected by the
validator before any tool logic runs. That is what makes "give it an invalid input" a
schema answer rather than a runtime traceback.

## Custom server — `evaluate_daily_energy_model`

| Code | Class | Meaning |
|---|---|---|
| `PROFILE_INCOMPLETE` | Failure | A profile field is missing. The tool refuses rather than substituting a population mean. |
| `WHOOP_DAY_MISSING` | Failure | No cycle for the day key. `retryable: false`; the caller can retry with `expenditure_model: mifflin_only`, which the contract names as the fallback. |
| `WHOOP_UNIT_UNRECOGNISED` | Failure | The energy column's unit token is unknown. Fails loudly: a silent default to kilocalories inflates a kilojoule export by 4.184x. |
| `WHOOP_CYCLE_AMBIGUOUS` | Failure | Two complete cycles for one date **and** `strict_cycles: true`. |
| `TWO_CYCLES_FOR_DATE` | Empty success (flag) | The same data state with `strict_cycles: false`, the default: the longest cycle is used and the flag is raised. One state, two documented reactions, and the parameter says which. |
| `reconciliation: null` | Empty success | Fewer than two weigh-ins inside `trend_window_days`, or under a week between the earliest and latest. A block that is absent with a flag, not a zero. |
| `ACTIVITY_RESIDUAL_NEGATIVE` | Empty success (flag) | Whoop's basal estimate disagrees with ours; the residual is clamped at 0 and flagged. |

## Custom server — `check_supplement_stack`

| Code | Class | Meaning |
|---|---|---|
| `PROFILE_INCOMPLETE` | Failure | Limits depend on age, sex and life stage. |
| `UNIT_UNCONVERTIBLE` | Failure | An IU amount with no conversion, or vitamin E in IU with no form. One IU of natural is 0.67 mg and of synthetic 0.45 mg — not one constant, so the form cannot be optional. |
| `REFERENCE_TABLE_UNAVAILABLE` | Failure | The scraped reference table is missing or unreadable. |
| `LEDGER_UNREADABLE` | Failure | `window_days > 1` and the ledger is corrupt. |
| `no_reference[]` | Empty success | No upper limit exists in the DRIs at all — EPA/DHA is the standing example. Not a violation. |
| `scope_blocked[]` | Empty success | A `TOTAL`-scope limit with no food contribution supplied. The tool refuses to evaluate the rule rather than comparing a supplemental total against a whole-diet limit. Two reasons: `TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION` and `BASIS_UNAVAILABLE_IN_FOOD_CONTRIBUTION`. |
| `unmatched_products[]` | Empty success | A product id that is not in the catalogue. |
| `adherence: null` | Empty success | `window_days: 1` — there is no adherence to report over a single day. |

## Custom server — `plan_gap_closing_intake`

| Code | Class | Meaning |
|---|---|---|
| `CONSTRAINT_NOT_EVALUABLE` | Failure | A constraint was declared but the input carries no data to compute it. Refusing beats ignoring it: the caller would otherwise believe the plan honoured it. |
| `CONTRADICTORY_CONSTRAINTS` | Failure | Mutually impossible before the search begins. |
| `GAP_INVALID` | Failure | The protein floor is unreachable at any mass across every candidate. About the input's physics, not the constraints. |
| `feasible: false` | **Empty success** | Searched, and no combination works. Carries the binding constraint, the shortfall, and the minimal relaxations — all derived by removing one condition at a time and re-running, so the named constraint is the one whose removal admits a solution rather than the first `if` to fire. |
| `EXCLUSIONS_TOO_BROAD` | Empty success | Exclusions removed every candidate. Deliberately not an error: the input schema requires a non-empty candidate list, so the only way to end up with none is a computed one. `EMPTY_CANDIDATE_SET` was removed from the error list for exactly this reason — one situation cannot be both a failure and an empty success. |

An upper intake level is never offered as something to relax. `NUTRIENT_CEILING` can be
named as the binding constraint, but suggesting it be raised would be advising someone to
exceed a published limit.
