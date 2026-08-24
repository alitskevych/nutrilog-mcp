# Design rationale

Four questions, in the order the submission asks them, then the limitations. Where a claim
here can be checked, the command that checks it is named.

---

## 1. Why this existing server

The agent's entire input is text a person wrote by hand: the journal lines, the
anthropometry, the declared deficit policy, the pantry, the supplement stack. None of it
exists in a database anywhere. That makes the vault not a convenient source but the **only**
source, and it makes the write half matter as much as the read half — the output belongs
back in the same note, beside what the person wrote, because that is where they will look
for it.

Three properties made Obsidian the right choice rather than merely an allowed one.

**The approved repository is itself the MCP server.** Since 4.0.0 the plugin serves `/mcp/`
over Streamable HTTP from inside Obsidian. No third-party wrapper is involved, so the
"unmaintained or unverifiable substitute" question never arises. Installed here: 5.1.0.
Worth knowing: **anything at or below 3.6.2 has no MCP at all**, per the
repository's releases — so the version is a real constraint, not a formality.

**Its lifecycle is genuinely independent of the agent.** The server runs inside a desktop
application that was already open before the agent existed. Under stdio a client spawns its
server as a child process, and "startable independently" is then not demonstrable at all.
That is why *both* connections here are HTTP, including our own — a decision worth being
able to defend rather than one made by default.

**The two connections sit on opposite sides of a protocol revision, and that is worth
showing.** The plugin still mints session ids and expects the `initialize` handshake;
revision 2026-07-28 removed protocol sessions entirely, and our own server answers
`server/discover`. One client library talks to both because `negotiate_auto` probes the
modern path and falls back:

| Connection | Negotiated | Via |
|---|---|---|
| Obsidian plugin | `2025-11-25` | `initialize` handshake (legacy) |
| nutrilog-mcp | `2026-07-28` | `server/discover` |

`make doctor` prints this per connection. A single number would be wrong about one of them.

A note on what the plugin does *not* do: **none of its 16 tools declares an `outputSchema`**.
Every result is a JSON string inside a text block that the caller has to parse. Part B's
structured-output requirement is therefore met by our server, where all four tools declare
one. Pointing at `docs/obsidian_raw_tools_list.json` costs less than claiming a capability
that is not there.

---

## 2. Why each custom tool belongs at the MCP boundary

Answered per tool, because the general answer ("they are domain operations") is the one that
does not survive a follow-up question.

### `resolve_food_entries`

**What crosses the boundary:** a decision about *what was eaten and how much*, made against
three declared data sources with an explicit precedence — two of them implemented — plus a
persistent alias store.

The model cannot do this. Turning «рибні котлетки зі спагеті, зʼїв половину» into 110.5 g
across four USDA rows requires a curated composition table, a portion table, and a fallback
search — none of which fit in a prompt, and all of which have to give the same answer twice.
More to the point, this tool **owns state**: the alias store is what turns a miss into a
learned phrasing, and state with a lifetime longer than a request is exactly what belongs
behind a tool call rather than inside a context window.

The precedence order is the design decision here, not the lookup. `office_catalog` wins over
`usda_local` because a curated dish carries a verified composition and a canonical serving
weight; `off_live` is last because a barcoded label is the least controlled of the three.
Precision over recall throughout: an honest miss surfaces as `unresolved` with ranked
candidates the user can confirm, while a confident wrong match silently poisons every total
downstream.

### `evaluate_daily_energy_model`

**What crosses the boundary:** a dataset the model has never seen, plus a policy the user
declared.

`compute_energy_balance` was the rejected candidate name for this tool, and rejecting it is the rationale.
The old name advertised arithmetic, which invites the sharpest possible objection: *Mifflin
is four multiplications, any model knows it by heart, and a tool whose core is arithmetic the
caller could do itself is a helper rather than something at an MCP boundary.* That objection
would have been correct.

What is here instead cannot be done without the dataset:

