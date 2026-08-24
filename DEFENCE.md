# Defence script

A 10–15 minute individual defence, live or recorded. Every command below has been run and
every number quoted is from its output, not from an estimate.

**Read this first if you read nothing else:** the nine mandatory demo points are covered by
five commands. If time runs short, the cut list at the bottom is already in the right order.

---

## Step zero — before the recording starts

```bash
make reset-state
```

Not optional, and not tidiness. Two separate things it puts back, and the second one is the
one that bites:

**The verdict sections.** A run writes into `demo-vault/daily/<DAY>.md`, so the second run
patches an already-written section and the diff you point at is no longer the first-write
diff. The three notes come back from `pristine/`.

**The alias store.** Rehearse segment 5's confirmation step and `data/ledger.sqlite` now
exists with «мигдаль жменя» in it — which is the point of the step. Run the take without
resetting and that entry resolves silently at confidence 1.0, so the branch that was supposed
to miss, offer five candidates and wait never fires. The most convincing sixty seconds of the
demo is exactly the part that stops working, and it stops working *quietly*.

Measured over three back-to-back rehearsal passes. With no confirmation step nothing is
written to the ledger at all — the stub declines to break a tie, so the file is never
created; the hazard is created by the demo, not by the runs. And it is real once it exists:
after a rehearsal that includes the confirm step, `make agent-verbose DAY=2026-08-23` opens
with `resolve pass 1: 4 resolved, 2 unresolved` instead of `3 resolved, 3 unresolved`, and
after `make reset-state` it is back to 3 and 3.

Then, in order:

1. **Obsidian open**, with `demo-vault` loaded and the plugin enabled. The MCP server runs
   inside the app — no app, no endpoint. Minimised is fine.
2. **Settings panel closed and off-camera.** The API key is visible there. Plan to rotate it
   in Settings → Local REST API right after the defence.
3. `make server` in terminal 1, and leave it running. It must be listening *before* the agent
   exists — that is the point of it being a separate process.
4. `make doctor` once, to warm the caches. **Four** blocks, and the command exits 0: the two
   MCP connections and the dependency check read `[OK]`, the inference provider reads
   `[STUB]`, which counts as healthy. Nothing is colour-coded — do not say "green".
5. Terminal font large enough to read at 1080p. `make agent-verbose` output is the densest
   thing that will be on screen.

If the take is spoiled, **re-record the whole take**. Splicing successful fragments together
is explicitly unacceptable, and a 14-minute re-record costs less than a disqualified
submission.

---

## Timing

| Segment | Budget | Demo points |
|---|---|---|
| 1. Independent startup and architecture | 2:00 | 1, 2, 7 |
| 2. The approved server inside a flow | 2:30 | 3, 4, 5 |
| 3. Custom server end to end | 3:30 | 6, 8 |
| 4. Failure, and a second one for free | 2:00 | 9 |
| 5. Variations and questions | 3:30 | — |
| **Total** | **13:30** | all nine |

Runs are not a constraint. **Measured over two full timed passes**, with the shipped `.env`
(no provider, so the deterministic stub answers), every command in the script:

| | | | | |
|---|--:|---|--:|---|
| `make reset-state` | 0.2 s | `make agent DAY=…` | 1.2–1.4 s | exit 0 |
| `make doctor` | 1.0–1.2 s | bad key | 1.0–1.1 s | exit 10 |
| `make agent-dry` | 1.3 s | missing note | 1.0–1.1 s | exit 11 |
| `make agent-verbose` | 1.3 s | incomplete profile | 1.0–1.2 s | exit 21 |
| `--confirm` | 1.2–1.3 s | server stopped | — | exit 20 |

**Eleven commands, about twelve seconds of machine time — 1.5% of the budget.** The rest is
speech. With a provider configured the model is called at most four times per day — three
interpretations plus the verdict on the dirty day, one verdict on the others — which puts a
run at roughly 15–25 seconds and all three days inside a minute. Either way the ceiling is
the graph: in a free-running loop every step is a round trip.

The material to be read out verbatim (every *italic* line and blockquote here) is about 690
words — five to six minutes at a normal speaking pace. The other seven or eight minutes are
unscripted explanation off the bullets, and that is where a rehearsal overruns. **Segment 3
is the thinnest script against the largest budget** — 3:30, mostly the supplement contract —
so time that one first.

