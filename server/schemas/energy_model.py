"""Контракт `evaluate_daily_energy_model` — §5.2 специфікації.

Туліс не-retrieval: датасет (Whoop CSV-експорт) плюс оголошена користувачем політика.
**Side effects: немає.** Читає лише `data/whoop/*.csv`, нічого не пише, мережі не
торкається — функціонально чистий при фіксованому датасеті, тому детермінованість
доводиться простим повторним викликом.

Дві структурні речі, які тут не косметика:

* Кожна політична константа піднята в схему опційним полем із задокументованим
  дефолтом. Без цього «зміни одну конфігурацію» на захисті = перенабір магічного
  числа в коді, а гілка низького recovery невидима у даних.
* `expenditure.cycle_hours` + `expenditure.bmr_basis{}` існують рівно для того, щоб
  `bmr_kcal` був ВИВОДНИМ із виходу. Прорейт тривалістю циклу й інша вага дають те
  саме число; без цих полів питання «звідки 1703, якщо Mifflin дає 1751» не має
  відповіді в даних.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import Field

from server.schemas.common import Sex, StrictModel

MODEL_FACING_DESCRIPTION = (
    "Reconciles resolved intake against energy expenditure from a Whoop CSV export "
    "and the user's declared deficit policy, returning remaining kcal and macro "
    "headroom for the day. Expenditure uses one of three explicit accounting models "
    "and never adds a basal estimate on top of a Whoop total, which already includes "
    "basal. All policy constants — deficit targets, recovery threshold, protein "
    "floor — are optional inputs with documented defaults, not hidden constants. "
    "Use once per day after food entries are resolved. Do not use to look up a BMR "
    "formula, and do not call it before resolution: partial intake produces a "
    "misleading remainder."
)

# Формат дня і формат локального штампа циклу. Патерн стоїть лише на вході (`date`):
# на виході він би перетворив зайву секунду з майбутнього парсера на помилку
# валідації там, де §5 жодної межі не оголошує.
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
LOCAL_DATETIME_FORMAT = "YYYY-MM-DDTHH:MM, local wall time, no offset"


# ─── enum'и ──────────────────────────────────────────────────────────────────


class Goal(str, Enum):
    """Напрям, у який користувач веде вагу — визначає знак і сенс цільового дефіциту."""

    LOSE = "lose"
    MAINTAIN = "maintain"
    GAIN = "gain"


class ExpenditureModel(str, Enum):
    """Спосіб обліку витрат — оголошений явно, бо саме тут ховається подвійний BMR.

    `whoop_tdee` бере добовий тотал Whoop як є; `mifflin_only` не читає CSV взагалі;
    `reconciled` (дефолт) розкладає тотал на BMR і залишок активності. Жоден із трьох
    не додає власну базальну оцінку ПОВЕРХ Whoop-тоталу, який базальну вже містить —
    таке додавання завищує витрати в 1.6–1.75×.
    """

    RECONCILED = "reconciled"
    WHOOP_TDEE = "whoop_tdee"
    MIFFLIN_ONLY = "mifflin_only"


class CycleSource(str, Enum):
    """Звідки взявся ключ дня — з циклу Whoop чи з календарної дати без циклу."""

    WHOOP_CYCLE = "whoop_cycle"
    MIFFLIN_FALLBACK = "mifflin_fallback"


class EnergyUnit(str, Enum):
    """Одиниця, розпізнана в заголовку `Energy burned` CSV-експорту.

    Заголовок залежить від локалі, тому одиниця повідомляється у виході: тихий дефолт
    у ккал на кДж-експорті завищив би кожне число в 4.184×.
    """

    KCAL = "kcal"
    KJ = "kj"


class WeightSource(str, Enum):
    """Чия вага пішла в Mifflin — і чому серії Whoop тут немає.

    Перевірено 24.08 на реальному експорті: **у Whoop немає колонки ваги ні в
    `physiological_cycles.csv`, ні в `sleeps.csv`, ні в `workouts.csv`, ні в
    `journal_entries.csv`** (журнал несе рівно чотири yes/no-питання, і жодне не про вагу).
    Тому вага приходить лише з vault: `profile.weight_kg` — поточне значення, а
    `weight_series[]` — датований лог для калібрування тренду.

    Виявилось, що так навіть чистіше: вага лишається в Obsidian і доїжджає типізованим
    аргументом, тобто межа «власний сервер ніколи не читає vault» не має винятку.
    """

    PROFILE_ARG = "profile_arg"
    PROFILE_SERIES = "profile_series"


class TrendConfidence(str, Enum):
    """Наскільки довіряти калібруванню тренду — функція довжини й шумності вікна."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TargetReason(str, Enum):
    """Чому застосований саме цей дефіцит — щоб гілка була видима у даних, а не в коді."""

    DEFAULT = "default"
    LOW_RECOVERY = "low_recovery"
    USER_OVERRIDE = "user_override"