- Expenditure comes from a Whoop export with **three mutually exclusive accountings**, and
  choosing wrongly is not a rounding error. `Energy burned (cal)` is the *whole* cycle
  including basal; adding a separately computed BMR on top inflates expenditure by about
  1.7x, and every target downstream is then wrong. A test asserts `tdee_kcal <=
  whoop_total_kcal` so that cannot creep back.
- The day key is the local date of `Wake onset`, because a row is a sleep-onset-to-
  sleep-onset cycle rather than a calendar day. A date can carry two cycles or none.
- Every policy constant — deficit targets, the recovery threshold, the protein floor, the
  trend window, the tissue energy density — is an optional input with a documented default,
  read from `profile.md`. That is what makes "change one configuration value" a one-line edit
  to a note instead of hunting for a constant, and it removes an unvoiced medical claim: the
  policy is the user's declaration, not the server's assertion.

### `check_supplement_stack`

**What crosses the boundary:** a reference table that does not exist in machine-readable form
anywhere, and a unit system that is genuinely counter-intuitive.

There is no canonical machine-readable DRI dataset. NIH ODS is a secondary republisher whose
site returns 403 to automated requests. The canon is **seven** NASEM/IOM reports from
1997 to 2019 — counted in the data, not estimated — and the most recent consolidated tables
are Appendix J of the 2019 sodium/potassium report. `data/scrape_nasem_appj.py` scrapes 792
rows from it. No number is hand-entered; every row carries its report and its year; 247 of
the 792 carry a nutrient-specific footnote verbatim, and the remaining 545 carry an explicit
absence marker rather than an invented quote.

But the reason this belongs behind a tool is narrower and sharper: **for three nutrients the
limit is expressed in a different basis than the one a tracker naturally sums in**, and a
naive implementation produces confident false violations on an ordinary diet.

The clearest case, on the most ordinary supplement stack there is. A multivitamin's 400 mcg
of folic acid plus a B-complex's 400 mcg is 800 mcg against a limit of 1000 written *in folic
acid* — 20% of headroom, entirely fine. The same intake expressed as DFE is 800 × 1.7 = 1360
mcg, which a tracker summing DFE reports as **136% of the limit**. Separate accumulators per
basis are what prevent that, and they are not something a caller can be trusted to get right.

Two more distinctions the tool owns:

- **`ul_scope`.** Magnesium's limit says, in its own words, "intake from a pharmacological
  agent only and do not include intake from food and water". Comparing whole-diet magnesium
  against 350 mg flags a healthy diet, because food magnesium alone approaches it. So a
  `PHARMACOLOGICAL_ONLY` limit is compared against the supplemental pool alone, which is
  what makes magnesium 400 against 350 a real violation rather than an artefact.

  The `TOTAL`-scope limits are the mirror image, and they are where `scope_blocked` comes
  from: zinc's 40 mg is written for the whole diet, so comparing 45 mg of *supplemental*
  zinc against it is not a comparison worth making. With no food contribution supplied the
  tool **refuses to evaluate the rule** rather than producing a number that is above the line
  for the wrong reason. Two scopes, two different reasons, and only the second one blocks.
- **`evidence_tier` and `endpoint`.** Five of the six interaction rules rest on
  single-meal absorption studies that never reach a blood marker. Zinc↔copper reaches a
  clinical outcome and is tier 1; calcium↔therapeutic iron is a large absorption effect and
  gets timing advice; vitamin C↔iron is informational. The primary vitamin D paper says it in
  its own title: intake conditions affect absorption of the supplement but not the 25(OH)D
  response. So `FAT_SOLUBLE_NO_FAT` exists at severity `info`, not as a violation.

### `plan_gap_closing_intake`

**What crosses the boundary:** a multi-objective search over discrete masses with external
constraints — and, more importantly, a *proof of impossibility* when there is none.

Greedy on calories breaks the protein floor; greedy on protein breaks the calorie ceiling;
masses move in fixed steps; and violations from the supplement check arrive as typed
constraints. On the committed pantry, against the contract example's gap
(520 kcal, 48 g protein, 11 g fibre), protein alone fits in 518.5 kcal while protein together
with the fibre floor needs 676.5. A row filter cannot produce that
distinction, and the distinction is the whole answer.

