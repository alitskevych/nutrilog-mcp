# Custom MCP server — tool contracts

Eight rows per tool, as Part C requires. **Four of them are generated** from a running server, so they cannot disagree with what it serves:

| Row | Source |
|---|---|
| Name | `tools/list` |
| Model-facing description | `tools/list`, verbatim |
| Input schema | `tools/list`, verbatim |
| Output schema | `tools/list`, verbatim |
| Purpose | `docs/tools_prose.toml`, hand-written |
| Error conditions | `docs/tools_prose.toml`, hand-written |
| Side effects | `docs/tools_prose.toml`, hand-written |
| Example | `docs/tools_prose.toml`, hand-written |

Regenerate with `make gen-docs`. Do not edit the generated rows here — edit the server, re-run, and they follow. The raw JSON Schemas, exactly as `tools/list` returns them, are committed beside this file in `tools_schemas.json`.

| | |
|---|---|
| Generated at | 2026-08-24T18:31:41+00:00 |
| Endpoint | `http://127.0.0.1:8931/mcp` |
| Negotiated revision | `2026-07-28` via `server/discover` |
| Tools | 4 |
| Declaring an output schema | 4 of 4 |

---

## `check_supplement_stack`

### Purpose

Decomposes taken products into nutrients via label composition, normalises units into the
basis each limit is actually written in, and evaluates safety rules over the set and the
window. Called after food resolution — because a limit whose scope is total intake needs the
food contribution — and before planning, because its violations become the planner's typed
constraints.

The framing that matters: this is not "a lookup in a local table plus rules". It is
decomposition, unit normalisation, and paired rules over a set. The lookup is the least
interesting thing in it.

### Model-facing description

*Verbatim, as exposed through MCP.*

> Evaluates a day or window of supplement products against NASEM upper intake levels and interaction rules. Decomposes products into nutrients via label composition, converts IU, mcg, DFE, RAE and NE into the basis each limit is actually expressed in, and refuses to evaluate a total-intake limit when the food contribution is missing rather than comparing mismatched totals. Returns violations with severity, evidence tier, measured endpoint and a citable reference id. Use after food resolution and before planning intake. Do not use for macronutrients, and do not treat its output as clinical guidance: upper intake levels are population reference values.

### Input schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `intake` | array[$ref][IntakeItem] | **yes** | `minItems`: 1, `maxItems`: 30 |
| `profile` | SupplementProfile | **yes** | — |
| `food_micronutrients` | object \| null | no | `default`: null |
| `window_days` | integer | no | `minimum`: 1, `maximum`: 30, `default`: 1 |
| `evidence_tier_min` | EvidenceTier | no | `default`: 1 |
| `clinician_override` | array \| null | no | `default`: null |

**Nested models**

`AdHocNutrient`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `nutrient` | Nutrient | **yes** | — |
| `amount` | number | **yes** | `exclusiveMinimum`: 0 |
| `unit` | MassUnit | **yes** | — |
| `form` | NutrientForm \| null | no | `default`: null |

`Basis` — enum: `folic_acid`, `food_folate`, `dfe`, `preformed_retinol`, `carotenoid`, `rae`, `niacin`, `ne`, `as_nutrient`

`DoseUnit` — enum: `g`, `mg`, `mcg`, `iu`, `ml`, `capsule`, `tablet`

`EvidenceTier` — enum: `1`, `2`, `3`

`IntakeItem`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `product_id` | string \| null | no | `default`: null |
| `ad_hoc` | AdHocNutrient \| null | no | `default`: null |
| `dose` | number | **yes** | `exclusiveMinimum`: 0 |
| `unit` | DoseUnit | **yes** | — |
| `time_hhmm` | string \| null | no | `default`: null |
| `with_fat` | boolean | no | `default`: false |

`LifeStage` — enum: `none`, `pregnant`, `lactating`

`MassUnit` — enum: `g`, `mg`, `mcg`, `iu`

`Nutrient` — enum: `magnesium`, `zinc`, `copper`, `calcium`, `iron`, `selenium`, `potassium`, `sodium`, `vitamin_a`, `vitamin_c`, `vitamin_d`, `vitamin_e`, `vitamin_k`, `folate`, `niacin`, `vitamin_b6`, `vitamin_b12`, `epa_dha`

`NutrientAmount`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `amount` | number | **yes** | `minimum`: 0 |
| `unit` | MassUnit | **yes** | — |
| `basis` | Basis | **yes** | — |
| `pool` | Pool | no | `default`: `total` |

`NutrientForm` — enum: `natural`, `synthetic`

`Pool` — enum: `food`, `supplemental`, `total`

`Sex` — enum: `male`, `female`

`SupplementProfile`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `age_years` | integer | **yes** | `minimum`: 1, `maximum`: 100 |
| `sex` | Sex | **yes** | — |
| `life_stage` | LifeStage | no | `default`: `none` |

### Output schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `accumulators` | array[$ref][Accumulator] | **yes** | — |
| `violations` | array[$ref][Violation] | **yes** | — |
| `within_limits` | array[$ref][WithinLimit] | **yes** | — |
| `no_reference` | array[$ref][Nutrient] | **yes** | — |
| `scope_blocked` | array[$ref][ScopeBlocked] | **yes** | — |
| `unmatched_products` | array[string] | **yes** | — |
| `adherence` | Adherence \| null | **yes** | — |
| `micro_coverage` | number | **yes** | `minimum`: 0, `maximum`: 1 |
| `reference_version` | string | **yes** | `minLength`: 1 |

**Nested models**

`Accumulator`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `nutrient` | Nutrient | **yes** | — |
| `basis` | Basis | **yes** | — |
| `pool` | Pool | **yes** | — |
| `amount` | number | **yes** | `minimum`: 0 |
| `unit` | MassUnit | **yes** | — |

`Adherence`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `window_days` | integer | **yes** | `minimum`: 2, `maximum`: 30 |
| `per_product` | array[$ref][ProductAdherence] | **yes** | — |

`Basis` — enum: `folic_acid`, `food_folate`, `dfe`, `preformed_retinol`, `carotenoid`, `rae`, `niacin`, `ne`, `as_nutrient`

`Endpoint` — enum: `single_meal_absorption`, `serum_status`, `clinical_outcome`

`EvidenceTier` — enum: `1`, `2`, `3`

`MassUnit` — enum: `g`, `mg`, `mcg`, `iu`

`Nutrient` — enum: `magnesium`, `zinc`, `copper`, `calcium`, `iron`, `selenium`, `potassium`, `sodium`, `vitamin_a`, `vitamin_c`, `vitamin_d`, `vitamin_e`, `vitamin_k`, `folate`, `niacin`, `vitamin_b6`, `vitamin_b12`, `epa_dha`