class EnergyFlagCode(str, Enum):
    """Проблеми якості моделі, які не роблять виклик збоєм.

    Флаг — це твердження про дані, а не про людину: `UNDERLOG_SUSPECTED` каже, що
    спожите нижче BMR × `underlog_ratio`, і нічого більше.
    """

    PROTEIN_FLOOR_BREACH = "PROTEIN_FLOOR_BREACH"
    UNDERLOG_SUSPECTED = "UNDERLOG_SUSPECTED"
    TWO_CYCLES_FOR_DATE = "TWO_CYCLES_FOR_DATE"
    TREND_WINDOW_TOO_SHORT = "TREND_WINDOW_TOO_SHORT"
    ACTIVITY_RESIDUAL_NEGATIVE = "ACTIVITY_RESIDUAL_NEGATIVE"
    WEIGHT_SOURCE_DISAGREEMENT = "WEIGHT_SOURCE_DISAGREEMENT"


class EnergyErrorCode(str, Enum):
    """Коди класу «збій»: MCP tool error з `isError`, а не успішний payload із нулями.

    Не частина вихідної схеми — реєстр існує, щоб `docs/errors.md` і реалізація T26
    брали ті самі рядки, і щоб різниця між збоєм і флагом була видима в одному місці.
    """

    PROFILE_INCOMPLETE = "PROFILE_INCOMPLETE"
    WHOOP_DAY_MISSING = "WHOOP_DAY_MISSING"
    WHOOP_UNIT_UNRECOGNISED = "WHOOP_UNIT_UNRECOGNISED"
    WHOOP_CYCLE_AMBIGUOUS = "WHOOP_CYCLE_AMBIGUOUS"


# ─── вхід ────────────────────────────────────────────────────────────────────


class EnergyProfile(StrictModel):
    """Антропометрія, без якої TDEE не рахується.

    Усі п'ять полів обов'язкові свідомо: за браку поля туліс відмовляється
    (`PROFILE_INCOMPLETE`), а не підставляє середнє по популяції. Приходить з
    `profile.md` через Obsidian MCP типізованим аргументом — власний сервер vault
    не читає.
    """

    sex: Annotated[Sex, Field(description="Biological sex, as the Mifflin-St Jeor equation uses it.")]
    age_years: Annotated[int, Field(ge=14, le=100, description="Age in whole years.")]
    height_cm: Annotated[float, Field(ge=120, le=230, description="Standing height in centimetres.")]
    weight_kg: Annotated[
        float,
        Field(
            ge=35,
            le=250,
            description="Body weight in kilograms, as declared in the profile note. Echoed back in `expenditure.bmr_basis.weight_kg_used` when it is the weight actually used.",
        ),
    ]
    goal: Annotated[Goal, Field(description="Direction the user is steering weight in.")]


class IntakeTotals(StrictModel):
    """Спожите за день — сума виходу `resolve_food_entries`, а не незалежна оцінка.

    Викликати до розв'язання їжі не можна: часткове споживання дає осмислено
    виглядаючий, але хибний залишок.
    """

    kcal: Annotated[float, Field(ge=0, description="Total energy consumed, kcal, computed from resolved entry components.")]
    protein_g: Annotated[float, Field(ge=0, description="Total protein consumed, grams.")]
    fat_g: Annotated[float, Field(ge=0, description="Total fat consumed, grams.")]
    carb_g: Annotated[float, Field(ge=0, description="Total carbohydrate consumed, grams.")]
    fiber_g: Annotated[float, Field(ge=0, description="Total dietary fibre consumed, grams.")]