The part that makes this a tool rather than a query: **`feasible: false` is a success**, and
the binding constraint is *derived* rather than named. The tool removes one condition at a
time, re-runs the same search, and reports the condition whose removal admits a solution.
Without that, `binding_constraint` would be the name of whichever `if` fired first. A test
takes the offered relaxation and runs it, to check the suggestion is true rather than
plausible.

One rule has no exception: an upper intake level is **never** offered as something to relax.
`NUTRIENT_CEILING` can be named as what blocks the plan — that is useful — but suggesting it
be raised would be advising someone to exceed a published limit.

### Why not a fifth tool, and why validation is split

The obvious fifth tool is a journal validator. It would not have inputs of its own beyond the
first tool's output, which makes it the same tool with a different response shape rather than
a distinct responsibility.

Validation is split between two tools instead, on one principle: **a check lives where the
context that makes it computable lives.** Entry-level checks — duplicates, implausible
portions, claimed-versus-computed deltas — need the resolved entries, so they belong to
`resolve_food_entries`. Energy-model checks — the protein floor, under-logging, cycle
anomalies — need the profile, the policy and the Whoop cycle, so they belong to
`evaluate_daily_energy_model`. Neither could do the other's job without being handed the
other's inputs.

---

## 3. How the tool set supports the workflow

The flow is not a fixed sequence, and the difference matters: each step's output changes what
happens next.

```
Obsidian  ──▶ journal, profile, policy, pantry, supplements
                │
                ▼
        resolve_food_entries ──▶ unresolved[] + warnings[]
                │                     │
                │                     └─▶ re-resolve with a fraction, a unit
                │                         override, an exclusion       (loop, max 2)
                ▼
        evaluate_daily_energy_model
                │  recovery 38% < 45%  ──▶ deficit 500 becomes 250
                │  protein 0.89 g/kg   ──▶ a different path than plain calories left
                ▼
        check_supplement_stack
                │  micros[] from step 1 feed food_micronutrients, or TOTAL limits block
                │  violations become typed constraints
                │  within_limits[].limit − observed becomes gap.nutrient_ceilings[],
                │  in the unit and basis the limit was written in
                ▼
        plan_gap_closing_intake
                │  feasible: false ──▶ relax one constraint, never the UL   (loop, max 2)
                ▼
Obsidian  ◀── the verdict, patched into one heading
```

Three dependencies are real rather than decorative:

1. **Step 1 → step 3.** `micros[]` carries a basis per nutrient, and that is what
   `food_micronutrients` consumes. Without it every `TOTAL`-scope limit lands in
   `scope_blocked` and the strongest part of the supplement tool never runs. With 8 mg of
   food zinc supplied, supplemental 45 becomes total 53 against a limit of 40 — a violation
   for the right reason.
2. **Step 3 → step 4.** Headroom from `within_limits` becomes `gap.nutrient_ceilings[]`. This
   is why the planner's schema carries `micros_per_100g` on candidates: without it
   `DO_NOT_INCREASE_NUTRIENT` would be an enum member declaring a check that cannot be
   computed, and the tool refuses with `CONSTRAINT_NOT_EVALUABLE` rather than accepting it
   and ignoring it.
3. **Everything → Obsidian.** Every number in the verdict traces to text in the vault.
   `protein_floor_g_per_kg: 1.8` in `profile.md` becomes the argument
   `policy.protein_floor_g_per_kg`, meets the weight in force, gives a floor of 140 g,
   and 69.4 g logged against it becomes `PROTEIN_FLOOR_BREACH` and then a line in the note.