`Pool` — enum: `food`, `supplemental`, `total`

`ProductAdherence`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `product_id` | string | **yes** | `minLength`: 1 |
| `days_taken` | integer | **yes** | `minimum`: 0 |
| `days_expected` | integer | **yes** | `minimum`: 1 |
| `pct` | number | **yes** | `minimum`: 0, `maximum`: 100 |

`ScopeBlocked`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `nutrient` | Nutrient | **yes** | — |
| `ul_scope` | UlScope \| null | no | `default`: null |
| `reason` | ScopeBlockedReason | **yes** | — |
| `detail` | string | **yes** | `minLength`: 1 |

`ScopeBlockedReason` — enum: `TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION`, `BASIS_UNAVAILABLE_IN_FOOD_CONTRIBUTION`

`Severity` — enum: `info`, `low`, `medium`, `high`

`UlScope` — enum: `TOTAL`, `SUPPLEMENT_AND_FORTIFIED`, `PHARMACOLOGICAL_ONLY`

`Violation`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `code` | ViolationCode | **yes** | — |
| `severity` | Severity | **yes** | — |
| `nutrient` | Nutrient | **yes** | — |
| `basis` | Basis \| null | no | `default`: null |
| `observed` | number \| null | no | `default`: null |
| `limit` | number \| null | no | `default`: null |
| `unit` | MassUnit \| null | no | `default`: null |
| `ul_scope` | UlScope \| null | no | `default`: null |
| `evidence_tier` | EvidenceTier | **yes** | — |
| `endpoint` | Endpoint | **yes** | — |
| `reference_id` | string \| null | no | `default`: null |
| `footnote_verbatim` | string \| null | no | `default`: null |
| `exclusion_clause` | string \| null | no | `default`: null |
| `window_days` | integer \| null | no | `default`: null |
| `detail` | string \| null | no | `default`: null |

`ViolationCode` — enum: `UL_EXCEEDED`, `NUTRIENT_OVERLAP`, `ABSORPTION_CONFLICT`, `ABSORPTION_SYNERGY`, `FAT_SOLUBLE_NO_FAT`, `TIMING_CONFLICT`

`WithinLimit`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `nutrient` | Nutrient | **yes** | — |
| `basis` | Basis | **yes** | — |
| `observed` | number | **yes** | `minimum`: 0 |
| `limit` | number | **yes** | `exclusiveMinimum`: 0 |
| `unit` | MassUnit | **yes** | — |
| `headroom_pct` | number | **yes** | `minimum`: 0 |

### Error conditions

**Failures:**

- `PROFILE_INCOMPLETE` — limits depend on age, sex and life stage; without them no rule is
  evaluated.
- `UNIT_UNCONVERTIBLE` — an IU amount with no defined factor, or vitamin E in IU with no
  form. One IU of natural alpha-tocopherol is 0.67 mg and of synthetic 0.45 mg. Two
  conversions, not one, so the form cannot be optional.
- `REFERENCE_TABLE_UNAVAILABLE` — the scraped NASEM table is missing or unreadable. The
  only failure of this tool that is not about the call: everything else it can refuse, it
  refuses because of what was asked.

**Empty success** — four different kinds, and none of them is a violation:

- `no_reference[]` — no upper limit exists in the DRIs at all. EPA/DHA is the standing
  example: EFSA offers an orientation value, the DRIs do not.
- `scope_blocked[]` — a `TOTAL`-scope limit with no food contribution supplied. The tool
  refuses to evaluate the rule rather than comparing a supplemental total against a limit
  written for the whole diet. Two reasons: `TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION` and
  `BASIS_UNAVAILABLE_IN_FOOD_CONTRIBUTION`.
- `unmatched_products[]` — a product id absent from the catalogue.
- `adherence: null` at `window_days: 1` — there is no adherence over a single day.

The first three lower `micro_coverage`, so an answer built on less evidence says so.
`adherence` is a product-day measure and does not enter that figure at all.

### Side effects

**None.** It reads `data/nih_dri_ul.json` and `data/supplements.json` and nothing else —
no ledger, no vault, no network. A pure function of its arguments plus two committed files,
which is why a repeat call is the whole proof of determinism.

One thing worth stating in the same breath: upper intake levels are population reference
values, blind to medication, pregnancy and comorbidity. The table carries its own exclusion
clause, so every `UL_EXCEEDED` violation carries that clause verbatim and is a **warning**,
never a block — and `clinician_override` exists in the schema for nutrients taken under
supervision. The interaction codes carry no exclusion clause because they are not limit
breaches; what they carry instead is `evidence_tier` and `endpoint`, so a timing suggestion
cannot be read as a clinical finding. No intake is ever described as safe.

### Example

The demo stack from `data/supplements.json`, run through the tool. All six violation codes
fire on this one call, and the numbers are asserted in `tests/test_tool_behaviour.py`.

```json
→ {"intake": [{"product_id": "supp:mg_glycinate", "dose": 2, "unit": "capsule",
               "time_hhmm": "21:00", "with_fat": true}, "… eight more at 08:30"],
   "profile": {"age_years": 33, "sex": "male"}, "window_days": 1}
```

```json
← {"accumulators": [{"nutrient": "folate", "basis": "folic_acid", "pool": "supplemental",
                     "amount": 800.0, "unit": "mcg"},
                    {"nutrient": "folate", "basis": "dfe", "amount": 1360.0, "unit": "mcg"},
                    {"nutrient": "vitamin_a", "basis": "preformed_retinol", "amount": 750.0},
                    {"nutrient": "vitamin_a", "basis": "carotenoid", "amount": 1800.0},
                    {"nutrient": "vitamin_a", "basis": "rae", "amount": 1650.0}, "…"],
   "violations": [{"code": "UL_EXCEEDED", "severity": "high", "nutrient": "magnesium",
                   "observed": 400.0, "limit": 350.0, "unit": "mg",
                   "ul_scope": "PHARMACOLOGICAL_ONLY", "evidence_tier": 1,
                   "endpoint": "clinical_outcome",
                   "footnote_verbatim": "The ULs for magnesium represent intake from a pharmacological agent only and do not include intake from food and water.",
                   "exclusion_clause": "The UL is not meant to apply to individuals who are treated with the nutrient under medical supervision…"},
                  {"code": "UL_EXCEEDED", "nutrient": "niacin",
                   "observed": 50.0, "limit": 35.0, "unit": "mg",
                   "ul_scope": "SUPPLEMENT_AND_FORTIFIED"},
                  {"code": "ABSORPTION_CONFLICT", "nutrient": "copper",
                   "evidence_tier": 1, "endpoint": "clinical_outcome"}, "…"],
   "within_limits": [{"nutrient": "folate", "observed": 800.0, "limit": 1000.0,
                      "headroom_pct": 20.0}],
   "no_reference": ["epa_dha", "vitamin_b12"],
   "scope_blocked": [{"nutrient": "zinc", "ul_scope": "TOTAL",
                      "reason": "TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION"}, "…"],
   "adherence": null, "micro_coverage": 0.6429,
   "reference_version": "nasem-appJ-2019"}
```