---

## Segment 1 — startup and architecture (2:00) · points 1, 2, 7

Terminal 1 already shows the server listening. Say: *the custom server is a separate process
that was already running before the agent existed. Under stdio a client spawns its server as
a child process, so "startable independently" would not be demonstrable at all — which is why
both connections here are HTTP.*

Terminal 2:

```bash
make doctor
```

Three demo points in one command — 60 lines, so plan to scroll rather than promising it all
fits. Point at:

- **both connections up**, with their endpoints and transports;
- **the negotiated revision, per connection** — Obsidian `2025-11-25` via the `initialize`
  handshake, ours `2026-07-28` via `server/discover`. Say it plainly: *the two connections sit
  on opposite sides of a protocol revision. One client library talks to both because it probes
  the modern path and falls back. A single number would be wrong about one of them.*
- **16 tools on Obsidian, 0 with an output schema; 4 on ours, 4 with one.** That covers point
  7 and pre-empts the structured-output question in the same breath.
- **the third block: the inference provider.** Say: *nothing else in a run touches the
  network — every dataset is committed, and the custom server makes no outbound calls at all —
  so this is the only live dependency there is. It is reported here rather than surfacing
  later as "the agent is broken".* If asked about API fixtures: *the assignment requires them
  of a server that calls a network API at runtime; this one does not, so its prepared dataset
  is the deterministic demo input.*

Twenty seconds on the boundary diagram, then move.

---

## Segment 2 — the approved server inside a flow (2:30) · points 3, 4, 5

```bash
make agent DAY=2026-08-23
```

While it runs, trace **one value** end to end. Rehearse this verbatim; it is forty-five
seconds and it answers "where did this number come from" before it is asked:

> `protein_floor_g_per_kg: 1.8` is a row in the policy table of `profile.md`, which only
> Obsidian can read. The agent reads it and passes it as `policy.protein_floor_g_per_kg`; the
> custom server never touches the vault. The energy model multiplies it by the weight in
> force, 78 kg, giving a floor of 140 g. The resolved entries total 69.4 g, which is
> 0.89 g/kg, so `PROTEIN_FLOOR_BREACH` fires carrying that arithmetic in its own detail
> string — and that becomes a line in the verdict written back into the note the journal
> came from.

Then the contract, from `docs/obsidian_contract.md`:

- **`vault_read`** — name, the verbatim model-facing description, `path` required plus
  optional `targetType` / `target` / `scope`, and **no output schema**: every result is a JSON
  string in a text block that the caller parses.
- **`vault_patch`** for the write. This is the side-effect answer, so give it properly: *it
  edits one addressed node — the body of the heading named `Вердикт`. Verified on a live
  vault: after the patch the food list and the human notes came back byte-identical. The
  boundary is structural, not a guard I wrote. `ifMatch` carries the version read moments
  earlier, so if the note changed in between the patch fails without touching the file. And
  `replace` is idempotent — three writes of the same verdict give identical content.*

If asked why not a whole-note write: *the plugin offers both. The original design assumed only
the whole-note one and built comment markers plus a "note looks suspiciously short" heuristic
around it. Checking the live contract showed the assumption was wrong, so the guard came out.*

---

## Segment 3 — custom server end to end (3:30) · points 6, 8

The run from segment 2 already covered point 6. Show its trace and read the branches off it:

```
resolve pass 1: 3 resolved, 3 unresolved
reinterpret: 1 correction(s), 2 still unresolved
energy: tdee 2180, deficit 250 (low_recovery), remaining 378,
        trend -0.48 vs -0.45 кг/тиж → residual -33 ккал/добу (medium)
supplements: 15 violation(s), 2 scope-blocked, food contribution for 13 nutrient(s)
plan pass 1: feasible=False, binding PROTEIN_FLOOR_VS_KCAL_CEILING
replan: relaxed gap.kcal_max (378 → 1005 kcal admits a solution), feasible=True
```

Say: *every branch there is a conditional edge on a tool's output, not a decision the model
made. The model does two things in this whole flow — it interprets a journal line the resolver
could not, and it writes the verdict from numbers already computed. An LLM loop is
deterministic only on paper; a branch that did not fire is a claim I did not show, so the
branches are properties of the data.*

Then run the clean day to prove the sequence is not fixed:

```bash
make agent DAY=2026-08-22
```

