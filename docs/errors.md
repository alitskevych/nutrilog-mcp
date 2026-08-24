# Errors: three result classes, and one code per row

Every code that decides a **result class**, and which of the three it decides. The classes
matter more than the codes: Part B requires that a caller can tell a failure from a
successful empty result, and this domain produces an unusual number of cases that could
plausibly be read either way.

Not a register of every string the system prints. The quality flags a successful call can
carry — `PROTEIN_FLOOR_BREACH`, `UNDERLOG_SUSPECTED`, `TREND_WINDOW_TOO_SHORT`,
`WEIGHT_SOURCE_DISAGREEMENT`, `DUPLICATE_ENTRY`, `IMPLAUSIBLE_PORTION`,
`CLAIMED_VS_COMPUTED_DELTA`, and the six `ViolationCode` values — are documented with their
tools in [`tools.md`](tools.md), because none of them changes what class the result is in.
The two flags that appear below are here only because they are the ones people mistake for
failures.

| Class | Shape on the wire | What it means |
|---|---|---|
| **Failure** | MCP tool error — the call raises. Never a successful payload full of zeros. | The question could not be answered. |
| **Partial degradation** | Success, `degraded: true`, non-empty `errors[]` naming the source. | Answered, but one source did not contribute and the output says which. |
| **Empty success** | Success with explicit emptiness markers and a reason. Never a bare zero. | Answered, and the answer is "nothing", with the reason attached. |

The distinction that costs the most if collapsed: **"the vault is unreachable" and "today
has nothing logged" are different answers.** A run that fails to read must never produce
the second while the first is true, which is why every failure in the **next section**
aborts before the custom server is called. Refusals from the custom server itself happen
later by definition — the vault has already been read by then.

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
| `OBSIDIAN_UNREACHABLE` | 12 | quitting Obsidian, or toggling the plugin off | `ConnectError: All connection attempts failed <- OSError: All connection attempts failed <- ConnectionRefusedError: [Errno 61] Connect call failed ('127.0.0.1', 27124)` |
| `OBSIDIAN_TLS_UNTRUSTED` | 13 | unsetting `SSL_CERT_FILE` while the endpoint is HTTPS | `SSLCertVerificationError: ('"Obsidian Local REST API" certificate is not trusted',)` |

Each message states, in its own line, that nothing was written to any note. That line is
the point: a partial verdict written after a failed read would look complete.

### Two of these are not what they appear

**`OBSIDIAN_NOTE_NOT_FOUND` is not `PROFILE_INCOMPLETE`.** An absent note aborts the run
here, before the custom server is reached, so it cannot demonstrate the custom server
refusing an incomplete profile. Those are separate demonstrations: this one is Part A's
"request a missing note", and the incomplete profile is forced by `profile-incomplete.md`,
a note that exists and is missing `height_cm`. What comes back from that one is
`NUTRILOG_TOOL_REFUSED` (exit 21) carrying `profile.height_cm  Field required` — see the
note under `evaluate_daily_energy_model` on why the schema, not the tool body, is what
refuses.

**`OBSIDIAN_TLS_UNTRUSTED` is not `OBSIDIAN_UNREACHABLE`.** A rejected self-signed
certificate presents as a connection that will not open, and reads as a dead server. They
need different fixes — a trust anchor versus starting a process — so they are separate
classes with separate remediation.

### Other connections

| Code | Exit | Class | Notes |
|---|---:|---|---|
| `NUTRILOG_TOOL_REFUSED` | 21 | Failure | The envelope every custom-server refusal in the three tables below arrives in. The tool's own code travels inside the message and is printed there, so `PROFILE_INCOMPLETE` stays more useful than "the server failed". |
| `NUTRILOG_UNREACHABLE` | 20 | Failure | The custom server is a separate process; start it with `make server`. A refused connection looks identical to a missing Obsidian, so the classifier is told which endpoint was being dialled rather than guessing from the transport message. |
| `INFERENCE_UNAVAILABLE` | 30 | Failure | A **configured** provider that does not answer. An unconfigured one is not a failure at all: `from_env` returns the deterministic stub, the whole graph runs, and `make doctor` reports `[STUB]` and exits 0. The class is raised by the model wrapper itself, because a refused connection to OpenRouter is the same `ConnectError` a stopped server produces. |
| `UNCLASSIFIED` | 1 | Failure | Nothing matched. The fix is to add a signature, not to widen an existing class — a class that matches everything explains nothing. |

---

## Custom server — `resolve_food_entries`