Three rows are worth reading twice.

**Folate is the case the whole basis design exists for.** A multivitamin's 400 mcg plus a
B-complex's 400 mcg is 800 mcg of folic acid against a limit of 1000 written *in folic
acid* — 20% of headroom, entirely fine. The same intake expressed as DFE is 800 x 1.7 =
1360 mcg, which a tracker summing DFE would report as 136% of the limit. That is a confident
false violation on the most ordinary supplement stack there is, and separate accumulators
are what prevent it.

**Magnesium is comparable without a food contribution, and zinc is not.** Magnesium's scope
is `PHARMACOLOGICAL_ONLY` — the footnote above says so in its own words — so the
supplemental pool is the right one to compare. Zinc's limit is `TOTAL` scope, so 45 mg of
supplemental zinc against a 40 mg whole-diet limit is not a comparison worth making, and the
tool blocks instead. Pass `food_micronutrients` and it evaluates: 45 + 8 from food = 53 mg,
which does exceed the limit, and now for the right reason.

**Carotenoids accumulate and are never scored.** The vitamin A limit is written in preformed
retinol, which the source's footnote states explicitly, so 1800 mcg of beta-carotene is
reported and never compared. Carrots are the demonstration: 100 g has 8285 mcg of
beta-carotene and **zero** preformed retinol, so a tracker summing RAE would flag 360 g of
carrots as a UL breach while the correct accumulator sits at nothing.

---

## `evaluate_daily_energy_model`

### Purpose

Reconciles the day's resolved intake against expenditure from the Whoop export and the
user's declared deficit policy, and returns what is left of the budget plus quality flags.
Called once per day, after resolution and before planning.

It is the only tool that knows what a target is. The others have no business inventing one.

The name says "model" rather than "compute" on purpose. A tool whose core is four
multiplications any model knows by heart is a helper, not something that earns a place at an
MCP boundary. What is here instead is a *model*: three mutually exclusive expenditure
accountings, a calibration against the observed weight trend, and every policy constant
lifted into the schema as an optional input with a documented default.

### Model-facing description

*Verbatim, as exposed through MCP.*

> Reconciles resolved intake against energy expenditure from a Whoop CSV export and the user's declared deficit policy, returning remaining kcal and macro headroom for the day. Expenditure uses one of three explicit accounting models and never adds a basal estimate on top of a Whoop total, which already includes basal. All policy constants — deficit targets, recovery threshold, protein floor — are optional inputs with documented defaults, not hidden constants. Use once per day after food entries are resolved. Do not use to look up a BMR formula, and do not call it before resolution: partial intake produces a misleading remainder.

### Input schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `date` | string | **yes** | `pattern`: `^\d{4}-\d{2}-\d{2}$` |
| `profile` | EnergyProfile | **yes** | — |
| `intake` | IntakeTotals | **yes** | — |
| `policy` | EnergyPolicy | no | `default`: {"expenditure_model": "reconciled", "target_deficit_kcal": 500, "low_recovery_deficit_kcal": 250, "recovery_threshold_pct": 45, "protein_floor_g_per_kg": 1.8, "underlog_ratio": 0.9, "trend_window_days": 14, "energy_density_kcal_per_kg": 7700.0, "strict_cycles": false} |
| `weight_series` | array[$ref][WeightPoint] | no | `default`: [] |

**Nested models**

`EnergyPolicy`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `expenditure_model` | ExpenditureModel | no | `default`: `reconciled` |
| `target_deficit_kcal` | integer | no | `minimum`: 0, `maximum`: 1200, `default`: 500 |
| `low_recovery_deficit_kcal` | integer | no | `minimum`: 0, `maximum`: 1200, `default`: 250 |
| `recovery_threshold_pct` | integer | no | `minimum`: 0, `maximum`: 100, `default`: 45 |
| `protein_floor_g_per_kg` | number | no | `minimum`: 0.8, `maximum`: 3.0, `default`: 1.8 |
| `underlog_ratio` | number | no | `minimum`: 0.3, `maximum`: 1.5, `default`: 0.9 |
| `trend_window_days` | integer | no | `minimum`: 7, `maximum`: 30, `default`: 14 |
| `energy_density_kcal_per_kg` | number | no | `minimum`: 6000, `maximum`: 9000, `default`: 7700 |
| `strict_cycles` | boolean | no | `default`: false |

`EnergyProfile`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `sex` | Sex | **yes** | — |
| `age_years` | integer | **yes** | `minimum`: 14, `maximum`: 100 |
| `height_cm` | number | **yes** | `minimum`: 120, `maximum`: 230 |
| `weight_kg` | number | **yes** | `minimum`: 35, `maximum`: 250 |
| `goal` | Goal | **yes** | — |

`ExpenditureModel` — enum: `reconciled`, `whoop_tdee`, `mifflin_only`

`Goal` — enum: `lose`, `maintain`, `gain`