class WeightPoint(StrictModel):
    """Одне датоване вимірювання ваги з `profile.md`.

    Whoop ваги не публікує — перевірено на реальному експорті, колонки немає ні в
    одному з чотирьох файлів. Тому серія живе у vault і доїжджає типізованим
    аргументом; межа «власний сервер ніколи не читає vault» лишається без винятку.

    Датована пара, а не голий список чисел: калібрування трендом ділить різницю ваг
    на різницю дат, і без дат знаменника не існує. Нерівномірні інтервали — норма
    (людина не важиться щодня), і саме тому кожна точка несе свою дату.
    """

    date: Annotated[str, Field(pattern=DATE_PATTERN, description="Date of the measurement, YYYY-MM-DD. Measurements after the evaluated date are ignored rather than rejected: a series copied from a note may legitimately run past the day being evaluated.")]
    weight_kg: Annotated[float, Field(ge=35, le=250, description="Measured body weight in kilograms.")]


# Спільні описи політики: `EnergyPolicy` (усе опційне) і `EnergyPolicyEffective`
# (усе обов'язкове) описують ті самі дев'ять констант, і розходження описів між
# входом і відлунням було б розходженням документації з кодом.
_EXPENDITURE_MODEL_DESC = "Which accounting model produces expenditure. `reconciled` splits the Whoop daily total into basal plus activity residual; `whoop_tdee` takes the total as-is; `mifflin_only` ignores the CSV and uses the equation alone. None of them adds a basal estimate on top of a Whoop total."
_TARGET_DEFICIT_DESC = "Energy deficit to apply on a normal day, kcal. Passing this explicitly is what makes `target.reason` report `user_override`."
_LOW_RECOVERY_DEFICIT_DESC = "Smaller deficit to apply when Whoop recovery is below `recovery_threshold_pct`, kcal."
_RECOVERY_THRESHOLD_DESC = "Whoop recovery percentage below which the low-recovery deficit replaces the normal one."
_PROTEIN_FLOOR_DESC = "Protein floor in grams per kilogram of body weight; intake below it raises PROTEIN_FLOOR_BREACH."
_UNDERLOG_RATIO_DESC = "Intake below BMR times this ratio raises UNDERLOG_SUSPECTED."
_TREND_WINDOW_DESC = "Length of the rolling window, in days, used to compare observed weight trend against the trend predicted from energy balance. A shorter history yields `reconciliation: null` plus TREND_WINDOW_TOO_SHORT, not an error."
_ENERGY_DENSITY_DESC = "Energy density of body tissue, kcal per kilogram, used to turn a weight-trend gap into kcal per day. A physiological conversion rather than a policy, lifted into the schema for the same reason as the rest: otherwise `reconciliation.residual_kcal_per_day` is not derivable from the output."
_STRICT_CYCLES_DESC = "How to treat a date carrying two complete Whoop cycles. False (default): take the longest cycle and raise the TWO_CYCLES_FOR_DATE flag. True: fail the call with WHOOP_CYCLE_AMBIGUOUS instead of choosing. One data state, one documented reaction per value."


class EnergyPolicy(StrictModel):
    """Політика дефіциту, оголошена користувачем у `profile.md`, а не твердження сервера.

    Кожне поле опційне з дефолтом: це знімає неозвучену медичну заяву, робить гілку
    низького recovery видимою в даних і перетворює «зроби невелику зміну
    конфігурації» на один рядок у нотатці, після якого змінюється кожне число далі.
    """

    expenditure_model: Annotated[ExpenditureModel, Field(description=_EXPENDITURE_MODEL_DESC)] = ExpenditureModel.RECONCILED
    target_deficit_kcal: Annotated[int, Field(ge=0, le=1200, description=_TARGET_DEFICIT_DESC)] = 500
    low_recovery_deficit_kcal: Annotated[int, Field(ge=0, le=1200, description=_LOW_RECOVERY_DEFICIT_DESC)] = 250
    recovery_threshold_pct: Annotated[int, Field(ge=0, le=100, description=_RECOVERY_THRESHOLD_DESC)] = 45
    protein_floor_g_per_kg: Annotated[float, Field(ge=0.8, le=3.0, description=_PROTEIN_FLOOR_DESC)] = 1.8
    underlog_ratio: Annotated[float, Field(ge=0.3, le=1.5, description=_UNDERLOG_RATIO_DESC)] = 0.9
    trend_window_days: Annotated[int, Field(ge=7, le=30, description=_TREND_WINDOW_DESC)] = 14
    energy_density_kcal_per_kg: Annotated[float, Field(ge=6000, le=9000, description=_ENERGY_DENSITY_DESC)] = 7700
    strict_cycles: Annotated[bool, Field(description=_STRICT_CYCLES_DESC)] = False


