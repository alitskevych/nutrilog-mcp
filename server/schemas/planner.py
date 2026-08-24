"""Контракт `plan_gap_closing_intake` — §5.4.

Туліс шукає комбінацію доступних продуктів, яка закриває залишок бюджету за кількома
цілями одночасно, або доводить, що розв'язку немає, і називає зв'язуючий констрейнт.

Дві речі, які тут закріплені схемою, а не сподіванням на реалізацію:

1. **`feasible: false` — це успіх.** Різниця між «я порахував і розв'язку немає» та
   «я впав» мусить бути видима у виході, тому непорожній `infeasibility` — нормальна
   відповідь, а не помилка. Помилки виклику живуть у `PlannerErrorCode` і йдуть як
   MCP tool error, ніколи як поле результату.
2. **Кожен код констрейнта обчислюваний із входу.** `AVOID_IN_SLOT` неможливо
   перевірити без `candidates[].slot_hhmm`, а `DO_NOT_INCREASE_NUTRIENT` — без
   `candidates[].micros_per_100g` і `gap.nutrient_ceilings[]`. Тому ці поля є у схемі:
   інакше енум оголошує перевірку, якої фізично не можна зробити.

Чиста функція від входу: кандидати й констрейнти передає агент, туліс не читає ні
даних, ні мережі.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import Field, model_validator

from server.schemas.common import (
    Basis,
    MassUnit,
    Nutrient,
    NutrientAmount,
    Severity,
    StrictModel,
)

# Дослівний англійський текст «Model-facing description» із §5.4. Іде в MCP
# (`description` туліса) і в згенеровану контрактну документацію — розходження з §5
# читається як «descriptions contradict behavior», тому текст не переписується
# своїми словами й не редагується без правки самої §5.
MODEL_FACING_DESCRIPTION = (
    "Searches for combinations of available foods that close a remaining energy and "
    "protein gap within tolerance while satisfying typed constraints, including "
    "supplement timing and absorption constraints produced by check_supplement_stack. "
    "Returns ranked options, or an infeasible result naming the binding constraint and "
    "the relaxations that would admit a solution, where any exist. This is constraint "
    "satisfaction over what is available, not a dietary recommendation. Use only when "
    "a nonzero remainder exists. Do not use to suggest foods in general, and never "
    "relax an upper-intake-level constraint."
)

# §5.3 виписує цей патерн для `time_hhmm` дослівно; §5.4 пише лише «HH:MM», але це той
# самий час доби у тому самому дні, тому й та сама межа.
HHMM_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


# ─── енуми кодів ─────────────────────────────────────────────────────────────


class FoodSource(str, Enum):
    """Звідки взято склад кандидата.

    Кандидати — це вже розв'язані позиції комори, тому набір джерел той самий, що в
    `resolve_food_entries`: провенанс мусить доїхати до плану, інакше не видно, чиїм
    числом порахована опція.
    """

    OFFICE_CATALOG = "office_catalog"
    USDA_LOCAL = "usda_local"
    OFF_LIVE = "off_live"


class ConstraintCode(str, Enum):
    """Типізовані констрейнти, які приймає планувальник.

    Констрейнти приходять об'єктами цього енуму, а не прокинутим виходом
    `check_supplement_stack`: чужий блоб на вході — це те, за що знімають бали за
    «schemas are explicit, constrained», і водночас те, що робить залежність
    tool→tool невидимою.
    """

    AVOID_IN_SLOT = "AVOID_IN_SLOT"
    REQUIRE_FAT_IN_SLOT = "REQUIRE_FAT_IN_SLOT"
    DO_NOT_INCREASE_NUTRIENT = "DO_NOT_INCREASE_NUTRIENT"
    EXCLUDE_ITEM = "EXCLUDE_ITEM"


class BindingConstraint(str, Enum):
    """Умова, яка фактично зробила задачу нерозв'язною.

    Виводиться з порушеної умови, а не з того, яка перевірка спрацювала першою —
    інакше зв'язуючий констрейнт описував би порядок коду, а не задачу.
    """

    PROTEIN_FLOOR_VS_KCAL_CEILING = "PROTEIN_FLOOR_VS_KCAL_CEILING"
    CANDIDATE_SET_TOO_THIN = "CANDIDATE_SET_TOO_THIN"
    # Порожній набір після виключень — це порахований результат, а не збій виклику:
    # порожній `candidates` відсікає валідатор, тому єдиний шлях лишитися без
    # кандидатів веде сюди. Саме тому `EMPTY_CANDIDATE_SET` немає серед помилок.
    EXCLUSIONS_TOO_BROAD = "EXCLUSIONS_TOO_BROAD"
    NUTRIENT_CEILING = "NUTRIENT_CEILING"


class SearchMethod(str, Enum):
    """Яким пошуком отримано відповідь — це те, що робить результат перевірним."""

    EXHAUSTIVE = "exhaustive"
    BRANCH_AND_BOUND = "branch_and_bound"


class PlannerErrorCode(str, Enum):
    """Коди рівня виклику: їдуть як MCP tool error, ніколи як поле результату.

    Тут немає `EMPTY_CANDIDATE_SET`: одна ситуація не може бути одночасно збоєм і
    порожнім успіхом, а «виключення прибрали всіх кандидатів» уже має відповідь у
    `BindingConstraint.EXCLUSIONS_TOO_BROAD`.
    """

    CONSTRAINT_NOT_EVALUABLE = "CONSTRAINT_NOT_EVALUABLE"
    CONTRADICTORY_CONSTRAINTS = "CONTRADICTORY_CONSTRAINTS"
    GAP_INVALID = "GAP_INVALID"


# ─── вхід ────────────────────────────────────────────────────────────────────


class NutrientCeiling(StrictModel):
    """Скільки нутрієнта план ще має право додати.

    Це жива залежність tool→tool: агент виводить `headroom_amount` із
    `within_limits[].limit − observed` попереднього туліса. Без цього рядка
    `DO_NOT_INCREASE_NUTRIENT` — декорація, бо «не збільшувати» без стелі не має
    числа, з яким порівнювати.
    """

    nutrient: Annotated[Nutrient, Field(description="Nutrient this ceiling applies to.")]
    basis: Annotated[
        Basis,
        Field(
            description=(
                "Basis the headroom is expressed in. Must be the basis the limit itself "
                "is written in, i.e. the same basis check_supplement_stack reported."
            )
        ),
    ]
    headroom_amount: Annotated[
        float,
        Field(
            ge=0,
            description=(
                "How much of the nutrient the plan may still add, in `unit`. Derived by "
                "the agent from within_limits[].limit minus observed. Zero means no room."
            ),
        ),
    ]
    unit: Annotated[MassUnit, Field(description="Unit `headroom_amount` is expressed in.")]


class Candidate(StrictModel):
    """Одна доступна позиція, з якої дозволено складати план.

    Кандидатів передає агент (комора з Obsidian, розв'язана першим тулісом) — сервер
    не має власного файлового джерела для них, і саме тому планувальник лишається
    чистою функцією від входу.
    """

    id: Annotated[str, Field(min_length=1, description="Stable id of the candidate item.")]
    name: Annotated[str, Field(min_length=1, description="Human-readable name, echoed back in options.")]
    source: Annotated[FoodSource, Field(description="Where this candidate's composition came from.")]

    kcal_per_100g: Annotated[float, Field(ge=0, description="Energy per 100 g.")]
    protein_g_per_100g: Annotated[float, Field(ge=0, description="Protein grams per 100 g.")]
    fat_g_per_100g: Annotated[
        float,
        Field(ge=0, description="Fat grams per 100 g. This is what makes REQUIRE_FAT_IN_SLOT evaluable."),
    ]
    carb_g_per_100g: Annotated[float, Field(ge=0, description="Carbohydrate grams per 100 g.")]
    fiber_g_per_100g: Annotated[float, Field(ge=0, description="Fiber grams per 100 g.")]

    min_g: Annotated[float, Field(gt=0, description="Smallest portion that may be taken of this item.")]
    max_g: Annotated[float, Field(gt=0, description="Largest portion that may be taken of this item.")]
    step_g: Annotated[
        float,
        Field(gt=0, description="Portion granularity; masses are discrete multiples of this step, not continuous."),
    ]

    slot_hhmm: Annotated[
        str | None,
        Field(
            default=None,
            pattern=HHMM_PATTERN,
            description=(
                "Local time of the slot this item would go into. Required for any "
                "*_IN_SLOT constraint to be evaluable; omit only when no slot "
                "constraint is in play."
            ),
        ),
    ]
    micros_per_100g: Annotated[
        dict[Nutrient, NutrientAmount] | None,
        Field(
            default=None,
            description=(
                "Micronutrients per 100 g of this candidate, each in the basis its limit "
                "is written in (carried over from resolve_food_entries micros[], same "
                "basis). Required for DO_NOT_INCREASE_NUTRIENT to be evaluable."
            ),
        ),
    ]


class Gap(StrictModel):
    """Залишок бюджету, який план мусить закрити.

    Багатоцільовий на рівні схеми: жадібний по калоріях набір порушує білковий поріг,
    тому ці три числа не зводяться до одного.
    """

    kcal_max: Annotated[int, Field(ge=0, le=2000, description="Upper bound on the energy the plan may add.")]
    protein_g_min: Annotated[float, Field(ge=0, description="Protein grams the plan must reach.")]
    fiber_g_min: Annotated[float, Field(default=0, ge=0, description="Fiber grams the plan must reach.")]
    nutrient_ceilings: Annotated[
        list[NutrientCeiling],
        Field(
            default_factory=list,
            description=(
                "Remaining headroom per nutrient, derived by the agent from "
                "check_supplement_stack within_limits[]. Required whenever any "
                "constraint has code DO_NOT_INCREASE_NUTRIENT: without a matching row "
                "that constraint is rejected with CONSTRAINT_NOT_EVALUABLE."
            ),
        ),
    ]


_QUALIFIER_FIELDS = ("nutrient", "basis", "slot_hhmm", "item_id")


def _required_qualifiers(code: ConstraintCode) -> frozenset[str]:
    """Які підполя обов'язкові для цього коду.

    Правило `_IN_SLOT` виведене із суфікса самого коду, дослівно як у §5.4 — щоб
    п'ятий слотовий код не додав тихо необчислюваного констрейнта.
    """
    if code is ConstraintCode.DO_NOT_INCREASE_NUTRIENT:
        return frozenset({"nutrient", "basis"})
    if code is ConstraintCode.EXCLUDE_ITEM:
        return frozenset({"item_id"})
    if code.value.endswith("_IN_SLOT"):
        return frozenset({"slot_hhmm"})
    return frozenset()


class ConstraintSpec(StrictModel):
    """Один типізований констрейнт, з умовно обов'язковими квантифікаторами.

    Підполя обов'язкові рівно для свого коду й заборонені для решти — інакше схема
    брехала б: `{code: EXCLUDE_ITEM}` без `item_id` виглядав би валідним, а туліс не
    мав би чого виключати.
    """

    code: Annotated[ConstraintCode, Field(description="Which typed constraint this is.")]
    nutrient: Annotated[
        Nutrient | None,
        Field(default=None, description="Nutrient not to increase. Required iff code = DO_NOT_INCREASE_NUTRIENT."),
    ]
    basis: Annotated[
        Basis | None,
        Field(
            default=None,
            description=(
                "Basis the ceiling is written in; must match the gap.nutrient_ceilings "
                "row. Required iff code = DO_NOT_INCREASE_NUTRIENT."
            ),
        ),
    ]
    slot_hhmm: Annotated[
        str | None,
        Field(
            default=None,
            pattern=HHMM_PATTERN,
            description="Slot the constraint applies to. Required iff code ends with _IN_SLOT.",
        ),
    ]
    item_id: Annotated[
        str | None,
        Field(
            default=None,
            min_length=1,
            description="Candidate id to exclude. Required iff code = EXCLUDE_ITEM.",
        ),
    ]
    severity: Annotated[
        Severity,
        Field(
            description=(
                "How hard this constraint is. Reported back in constraint_notes and in "
                "relaxation suggestions; an upper-intake-level constraint is never the "
                "one relaxed, whatever its severity."
            )
        ),
    ]

    @model_validator(mode="after")
    def _qualifiers_match_code(self) -> ConstraintSpec:
        """Умовна обов'язковість підполів — «iff» у два боки, не «at least»."""
        required = _required_qualifiers(self.code)
        present = {name for name in _QUALIFIER_FIELDS if getattr(self, name) is not None}
        if missing := sorted(required - present):
            raise ValueError(f"constraint {self.code.value} requires {', '.join(missing)}")
        if extra := sorted(present - required):
            raise ValueError(f"constraint {self.code.value} does not take {', '.join(extra)}")
        return self


class Tolerance(StrictModel):
    """Наскільки план дозволено перевищити енергетичну стелю.

    Дискретні кроки мас майже ніколи не дають точного попадання, тому без допуску
    задача штучно нерозв'язна.
    """

    kcal_over_pct: Annotated[
        float,
        Field(default=5, ge=0, le=20, description="Percent of gap.kcal_max the plan may exceed."),
    ]


# ─── вихід ───────────────────────────────────────────────────────────────────
#
# Одне правило на весь вихід: порожнеча виражається порожнім СПИСКОМ або явним
# `null`, ніколи порожнім рядком. Тому кожен рядок-ідентифікатор і кожен рядок-проза
# тут має `min_length=1` — інакше `constraint_notes: [""]` читався б як «нота є», а
# `explanation: ""` — як «причину названо».


class PlanItem(StrictModel):
    """Одна позиція опції з конкретною масою, кратною `step_g` свого кандидата."""

    id: Annotated[str, Field(min_length=1, description="Candidate id this portion is taken from.")]
    name: Annotated[str, Field(min_length=1, description="Candidate name, echoed for readability.")]
    grams: Annotated[float, Field(gt=0, description="Portion mass in grams; a multiple of the candidate's step_g.")]


class PlanTotals(StrictModel):
    """Сума опції — обчислена зі складу позицій, а не заявлена."""

    kcal: Annotated[float, Field(ge=0, description="Total energy of the option.")]
    protein_g: Annotated[float, Field(ge=0, description="Total protein grams.")]
    fat_g: Annotated[float, Field(ge=0, description="Total fat grams.")]
    carb_g: Annotated[float, Field(ge=0, description="Total carbohydrate grams.")]
    fiber_g: Annotated[float, Field(ge=0, description="Total fiber grams.")]


class Satisfies(StrictModel):
    """Який саме поріг закрито — по одному прапорцю на ціль.

    Один агрегований `ok` приховав би, що набір взяв калорії, але не добрав білка, —
    а це і є та гілка, на яку агент реагує різними шляхами.
    """

    kcal: Annotated[bool, Field(description="Total energy is within kcal_max plus tolerance.")]
    protein: Annotated[bool, Field(description="Total protein reaches protein_g_min.")]
    fiber: Annotated[bool, Field(description="Total fiber reaches fiber_g_min.")]


class PlanOption(StrictModel):
    """Одна пропозиція набору. Опції відсортовані найкращою першою."""

    items: Annotated[
        list[PlanItem],
        Field(min_length=1, description="Portions making up this option; at most max_items entries."),
    ]
    totals: Annotated[PlanTotals, Field(description="Macros summed over items.")]
    satisfies: Annotated[Satisfies, Field(description="Which of the three gap targets this option actually closes.")]
    constraint_notes: Annotated[
        list[Annotated[str, Field(min_length=1)]],
        Field(description="One note per constraint that shaped this option, naming the constraint it answers."),
    ]
    score: Annotated[
        float,
        Field(description="Ranking key; higher is better. Comparable within one call only, not across calls."),
    ]


class SlackNeeded(StrictModel):
    """Наскільки треба посунути межі, щоб розв'язок з'явився — по кожній цілі окремо."""

    kcal: Annotated[float, Field(ge=0, description="Extra kcal of headroom that would admit a solution.")]
    protein_g: Annotated[float, Field(ge=0, description="Protein grams that would have to be given up.")]


class RelaxationSuggestion(StrictModel):
    """Мінімальна зміна одного входу, яка робить задачу розв'язною.

    `constraint` — це шлях поля входу (наприклад `fiber_g_min`), тому агент бачить,
    що саме змінювати. UL-констрейнт тут не з'являється ніколи.
    """

    constraint: Annotated[
        str,
        Field(min_length=1, description="Input field or constraint code that would have to give."),
    ]
    minimal_change: Annotated[
        str,
        Field(min_length=1, description="Smallest change to it that admits a solution, e.g. '11 -> 6 g'."),
    ]


class Infeasibility(StrictModel):
    """Пояснення, чому розв'язку немає. Присутність цього блоку — успіх, не помилка.

    Порожньо (`null`) лише тоді, коли `feasible: true`.
    """

    binding_constraint: Annotated[
        BindingConstraint,
        Field(description="The condition that actually blocked every combination, derived from what was violated."),
    ]
    explanation: Annotated[
        str,
        Field(min_length=1, description="Why no combination fits, in numbers the reader can check."),
    ]
    slack_needed: Annotated[SlackNeeded, Field(description="How far each target is from admitting a solution.")]
    relaxation_suggestions: Annotated[
        list[RelaxationSuggestion],
        Field(description="Minimal relaxations, never including an upper-intake-level constraint."),
    ]


class SearchStats(StrictModel):
    """Скільки роботи насправді зроблено — це те, що відрізняє пошук від фільтра."""

    candidates_considered: Annotated[int, Field(ge=0, description="Candidates left after exclusions and constraints.")]
    combinations_evaluated: Annotated[int, Field(ge=0, description="Combinations actually scored.")]
    method: Annotated[SearchMethod, Field(description="Search strategy used.")]


class GapClosingPlanResult(StrictModel):
    """Корінь результату §5.4.

    `feasible: false` з названим зв'язуючим констрейнтом — один із трьох класів
    результату («порожній успіх»), а не збій: збій ішов би як MCP tool error з кодом
    із `PlannerErrorCode`.
    """

    feasible: Annotated[bool, Field(description="Whether at least one combination satisfies the gap and constraints.")]
    options: Annotated[
        list[PlanOption],
        Field(description="Ranked options, best first; empty exactly when feasible is false."),
    ]
    infeasibility: Annotated[
        Infeasibility | None,
        Field(description="Why nothing fits, present exactly when feasible is false. Null on a feasible result."),
    ]
    search: Annotated[SearchStats, Field(description="What the search actually did, for auditing the result.")]


__all__ = [
    "HHMM_PATTERN",
    "MODEL_FACING_DESCRIPTION",
    "BindingConstraint",
    "Candidate",
    "ConstraintCode",
    "ConstraintSpec",
    "FoodSource",
    "Gap",
    "GapClosingPlanResult",
    "Infeasibility",
    "NutrientCeiling",
    "PlanItem",
    "PlanOption",
    "PlanTotals",
    "PlannerErrorCode",
    "RelaxationSuggestion",
    "Satisfies",
    "SearchMethod",
    "SearchStats",
    "SlackNeeded",
    "Tolerance",
]