`IntakeTotals`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal` | number | **yes** | `minimum`: 0 |
| `protein_g` | number | **yes** | `minimum`: 0 |
| `fat_g` | number | **yes** | `minimum`: 0 |
| `carb_g` | number | **yes** | `minimum`: 0 |
| `fiber_g` | number | **yes** | `minimum`: 0 |

`Sex` — enum: `male`, `female`

`WeightPoint`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `date` | string | **yes** | `pattern`: `^\d{4}-\d{2}-\d{2}$` |
| `weight_kg` | number | **yes** | `minimum`: 35, `maximum`: 250 |

### Output schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `date` | string | **yes** | `pattern`: `^\d{4}-\d{2}-\d{2}$` |
| `cycle_key` | string | **yes** | `pattern`: `^\d{4}-\d{2}-\d{2}$` |
| `cycle_source` | CycleSource | **yes** | — |
| `expenditure` | Expenditure | **yes** | — |
| `reconciliation` | Reconciliation \| null | **yes** | — |
| `target` | Target | **yes** | — |
| `remaining` | Remaining | **yes** | — |
| `flags` | array[$ref][EnergyFlag] | **yes** | — |
| `policy_effective` | EnergyPolicyEffective | **yes** | — |

**Nested models**

`BmrBasis`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `weight_kg_used` | number | **yes** | `exclusiveMinimum`: 0 |
| `weight_source` | WeightSource | **yes** | — |
| `prorated_to_cycle` | boolean | **yes** | — |

`CycleSource` — enum: `whoop_cycle`, `mifflin_fallback`

`EnergyFlag`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `code` | EnergyFlagCode | **yes** | — |
| `detail` | string | **yes** | `minLength`: 1 |

`EnergyFlagCode` — enum: `PROTEIN_FLOOR_BREACH`, `UNDERLOG_SUSPECTED`, `TWO_CYCLES_FOR_DATE`, `TREND_WINDOW_TOO_SHORT`, `ACTIVITY_RESIDUAL_NEGATIVE`, `WEIGHT_SOURCE_DISAGREEMENT`

`EnergyPolicyEffective`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `expenditure_model` | ExpenditureModel | **yes** | — |
| `target_deficit_kcal` | integer | **yes** | `minimum`: 0, `maximum`: 1200 |
| `low_recovery_deficit_kcal` | integer | **yes** | `minimum`: 0, `maximum`: 1200 |
| `recovery_threshold_pct` | integer | **yes** | `minimum`: 0, `maximum`: 100 |
| `protein_floor_g_per_kg` | number | **yes** | `minimum`: 0.8, `maximum`: 3.0 |
| `underlog_ratio` | number | **yes** | `minimum`: 0.3, `maximum`: 1.5 |
| `trend_window_days` | integer | **yes** | `minimum`: 7, `maximum`: 30 |
| `energy_density_kcal_per_kg` | number | **yes** | `minimum`: 6000, `maximum`: 9000 |
| `strict_cycles` | boolean | **yes** | — |

`EnergyUnit` — enum: `kcal`, `kj`

`Expenditure`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `model` | ExpenditureModel | **yes** | — |
| `bmr_kcal` | number | **yes** | `minimum`: 0 |
| `whoop_total_kcal` | number \| null | **yes** | — |
| `activity_residual_kcal` | number \| null | **yes** | — |
| `tdee_kcal` | number | **yes** | `minimum`: 0 |
| `unit_detected` | EnergyUnit \| null | **yes** | — |
| `cycle_start_local` | string \| null | **yes** | — |
| `cycle_end_local` | string \| null | **yes** | — |
| `cycle_hours` | number \| null | **yes** | — |
| `bmr_basis` | BmrBasis | **yes** | — |

`ExpenditureModel` — enum: `reconciled`, `whoop_tdee`, `mifflin_only`

`Reconciliation`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `observed_trend_kg_per_week` | number | **yes** | — |
| `predicted_trend_kg_per_week` | number | **yes** | — |
| `residual_kcal_per_day` | number | **yes** | — |
| `days_used` | integer | **yes** | `minimum`: 0 |
| `confidence` | TrendConfidence | **yes** | — |

`Remaining`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal` | number | **yes** | — |
| `protein_g` | number | **yes** | — |
| `fiber_g` | number | **yes** | — |

`Target`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `deficit_kcal_applied` | integer | **yes** | — |
| `reason` | TargetReason | **yes** | — |
| `recovery_pct` | integer \| null | **yes** | — |

`TargetReason` — enum: `default`, `low_recovery`, `user_override`

`TrendConfidence` — enum: `low`, `medium`, `high`

`WeightSource` — enum: `profile_arg`, `profile_series`

### Error conditions

**Failures:**

- `PROFILE_INCOMPLETE` — a profile field is missing. Without it there is no BMR, and the
  tool refuses rather than substituting a population mean.
- `WHOOP_DAY_MISSING` — no cycle for the day key. `retryable: false`; the caller can retry
  with `expenditure_model: mifflin_only`, which the contract names as the fallback for
  exactly this state.
- `WHOOP_UNIT_UNRECOGNISED` — the energy column's unit token matched nothing known. Fails
  loudly, because a silent default to kilocalories inflates a kilojoule export by 4.184x.
- `WHOOP_CYCLE_AMBIGUOUS` — two complete cycles for one date **and**
  `policy.strict_cycles: true`.

**Empty success:**

- `reconciliation: null` with `TREND_WINDOW_TOO_SHORT` — fewer than two weigh-ins inside
  `trend_window_days`, or a span under a week between the earliest and latest. An absent
  block with a reason, not a zero. The span floor is physiological rather than statistical:
  daily weight swings are the same size as a week of real change, so a slope fitted across
  three days describes the noise.
- `TWO_CYCLES_FOR_DATE` — the same data state as `WHOOP_CYCLE_AMBIGUOUS`, but with
  `strict_cycles` at its default of `false`: the longest cycle is used and the flag is
  raised. One state, two documented reactions, and the parameter says which one applies.
- `ACTIVITY_RESIDUAL_NEGATIVE` — Whoop's internal basal estimate disagrees with ours; the
  residual is clamped at 0 and flagged rather than reported negative.

### Side effects

**None.** It reads `data/whoop/*.csv`, writes nothing, and never touches the network.

Functionally pure given a fixed dataset, which is why it is the easiest tool to prove
deterministic: the same date and the same profile give the same numbers every time.

### Example

The full trace, asserted in `tests/test_tool_behaviour.py`.

```json
→ {"date": "2026-08-23",
   "profile": {"sex": "male", "age_years": 33, "height_cm": 181,
               "weight_kg": 78, "goal": "lose"},
   "intake": {"kcal": 1410, "protein_g": 92, "fat_g": 58, "carb_g": 121, "fiber_g": 19},
   "weight_series": [{"date": "2026-08-10", "weight_kg": 78.9},
                     {"date": "2026-08-13", "weight_kg": 78.7},
                     {"date": "2026-08-16", "weight_kg": 78.5},
                     {"date": "2026-08-19", "weight_kg": 78.3},
                     {"date": "2026-08-22", "weight_kg": 78.1},
                     {"date": "2026-08-23", "weight_kg": 78.0}]}
```