class EnergyPolicyEffective(StrictModel):
    """Ті самі дев'ять констант після застосування дефолтів — усі обов'язкові.

    Окрема модель, а не `EnergyPolicy` з опційними полями: у виході «поле відсутнє»
    не буває, і саме повнота цього відлуння робить кожне число результату виводним
    без доступу до вихідного коду.
    """

    expenditure_model: Annotated[ExpenditureModel, Field(description=_EXPENDITURE_MODEL_DESC)]
    target_deficit_kcal: Annotated[int, Field(ge=0, le=1200, description=_TARGET_DEFICIT_DESC)]
    low_recovery_deficit_kcal: Annotated[int, Field(ge=0, le=1200, description=_LOW_RECOVERY_DEFICIT_DESC)]
    recovery_threshold_pct: Annotated[int, Field(ge=0, le=100, description=_RECOVERY_THRESHOLD_DESC)]
    protein_floor_g_per_kg: Annotated[float, Field(ge=0.8, le=3.0, description=_PROTEIN_FLOOR_DESC)]
    underlog_ratio: Annotated[float, Field(ge=0.3, le=1.5, description=_UNDERLOG_RATIO_DESC)]
    trend_window_days: Annotated[int, Field(ge=7, le=30, description=_TREND_WINDOW_DESC)]
    energy_density_kcal_per_kg: Annotated[float, Field(ge=6000, le=9000, description=_ENERGY_DENSITY_DESC)]
    strict_cycles: Annotated[bool, Field(description=_STRICT_CYCLES_DESC)]


# ─── вихід ───────────────────────────────────────────────────────────────────


class BmrBasis(StrictModel):
    """Чому `bmr_kcal` саме такий, а не рівний підручниковому Mifflin.

    Прорейт тривалістю циклу й інша вага дають те саме число, тому без цього блоку
    їх неможливо відрізнити — і виведення BMR із виходу ламається.
    """

    weight_kg_used: Annotated[float, Field(gt=0, description="Body weight, kg, actually substituted into the equation.")]
    weight_source: Annotated[
        WeightSource,
        Field(description="Where that weight came from. Named explicitly because the profile note and the Whoop weight series can disagree; a gap above 2 kg also raises WEIGHT_SOURCE_DISAGREEMENT."),
    ]
    prorated_to_cycle: Annotated[
        bool,
        Field(description="Whether the 24-hour basal figure was scaled by `cycle_hours` / 24. True means `bmr_kcal` is below the textbook daily value by construction."),
    ]


