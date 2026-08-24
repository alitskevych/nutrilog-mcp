"""Контракт туліса `resolve_food_entries` (§5.1) — вхідні й вихідні моделі.

Цей модуль існує, щоб рядок харчового журналу перестав бути текстом ще ДО того, як
його побачить будь-яка логіка: межі (`1..40`, `fraction` у `(0,1]`) відсікаються
валідатором, а не гілкою в тілі туліса, і саме тому «41-й запис» і `fraction: 1.5` —
це порушення схеми, а не помилка виконання.

Нічого тут не читає файлів, не знає про мережу й не згадує демо-дані.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import Field

from server.schemas.common import (
    Nutrient,
    NutrientAmount,
    Severity,
    StrictModel,
    ToolErrorItem,
)

# Дослівний англійський текст «Model-facing description» із §5.1. Його читає модель,
# і той самий рядок генерується в docs/tools.md — розходження з §5 коштує критерій 2.
MODEL_FACING_DESCRIPTION: str = (
    "Resolves free-text food log lines into normalized entries with computed "
    "macronutrients. Tries an office-catering catalog of composed dishes first, then a "
    "local USDA subset, then the Open Food Facts API for barcoded packaged products; "
    "unmatched lines come back with ranked candidates rather than a guess. Macros are "
    "always computed from component grams, never read from a stored total. Use when a "
    "food log needs to become structured data, or to re-resolve after correcting a "
    "portion, unit or exclusion. Do not use for supplements, and do not use to look up "
    "a single food's nutrition as a reference question."
)

# Формат часу доби. §5.1 пише лише «HH:MM»; беремо той самий строгий патерн, що §5.3
# виписує дослівно, щоб «25:00» не проходило в одному тулісі й падало в іншому.
HHMM_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
ISO_DATE_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"


# ─── словник туліса ──────────────────────────────────────────────────────────


class FoodSource(str, Enum):
    """Три джерела розв'язання — і водночас їхній пріоритет.

    Порядок значень тут не косметика: точність над повнотою. Кураторський каталог має
    канонічну вагу порції й перевірений склад, тому виграє завжди; жива мережа — остання.
    """

    OFFICE_CATALOG = "office_catalog"
    USDA_LOCAL = "usda_local"
    OFF_LIVE = "off_live"


# Кортеж, а не список: це спільна константа словника, і мутабельний дефолт, який
# бачать усі виклики, — не те, чим має бути «default all three» із §5.1.
DEFAULT_SOURCES: tuple[FoodSource, ...] = (
    FoodSource.OFFICE_CATALOG,
    FoodSource.USDA_LOCAL,
    FoodSource.OFF_LIVE,
)


class ComponentRole(str, Enum):
    """Роль компонента у складеній страві — одиниця виключення.

    Існує, щоб цикл виправлення був викликом того самого туліса з іншим аргументом
    («без соусу»), а не переписаною нотаткою журналу.
    """

    PROTEIN = "protein"
    CARB = "carb"
    FAT = "fat"
    VEG = "veg"
    SAUCE = "sauce"
    DAIRY = "dairy"


class Provenance(str, Enum):
    """Звідки фізично взялися макро конкретного запису.

    `ESTIMATED_FROM_COMPONENTS` — не «один із варіантів», а нормальний і очікуваний шлях:
    жорстка межа №5 каже, що макро ЗАВЖДИ обчислені з `components_used[]`, а заявлені
    каталогом тотали є входом рівно однієї перевірки (`CLAIMED_VS_COMPUTED_DELTA`) і
    структурно не можуть стати відповіддю. Саме це закріплює `test_no_stored_macros.py`.
    Два інші значення описують записи, де складу немає взагалі: зважений рядок USDA і
    транскрипція етикетки OFF.
    """

    ESTIMATED_FROM_COMPONENTS = "estimated_from_components"
    USDA_MEASURED = "usda_measured"
    OFF_LABEL = "off_label"


class UnresolvedReason(str, Enum):
    """Чому саме ЦЕЙ рядок не розв'язався — властивість рядка, не збій виклику.

    `PORTION_UNKNOWN` тут четвертим значенням свідомо: одиниця тексту («жменя кеш'ю»)
    відсутня в portion_table і не виводиться. Якби це валило виклик, одна незнайома
    одиниця знищувала б вердикт дня, а коди рівня записів змішалися б з кодами рівня
    виклику в одному списку.
    """

    NO_MATCH = "NO_MATCH"
    BELOW_MIN_CONFIDENCE = "BELOW_MIN_CONFIDENCE"
    AMBIGUOUS_MULTI_MATCH = "AMBIGUOUS_MULTI_MATCH"
    PORTION_UNKNOWN = "PORTION_UNKNOWN"


class ResolveWarningCode(str, Enum):
    """П'ять перевірок рівня записів — вони живуть тут, бо тут є контекст для них.

    Перевірка рівня енергетичної моделі не має чого робити в цьому тулісі, і навпаки:
    жоден інший туліс не бачить ні сусідніх рядків журналу, ні складу страви.
    """

    DUPLICATE_ENTRY = "DUPLICATE_ENTRY"                    # той самий продукт у межах N хвилин
    UNIT_MISMATCH_SUSPECTED = "UNIT_MISMATCH_SUSPECTED"    # «1 авокадо» прочитане як 1 г
    IMPLAUSIBLE_PORTION = "IMPLAUSIBLE_PORTION"            # 300 г оливкової олії
    CLAIMED_VS_COMPUTED_DELTA = "CLAIMED_VS_COMPUTED_DELTA"  # тотали каталогу ≠ обчислені зі складу
    LOW_CONFIDENCE_MATCH = "LOW_CONFIDENCE_MATCH"


class ResolveDegradationCode(str, Enum):
    """Коди, що їдуть в `errors[]` разом з успішним результатом і `degraded=True`.

    Клас «часткова деградація» мусить бути відтворюваним без мережі, інакше він помирає
    разом із живим OFF: `COMPONENT_MISSING` — це локальний носій класу, відсутній
    USDA-рядок для одного компонента страви дає успіх зі зниженим `coverage`.
    """

    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"  # OFF недосяжний або таймаут; retryable
    COMPONENT_MISSING = "COMPONENT_MISSING"    # немає USDA-рядка на компонент; не retryable


class ResolveFailureCode(str, Enum):
    """Коди рівня виклику — вони йдуть як MCP tool error (`isError`), НЕ в `errors[]`.

    Оголошені окремим enum саме тому, що змішування їх з `ResolveDegradationCode` в
    одному списку і є та помилка, проти якої §6 виписує три класи результату.
    """

    CATALOG_VERSION_MISMATCH = "CATALOG_VERSION_MISMATCH"
    PERSIST_WITHOUT_DATE = "PERSIST_WITHOUT_DATE"
    LEDGER_WRITE_FAILED = "LEDGER_WRITE_FAILED"


# ─── вхідні вкладені моделі ──────────────────────────────────────────────────


class FoodLogEntryInput(StrictModel):
    """Один рядок журналу як його написала людина, плюс поправки від агента.

    Поправки (`fraction`, `exclude_component_roles`) живуть тут, а не в нотатці:
    агент ніколи не редагує харчовий лог, тому цикл виправлення — це повторний виклик
    з іншими аргументами.
    """

    raw_text: Annotated[
        str,
        Field(min_length=1, max_length=200, description="Verbatim food log line as the human wrote it."),
    ]
    logged_at: Annotated[
        str | None,
        Field(default=None, pattern=HHMM_PATTERN, description="Local time of day the entry was eaten, 'HH:MM'. Enables the DUPLICATE_ENTRY check."),
    ] = None
    fraction: Annotated[
        float,
        Field(default=1.0, gt=0, le=1, description="Portion of the resolved item actually eaten, in (0,1]. 0.5 means half."),
    ] = 1.0
    exclude_component_roles: Annotated[
        list[ComponentRole] | None,
        Field(default=None, description="Component roles to drop from a composed dish before computing macros, e.g. ['sauce']."),
    ] = None


class AliasConfirmation(StrictModel):
    """Підтверджене людиною відображення фрази на конкретний id.

    Це вхід у видимий побічний ефект: рядок аліасів. Сховище комітиться порожнім, тому
    навчання показується живцем, а не приходить пре-заповненим.
    """

    raw_text: Annotated[str, Field(min_length=1, description="Journal phrase the human confirmed.")]
    resolved_id: Annotated[str, Field(min_length=1, description="Item id the phrase resolves to, e.g. 'usda:171705'.")]


# ─── вихідні моделі ──────────────────────────────────────────────────────────


class MacroTotals(StrictModel):
    """Обчислені макро одного запису.

    Завжди підсумок по `components_used[]` після застосування `fraction` і виключень —
    ніколи не прочитаний зі сховища тотал.
    """

    kcal: Annotated[float, Field(ge=0, description="Energy, kcal, computed from components.")]
    protein_g: Annotated[float, Field(ge=0, description="Protein, grams.")]
    fat_g: Annotated[float, Field(ge=0, description="Fat, grams.")]
    carb_g: Annotated[float, Field(ge=0, description="Carbohydrate, grams.")]
    fiber_g: Annotated[float, Field(ge=0, description="Dietary fiber, grams.")]


class ComponentUsed(StrictModel):
    """Один USDA-рядок і його маса у складі запису — доказ походження макро.

    Присутність цього списку і є відповідь на атаку «зашиті демо-відповіді»: макро
    відтворюються з одного лише складу, без жодного збереженого тотала.
    """

    usda_fdc_id: Annotated[int, Field(ge=1, description="USDA FoodData Central id of the component row.")]
    grams: Annotated[float, Field(ge=0, description="Grams of this component contributed to the entry, after fraction and exclusions.")]


class ResolvedEntry(StrictModel):
    """Розв'язаний рядок журналу — нормалізований, зважений, з обчисленими макро.

    Жодне поле виходу не має дефолта: §5.1 перелічує їх як поля, що присутні в КОЖНОМУ
    записі, а дефолт викинув би їх із `required` в `outputSchema` — і викликач уже не мав
    би права на них розраховувати. `micros{...}|null` тому обов'язкове-але-nullable:
    саме `null` (а не відсутній ключ і не нуль) означає «джерело не звітує мікро».
    """

    index: Annotated[int, Field(ge=0, description="Zero-based position of the source line in the request `entries` array.")]
    raw_text: Annotated[str, Field(description="Verbatim source line, echoed so the caller can report the interpretation.")]
    resolved_id: Annotated[str, Field(min_length=1, description="Stable id of the matched item, prefixed by source, e.g. 'office:0142'.")]
    name: Annotated[str, Field(min_length=1, description="Canonical item name from the matching source.")]
    source: Annotated[FoodSource, Field(description="Which source produced the match.")]
    provenance: Annotated[
        Provenance,
        Field(description="How the macros were obtained. Normally 'estimated_from_components': macros are always computed from component grams, never read from a stored total."),
    ]
    grams: Annotated[float, Field(ge=0, description="Total mass attributed to this entry after portion normalization, fraction and exclusions.")]
    fraction_applied: Annotated[float, Field(gt=0, le=1, description="Fraction actually applied, echoed so the caller can report 'ate half'.")]
    macros: Annotated[MacroTotals, Field(description="Macronutrients computed from `components_used`.")]
    micros: Annotated[
        dict[Nutrient, NutrientAmount] | None,
        Field(description="Per-nutrient food contribution, each carrying its own basis; null when the source reports no micronutrients at all. Feed this to check_supplement_stack as `food_micronutrients` — a total-scope limit cannot be evaluated without it."),
    ]
    micro_coverage: Annotated[
        float,
        Field(ge=0, le=1, description="Share of the requested nutrients this entry actually reports. Distinguishes 'not analysed' from zero."),
    ]
    confidence: Annotated[float, Field(ge=0, le=1, description="Match confidence; 1.0 for a confirmed alias.")]
    components_used: Annotated[
        list[ComponentUsed],
        Field(description="Component rows the macros were summed from. Empty only for sources that carry no composition (a measured USDA row or an OFF label)."),
    ]


class Candidate(StrictModel):
    """Ранжований кандидат на нерозв'язаний рядок.

    Кандидати замість припущення — це те, що робить `unresolved[]` порожнім успіхом з
    причиною, а не тихим нулем: агенту є що показати людині й чим уточнити повторний запит.
    """

    id: Annotated[str, Field(min_length=1, description="Candidate item id, e.g. 'usda:171705'.")]
    name: Annotated[str, Field(min_length=1, description="Candidate item name.")]
    score: Annotated[float, Field(ge=0, le=1, description="Ranking score; higher is a closer match.")]
    source: Annotated[FoodSource, Field(description="Source the candidate came from.")]


class UnresolvedEntry(StrictModel):
    """Рядок, який туліс свідомо не розв'язав, з причиною і кандидатами."""

    index: Annotated[int, Field(ge=0, description="Zero-based position of the source line in the request `entries` array.")]
    raw_text: Annotated[str, Field(description="Verbatim source line, so the caller can quote it back to the human.")]
    reason: Annotated[
        UnresolvedReason,
        Field(description="Why this single line was not resolved. A row-level property: the remaining lines resolve normally and the call still succeeds."),
    ]
    candidates: Annotated[
        list[Candidate],
        Field(description="Ranked alternatives instead of a guess; empty when nothing plausible was found."),
    ]


class ResolveWarning(StrictModel):
    """Запис розв'язано, але щось у ньому виглядає підозріло.

    Попередження ніколи не блокують: вони існують, щоб агент повідомив свою
    інтерпретацію («інтерпретовано „1 авокадо" як 1 шт, не 1 г»), а не щоб відмовитись.
    """

    code: Annotated[ResolveWarningCode, Field(description="Which entry-level check fired.")]
    entry_index: Annotated[int, Field(ge=0, description="Zero-based index of the entry the warning is about.")]
    severity: Annotated[Severity, Field(description="How much the warning should influence the caller.")]
    detail: Annotated[str, Field(min_length=1, description="Human-readable specifics, including the numbers that triggered the check.")]


class ResolveFoodEntriesResult(StrictModel):
    """Повний результат розв'язання дня — і носій усіх трьох класів результату.

    Успіх, часткова деградація (`degraded=True` + непорожній `errors[]`) і порожній
    успіх (`unresolved[]` з причиною) — це той самий тип, тому викликач відрізняє їх
    полями, а не вгадуванням за формою відповіді.
    """

    entries: Annotated[list[ResolvedEntry], Field(description="Successfully resolved entries, in request order.")]
    unresolved: Annotated[list[UnresolvedEntry], Field(description="Entries deliberately left unresolved, each with a reason and ranked candidates.")]
    warnings: Annotated[list[ResolveWarning], Field(description="Entry-level checks that fired on resolved entries.")]
    coverage: Annotated[
        float,
        Field(ge=0, le=1, description="Share of requested entries that resolved. Lowered by a missing component, so a degraded call cannot report full coverage."),
    ]
    degraded: Annotated[
        bool,
        Field(description="True when the call succeeded but a source failed; `errors` is then non-empty. Never signalled by zeros."),
    ]
    errors: Annotated[
        list[ToolErrorItem],
        Field(description="Non-fatal source failures behind `degraded`. Call-level failures are returned as an MCP tool error instead, never here."),
    ]
    persisted: Annotated[bool, Field(description="Whether day ledger rows were actually written.")]
    catalog_version: Annotated[
        str,
        Field(description="Version of the office catalog that produced the matches; empty string when no catalog was loaded."),
    ]
    reference_dates: Annotated[
        dict[str, str],
        Field(description="Per-source data vintage, source key to ISO date, e.g. {'usda_sr_legacy': '2018-04'}. Answers 'how old is this number' without a second call."),
    ]


__all__ = [
    "DEFAULT_SOURCES",
    "HHMM_PATTERN",
    "ISO_DATE_PATTERN",
    "MODEL_FACING_DESCRIPTION",
    "AliasConfirmation",
    "Candidate",
    "ComponentRole",
    "ComponentUsed",
    "FoodLogEntryInput",
    "FoodSource",
    "MacroTotals",
    "Provenance",
    "ResolveDegradationCode",
    "ResolveFailureCode",
    "ResolveFoodEntriesResult",
    "ResolveWarning",
    "ResolveWarningCode",
    "ResolvedEntry",
    "UnresolvedEntry",
    "UnresolvedReason",
]