```json
← {"cycle_key": "2026-08-23", "cycle_source": "whoop_cycle",
   "expenditure": {"model": "reconciled", "bmr_kcal": 1703.0,
                   "whoop_total_kcal": 2180.0, "activity_residual_kcal": 477.0,
                   "tdee_kcal": 2180.0, "unit_detected": "kcal",
                   "cycle_hours": 23.33,
                   "bmr_basis": {"weight_kg_used": 78.0,
                                 "weight_source": "profile_series",
                                 "prorated_to_cycle": true}},
   "reconciliation": {"observed_trend_kg_per_week": -0.48,
                      "predicted_trend_kg_per_week": -0.45,
                      "residual_kcal_per_day": -33.0,
                      "days_used": 13, "confidence": "medium"},
   "target": {"deficit_kcal_applied": 250, "reason": "low_recovery", "recovery_pct": 38},
   "remaining": {"kcal": 520.0, "protein_g": 48.0, "fiber_g": 11.0},
   "flags": [{"code": "PROTEIN_FLOOR_BREACH",
              "detail": "92 г = 1.18 г/кг, поріг 1.8 г/кг (140 г при 78 кг)"},
             {"code": "UNDERLOG_SUSPECTED",
              "detail": "спожите 1410 ккал нижче BMR 1703 × 0.9 = 1533 ккал — твердження про повноту журналу, не про людину"}],
   "policy_effective": {"…": "all nine fields after defaults"}}
```

Every number traces to a source:

- **BMR** — Mifflin on `profile.weight_kg: 78` gives 1751 kcal/day; the cycle ran 23 h 20 m,
  so 1751 x (23⅓/24) = **1703**. `bmr_basis` exists so this is derivable from the output
  rather than taken on trust.
- **activity** — 2180 − 1703 = **477**. The Whoop total *is* the TDEE; adding a basal
  estimate on top of a figure that already includes one inflates expenditure by ~1.7x, and a
  test asserts `tdee_kcal <= whoop_total_kcal` to keep that from creeping back.
- **deficit** — `Recovery score % 38` in
  `data/whoop/synthetic_physiological_cycles.csv` is below `recovery_threshold_pct: 45`, so
  500 becomes **250**.
- **remaining** — 2180 − 1410 − 250 = **520**.
- **protein floor** — `protein_floor_g_per_kg: 1.8` x 78 = 140 g against 92 g logged.
- **observed trend** — least squares over the six weigh-ins, 78.9 kg down to 78.0 kg across
  13 days = **−0.48** kg/week. Least squares rather than last-minus-first: two weigh-ins
  would carry the whole estimate, and day-to-day weight noise is larger than a week of real
  change.
- **predicted trend** — the declared plan, `target_deficit_kcal: 500` x 7 ÷ 7700 = **−0.45**
  kg/week. The standing target, not this day's applied deficit of 250 and not this day's
  balance: the weight window is a fortnight wide and the intake argument is one day, so
  extrapolating the day produces an artefact — on the demo day 2026-08-24 it reported a
  predicted *gain* of 0.68 kg/week and a residual near −1300 kcal/day. A standing policy
  holds across the window by construction.
- **residual** — (0.45 − 0.48) kg/week x `energy_density_kcal_per_kg: 7700` ÷ 7 = **−33**
  kcal/day, computed from the published rounded trends so the output closes on itself. Both
  trends are negative while losing, so *losing slower than the plan promises* puts
  `observed` above `predicted` — the positive case. This one is negative: the scale is
  running 33 kcal/day ahead of the plan. Three causes, and the block does not choose between
  them — expenditure overstated, log understated, or the plan not followed. It is the one
  number in the tool that no formula produces: it needs a scale.

The example's `intake` is a representative input rather than the demo day's own total: it is
chosen so one call shows both `PROTEIN_FLOOR_BREACH` and `UNDERLOG_SUSPECTED`. The dirty day
itself resolves to 1552 kcal and 69.4 g of protein — two of its six entries stay unresolved,
and an entry with no known portion contributes nothing rather than an invented estimate —
which gives the same protein breach and a remainder of 378.

---

## `plan_gap_closing_intake`

### Purpose

Searches for a combination of available items that closes the remaining budget across
several targets at once, while honouring typed constraints from the supplement check — or
proves there is no solution and names the constraint that blocks it. Called last, and only
when the remainder is non-zero.

This is constraint satisfaction over what is actually in the house. It is not a dietary
recommendation, and it never relaxes an upper-intake-level constraint.

Why it is not a row filter: the problem is multi-objective. Greedy on calories breaks the
protein floor, greedy on protein breaks the calorie ceiling, and masses move in discrete
steps. On the committed pantry, protein alone fits in 518 kcal while protein together with
the fibre floor needs 676 — a filter cannot produce that distinction, and it is the whole
answer.

### Model-facing description

*Verbatim, as exposed through MCP.*

> Searches for combinations of available foods that close a remaining energy and protein gap within tolerance while satisfying typed constraints, including supplement timing and absorption constraints produced by check_supplement_stack. Returns ranked options, or an infeasible result naming the binding constraint and the relaxations that would admit a solution, where any exist. This is constraint satisfaction over what is available, not a dietary recommendation. Use only when a nonzero remainder exists. Do not use to suggest foods in general, and never relax an upper-intake-level constraint.

### Input schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `gap` | Gap | **yes** | — |
| `candidates` | array[$ref][Candidate] | **yes** | `minItems`: 1, `maxItems`: 80 |
| `constraints` | array[$ref][ConstraintSpec] | no | `default`: [] |
| `exclusions` | array[string] | no | `default`: [] |
| `max_items` | integer | no | `minimum`: 1, `maximum`: 6, `default`: 3 |
| `tolerance` | Tolerance | no | `default`: {"kcal_over_pct": 5.0} |
| `max_options` | integer | no | `minimum`: 1, `maximum`: 5, `default`: 3 |

**Nested models**

`Basis` — enum: `folic_acid`, `food_folate`, `dfe`, `preformed_retinol`, `carotenoid`, `rae`, `niacin`, `ne`, `as_nutrient`

`Candidate`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `id` | string | **yes** | `minLength`: 1 |
| `name` | string | **yes** | `minLength`: 1 |
| `source` | FoodSource | **yes** | — |
| `kcal_per_100g` | number | **yes** | `minimum`: 0 |
| `protein_g_per_100g` | number | **yes** | `minimum`: 0 |
| `fat_g_per_100g` | number | **yes** | `minimum`: 0 |
| `carb_g_per_100g` | number | **yes** | `minimum`: 0 |
| `fiber_g_per_100g` | number | **yes** | `minimum`: 0 |
| `min_g` | number | **yes** | `exclusiveMinimum`: 0 |
| `max_g` | number | **yes** | `exclusiveMinimum`: 0 |
| `step_g` | number | **yes** | `exclusiveMinimum`: 0 |
| `slot_hhmm` | string \| null | no | `default`: null |
| `micros_per_100g` | object \| null | no | `default`: null |

`ConstraintCode` — enum: `AVOID_IN_SLOT`, `REQUIRE_FAT_IN_SLOT`, `DO_NOT_INCREASE_NUTRIENT`, `EXCLUDE_ITEM`