It finishes without calling the planner, because the remainder is −316 kcal — nothing to plan.

### Point 8 — one contract, deeply: `check_supplement_stack`

Pick the one design decision worth four minutes of anyone's attention.

**The unit a limit is written in is not the unit a tracker sums.** Take the most ordinary
supplement stack there is — a multivitamin plus a B-complex:

- 400 mcg of folic acid plus 400 mcg is 800 mcg;
- the limit is 1000 mcg, **written in folic acid** — 20% of headroom, entirely fine;
- the same intake expressed as DFE is 800 × 1.7 = **1360 mcg, or 136% of the limit**.

A tracker summing DFE reports a confident violation on a healthy stack. That is why there are
separate accumulators per basis, and why only the correct one is ever compared.

**Then `ul_scope`, and why the tool sometimes refuses.** Magnesium's footnote says, in its own
words: *"The ULs for magnesium represent intake from a pharmacological agent only and do not
include intake from food and water."* Food magnesium alone approaches 350 mg, so scoring a
whole diet against that limit flags a healthy diet. Zinc is the opposite: its limit is total
scope, so comparing 45 mg of supplemental zinc against a 40 mg whole-diet limit is not a
comparison worth making — the tool returns `scope_blocked` instead of a number.

Show the dependency closing that: with the food contribution from step one supplied, zinc
becomes **54.8 mg against 40**, and now it is a violation for the right reason. On the same
day two nutrients stay `scope_blocked` — `vitamin_b6` and `vitamin_d` — because the resolved
food carried no figure for them. One rule, three outcomes, decided by data.

If asked where 350 came from: `reference_id`, the report, the year, and the footnote verbatim
— all on the violation. Nothing in the table was typed by hand;
`data/scrape_nasem_appj.py` scrapes 792 rows from NASEM Appendix J.

---

## Segment 4 — failure (2:00) · point 9

One command, deterministic, and it does not depend on how fast Obsidian closes. Prefer the
environment override to editing `.env`: it cannot leave the repository in a broken state if the
take is cut short.

```bash
OBSIDIAN_API_KEY=deadbeef uv run python -m agent --date 2026-08-23
```

```
FAILED  OBSIDIAN_UNAUTHORISED  (exit 10)
  what   the Obsidian connection refused the API key
  when   reading inputs for 2026-08-23
  cause  MCPError: Server returned an error response
  fix    check OBSIDIAN_API_KEY against Settings -> Local REST API. The key is per vault, so
         a key from a different vault authenticates against nothing.
  state  the run was aborted; no verdict was written to any note
```

Three things to say, in this order:

1. **A typed message, not a traceback**, with its own exit code. Four failures of this
   connection are handled and each has a different code: 401 → 10, 404 → 11, connection
   refused → 12, TLS → 13.
2. **Nothing was written.** Open the note to show the verdict from segment 2 is untouched.
   *"The vault is unreachable" and "today has nothing logged" are different answers, and a
   partial verdict written after a failed read would present the second while the first is
   what happened.*
3. **The HTTP status had to be recovered from the transport.** The MCP client flattens a
   rejected request into a generic `-32603` and drops the status — and that status is the
   whole difference between "the key was refused" and "the note is missing". It is captured
   at the transport and handed to the classifier.

Nothing to restore — the override lived for one process. Then a second failure, free, if there
is time:

```bash
uv run python -m agent --date 2026-01-15
```

Exit 11, and it is literally *"request a missing note"* from the approved-server table's own
list of typical failures. Through `make` the code still prints — `make: *** [agent] Error 11`
— but make's own exit status is 2, so check codes directly.

---

## Segment 5 — variations and questions (3:30)

For a **recorded** defence these are mandatory, not optional: one changed valid input, one
invalid input, and one value traced from source to output. The trace was segment 2.

### A changed valid input — one line in a note

Edit the policy table in `profile.md`: `recovery_threshold_pct` from 45 to 30.

```bash
make agent-dry DAY=2026-08-23
```

Recovery that day is 38%. At a threshold of 45 the low-recovery branch fires and the deficit
is cut to 250; at 30 it does not. Measured, exactly three things move: the applied deficit
(250 → 500), its stated reason (`low_recovery` → `user_override`), and the remaining budget
(378 → 128 kcal), which carries into the planner's gap and the relaxation line. What does
*not* move is the protein gap — 71 g either way, because the floor is a function of weight,
not of the deficit — and the planner still runs both times. Say the three, not "everything".