| Code | Class | Meaning |
|---|---|---|
| `SOURCE_UNAVAILABLE` | Partial degradation | `off_live` was requested and this build has no Open Food Facts client, so it contributed nothing. `retryable: true`, `degraded: true`, and the entries that reached it fall through to the remaining sources or stay unresolved rather than being guessed. The declared-but-absent source degrades instead of pretending. |
| `COMPONENT_MISSING` | Partial degradation | A USDA row does not report every macronutrient for a dish component. The affected values are left out rather than counted as zero, and `coverage` drops. This is the local carrier of the degradation class, so it survives dropping the live-network work. |
| `CATALOG_VERSION_MISMATCH` | Failure | A confirmed alias points at a catalogue id that is not in the installed catalogue; the message names the version it was confirmed against. Not an argument — the tool accepts no catalogue version. |
| `DATASET_UNAVAILABLE` | Failure | A committed dataset is missing or unreadable. `retryable: true`, because putting the file back is a fix. A broken installation, not a state of the day. |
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
| `PROFILE_INCOMPLETE` | Failure | The contract's name for a missing profile field. **What you will actually see is the schema getting there first:** all five fields are declared required, so the refusal reads `profile.height_cm  Field required` and the tool body never gets to phrase it. Same class, same exit code, and rejecting at the boundary is strictly better than the tool re-checking what the schema already promised — the code name is kept because the contract's error list is what a caller reads. |
| `DATE_NOT_A_CALENDAR_DATE` | Failure | `2026-13-45` matches the pattern and is not a date. `retryable: false`. Same category as `time_hhmm: "25:00"` next door: right shape, no such thing. |
| `WHOOP_DAY_MISSING` | Failure | No cycle for the day key. `retryable: false`; the caller can retry with `expenditure_model: mifflin_only`, which the contract names as the fallback. |
| `WHOOP_UNIT_UNRECOGNISED` | Failure | The energy column's unit token is unknown. Fails loudly: a silent default to kilocalories inflates a kilojoule export by 4.184x. |
| `WHOOP_CYCLE_AMBIGUOUS` | Failure | Two complete cycles for one date **and** `strict_cycles: true`. |
| `TWO_CYCLES_FOR_DATE` | Empty success (flag) | The same data state with `strict_cycles: false`, the default: the longest cycle is used and the flag is raised. One state, two documented reactions, and the parameter says which. |
| `reconciliation: null` | Empty success | Fewer than two weigh-ins inside `trend_window_days`, or under a week between the earliest and latest. A block that is absent with a flag, not a zero. |
| `ACTIVITY_RESIDUAL_NEGATIVE` | Empty success (flag) | Whoop's day total came in below our own prorated BMR, so the activity residual would be negative. It is clamped at 0, TDEE is taken as BMR, and the flag says so — spending less than your own basal rate is not a thing that happens, so this is two basal models disagreeing, not a measurement. |

## Custom server — `check_supplement_stack`

| Code | Class | Meaning |
|---|---|---|
| `PROFILE_INCOMPLETE` | Failure | Limits depend on age, sex and life stage. |
| `UNIT_UNCONVERTIBLE` | Failure | An IU amount with no conversion, or vitamin E in IU with no form. One IU of natural is 0.67 mg and of synthetic 0.45 mg — not one constant, so the form cannot be optional. |
| `REFERENCE_TABLE_UNAVAILABLE` | Failure | The scraped reference table is missing or unreadable. The only failure of this tool that is not about the call itself. |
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
| `feasible: false` | **Empty success** | Searched, and no combination works. `binding_constraint` is one of four values, and they do not all mean the same kind of thing. |

The four, because the difference matters when someone asks what "binding" means:

| `binding_constraint` | What it says | Shortfall and relaxations |
|---|---|---|
| `PROTEIN_FLOOR_VS_KCAL_CEILING` | The two floors fight each other: the densest protein available needs more kcal than the ceiling allows. | Both present. Derived by removing one condition at a time and re-running, so the named constraint is the one whose removal admits a solution, not the first `if` to fire. |
| `NUTRIENT_CEILING` | A `DO_NOT_INCREASE_NUTRIENT` constraint has no headroom left. | Neither. There is no amount of slack that fixes it, which is the point. |
| `EXCLUSIONS_TOO_BROAD` | Exclusions removed every candidate, so nothing was searched — `combinations_evaluated: 0`. | One suggestion, "drop at least one exclusion", and it is a literal from the early return rather than a search result. Deliberately not an error: the input schema requires a non-empty candidate list, so the only way to end up with none is a computed one. `EMPTY_CANDIDATE_SET` was removed from the error list for exactly this reason — one situation cannot be both a failure and an empty success. |
| `CANDIDATE_SET_TOO_THIN` | **The inverse of the others:** no single relaxation admits a solution, so the limit is the candidate set itself rather than any one threshold. | Neither, and that absence is the finding. |

An upper intake level is never offered as something to relax. `NUTRIENT_CEILING` can be
named as the binding constraint, but suggesting it be raised would be advising someone to
exceed a published limit.