`ConstraintSpec`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `code` | ConstraintCode | **yes** | — |
| `nutrient` | Nutrient \| null | no | `default`: null |
| `basis` | Basis \| null | no | `default`: null |
| `slot_hhmm` | string \| null | no | `default`: null |
| `item_id` | string \| null | no | `default`: null |
| `severity` | Severity | **yes** | — |

`FoodSource` — enum: `office_catalog`, `usda_local`, `off_live`

`Gap`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal_max` | integer | **yes** | `minimum`: 0, `maximum`: 2000 |
| `protein_g_min` | number | **yes** | `minimum`: 0 |
| `fiber_g_min` | number | no | `minimum`: 0, `default`: 0 |
| `nutrient_ceilings` | array[$ref][NutrientCeiling] | no | — |

`MassUnit` — enum: `g`, `mg`, `mcg`, `iu`

`Nutrient` — enum: `magnesium`, `zinc`, `copper`, `calcium`, `iron`, `selenium`, `potassium`, `sodium`, `vitamin_a`, `vitamin_c`, `vitamin_d`, `vitamin_e`, `vitamin_k`, `folate`, `niacin`, `vitamin_b6`, `vitamin_b12`, `epa_dha`

`NutrientAmount`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `amount` | number | **yes** | `minimum`: 0 |
| `unit` | MassUnit | **yes** | — |
| `basis` | Basis | **yes** | — |
| `pool` | Pool | no | `default`: `total` |

`NutrientCeiling`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `nutrient` | Nutrient | **yes** | — |
| `basis` | Basis | **yes** | — |
| `headroom_amount` | number | **yes** | `minimum`: 0 |
| `unit` | MassUnit | **yes** | — |

`Pool` — enum: `food`, `supplemental`, `total`

`Severity` — enum: `info`, `low`, `medium`, `high`

`Tolerance`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal_over_pct` | number | no | `minimum`: 0, `maximum`: 20, `default`: 5 |

### Output schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `feasible` | boolean | **yes** | — |
| `options` | array[$ref][PlanOption] | **yes** | — |
| `infeasibility` | Infeasibility \| null | **yes** | — |
| `search` | SearchStats | **yes** | — |

**Nested models**

`BindingConstraint` — enum: `PROTEIN_FLOOR_VS_KCAL_CEILING`, `CANDIDATE_SET_TOO_THIN`, `EXCLUSIONS_TOO_BROAD`, `NUTRIENT_CEILING`

`Infeasibility`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `binding_constraint` | BindingConstraint | **yes** | — |
| `explanation` | string | **yes** | `minLength`: 1 |
| `slack_needed` | SlackNeeded | **yes** | — |
| `relaxation_suggestions` | array[$ref][RelaxationSuggestion] | **yes** | — |

`PlanItem`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `id` | string | **yes** | `minLength`: 1 |
| `name` | string | **yes** | `minLength`: 1 |
| `grams` | number | **yes** | `exclusiveMinimum`: 0 |

`PlanOption`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `items` | array[$ref][PlanItem] | **yes** | `minItems`: 1 |
| `totals` | PlanTotals | **yes** | — |
| `satisfies` | Satisfies | **yes** | — |
| `constraint_notes` | array[string] | **yes** | — |
| `score` | number | **yes** | — |

`PlanTotals`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal` | number | **yes** | `minimum`: 0 |
| `protein_g` | number | **yes** | `minimum`: 0 |
| `fat_g` | number | **yes** | `minimum`: 0 |
| `carb_g` | number | **yes** | `minimum`: 0 |
| `fiber_g` | number | **yes** | `minimum`: 0 |

`RelaxationSuggestion`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `constraint` | string | **yes** | `minLength`: 1 |
| `minimal_change` | string | **yes** | `minLength`: 1 |

`Satisfies`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal` | boolean | **yes** | — |
| `protein` | boolean | **yes** | — |
| `fiber` | boolean | **yes** | — |

`SearchMethod` — enum: `exhaustive`, `branch_and_bound`

`SearchStats`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `candidates_considered` | integer | **yes** | `minimum`: 0 |
| `combinations_evaluated` | integer | **yes** | `minimum`: 0 |
| `method` | SearchMethod | **yes** | — |

`SlackNeeded`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal` | number | **yes** | `minimum`: 0 |
| `protein_g` | number | **yes** | `minimum`: 0 |

### Error conditions

**Failures — asked for something unanswerable:**

- `CONSTRAINT_NOT_EVALUABLE` — a constraint was declared but the input carries no data to
  compute it: `DO_NOT_INCREASE_NUTRIENT` with no matching row in `gap.nutrient_ceilings`, or
  no `micros_per_100g` on any candidate; a `*_IN_SLOT` code with no `candidates[].slot_hhmm`.
  Refusing beats ignoring, because a silently ignored constraint leaves the caller believing
  the plan honoured it.
- `CONTRADICTORY_CONSTRAINTS` — mutually impossible before the search begins.
- `GAP_INVALID` — the protein floor is unreachable at any mass across every candidate. About
  the input's physics, not the constraints.

**Empty success — searched, and there is no solution:**

- `feasible: false` carries the binding constraint, the shortfall, and the minimal
  relaxations. This is the most important classification in the tool: "I computed it and
  there is no answer" must be visibly different from "I fell over".
- `EXCLUSIONS_TOO_BROAD` — exclusions removed every candidate. Deliberately not an error:
  the schema requires a non-empty candidate list, so the only way to end up with none is a
  computed one. `EMPTY_CANDIDATE_SET` was removed from the error list for exactly this
  reason — one situation cannot be both a failure and an empty success.

The binding constraint is **derived, not named by the order of checks**. The tool removes one
condition at a time, re-runs the same search, and reports the condition whose removal admits
a solution. Without that, `binding_constraint` would just be the name of the first `if`.

### Side effects

**None.** A pure function of its input. It reads no datasets and no network: the candidates
and the constraints are passed in by the agent, which is what keeps the boundary between the
two connections intact.

### Example

The representative remainder from the energy example above, against the committed pantry —
not the dirty day's own, which is 378 kcal and 71 g. Asserted in
`tests/test_tool_behaviour.py`, including a test that runs the offered relaxation to prove
it works.

```json
→ {"gap": {"kcal_max": 520, "protein_g_min": 48, "fiber_g_min": 11},
   "candidates": ["… six items from pantry.md"], "max_items": 3}