Say: *the policy is the user's declaration, read from their own note, not a constant in the
server. All nine constants are optional inputs with documented defaults, which is exactly what
makes this a one-line edit — and it takes an unvoiced medical claim out of the tool.*

Worth adding, because it is the more interesting version of the same point: *the defaults were
chosen to agree with this note, so for a while the graph forwarded none of them and produced
identical numbers. The note looked load-bearing and was decorative. The regression test asserts
the **argument**, not the result, because the result agrees either way.*

### An invalid input — refused by the schema, before the tool's own logic

```bash
uv run python -m agent --date 2026-08-24 --profile-note profile-incomplete.md
```

```
FAILED  NUTRILOG_TOOL_REFUSED  (exit 21)
  cause  evaluate_daily_energy_model failed: 1 validation error … profile.height_cm  Field required
```

*The tool refuses rather than substituting a population mean. A refusal is an answer, and it
arrives in the same structured shape as any other.* Note what happens first: resolution runs
to completion over the whole journal, and only the second tool refuses — the failure is
scoped to the tool whose contract was violated, not to the run. Then one extra sentence, because it is a
better story than the refusal itself: *the agent used to raise `KeyError` here before the call
was ever made, which stole the tool's right to refuse with its own documented code. It now
passes through whatever the note carried and lets the schema reject it.*

### Empty success, side by side

Worth thirty seconds because it is half of a rubric criterion. Three of them are on screen in
the dirty day's own verdict, in Ukrainian rather than as JSON keys:

- «Ліміту не існує: epa_dha, vitamin_b12» — `no_reference`. No upper limit exists in the DRIs
  at all, so this is not a violation.
- «Не оцінено vitamin_b6 / vitamin_d: TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION» —
  `scope_blocked`. A total-scope limit with no food contribution; the tool declined to
  evaluate the rule.
- `plan pass 1: feasible=False, binding PROTEIN_FLOOR_VS_KCAL_CEILING` in the trace —
  searched, and there is no answer.

*Three empty results, each with a reason. None of them is a zero, and none of them is a
failure.* A fourth, `adherence: null`, is in the supplement tool's payload whenever
`window_days` is 1 — one day cannot describe adherence — but it does not reach the verdict, so
do not promise it on screen. `reconciliation` is **not** null on any demo day: the profile
note carries six dated weigh-ins, so the calibration block is filled, and its own null path
needs a thinner series than the demo has.

### The alias loop — the best sixty seconds available

Three commands, and the third is the one that lands.

```bash
make agent-verbose DAY=2026-08-23
```

Under `--- resolved.unresolved ---`, «мигдаль жменя» matches five almond variants — 0.967,
0.950, 0.917, 0.900, 0.883 — and the top two are 0.017 apart. The model declines to choose
and the entry stays `AMBIGUOUS_MULTI_MATCH` carrying all five candidates. Say: *guessing
between near-equals is exactly what produces a silently wrong day, and the model is not
allowed to do it.*

```bash
uv run python -m agent --date 2026-08-23 --dry-run --confirm 'мигдаль жменя=usda:170567'
```

`resolve pass 1: 4 resolved, 2 unresolved, 1 confirmed alias(es) applied`. Then, **without
the flag**:

```bash
make agent-dry DAY=2026-08-23
```

`4 resolved, 2 unresolved` again. It was learned: `data/ledger.sqlite` now exists and did not
before — the store ships empty and this is what fills it. *The decision was the user's, it was
kept, and the model never got a vote.*

---

## Questions to have rehearsed

**Where did that number come from?** Every violation carries a `reference_id`, and the report
and year travel inside its `detail` — `appJ_tab9:zinc:31-50 y`, "Dietary Reference Intakes for
Vitamin A … and Zinc, 2001". **Seven** different NASEM reports between 1997 and 2019 feed the
792 rows, and every row knows which one. A verbatim footnote exists where the source table
carries one — 14 of the 36 nutrients, magnesium among them; zinc has none, and its
`footnote_verbatim` says so in as many words rather than being empty.

**Which limits apply only to supplements?** Magnesium (pharmacological agent only), folic
acid, niacin, synthetic vitamin E. Everything else is total intake — and the table says so in
its own NOTES: *"Unless otherwise specified, the UL represents total intake from food, water,
and supplements."*