class Expenditure(StrictModel):
    """Витрати за цикл, розкладені так, щоб кожне число перевірялося арифметикою.

    Whoop-тотал уже містить базальну складову, включно зі сном; колонки «тільки
    активність» в експорті не існує, тому активність тут — залишок, а не окреме
    джерело.
    """

    model: Annotated[ExpenditureModel, Field(description="Accounting model that produced these numbers.")]
    bmr_kcal: Annotated[
        float,
        Field(ge=0, description="Basal energy for the cycle, kcal. Derivable from `bmr_basis` and `cycle_hours`: Mifflin-St Jeor on `bmr_basis.weight_kg_used`, scaled by `cycle_hours` / 24 when `bmr_basis.prorated_to_cycle` is true."),
    ]
    whoop_total_kcal: Annotated[
        float | None,
        Field(ge=0, description="Whoop `Energy burned` for the cycle, kcal, already converted from the detected unit. Null when no CSV row was read at all (`mifflin_only`), which is not the same as zero."),
    ]
    activity_residual_kcal: Annotated[
        float | None,
        Field(ge=0, description="`whoop_total_kcal` minus `bmr_kcal`, clamped at 0. A clamp means the Whoop basal model disagrees with ours and ACTIVITY_RESIDUAL_NEGATIVE is raised. Null when there is no Whoop total to subtract from."),
    ]
    tdee_kcal: Annotated[float, Field(ge=0, description="Total daily energy expenditure actually used for the budget, kcal.")]
    unit_detected: Annotated[
        EnergyUnit | None,
        Field(description="Unit found in the CSV `Energy burned` header; kJ values are divided by 4.184. Null when no CSV was read. An unrecognised header fails the call rather than defaulting."),
    ]
    cycle_start_local: Annotated[
        str | None,
        Field(description=f"Start of the sleep-to-sleep cycle ({LOCAL_DATETIME_FORMAT}). Null when no cycle was used."),
    ]
    cycle_end_local: Annotated[
        str | None,
        Field(description=f"End of the cycle ({LOCAL_DATETIME_FORMAT}). Null when no cycle was used, or when the cycle is still open."),
    ]
    cycle_hours: Annotated[
        float | None,
        Field(gt=0, description="Cycle length in hours. A Whoop row is a cycle from sleep onset to sleep onset, not a calendar day, so this is rarely exactly 24 and is the proration factor for `bmr_kcal`."),
    ]
    bmr_basis: Annotated[BmrBasis, Field(description="Which weight and which proration produced `bmr_kcal`.")]


class Reconciliation(StrictModel):
    """Калібрування моделі спостереженим трендом ваги — те, чого формула не скаже.

    Позитивний `residual_kcal_per_day` означає, що тренд повільніший за обіцяний планом.

    Передбачена сторона — **оголошений план**, а не баланс цього дня. Історії
    споживання у вхідному контракті немає (а читати її з леджера означало б дати цьому
    тулісу друге джерело даних і зламати «side effects: none»), і екстраполювати один
    день на вікно означало б публікувати артефакт: один день переїдання дає «+0.68
    кг/тиж» і залишок під −1300 ккал/добу — впевнене число ні про що.

    `policy_effective.target_deficit_kcal` такої проблеми не має: це стала політика, яка
    діє на все вікно за побудовою. Тому залишок відповідає на питання, варте відповіді, —
    **чи дає план той тренд, який обіцяє**. Розходження має рівно три причини, і блок не
    вибирає між ними: витрати завищені, лог занижений, або план не виконувався.
    """

    observed_trend_kg_per_week: Annotated[float, Field(description="Weight trend measured from `weight_series` inside the window by least squares, kg per week. Negative means losing. Least squares rather than first-versus-last: endpoints put the entire estimate on two weigh-ins, and day-to-day weight noise is larger than a week of real change.")]
    predicted_trend_kg_per_week: Annotated[float, Field(description="Weight trend the declared plan promises: `policy_effective.target_deficit_kcal` times 7, divided by `policy_effective.energy_density_kcal_per_kg`, signed by `profile.goal`. The standing target rather than this day's applied deficit or this day's balance: a standing policy holds across the window by construction, while one day extrapolated across a fortnight produces an artefact. See the class note.")]
    residual_kcal_per_day: Annotated[
        float,
        Field(description="(`observed_trend_kg_per_week` minus `predicted_trend_kg_per_week`) times `policy_effective.energy_density_kcal_per_kg`, divided by 7, computed from the two published trends so the block closes on itself. Both trends are negative while losing, so a loss slower than the plan promises gives a positive residual: expenditure overstated, log understated, or the plan not followed, by this many kcal per day. Negative is the mirror image, the trend running ahead of the plan."),
    ]
    days_used: Annotated[int, Field(ge=0, description="Span covered by the weight measurements inside the window, in days, from the earliest to the latest. The count of measurements is not the same thing: four weigh-ins in one week are four points across six days.")]
    confidence: Annotated[
        TrendConfidence,
        Field(description="How much weight to put on this calibration. `high` needs measurements on at least half the days of the window and a span covering all but one of them; `medium` needs three measurements spanning at least a week; anything thinner is reported as `low` rather than withheld."),
    ]