```

```json
← {"feasible": false, "options": [],
   "infeasibility": {
     "binding_constraint": "PROTEIN_FLOOR_VS_KCAL_CEILING",
     "explanation": "Protein alone fits under the ceiling, but not together with the fiber floor of 11 g: no combination satisfies both within 520 kcal.",
     "slack_needed": {"kcal": 156.5, "protein_g": 0.0},
     "relaxation_suggestions": [
       {"constraint": "gap.fiber_g_min", "minimal_change": "11 → 0 g admits a solution"},
       {"constraint": "gap.kcal_max", "minimal_change": "520 → 676 kcal admits a solution"}]},
   "search": {"candidates_considered": 6, "combinations_evaluated": 3858,
              "method": "branch_and_bound"}}
```

Cottage cheese is the densest protein available at 12.9 g per 100 kcal, but its 400 g
maximum caps it at 41.8 g, so oats have to cover the rest. 48 g of protein
needs 518.5 kcal on its own — which fits. Add the 11 g fibre floor and the cheapest
satisfying set costs 676.5 kcal against the ceiling of 520, hence
`slack_needed.kcal: 156.5` — exactly 676.5 − 520. The 5% tolerance is applied when testing
whether a set is feasible, not when sizing the shortfall, so the slack is measured against
the ceiling as stated rather than against the tolerated one.

Both relaxations were found by the search rather than asserted: dropping the fibre floor
really does admit a solution, at 518.5 kcal, and a test re-runs it to check. Raising
`kcal_max` to 676 admits one too. "Minimal" here means the smallest of the relaxations the
search tried — one condition removed at a time and re-run — not the smallest number that
could possibly work.

`method: branch_and_bound` because the search pruned: calories rise monotonically with mass,
so once a partial set exceeds the ceiling no larger mass can return it, and that branch is
cut without losing any solution. The result stays exact.

An upper intake level never appears among the relaxations. `NUTRIENT_CEILING` can be named
as the binding constraint — and a separate test provokes exactly that on an input where the
magnesium headroom really does block every option — but suggesting it be raised would be
advising someone to exceed a published limit.

---

## `resolve_food_entries`

### Purpose

Turns free-text journal lines into normalised entries with computed macronutrients. The
model calls it first in any daily run, and again when it has `warnings` or `unresolved`
entries and something concrete to correct — a fraction, a unit override, an exclusion.

It does not look up a single food as a reference question, and it does not handle
supplements: those go to `check_supplement_stack`, because a supplement's composition comes
off a label rather than out of a food table.

The resolution cascade is `office_catalog -> usda_local -> off_live`, and the order is
precedence rather than preference. The curated catalog wins because it carries a verified
composition and a canonical serving weight; USDA is the fallback for a whole food; Open Food
Facts is last because a barcoded product's label is the least controlled of the three.

### Model-facing description

*Verbatim, as exposed through MCP.*

> Resolves free-text food log lines into normalized entries with computed macronutrients. Tries an office-catering catalog of composed dishes first, then a local USDA subset, then the Open Food Facts API for barcoded packaged products; unmatched lines come back with ranked candidates rather than a guess. Macros are always computed from component grams, never read from a stored total. Use when a food log needs to become structured data, or to re-resolve after correcting a portion, unit or exclusion. Do not use for supplements, and do not use to look up a single food's nutrition as a reference question.

### Input schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `entries` | array[$ref][FoodLogEntryInput] | **yes** | `minItems`: 1, `maxItems`: 40 |
| `sources` | array[$ref][FoodSource] | no | `minItems`: 1, `maxItems`: 3, `default`: ["office_catalog", "usda_local", "off_live"] |
| `confirmations` | array \| null | no | `default`: null |
| `min_confidence` | number | no | `minimum`: 0, `maximum`: 1, `default`: 0.55 |
| `persist` | boolean | no | `default`: false |
| `ledger_date` | string \| null | no | `default`: null |

**Nested models**

`AliasConfirmation`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `raw_text` | string | **yes** | `minLength`: 1 |
| `resolved_id` | string | **yes** | `minLength`: 1 |

`ComponentRole` — enum: `protein`, `carb`, `fat`, `veg`, `sauce`, `dairy`

`FoodLogEntryInput`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `raw_text` | string | **yes** | `minLength`: 1, `maxLength`: 200 |
| `logged_at` | string \| null | no | `default`: null |
| `fraction` | number | no | `maximum`: 1, `exclusiveMinimum`: 0, `default`: 1.0 |
| `exclude_component_roles` | array \| null | no | `default`: null |

`FoodSource` — enum: `office_catalog`, `usda_local`, `off_live`

### Output schema

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `entries` | array[$ref][ResolvedEntry] | **yes** | — |
| `unresolved` | array[$ref][UnresolvedEntry] | **yes** | — |
| `warnings` | array[$ref][ResolveWarning] | **yes** | — |
| `coverage` | number | **yes** | `minimum`: 0, `maximum`: 1 |
| `degraded` | boolean | **yes** | — |
| `errors` | array[$ref][ToolErrorItem] | **yes** | — |
| `persisted` | boolean | **yes** | — |
| `catalog_version` | string | **yes** | — |
| `reference_dates` | object | **yes** | — |

**Nested models**

`Basis` — enum: `folic_acid`, `food_folate`, `dfe`, `preformed_retinol`, `carotenoid`, `rae`, `niacin`, `ne`, `as_nutrient`

`Candidate`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `id` | string | **yes** | `minLength`: 1 |
| `name` | string | **yes** | `minLength`: 1 |
| `score` | number | **yes** | `minimum`: 0, `maximum`: 1 |
| `source` | FoodSource | **yes** | — |

`ComponentUsed`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `usda_fdc_id` | integer | **yes** | `minimum`: 1 |
| `grams` | number | **yes** | `minimum`: 0 |

`FoodSource` — enum: `office_catalog`, `usda_local`, `off_live`

`MacroTotals`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `kcal` | number | **yes** | `minimum`: 0 |
| `protein_g` | number | **yes** | `minimum`: 0 |
| `fat_g` | number | **yes** | `minimum`: 0 |
| `carb_g` | number | **yes** | `minimum`: 0 |
| `fiber_g` | number | **yes** | `minimum`: 0 |

`MassUnit` — enum: `g`, `mg`, `mcg`, `iu`

`Nutrient` — enum: `magnesium`, `zinc`, `copper`, `calcium`, `iron`, `selenium`, `potassium`, `sodium`, `vitamin_a`, `vitamin_c`, `vitamin_d`, `vitamin_e`, `vitamin_k`, `folate`, `niacin`, `vitamin_b6`, `vitamin_b12`, `epa_dha`

`NutrientAmount`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `amount` | number | **yes** | `minimum`: 0 |
| `unit` | MassUnit | **yes** | — |
| `basis` | Basis | **yes** | — |
| `pool` | Pool | no | `default`: `total` |

`Pool` — enum: `food`, `supplemental`, `total`

`Provenance` — enum: `estimated_from_components`, `usda_measured`, `off_label`

`ResolveWarning`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `code` | ResolveWarningCode | **yes** | — |
| `entry_index` | integer | **yes** | `minimum`: 0 |
| `severity` | Severity | **yes** | — |
| `detail` | string | **yes** | `minLength`: 1 |

`ResolveWarningCode` — enum: `DUPLICATE_ENTRY`, `UNIT_MISMATCH_SUSPECTED`, `IMPLAUSIBLE_PORTION`, `CLAIMED_VS_COMPUTED_DELTA`, `LOW_CONFIDENCE_MATCH`

`ResolvedEntry`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `index` | integer | **yes** | `minimum`: 0 |
| `raw_text` | string | **yes** | — |
| `resolved_id` | string | **yes** | `minLength`: 1 |
| `name` | string | **yes** | `minLength`: 1 |
| `source` | FoodSource | **yes** | — |
| `provenance` | Provenance | **yes** | — |
| `grams` | number | **yes** | `minimum`: 0 |
| `fraction_applied` | number | **yes** | `maximum`: 1, `exclusiveMinimum`: 0 |
| `macros` | MacroTotals | **yes** | — |
| `micros` | object \| null | **yes** | — |
| `micro_coverage` | number | **yes** | `minimum`: 0, `maximum`: 1 |
| `confidence` | number | **yes** | `minimum`: 0, `maximum`: 1 |
| `components_used` | array[$ref][ComponentUsed] | **yes** | — |

`Severity` — enum: `info`, `low`, `medium`, `high`

`ToolErrorItem`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `source` | string | **yes** | — |
| `code` | string | **yes** | — |
| `message` | string | **yes** | — |
| `retryable` | boolean | **yes** | — |

`UnresolvedEntry`

| Field | Type | Required | Constraints / default |
|---|---|---|---|
| `index` | integer | **yes** | `minimum`: 0 |
| `raw_text` | string | **yes** | — |
| `reason` | UnresolvedReason | **yes** | — |
| `candidates` | array[$ref][Candidate] | **yes** | — |

`UnresolvedReason` — enum: `NO_MATCH`, `BELOW_MIN_CONFIDENCE`, `AMBIGUOUS_MULTI_MATCH`, `PORTION_UNKNOWN`

### Error conditions

**Failures** — the call raises, and nothing partial comes back:

- `CATALOG_VERSION_MISMATCH` — a stored confirmed alias points at an item id that is no
  longer in the installed catalog. Not an argument: the tool accepts no catalog version.
- `PERSIST_WITHOUT_DATE` — `persist: true` with no `ledger_date`.
- `LEDGER_WRITE_FAILED` — the ledger is not writable.

**Partial degradation** — success, `degraded: true`, non-empty `errors[]`:

- `COMPONENT_MISSING` — a USDA row does not report every macronutrient for a dish
  component. The affected values are left out rather than counted as zero, and `coverage`
  drops to say so. This is the local carrier of the degradation class, so it survives even
  if the live-network work is dropped.
- `SOURCE_UNAVAILABLE` — `off_live` was requested and this build has no Open Food Facts
  client, so it contributed nothing. `retryable: true`; the entries that reached it fall
  through to the remaining sources or stay unresolved rather than being guessed.

**Empty success** — success with explicit markers, one entry at a time:

- `NO_MATCH`, `BELOW_MIN_CONFIDENCE`, `AMBIGUOUS_MULTI_MATCH` — the entry lands in
  `unresolved[]` with ranked candidates and a reason.
- `PORTION_UNKNOWN` — the food is identified; the unit is not. USDA's own household
  measures put one cup between 28 g and 339 g depending on the food, so guessing would be
  worse than saying so. A property of one entry, never of the call.

Schema violations — `fraction > 1`, a 41st entry, an unknown field — are rejected by the
validator before any tool logic runs.

### Side effects

**Two, both bounded, plus one network path.**

1. With a non-empty `confirmations[]`, alias rows are inserted into `ledger.sqlite`. This is
   how the tool learns a phrasing: a miss with candidates, a confirmation, and the next run
   resolves at confidence 1.0 without asking. Reversible with `make reset-state`, which
   matters more than it sounds — once a phrase has been confirmed, the branch that was
   supposed to offer candidates and wait resolves silently at confidence 1.0 instead.
2. With `persist: true`, the day's entries are written to the ledger.

Network: **none in this build.** `off_live` is a declared source with no client behind it,
so requesting it degrades with `SOURCE_UNAVAILABLE` rather than reaching for a socket. Every
dataset this tool reads is committed.

The alias store ships **empty**. A store pre-loaded with the demo days' phrasings would be a
cleaner example of the forbidden hard-coded-answers pattern than the catalog itself.

### Example

Verified against the committed data. `tests/test_tool_behaviour.py` asserts the macro
arithmetic and the provenance of this call; the coverage figure and the per-macro rounding
are reproduced by running it.

```json
→ {"entries": [{"raw_text": "рибні котлетки зі спагеті", "fraction": 0.5}],
   "sources": ["office_catalog"]}