**Branches are properties of the data, not of the model's mood.** This is deliberate and it
is the reason the three demo days are shaped the way they are. An LLM loop is deterministic
only on paper: at a defence the model may resolve everything, decline to ask, accept an
infeasible result and summarise. A branch that did not fire is a claim you did not show. So
the clean day short-circuits after step 3, at the supplement check, because its remainder is
−316 kcal — there is no gap to plan against; the dirty day has a dish in neither source, a
duplicate, an unknown unit, a 5-way ambiguous match, a sub-45 recovery and 400 mg of
magnesium; and the incomplete profile, reached with `--profile-note profile-incomplete.md`,
is refused by the energy tool's schema. `make demo` walks the dirty day and one failure
through a **fixed** call order — it is a mechanics check, not the graph — and the other days
are `make agent-dry DAY=…`.

**The custom server never reads the vault.** `profile.md`, `pantry.md` and `supplements.md`
belong to Obsidian; the agent reads them and passes typed arguments. If the server read files
itself the two connections would blur, Obsidian's contribution to the flow would weaken, and
the server would acquire an undeclared file source outside its own list. It is also the
cleanest answer to "where did this value come from": the weight came from `profile.md`,
through the Obsidian connection, as `profile.weight_kg`.

---

## 4. Trade-offs

**Both servers on HTTP, including ours.** stdio is simpler and needs no port, but the client
spawns the server as a child process and "startable independently" stops being demonstrable.
Cost: a port to manage and a certificate question to answer.

**Our server is stateless; the plugin is not.** Revision 2026-07-28 fits our four tools,
which are pure functions of their arguments plus fixed datasets — three of them, at least:
`resolve_food_entries` owns a persistent alias store, so the same call can return a different
confidence after a confirmation. Transport statelessness is a separate claim and holds for
all four: nothing is carried between requests by the connection. It also means the two
connections negotiate different revisions, which needs explaining rather than hiding.

**A scoped patch instead of a whole-note write.** The plugin offers both. `vault_patch` with
`ifMatch` makes the boundary structural — nothing outside the verdict heading is reachable by
that code path — and makes the write conditional on the version read moments earlier. The
earlier design used comment markers plus a "note looks suspiciously short" heuristic, which
was a workaround for a limitation that does not exist.

**Prose in a sidecar, not in the generated document.** `docs/tools.md` has four generated
rows and four hand-written ones. Had the prose lived in the same file, the generator would
have to parse its own output to preserve it, and the first regeneration with slightly wrong
parsing would silently delete somebody's writing — after which nobody runs the generator and
the drift it existed to prevent happens anyway.

**Synthetic data instead of real.** A real Whoop export plus a real journal plus a real
supplement stack plus real anthropometry is a medical record, and the assignment requires a
demonstration vault with no sensitive notes. Synthetic is also strictly *better* for the
demo: a real personal week almost certainly does not contain a sub-45 recovery on the day the
demo needs one, and a real supplement stack fires perhaps one rule. The invented one fires
all six plus both empty-success markers in a single call.

**A committable subset instead of the full datasets.** SR Legacy expands to ~40 MB, of which
`food_nutrient.csv` alone is 36 MB. The subset is 61 foods and 265 KB, built by a script that
reproduces it from the official download. Open Food Facts dumps are 1.28 GB compressed and
cannot be committed at all.

**Four tools, not five.** The requirement is three. A fifth adds one more contract table, one
more chance for documentation to contradict code, and two minutes of defence time that do not
exist.

---

## 5. Known limitations

Written from the list of attacks available against this project, because a limitations
section that lists only comfortable limitations is not evidence of having looked.

**Micronutrient coverage from food is partial, and the reason is regulatory rather than
technical.** EU labelling (Reg. 1169/2011, art. 30) mandates exactly seven fields; fibre,
vitamins and minerals are voluntary. US FDA mandates vitamin D, calcium, iron and potassium.
Everything else appears mainly on fortified products. So the honest form of this limitation
is a citation, not a percentage — and `scope_blocked` is precisely the refusal that stops
partial coverage from becoming a false violation.

**SR Legacy is frozen at April 2018.** Chosen over Foundation Foods, which covers 394
products with substantial gaps — too sparse to compose real meals. FNDDS would be denser at
the cost of some values being calculated rather than measured.