class Target(StrictModel):
    """Єдине місце в системі, де є число «ціль» — решта туліс її вигадувати не має права."""

    # Без межі свідомо: §5 оголошує 0..1200 для ВХІДНИХ політичних констант
    # (`target_deficit_kcal`, `low_recovery_deficit_kcal`), а для виходу — жодної.
    # Перенести межу входу сюди означало б, що сервер валідує власний вихід проти
    # діапазону, якого контракт не обіцяв, і що гілка `goal: gain` (яку enum `Goal`
    # прямо допускає) падає ValidationError усередині сервера замість повернути
    # результат.
    deficit_kcal_applied: Annotated[int, Field(description="Deficit actually subtracted from expenditure, kcal.")]
    reason: Annotated[
        TargetReason,
        Field(description="Why this deficit and not another: `default` for the policy default, `low_recovery` when `recovery_pct` fell below the threshold, `user_override` when the caller passed `policy.target_deficit_kcal` explicitly."),
    ]
    recovery_pct: Annotated[
        int | None,
        Field(ge=0, le=100, description="Whoop recovery for the cycle, percent. Null when no recovery value was read, in which case the low-recovery branch cannot fire."),
    ]


class Remaining(StrictModel):
    """Залишок бюджету на день — те, що споживає планувальник.

    Три поля, не п'ять: жиру й вуглеводів тут немає, бо політика ставить підлогу
    білка й фібри, а не їх.
    """

    kcal: Annotated[float, Field(description="Energy left for the day: `tdee_kcal` minus `deficit_kcal_applied` minus intake kcal. Negative means the budget is already spent.")]
    protein_g: Annotated[float, Field(description="Protein still needed to reach the floor, grams. Zero or negative means the floor is already met.")]
    fiber_g: Annotated[float, Field(description="Fibre still needed to reach the daily fibre target, grams. Zero or negative means it is already met.")]


class EnergyFlag(StrictModel):
    """Одна проблема якості моделі: машинний код плюс людський детальний рядок."""

    code: Annotated[EnergyFlagCode, Field(description="Stable machine-readable flag code.")]
    detail: Annotated[str, Field(min_length=1, description="Human-readable detail, carrying the numbers that triggered the flag.")]


class DailyEnergyModelResult(StrictModel):
    """Коренева модель результату — денна енергетична модель із доказовою базою.

    Порожній успіх тут виглядає як `reconciliation: null` плюс флаг
    TREND_WINDOW_TOO_SHORT: коротка історія — це відсутній блок, а не збій.
    """

    date: Annotated[str, Field(pattern=DATE_PATTERN, description="The requested date, echoed back.")]
    cycle_key: Annotated[
        str,
        Field(pattern=DATE_PATTERN, description="Day key the expenditure row was matched on: the local date of Whoop `Wake onset`, which is not necessarily the calendar date of the cycle's start."),
    ]
    cycle_source: Annotated[
        CycleSource,
        Field(description="Whether a Whoop cycle backed this result or the equation stood alone."),
    ]
    expenditure: Annotated[Expenditure, Field(description="Expenditure for the cycle, decomposed so that every number can be re-derived.")]
    reconciliation: Annotated[
        Reconciliation | None,
        Field(description="Calibration of the model against the observed weight trend. Null when history is shorter than `policy_effective.trend_window_days` — an empty success with a flag, not a failure."),
    ]
    target: Annotated[Target, Field(description="Deficit applied today and why.")]
    remaining: Annotated[Remaining, Field(description="Budget left for the rest of the day.")]
    flags: Annotated[list[EnergyFlag], Field(description="Model-quality problems that do not make the call fail. Empty list means none fired.")]
    policy_effective: Annotated[
        EnergyPolicyEffective,
        Field(description="Every policy constant after defaults were applied. Present so the caller can re-derive each number above without reading the server's source."),
    ]


__all__ = [
    "DATE_PATTERN",
    "LOCAL_DATETIME_FORMAT",
    "BmrBasis",
    "CycleSource",
    "DailyEnergyModelResult",
    "EnergyErrorCode",
    "EnergyFlag",
    "EnergyFlagCode",
    "EnergyPolicy",
    "EnergyPolicyEffective",
    "EnergyProfile",
    "EnergyUnit",
    "Expenditure",
    "ExpenditureModel",
    "Goal",
    "IntakeTotals",
    "MODEL_FACING_DESCRIPTION",
    "Reconciliation",
    "Remaining",
    "Target",
    "TargetReason",
    "TrendConfidence",
    "WeightSource",
]