```

```json
← {"entries": [{"index": 0, "resolved_id": "office:0142",
                "name": "Парові рибні котлетки зі спагеті",
                "source": "office_catalog",
                "provenance": "estimated_from_components",
                "grams": 110.5, "fraction_applied": 0.5,
                "macros": {"kcal": 202.0, "protein_g": 15.0, "fat_g": 3.5,
                           "carb_g": 27.3, "fiber_g": 1.5},
                "confidence": 0.99,
                "components_used": [{"usda_fdc_id": 173725, "grams": 60.0}, "…"]}],
   "warnings": [{"code": "CLAIMED_VS_COMPUTED_DELTA", "entry_index": 0,
                 "detail": "каталог заявляє 334 ккал на порцію, зі складу 404 (+21%); повернуті макро — обчислені"}],
   "degraded": true,
   "errors": [{"source": "usda_local", "code": "COMPONENT_MISSING", "retryable": false}],
   "coverage": 0.95, "persisted": false, "catalog_version": "2026-08-24"}
```

Trace of the 202: `office:0142` in `data/office_catalog.json` is 120 g pollock + 70 g pasta
+ 6 g butter + 25 g carrot, so `serving_g` is 221; at `fraction: 0.5` that is 110.5 g and
the same four `usda_fdc_id`s from `data/usda_sr_legacy/subset.json`. The macros are summed
from those rows — 404 kcal for the full serving, 202 for half. Nothing is read from a
stored total.

---

## Generation status

Prose rows still to write: **0** — none.

