"""Схеми `check_supplement_stack` — §5.3.

Тут живе найважчий контракт проєкту, і важкий він з однієї причини: одиниця, у якій
виражений UL, майже ніколи не є одиницею, у якій трекер сумує. Тому в цьому модулі
немає жодної «просто кількості»: кожна кількість несе `basis`, кожне порушення несе
область дії ліміту, дослівну зноску й застереження про виключення, а відмова оцінити
правило (`scope_blocked`) є повноправним успішним результатом, а не помилкою.

Жодного слова про відсутність шкоди тут немає навмисно: UL — популяційна референсна
величина з власним застереженням, тому вихід — попередження з провенансом і дослівною
зноскою, ніколи не заборона.

Модуль нічого не читає: ні файлів, ні мережі, ні vault.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import Field, model_validator

from server.schemas.common import (
    Basis,
    Pool,
    DoseUnit,
    Endpoint,
    EvidenceTier,
    LifeStage,
    MassUnit,
    Nutrient,
    Severity,
    Sex,
    StrictModel,
    UlScope,
)

# Дослівний «Model-facing description» із §5.3 — його читає модель і з нього
# генерується рядок у docs/tools.md, тому переписувати своїми словами не можна.
MODEL_FACING_DESCRIPTION = (
    "Evaluates a day or window of supplement products against NASEM upper intake levels and "
    "interaction rules. Decomposes products into nutrients via label composition, converts IU, mcg, "
    "DFE, RAE and NE into the basis each limit is actually expressed in, and refuses to evaluate a "
    "total-intake limit when the food contribution is missing rather than comparing mismatched "
    "totals. Returns violations with severity, evidence tier, measured endpoint and a citable "
    "reference id. Use after food resolution and before planning intake. Do not use for "
    "macronutrients, and do not treat its output as clinical guidance: upper intake levels are "
    "population reference values."
)

TIME_HHMM_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


# ─── локальні enum'и ─────────────────────────────────────────────────────────


class NutrientForm(str, Enum):
    """Хіральна форма нутрієнта, бо для вітаміну E вона змінює саму конверсію.

    1 МО натурального (RRR-/d-) = 0.67 мг, синтетичного (all-rac-/dl-) = 0.45 мг —
    це не одна конверсія з похибкою, а два різні коефіцієнти, тому без форми
    перерахунок МО для вітаміну E віддає `UNIT_UNCONVERTIBLE`.
    """

    NATURAL = "natural"
    SYNTHETIC = "synthetic"


class ViolationCode(str, Enum):
    """Шість кодів §5.3 — enum, а не рядок, щоб код порушення не можна було вигадати.

    Три з них (`ABSORPTION_CONFLICT`, `ABSORPTION_SYNERGY`, `FAT_SOLUBLE_NO_FAT`)
    тримаються на абсорбції за один прийом, тому кожне порушення обов'язково несе
    `evidence_tier` і `endpoint`: інакше підказка про таймінг читалася б як клінічний
    висновок.
    """

    UL_EXCEEDED = "UL_EXCEEDED"
    NUTRIENT_OVERLAP = "NUTRIENT_OVERLAP"
    ABSORPTION_CONFLICT = "ABSORPTION_CONFLICT"
    ABSORPTION_SYNERGY = "ABSORPTION_SYNERGY"
    FAT_SOLUBLE_NO_FAT = "FAT_SOLUBLE_NO_FAT"
    TIMING_CONFLICT = "TIMING_CONFLICT"


class ScopeBlockedReason(str, Enum):
    """Чому саме правило не оцінювалося — двох причин достатньо, і вони різні.

    Перша — внеску їжі немає взагалі; друга — внесок є, але не в тому базисі, у якому
    написаний ліміт (RAE замість преформованого ретинолу), і тоді підстановка була б
    тихою заміною одиниці.
    """

    TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION = "TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION"
    BASIS_UNAVAILABLE_IN_FOOD_CONTRIBUTION = "BASIS_UNAVAILABLE_IN_FOOD_CONTRIBUTION"


# ─── вхід ────────────────────────────────────────────────────────────────────


class AdHocNutrient(StrictModel):
    """Склад продукту, якого немає в каталозі, оголошений прямо у виклику.

    Існує, щоб «щось із полиці» не змушувало ні дописувати каталог, ні тихо
    пропускати прийнятий нутрієнт: агент читає етикетку з нотатки Obsidian і передає
    склад типізованим аргументом.
    """

    nutrient: Annotated[Nutrient, Field(description="Which nutrient this product delivers.")]
    amount: Annotated[
        float,
        Field(
            gt=0,
            description="Nutrient content of ONE dispensing unit named by the item's `unit` (per capsule, per tablet, per ml, or per 1 g/mg/mcg for a bulk powder). Total intake is `dose` x this amount.",
        ),
    ]
    unit: Annotated[
        MassUnit,
        Field(description="Unit `amount` is expressed in. Dosage forms are not allowed here: a capsule cannot be the unit of its own content."),
    ]
    form: Annotated[
        NutrientForm | None,
        Field(
            default=None,
            description="Natural (RRR-/d-) or synthetic (all-rac-/dl-). Required for vitamin E declared in IU, where 1 IU is 0.67 mg natural but 0.45 mg synthetic; omitting it there yields UNIT_UNCONVERTIBLE instead of a guess.",
        ),
    ] = None


class IntakeItem(StrictModel):
    """Один прийом: скільки форм випуску прийнято, коли, і чий склад застосовувати.

    `dose` + `unit` — це кількість прийнятих форм випуску (1 капсула, 400 мг порошку),
    а не кількість нутрієнта; склад однієї форми приходить або з каталогу за
    `product_id`, або з `ad_hoc`. Рівно одне з двох — інакше було б два різні склади
    на один прийом.
    """

    product_id: Annotated[
        str | None,
        Field(
            default=None,
            min_length=1,
            description="Product id from the supplements catalog, e.g. 'supp:d3_2000'. Mutually exclusive with `ad_hoc`: give exactly one.",
        ),
    ] = None
    ad_hoc: Annotated[
        AdHocNutrient | None,
        Field(
            default=None,
            description="Label composition for a product that is not in the catalog. Mutually exclusive with `product_id`: give exactly one.",
        ),
    ] = None
    dose: Annotated[
        float,
        Field(gt=0, description="How many `unit` were taken. Not the nutrient amount: for 'supp:d3_2000' at 1 capsule this is 1, not 2000."),
    ]
    unit: Annotated[
        DoseUnit,
        Field(description="What `dose` counts: a dosage form (capsule, tablet, ml) or a mass of the product itself (g, mg, mcg, iu)."),
    ]
    time_hhmm: Annotated[
        str | None,
        Field(
            default=None,
            pattern=TIME_HHMM_PATTERN,
            description="Local time of intake, 24h 'HH:MM'. Omit if unknown; timing and fat-solubility rules are then skipped for this item rather than assumed.",
        ),
    ] = None
    with_fat: Annotated[
        bool,
        Field(default=False, description="Whether the item was taken with a fat-containing meal. Only affects A/D/E/K absorption advice, never a status claim."),
    ] = False

    @model_validator(mode="after")
    def _exactly_one_composition_source(self) -> IntakeItem:
        """XOR закріплений тут, а не в прозі: два склади на один прийом — це подвійний облік."""
        if (self.product_id is None) == (self.ad_hoc is None):
            raise ValueError(
                "give exactly one of `product_id` or `ad_hoc`: "
                "a catalog id and an ad-hoc composition would decompose the same dose twice"
            )
        return self


class SupplementProfile(StrictModel):
    """Профіль у мінімальному обсязі, від якого залежить сам ліміт.

    UL пишуться на вікову групу, статтю й життєвий етап (магній — 350 мг з 9 років,
    фолієва кислота у вагітних інша), тому без цих полів правило не оцінюється, а не
    оцінюється за середнім дорослим.
    """

    age_years: Annotated[int, Field(ge=1, le=100, description="Age in years; UL rows are age-banded, so this selects the row.")]
    sex: Annotated[Sex, Field(description="Biological sex; some UL rows differ by sex.")]
    life_stage: Annotated[
        LifeStage,
        Field(default=LifeStage.NONE, description="Pregnancy or lactation selects a different UL row where one exists."),
    ] = LifeStage.NONE


# ─── вихід ───────────────────────────────────────────────────────────────────


class Accumulator(StrictModel):
    """Один незалежний акумулятор — серце туліса, а не проміжна змінна у виводі.

    Фолат, вітамін A і ніацин мають по два-три акумулятори (`folic_acid`/`food_folate`/
    похідний `dfe`; `preformed_retinol`/`carotenoid`/похідний `rae`; `niacin`/`ne`), і з
    UL порівнюється лише той, у чиєму базисі ліміт написаний. Похідні існують для
    читача, а не для порівняння.
    """

    nutrient: Annotated[Nutrient, Field(description="Nutrient accumulated.")]
    basis: Annotated[
        Basis,
        Field(description="Unit system this total is accumulated in. Derived bases (dfe, rae, ne) are reported but never compared to a UL."),
    ]
    pool: Annotated[
        Pool,
        Field(description="Which intakes were summed. A PHARMACOLOGICAL_ONLY or SUPPLEMENT_AND_FORTIFIED limit may only be compared against the supplemental pool; a TOTAL limit needs the total pool, which is why it blocks without a food contribution."),
    ]
    amount: Annotated[float, Field(ge=0, description="Total over the window in `unit`.")]
    unit: Annotated[MassUnit, Field(description="Unit `amount` is expressed in.")]


class Violation(StrictModel):
    """Порушення правила — попередження з провенансом, ніколи не заборона.

    UL має власне застереження (не застосовується до людей під медичним наглядом), тому
    `exclusion_clause` і `footnote_verbatim` їдуть разом із числом: на питання «звідки
    350» відповідь мусить бути у самій відповіді, а не в голові автора.
    """

    code: Annotated[ViolationCode, Field(description="Which rule fired.")]
    severity: Annotated[Severity, Field(description="How strongly to act; 'info' means report without advice.")]
    nutrient: Annotated[
        Nutrient,
        Field(description="Nutrient the rule is about. For pair rules (zinc/copper, calcium/iron) this is the affected nutrient and `detail` names the other side."),
    ]
    basis: Annotated[
        Basis | None,
        Field(default=None, description="Basis `observed` and `limit` are both expressed in. Required for UL_EXCEEDED; absent for rules that compare no numbers."),
    ] = None
    observed: Annotated[float | None, Field(default=None, ge=0, description="Observed total in `unit`, in `basis`.")] = None
    limit: Annotated[float | None, Field(default=None, ge=0, description="Published limit in `unit`, in `basis`.")] = None
    unit: Annotated[MassUnit | None, Field(default=None, description="Unit both `observed` and `limit` are expressed in.")] = None
    ul_scope: Annotated[
        UlScope | None,
        Field(default=None, description="Which intake the limit applies to. PHARMACOLOGICAL_ONLY is not a synonym for 'from supplements': magnesium from food alone approaches 350 mg."),
    ] = None
    evidence_tier: Annotated[
        EvidenceTier,
        Field(description="How far the evidence reaches: 1 clinical outcome, 2 large single-meal absorption effect, 3 informational only."),
    ]
    endpoint: Annotated[
        Endpoint,
        Field(description="What the primary study actually measured. A single-meal absorption endpoint does not support a blood-status claim."),
    ]
    reference_id: Annotated[
        str | None,
        Field(default=None, min_length=1, description="Citable id of the reference row, e.g. 'nasem_1997:mg_ul_9plus'. Required for UL_EXCEEDED."),
    ] = None
    footnote_verbatim: Annotated[
        str | None,
        Field(default=None, description="The reference footnote copied verbatim, not paraphrased. Required for UL_EXCEEDED."),
    ] = None
    exclusion_clause: Annotated[
        str | None,
        Field(default=None, description="Verbatim clause stating whom the limit does not apply to. Required for UL_EXCEEDED: the limit is a population reference value."),
    ] = None
    window_days: Annotated[
        int | None,
        Field(default=None, ge=1, le=30, description="Number of days `observed` was accumulated over, so a fat-soluble total is readable."),
    ] = None
    detail: Annotated[
        str | None,
        Field(default=None, description="Human-readable specifics: the other side of a pair rule, the timing, or what the endpoint does and does not support."),
    ] = None

    @model_validator(mode="after")
    def _ul_violation_carries_its_provenance(self) -> Violation:
        """UL_EXCEEDED без зноски й id — це число без походження, тобто нічим не краще за вигадку.

        Набір обов'язкових полів — рівно той, який несе рядок UL_EXCEEDED у прикладі §5.3.
        `window_days` до нього не входить: у прикладі його немає, і вимагати його тут
        означало б відкинути власний канонічний приклад специфікації.
        """
        if self.code is not ViolationCode.UL_EXCEEDED:
            return self
        missing = [
            name
            for name in (
                "basis",
                "observed",
                "limit",
                "unit",
                "ul_scope",
                "reference_id",
                "footnote_verbatim",
                "exclusion_clause",
            )
            if getattr(self, name) is None
        ]
        if missing:
            raise ValueError(f"UL_EXCEEDED must carry its provenance; missing: {', '.join(missing)}")
        return self


class WithinLimit(StrictModel):
    """Нутрієнт, оцінений і не перевищений — з чесним запасом, а не просто відсутністю в `violations`.

    Це єдиний вихід, з якого агент виводить стелі для планувальника
    (`limit - observed`), тому рядок існує явно: «немає в порушеннях» і «оцінено й
    вписується» — різні твердження.
    """

    nutrient: Annotated[Nutrient, Field(description="Nutrient that was evaluated against a limit.")]
    basis: Annotated[
        Basis,
        Field(description="Accumulator both `observed` and `limit` are expressed in — folic acid rather than DFE, preformed retinol rather than RAE. Present for the same reason it is on a violation: the caller derives a planner ceiling from `limit - observed`, and a headroom carried in the wrong basis is a ceiling against the wrong number."),
    ]
    observed: Annotated[float, Field(ge=0, description="Observed total in `unit`, in `basis`.")]
    limit: Annotated[float, Field(gt=0, description="Published limit for this profile, in `unit`, in `basis`.")]
    unit: Annotated[
        MassUnit,
        Field(description="Unit both `observed` and `limit` are expressed in. Folate and selenium limits are published in micrograms and zinc's in milligrams, so a caller that assumed one unit for all of them would be wrong by a factor of a thousand on two nutrients out of three."),
    ]
    headroom_pct: Annotated[
        float,
        Field(ge=0, description="Percent of the limit still unused: 100 x (limit - observed) / limit. Never negative here; a negative headroom is a violation, not a within-limits row."),
    ]


class ScopeBlocked(StrictModel):
    """Правило, яке tool відмовився оцінювати — успіх із причиною, а не тиха відсутність.

    Порівняти добавкові 50 мкг вітаміну D зі стелею 100 мкг, написаною для повного
    раціону, означало б віддати завідомо неправильний запас; структура каже, чого
    саме бракує, щоб агент міг це полагодити одним повторним викликом.
    """

    nutrient: Annotated[Nutrient, Field(description="Nutrient whose rule was not evaluated.")]
    ul_scope: Annotated[
        UlScope | None,
        Field(default=None, description="Scope of the limit that could not be applied; this is why supplement-only totals are not comparable to it."),
    ] = None
    reason: Annotated[ScopeBlockedReason, Field(description="Which precondition is missing.")]
    detail: Annotated[
        str,
        Field(min_length=1, description="What exactly is missing and what would unblock it, e.g. which nutrient and basis to pass in `food_micronutrients`."),
    ]


class ProductAdherence(StrictModel):
    """Регулярність по одному продукту — побічний, але безкоштовний вихід вікна."""

    product_id: Annotated[str, Field(min_length=1, description="Catalog product id.")]
    days_taken: Annotated[int, Field(ge=0, description="Days in the window the product appears in the ledger.")]
    days_expected: Annotated[int, Field(ge=1, description="Days in the window it was expected on.")]
    pct: Annotated[float, Field(ge=0, le=100, description="days_taken as a percent of days_expected, 0-100.")]


class Adherence(StrictModel):
    """Статистика регулярності за вікном; існує лише коли вікно ширше за день."""

    window_days: Annotated[int, Field(ge=2, le=30, description="Window the statistic was computed over. Below 2 days there is nothing to be regular about, and the whole block is null.")]
    per_product: Annotated[list[ProductAdherence], Field(description="One row per product seen in the window.")]


class SupplementStackResult(StrictModel):
    """Коренева відповідь: чотири різні результати можуть співіснувати в одному виклику.

    Порушення, нутрієнт без референсу, правило, яке відмовилися оцінювати, і нутрієнт
    у межах — це не чотири стани туліса, а чотири рядки одного результату, тому всі
    списки завжди присутні й порожній список є змістовною відповіддю.
    """

    accumulators: Annotated[
        list[Accumulator],
        Field(description="Independent per-basis totals. Folate, vitamin A and niacin appear more than once here on purpose."),
    ]
    violations: Annotated[
        list[Violation],
        Field(description="Rules that fired. Warnings with provenance, never a block: upper intake levels are population reference values."),
    ]
    within_limits: Annotated[
        list[WithinLimit],
        Field(description="Nutrients evaluated against a limit and found below it, with remaining headroom."),
    ]
    no_reference: Annotated[
        list[Nutrient],
        Field(description="Nutrients with no published upper limit at all (EPA/DHA has none in the DRI). Not a violation and not an error."),
    ]
    scope_blocked: Annotated[
        list[ScopeBlocked],
        Field(description="Limits deliberately not evaluated because the food contribution needed by their scope is missing or in the wrong basis."),
    ]
    unmatched_products: Annotated[
        list[str],
        Field(description="Product ids from `intake` that are not in the catalog; their nutrients are absent from every total above."),
    ]
    adherence: Annotated[
        Adherence | None,
        Field(description="Regularity over the window, or null when window_days is 1 - an explicit empty success, not a missing field."),
    ]
    micro_coverage: Annotated[
        float,
        Field(ge=0, le=1, description="Share of the intake whose nutrient composition was actually resolved. Every unmatched product, blocked scope and missing reference lowers it."),
    ]
    reference_version: Annotated[
        str,
        Field(min_length=1, description="Version of the reference tables the limits came from, e.g. 'nasem-appJ-2019'."),
    ]


__all__ = [
    "MODEL_FACING_DESCRIPTION",
    "TIME_HHMM_PATTERN",
    "Accumulator",
    "AdHocNutrient",
    "Adherence",
    "IntakeItem",
    "NutrientForm",
    "ProductAdherence",
    "ScopeBlocked",
    "ScopeBlockedReason",
    "SupplementProfile",
    "SupplementStackResult",
    "Violation",
    "ViolationCode",
    "WithinLimit",
]