**What is the calibration block, and why is the predicted side the plan?** *The observed trend
is least squares over the dated weigh-ins in the note — Whoop publishes no weight column at
all, verified on a real export, so the vault is the only source. The predicted trend is the
declared 500 kcal deficit, which is −0.45 kg/week. The residual is the gap: −33 kcal/day here,
so the scale is running slightly ahead of the plan. It is the one number in the system a
formula cannot produce, because it needs a scale.* Then the honest half: *the predicted side is
the standing policy rather than this day's balance on purpose. The weight window is a fortnight
and the intake argument is one day, and extrapolating one day produced an artefact — on 08-24
it reported a predicted **gain** of 0.68 kg/week and a residual near −1300 kcal/day. A standing
policy holds across the window by construction. And the residual has three possible causes —
expenditure overstated, log understated, plan not followed — which the block deliberately does
not choose between.*

**Why not stdio?** The client spawns the server as a child process, and "startable
independently" stops being demonstrable.

**Why a graph rather than an agent loop?** Three reasons. Branches are properties of the data,
so a branch cannot fail to fire because the model felt otherwise. The iteration limits are
counted by the graph, not requested in a prompt. And only the tool a node needs is bound to
that node — `docs/tools_schemas.json` is about 31k tokens as committed, ~23k serialised
compactly, and sending that every turn is waste.

**Why not a fifth tool?** The obvious candidate is a journal validator, and it would have no
inputs of its own beyond the first tool's output — the same tool with a different response
shape. Validation is split instead, on one principle: a check lives where the context that
makes it computable lives.

**Is this medical advice?** No. It is cited arithmetic against a published table whose version
and thresholds are on screen. Upper intake levels are population reference values, blind to
medication and comorbidity, so a breach is a warning carrying the source's own exclusion
clause — never a block. `clinician_override` is in the schema. No intake is ever described as
safe: three tests forbid " is safe", "safe to take" and "safe level" from the tool prose, the
catalog and the rationale.

**Isn't this the reserved topic?** It launches nothing, owns no variable, and compares a day a
human wrote against fixed references it cannot change; the verdict is overwritten rather than
accumulated. The honest caveat: the ledger and the trend window do accumulate *data* — what
they never accumulate is conclusions about interventions. The safeguard is that no cross-day
comparison of interventions exists, and adding one would make the objection fair.

**How do you know the demo data isn't hard-coded answers?** Three ways, and they are
structural rather than assertions. Every entry carries a non-empty `components_used[]` and its
macros are summed from it — a test asserts exactly that, because macros without components
would be a stored total; a catalog dish then reports `provenance: estimated_from_components`
and a plain weighed USDA row reports `usda_measured`, which is the honest distinction rather
than one label for both. The catalog is wider than the demo days, and at least one dish eaten
on a demo day is deliberately absent so the fallback is visible. And the alias store ships
empty — you just watched it being filled.

---

## Rehearsal log

Two full timed passes, plus one deliberately without the reset. What they settled:

* **Every documented claim in this file was executed before the first pass** and the ones
  that did not reproduce were rewritten — the timings, the block count in `make doctor`, the
  empty-success examples, the NASEM report count, the token figure, the provenance claim, and
  the reason step zero exists. That sweep also found three exit codes the tables promised and
  the code could not produce (14, 20, 30); all three now reproduce on demand.
* **Nothing degrades between passes** except the thing that is supposed to: with the alias
  confirmed, the ambiguous match resolves silently on the next run, and `make reset-state`
  puts it back. Verified in both directions.
* **The clean day and the over-budget day take the same time as the dirty day**, so cutting
  them buys seconds, not minutes. Cut them for attention, not for the clock.
* **Nothing in the script needs a provider.** The stub answers, `make doctor` says `[STUB]`
  and exits 0. If a key is configured before the take, budget 15–25 seconds per run and
  re-time segment 3.

## What to cut, in this order

1. The second failure (missing note) — the first one already satisfies point 9.
2. The clean-day run — the dirty day's trace already shows the branches.
3. The alias loop — the most persuasive thing here, so cut it last among the optional parts.
4. **Never** cut: `make reset-state`, `make doctor`, one full dirty-day run, one failure. Those
   four carry all nine demo points between them.
