"""Shared schema vocabulary for all four tools.

Every enum here is a domain concept that appears in more than one contract. Keeping
them in one module is what makes `basis` mean the same thing in an accumulator, in a
food contribution, and in a planner constraint — the whole `ul_scope` design collapses
if two tools disagree about what "total" means.

Nothing in this module reads files, touches the network, or knows about demo data.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base for every contract model.

    `extra="forbid"` is a contract decision, not a style choice: it is what makes an
    unknown field a schema violation caught by the validator before tool logic runs,
    which is the behaviour §5 promises for `fraction: 1.5` and the 41st entry.
    """

    model_config = ConfigDict(extra="forbid", use_enum_values=False)


# ─── vocabulary ──────────────────────────────────────────────────────────────


class Nutrient(str, Enum):
    """Nutrients the reference tables actually carry a row for."""

    MAGNESIUM = "magnesium"
    ZINC = "zinc"
    COPPER = "copper"
    CALCIUM = "calcium"
    IRON = "iron"
    SELENIUM = "selenium"
    POTASSIUM = "potassium"
    SODIUM = "sodium"
    VITAMIN_A = "vitamin_a"
    VITAMIN_C = "vitamin_c"
    VITAMIN_D = "vitamin_d"
    VITAMIN_E = "vitamin_e"
    VITAMIN_K = "vitamin_k"
    FOLATE = "folate"
    NIACIN = "niacin"
    VITAMIN_B6 = "vitamin_b6"
    VITAMIN_B12 = "vitamin_b12"
    EPA_DHA = "epa_dha"


class Basis(str, Enum):
    """The unit system an amount is accumulated in.

    This enum is the single most load-bearing thing in the project. For folate,
    vitamin A and niacin the UL is expressed in a *different* basis than the one a
    tracker naturally sums in, so an amount without a basis is meaningless and
    comparing two amounts of different bases produces confident false violations.
    """

    # folate
    FOLIC_ACID = "folic_acid"          # the basis the 1000 mcg UL is written in
    FOOD_FOLATE = "food_folate"
    DFE = "dfe"                        # derived; never compared to the UL
    # vitamin A
    PREFORMED_RETINOL = "preformed_retinol"  # the basis the 3000 mcg UL is written in
    CAROTENOID = "carotenoid"
    RAE = "rae"                        # derived; never compared to the UL
    # niacin
    NIACIN = "niacin"                  # the basis the 35 mg UL is written in
    NE = "ne"                          # derived; never compared to the UL
    # everything else: the nutrient is its own unit system, and no redirect applies
    AS_NUTRIENT = "as_nutrient"


class Pool(str, Enum):
    """Which *pool* of intake an amount belongs to — orthogonal to `Basis`.

    Keeping these apart matters, and conflating them produces a wrong answer on the single
    most important row of the demo. `Basis` says which unit system a number is expressed in
    (folic acid vs DFE); `Pool` says which intakes were summed into it (supplements only vs
    food plus supplements). Magnesium's limit is written in plain elemental magnesium — so
    its basis is ordinary — while its scope restricts comparison to the supplemental pool.
    A single enum holding both cannot express that, and silently skips the comparison.
    """

    FOOD = "food"
    SUPPLEMENTAL = "supplemental"
    TOTAL = "total"


class UlScope(str, Enum):
    """Which intake a published upper limit is meant to apply to.

    `PHARMACOLOGICAL_ONLY` is not a synonym for "from supplements": the magnesium
    footnote says "intake from a pharmacological agent only", and food magnesium alone
    approaches 350 mg, so scoring whole-diet magnesium against it flags a healthy diet.
    """

    TOTAL = "TOTAL"
    SUPPLEMENT_AND_FORTIFIED = "SUPPLEMENT_AND_FORTIFIED"
    PHARMACOLOGICAL_ONLY = "PHARMACOLOGICAL_ONLY"


class EvidenceTier(int, Enum):
    """How far the evidence for an interaction rule actually reaches."""

    CLINICAL = 1        # clinical outcome; act on it
    ABSORPTION_LARGE = 2  # single-meal absorption, large effect; timing advice
    INFORMATIONAL = 3   # single-meal absorption; no status claim


class Endpoint(str, Enum):
    """What the primary study for a rule actually measured."""

    SINGLE_MEAL_ABSORPTION = "single_meal_absorption"
    SERUM_STATUS = "serum_status"
    CLINICAL_OUTCOME = "clinical_outcome"


class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class MassUnit(str, Enum):
    """Units a nutrient amount can be expressed in."""

    G = "g"
    MG = "mg"
    MCG = "mcg"
    IU = "iu"


class DoseUnit(str, Enum):
    """Units a supplement dose can be expressed in, including dosage forms."""

    G = "g"
    MG = "mg"
    MCG = "mcg"
    IU = "iu"
    ML = "ml"
    CAPSULE = "capsule"
    TABLET = "tablet"


class Sex(str, Enum):
    MALE = "male"
    FEMALE = "female"


class LifeStage(str, Enum):
    NONE = "none"
    PREGNANT = "pregnant"
    LACTATING = "lactating"


# ─── shared value objects ────────────────────────────────────────────────────


class NutrientAmount(StrictModel):
    """An amount that knows both which unit system it uses and which intakes it sums.

    A bare number here would silently reintroduce the folate/retinol/niacin error the whole
    design exists to avoid, which is why `basis` is required and not defaulted. `pool`
    defaults to `total` because that is what the reference tables assume unless a footnote
    says otherwise.
    """

    amount: Annotated[float, Field(ge=0, description="Amount in `unit`.")]
    unit: Annotated[MassUnit, Field(description="Unit `amount` is expressed in.")]
    basis: Annotated[
        Basis,
        Field(description="Unit system this amount is expressed in. Required: an amount without a basis cannot be compared to a limit."),
    ]
    pool: Annotated[
        Pool,
        Field(description="Which intakes were summed into this amount. A PHARMACOLOGICAL_ONLY or SUPPLEMENT_AND_FORTIFIED limit may only be compared against the supplemental pool."),
    ] = Pool.TOTAL


class ToolErrorItem(StrictModel):
    """One non-fatal problem, reported alongside a successful result.

    Used for the partial-degradation class: the call succeeded, `degraded` is true, and
    this list says which source failed and whether retrying could help.
    """

    source: Annotated[str, Field(description="Which data source produced the failure.")]
    code: Annotated[str, Field(description="Stable machine-readable code.")]
    message: Annotated[str, Field(description="Human-readable detail.")]
    retryable: Annotated[bool, Field(description="Whether an identical retry could succeed.")]


__all__ = [
    "Basis",
    "DoseUnit",
    "Endpoint",
    "EvidenceTier",
    "LifeStage",
    "MassUnit",
    "Nutrient",
    "NutrientAmount",
    "Pool",
    "Severity",
    "Sex",
    "StrictModel",
    "ToolErrorItem",
    "UlScope",
]