**The expenditure model is a choice, and Mifflin has error.** `reconciled` is the default and
it prorates BMR by cycle duration, but a population regression applied to one person carries
real uncertainty. This is why the trend calibration exists at all: comparing the observed
weight trend against the one predicted from energy balance is the only self-correcting signal
in the system. It is also why every policy constant is an input rather than a constant.

**The weight series has no source in Whoop.** Verified against a real export: there is no
body-weight column in any of the four files, and the journal carries exactly four yes/no
questions, none about weight. The series therefore comes from `profile.md`, which turned out
cleaner — the weight stays in the vault and the "server never reads the vault" boundary keeps
no exception — but it does mean the calibration depends on the user recording weights by hand.

**The portion table is partly hand-made, and says which parts.** Food-specific weights come
from USDA's own `food_portion` data and cite their `fdc_id`. The generic layer — "handful",
"scoop" — is a declared estimate with its derivation written down, and it is marked as such
so nothing borrows USDA's credibility. Both layers exist because one cannot: USDA's own
measures put one cup between 28 g and 339 g depending on the food, a 12-fold spread.

**Upper intake levels are population reference values.** The table carries its own exclusion
clause: the UL does not apply to people taking the nutrient under medical supervision, or to
those whose conditions change their sensitivity. So every `UL_EXCEEDED` violation is a
**warning** carrying that clause verbatim, never a block; `clinician_override` exists in the
schema; and nothing the server serves or returns describes anything as safe — zero
occurrences in the served schemas and in every tool result — because a population reference
value is blind to medication, pregnancy and comorbidity.

**Five of six interaction rules do not reach a blood marker.** Stated per rule, in the rule
itself, via `evidence_tier` and `endpoint`. The honest answer to "will this change my
ferritin?" for calcium↔iron and vitamin C↔iron is no.

**The catering catalog is derived by hand, and the method is written down.** Twelve dishes,
composition in grams from the published menu and a single weighing per dish rounded to 5 g.
Treat component grams as ±10%. Every component is bound to a real `fdc_id`; nothing is a
free-text ingredient.

**Obsidian must be running.** The MCP server lives inside the application, so there is no
headless mode. It can be minimised, but the vault must be open and the plugin enabled. This
is also why "stop Obsidian" is a realistic failure to demonstrate rather than a contrived
one.

**The model provider is the only live dependency with no offline mode.** Open Food Facts has
fixtures and an offline switch; the model does not. `make doctor` reports it as a third block
for that reason — otherwise "the provider is down" presents as "the agent is broken".

---

## 6. On the reserved topic

The reserved project is an optimiser that owns a variable, launches runs, and lets results
choose the next variation while accumulating a log.

This system launches nothing. It owns no variable. It compares a day a human wrote against
fixed published references it has no power to change, and it returns a verdict for one day
which is overwritten rather than accumulated.

The honest caveat: the ledger, the 14-day trend window and `window_days` all accumulate
*data*. What they do not do is accumulate *conclusions about interventions*. The distinction
holds as long as one line is never crossed — **no cross-day comparison of interventions**
("two weeks in deficit A, then B, let us see which worked"). That is the safeguard, and it is
the thing to refuse if anyone suggests adding it, because that single feature would make the
objection fair.

## 7. On what this system claims to be

Accounting and validation. Not prescription.

It cites arithmetic against a published table whose version and thresholds are shown, and it
names where every number came from. It does not select a regimen, does not tell anyone what
to eat, and does not decide anything on a person's behalf: the deficit policy is the user's
declaration, read from their own note, and the planner works over what is already in their
kitchen.

Where it must decline, it declines rather than guessing — a refused call naming the missing
profile field instead of a
population mean, `scope_blocked` instead of a mismatched comparison, `PORTION_UNKNOWN`
instead of an invented weight, `feasible: false` instead of a plan that breaks a stated
threshold. Declining is a result here, with a reason attached, and it is reported in the same
structured shape as any other.
