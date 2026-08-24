"""Реєстрація і реалізація туліса `evaluate_daily_energy_model` (§5.2).

**Side effects: немає.** Читає лише `data/whoop/*.csv` через `server.sources.loaders`,
нічого не пише й не торкається мережі. При фіксованому датасеті туліс функціонально
чистий, тому детермінованість доводиться повторним викликом, а не обіцянкою.

Центральне рішення модуля — Whoop-тотал НІКОЛИ не додається до власного BMR.
`Energy burned` у циклах — це повні добові витрати разом із базальною складовою й сном;
колонки «тільки активність» в експорті не існує. Тому активність тут — залишок
(`whoop_total − bmr`), а не окреме джерело: додавання завищило б витрати в 1.6–1.75×.

Три режими розходяться саме в тому, що робиться з цим залишком:

* `reconciled` (дефолт) — розкладає тотал на базальну частину й залишок активності,
  кламп залишку на 0 і флаг при негативному; при клампі TDEE узятий рівним BMR;
* `whoop_tdee` — бере тотал як є (TDEE = тотал), а залишок активності лишається
  довідковим числом, бо схема визначає його арифметично й дозволяє `null` лише тоді,
  коли тотала не було взагалі;
* `mifflin_only` — не читає CSV взагалі, тобто це фолбек на дні без циклу.

Дві межі, які тут видно в коді: власний сервер не читає vault (профіль приходить
типізованим аргументом), і жодна умова не згадує ні демо-дати, ні назви файлу — ключ
дня, вибір циклу й усі гілки політики обчислюються з входу.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from server.schemas.common import Sex
from server.schemas.energy_model import (
    MODEL_FACING_DESCRIPTION,
    BmrBasis,
    CycleSource,
    DailyEnergyModelResult,
    DATE_PATTERN,
    EnergyErrorCode,
    EnergyFlag,
    EnergyFlagCode,
    EnergyPolicy,
    EnergyPolicyEffective,
    EnergyProfile,
    EnergyUnit,
    Expenditure,
    ExpenditureModel,
    Goal,
    IntakeTotals,
    Remaining,
    Target,
    Reconciliation,
    TargetReason,
    TrendConfidence,
    WeightPoint,
    WeightSource,
)
from server.sources import loaders

# Дві помилки рівня виклику, яких §5.2 не перелічує, бо вони не доменні: жодного з
# чотирьох оголошених кодів не існує ні для «закомміченого датасету немає на диску», ні
# для форми дати, яку патерн схеми пропускає, а календар — ні. Код усе одно потрібен:
# §6 описує клас «збій» як `{code, message, retryable}`, тому безкодове повідомлення
# машинно не відрізнити. `DATASET_UNAVAILABLE` дослівно той самий рядок, що в
# `resolve_food`, щоб один стан не мав двох різних кодів у `docs/errors.md`.
DATASET_UNAVAILABLE_CODE = "DATASET_UNAVAILABLE"
DATE_NOT_A_CALENDAR_DATE_CODE = "DATE_NOT_A_CALENDAR_DATE"

# Цільова фібра рахується з витрат, а не з константи «30 г на день»: DRI виражає її
# як 14 г на 1000 ккал, тому вона масштабується разом із TDEE і лишається виводною з
# виходу. Ціль зрізається до цілих грамів — цілі у грамах публікуються цілими.
FIBRE_G_PER_1000_KCAL = 14.0

# Розрив між недатованим `profile.weight_kg` і найсвіжішим датованим вимірюванням, вище
# якого це вже не шум ваги, а застаріле поле. 2 кг — межа з §5.2; обидва числа приходять
# з однієї нотатки, тому розходження варте флагу, а не тихого перекриття.
WEIGHT_DISAGREEMENT_KG = 2.0

# Найкоротший проміжок між крайніми вимірюваннями, на якому нахил узагалі публікується.
# Тиждень — не статистична межа, а фізіологічна: добові коливання ваги (вода, вміст ШКТ)
# того ж порядку, що й тижнева реальна зміна, тому на коротшому проміжку нахил описує шум.
MIN_TREND_SPAN_DAYS = 7

# Знак дефіциту задає ціль, а не політика: `gain` означає надлишок тієї ж величини,
# тому `target.deficit_kcal_applied` буває негативним — і саме тому §5 не ставить йому
# нижньої межі, хоч вхідні політичні константи обмежені 0..1200.
_GOAL_SIGN = {Goal.LOSE: 1, Goal.MAINTAIN: 0, Goal.GAIN: -1}


def _mifflin_bmr_24h(profile: EnergyProfile, weight_kg: float) -> float:
    """Mifflin-St Jeor на добу, без округлення — округлення лише на виході.

    Проміжне округлення тут зсунуло б і прорейт, і залишок активності: різниця між
    1751 і 1751.25 після множення на cycle_hours/24 змінює вже цілий кілокалорій.

    Вага передається окремо, а не читається з профілю: коли є датована серія, у
    рівняння йде вимірювання, і `bmr_basis.weight_source` мусить називати те саме
    число, яке справді підставлене.
    """
    base = 10 * weight_kg + 6.25 * profile.height_cm - 5 * profile.age_years
    return base + (5 if profile.sex is Sex.MALE else -161)


def _day_key(value: str) -> dt.date:
    """Ключ дня — календарна дата, з якою потім матчиться локальна дата `Wake onset`.

    Патерн схеми пропускає «2026-13-45»: форма правильна, дати не існує. Це та сама
    категорія, що й `time_hhmm: "25:00"` у сусідньому контракті, тому відмова, а не
    підстановка найближчої дати.
    """
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ToolError(
            f"{DATE_NOT_A_CALENDAR_DATE_CODE}: date {value!r} matches the pattern but is "
            f"not a real calendar date: {exc} (retryable: false)"
        ) from exc


def _local(stamp: dt.datetime | None) -> str | None:
    """Локальний штамп циклу без зсуву — рівно так, як він лежить в експорті.

    Whoop пише naive wall-clock, а зсув тримає окремою колонкою `Cycle timezone`;
    приклеювати зсув тут означало б перевести момент у інший час, ніж бачив користувач.
    """
    return None if stamp is None else stamp.strftime("%Y-%m-%dT%H:%M")


def _select_cycle(day_key: dt.date, strict_cycles: bool) -> tuple[loaders.WhoopCycle, bool]:
    """Один повний цикл на ключ дня — плюс ознака, що вибір узагалі був.

    Дата може нести нуль, один або два цикли, і це властивість формату, а не збій
    даних. Неповний цикл (без `Cycle end time`, `Day Strain` і тотала) не використовується
    ні за яких умов: усереднювати відкритий цикл — це порівнювати півдня з добою.
    """
    try:
        grouped = loaders.whoop_cycles()
    except loaders.EnergyUnitUnrecognised as exc:
        # Гучне падіння замість тихого дефолту в ккал: кДж-експорт, прочитаний як ккал,
        # завищує кожне число далі в 4.184×, і жоден прапорець цього не показав би.
        raise ToolError(
            f"{EnergyErrorCode.WHOOP_UNIT_UNRECOGNISED.value}: {exc} (retryable: false)"
        ) from exc
    except loaders.DatasetUnavailable as exc:
        # Немає самого файлу експорту — це зламана інсталяція, а не стан дня, тому код
        # окремий від WHOOP_DAY_MISSING: там рядка немає, тут немає джерела. Повторний
        # виклик по тому, як експорт покладуть на місце, має сенс — звідси retryable: true.
        raise ToolError(f"{DATASET_UNAVAILABLE_CODE}: {exc} (retryable: true)") from exc

    same_day = grouped.get(day_key, [])
    complete = [cycle for cycle in same_day if cycle.complete]
    if not complete:
        open_cycles = len(same_day)
        raise ToolError(
            f"{EnergyErrorCode.WHOOP_DAY_MISSING.value}: no complete Whoop cycle whose "
            f"local wake-onset date is {day_key.isoformat()} "
            f"({open_cycles} incomplete cycle(s) on that key were skipped); "
            "retry with policy.expenditure_model = mifflin_only to fall back to the "
            "equation (retryable: false)"
        )
    if len(complete) > 1 and strict_cycles:
        raise ToolError(
            f"{EnergyErrorCode.WHOOP_CYCLE_AMBIGUOUS.value}: {len(complete)} complete "
            f"cycles carry the day key {day_key.isoformat()} and policy.strict_cycles is "
            "true, so the tool refuses to choose; set strict_cycles = false to take the "
            "longest cycle with a TWO_CYCLES_FOR_DATE flag (retryable: false)"
        )
    # Найдовший, а не перший: довший цикл покриває більшу частину доби, тому і прорейт
    # BMR, і тотал витрат ближчі до того, що людина назве «цим днем».
    chosen = max(complete, key=lambda cycle: cycle.cycle_hours or 0.0)
    return chosen, len(complete) > 1


def _weight_in_force(
    profile: EnergyProfile, series: list[WeightPoint], day_key: dt.date
) -> tuple[float, WeightSource, float | None]:
    """Яка вага пішла в рівняння — і чи розходиться вона з полем профілю.

    Датоване вимірювання виграє над недатованим полем: `profile.weight_kg` не несе
    моменту, тому по ньому не видно, чи воно від сьогодні, чи від травня. Беремо
    найсвіжіше вимірювання НЕ ПОЗДІШЕ дня, що оцінюється, — заглядати вперед означало б
    підставити у BMR вагу, якої на той день ще не існувало.

    Третє значення — розрив із полем профілю, або None, коли серії немає. Понад 2 кг —
    флаг: обидва числа походять з однієї нотатки, тому таке розходження означає, що
    поле застаріло, і його варто озвучити, а не тихо перекрити.
    """
    past = [point for point in series if dt.date.fromisoformat(point.date) <= day_key]
    if not past:
        return profile.weight_kg, WeightSource.PROFILE_ARG, None
    latest = max(past, key=lambda point: point.date)
    return latest.weight_kg, WeightSource.PROFILE_SERIES, latest.weight_kg - profile.weight_kg


def _observed_trend_kg_per_week(points: list[WeightPoint]) -> float:
    """Найменші квадрати по датованих вимірюваннях, кг/тиждень.

    Не «останнє мінус перше»: два крайні вимірювання несли б усю оцінку, а добовий шум
    ваги (вода, вміст ШКТ) більший за тижневу реальну зміну. Нахил по всіх точках
    використовує кожне вимірювання й не залежить від того, чи людина зважилась саме
    в перший і останній день вікна.
    """
    days = [dt.date.fromisoformat(point.date).toordinal() for point in points]
    origin = min(days)
    xs = [float(day - origin) for day in days]
    ys = [point.weight_kg for point in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:  # всі вимірювання одного дня — нахилу не існує
        return 0.0
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    return covariance / variance * 7


def _trend_confidence(points: list[WeightPoint], span_days: int, window_days: int) -> TrendConfidence:
    """Довіра до калібрування — функція густини й покриття вікна, не якості підгонки.

    R² тут був би оманливим: на шести точках майже будь-який тренд «підганяється добре».
    Питання не «наскільки гладка лінія», а «скільки днів вікна вона взагалі бачила».
    """
    if len(points) >= window_days / 2 and span_days >= window_days - 1:
        return TrendConfidence.HIGH
    if len(points) >= 3 and span_days >= 7:
        return TrendConfidence.MEDIUM
    return TrendConfidence.LOW


def _kcal(value: float) -> float:
    """Кілокалорії на виході — цілі. Дробова частина тут — шум приладу, не точність."""
    return float(round(value))


def register(srv: MCPServer) -> None:
    """Вішає рівно один туліс на переданий сервер."""

    @srv.tool(
        name="evaluate_daily_energy_model",
        description=MODEL_FACING_DESCRIPTION,
        structured_output=True,
    )
    def evaluate_daily_energy_model(
        date: Annotated[
            str,
            Field(
                pattern=DATE_PATTERN,
                description="Day to evaluate, YYYY-MM-DD. Matched against the local date of Whoop `Wake onset`, so a Whoop cycle that began the previous evening still belongs to this date.",
            ),
        ],
        profile: Annotated[
            EnergyProfile,
            Field(description="Anthropometrics and goal, as declared in the user's profile note and passed in as typed arguments. A missing field fails the call instead of substituting a population average."),
        ],
        intake: Annotated[
            IntakeTotals,
            Field(description="Day totals from resolved food entries. Call this tool after resolution: partial intake produces a misleading remainder."),
        ],
        policy: Annotated[
            EnergyPolicy,
            Field(description="User-declared deficit policy. Every field is optional and defaulted; the defaults in force are echoed back in `policy_effective`."),
        ] = EnergyPolicy(),
        weight_series: Annotated[
            list[WeightPoint],
            Field(description="Dated weight measurements from the user's profile note, used to calibrate the model against the observed trend. Optional: an empty series is not an error, it yields `reconciliation: null` plus a TREND_WINDOW_TOO_SHORT flag. Whoop publishes no weight column at all, so this is the only source of an observed trend."),
        ] = [],
    ) -> DailyEnergyModelResult:
        effective = EnergyPolicyEffective(**policy.model_dump())
        day_key = _day_key(date)
        flags: list[EnergyFlag] = []

        weight_used, weight_source, weight_gap = _weight_in_force(profile, weight_series, day_key)
        if weight_gap is not None and abs(weight_gap) > WEIGHT_DISAGREEMENT_KG:
            flags.append(
                EnergyFlag(
                    code=EnergyFlagCode.WEIGHT_SOURCE_DISAGREEMENT,
                    detail=(
                        f"найсвіжіше вимірювання серії {weight_used:g} кг розходиться з "
                        f"profile.weight_kg {profile.weight_kg:g} кг на {abs(weight_gap):.1f} кг "
                        f"(> {WEIGHT_DISAGREEMENT_KG:g}); у рівняння пішло датоване вимірювання, "
                        "поле профілю схоже на застаріле"
                    ),
                )
            )
        mifflin_24h = _mifflin_bmr_24h(profile, weight_used)
        reads_csv = policy.expenditure_model is not ExpenditureModel.MIFFLIN_ONLY

        if reads_csv:
            cycle, two_cycles = _select_cycle(day_key, policy.strict_cycles)
            if two_cycles:
                flags.append(
                    EnergyFlag(
                        code=EnergyFlagCode.TWO_CYCLES_FOR_DATE,
                        detail=(
                            f"дата {day_key.isoformat()} несе два повні цикли; узятий найдовший "
                            f"({cycle.cycle_hours:.2f} год), решта проігнорована"
                        ),
                    )
                )
            # Повний цикл за визначенням має і кінець, і тотал, тому дефолтів на None тут
            # немає: нуль замість тривалості дав би BMR 0, тобто тихо зіпсований результат
            # там, де потрібне гучне падіння.
            cycle_hours = cycle.cycle_hours
            # Прорейт саме тут і є відповіддю на «звідки 1703, якщо Mifflin дає 1751»:
            # рядок Whoop — цикл від засинання до засинання, а не 24 години.
            bmr_out = _kcal(mifflin_24h * cycle_hours / 24)
            unit_detected = EnergyUnit(loaders.whoop_energy_unit())
            cycle_source = CycleSource.WHOOP_CYCLE
            cycle_key = cycle.day_key.isoformat()
            recovery_pct = cycle.recovery_pct
            whoop_total_out: float | None = _kcal(cycle.energy_kcal)
            cycle_start_local = _local(cycle.cycle_start)
            cycle_end_local = _local(cycle.cycle_end)
            cycle_hours_out: float | None = round(cycle_hours, 2)
            prorated = True
        else:
            bmr_out = _kcal(mifflin_24h)
            unit_detected = None
            cycle_source = CycleSource.MIFFLIN_FALLBACK
            cycle_key = day_key.isoformat()
            recovery_pct = None
            whoop_total_out = None
            cycle_start_local = cycle_end_local = None
            cycle_hours_out = None
            prorated = False

        # Порядок гілок несе інваріант: `mifflin_only` — єдиний режим без CSV, тому в
        # решті гілок `whoop_total_out` уже не None і дефолт на нуль ніде не потрібен.
        if policy.expenditure_model is ExpenditureModel.MIFFLIN_ONLY:
            # Рівняння без даних дня: тотал і залишок — null, бо нічого не читалося.
            # Множника активності тут немає свідомо. §5.2 описує режим як «ignores the CSV
            # and uses the equation alone», а рівняння Mifflin-St Jeor дає саме базальну
            # величину; будь-який коефіцієнт активності був би десятою політичною
            # константою — якої немає ні у вхідній схемі, ні в `policy_effective`, — тобто
            # прихованим числом, яке власний model-facing опис туліса прямо заперечує.
            # На дні-фолбеку витрати оголошуються базальними, а не домноженими навмання.
            activity_out: float | None = None
            tdee_out = bmr_out
        else:
            # Залишок рахується з уже округленого BMR, тому в самому виході
            # whoop_total = bmr + activity сходиться до кілокалорії, а не приблизно.
            residual_raw = whoop_total_out - bmr_out
            # Кламп, а не негативна активність: витратити менше за власний базальний
            # рівень неможливо, тому це розходження двох базальних моделей, і воно
            # оголошується флагом замість того, щоб тихо зменшити витрати. Схема ставить
            # `activity_residual_kcal` ge=0 і дозволяє null ЛИШЕ коли тотала не було
            # взагалі, тому обидва режими з тоталом публікують число, а не null.
            clamped = residual_raw < 0
            activity_out = 0.0 if clamped else residual_raw
            if policy.expenditure_model is ExpenditureModel.WHOOP_TDEE:
                # Тотал як є — саме це й означає режим: розкладання не входить у бюджет,
                # воно лише повідомляється.
                tdee_out = whoop_total_out
            else:
                tdee_out = bmr_out if clamped else bmr_out + residual_raw
            if clamped:
                flags.append(
                    EnergyFlag(
                        code=EnergyFlagCode.ACTIVITY_RESIDUAL_NEGATIVE,
                        detail=(
                            f"Whoop-тотал {whoop_total_out:.0f} ккал нижчий за власний BMR "
                            f"{bmr_out:.0f} ккал на {abs(residual_raw):.0f} ккал; залишок активності "
                            "клампнутий на 0, і "
                            + (
                                "TDEE лишився Whoop-тоталом, як того вимагає whoop_tdee"
                                if policy.expenditure_model is ExpenditureModel.WHOOP_TDEE
                                else "TDEE узятий рівним BMR"
                            )
                        ),
                    )
                )

        # ── ціль ──
        recovery_is_low = recovery_pct is not None and recovery_pct < policy.recovery_threshold_pct
        if recovery_is_low:
            # Низький recovery має пріоритет над явно переданим дефіцитом: `target_deficit_kcal`
            # описаний як дефіцит «на звичайний день», і це гілка не звичайного дня.
            deficit_magnitude = policy.low_recovery_deficit_kcal
            reason = TargetReason.LOW_RECOVERY
        else:
            deficit_magnitude = policy.target_deficit_kcal
            # Те саме число з двох різних причин — і причина важливіша за число: явно
            # переданий дефіцит це `user_override`, той самий дефолт без передачі — `default`.
            reason = (
                TargetReason.USER_OVERRIDE
                if "target_deficit_kcal" in policy.model_fields_set
                else TargetReason.DEFAULT
            )
        deficit_applied = int(round(deficit_magnitude * _GOAL_SIGN[profile.goal]))

        # ── залишок бюджету ──
        # Та сама вага, що пішла в рівняння: підлога оголошена в грамах НА КІЛОГРАМ, тому
        # два різні кілограми в одному виклику дали б поріг, який не сходиться ні з BMR,
        # ні з `bmr_basis.weight_kg_used`.
        protein_floor_g = policy.protein_floor_g_per_kg * weight_used
        fibre_target_g = float(int(FIBRE_G_PER_1000_KCAL * tdee_out / 1000))
        remaining = Remaining(
            kcal=_kcal(tdee_out - deficit_applied - intake.kcal),
            protein_g=float(round(protein_floor_g - intake.protein_g)),
            fiber_g=float(round(fibre_target_g - intake.fiber_g)),
        )

        if intake.protein_g < protein_floor_g:
            flags.append(
                EnergyFlag(
                    code=EnergyFlagCode.PROTEIN_FLOOR_BREACH,
                    detail=(
                        f"{intake.protein_g:g} г = {intake.protein_g / weight_used:.2f} г/кг, "
                        f"поріг {policy.protein_floor_g_per_kg:g} г/кг "
                        f"({protein_floor_g:.0f} г при {weight_used:g} кг)"
                    ),
                )
            )

        underlog_threshold = bmr_out * policy.underlog_ratio
        if intake.kcal < underlog_threshold:
            flags.append(
                EnergyFlag(
                    code=EnergyFlagCode.UNDERLOG_SUSPECTED,
                    detail=(
                        f"спожите {intake.kcal:g} ккал нижче BMR {bmr_out:.0f} × "
                        f"{policy.underlog_ratio:g} = {underlog_threshold:.0f} ккал — твердження про "
                        "повноту журналу, не про людину"
                    ),
                )
            )

        # ── калібрування трендом ваги ──
        # Спостережена сторона — датовані вимірювання з `profile.md` (у Whoop колонки ваги
        # немає, перевірено на реальному експорті). Передбачена — баланс ЦЬОГО дня,
        # екстраполований на вікно: історії споживання у вході немає, а брати її з леджера
        # означало б дати цьому тулісу друге джерело даних і зламати «side effects: none».
        # Межа названа у схемі `Reconciliation`, а не замовчана.
        #
        # Двох вимірювань замало не тому, що математика не працює, а тому що добовий шум
        # ваги більший за тижневу реальну зміну. Замало → блок порожній із названою
        # причиною: порожній успіх, а не збій і не нулі.
        window_start = day_key - dt.timedelta(days=policy.trend_window_days - 1)
        in_window = sorted(
            (
                point
                for point in weight_series
                if window_start <= dt.date.fromisoformat(point.date) <= day_key
            ),
            key=lambda point: point.date,
        )
        span_days = (
            0
            if not in_window
            else (
                dt.date.fromisoformat(in_window[-1].date)
                - dt.date.fromisoformat(in_window[0].date)
            ).days
        )
        reconciliation: Reconciliation | None = None
        if len(in_window) >= 2 and span_days >= MIN_TREND_SPAN_DAYS:
            observed = round(_observed_trend_kg_per_week(in_window), 2)
            # Оголошений план, а не баланс цього дня. Вікно ваги — два тижні, а споживання
            # у вході рівно одне: екстраполяція одного дня на вікно дає артефакт (день
            # переїдання → «+0.68 кг/тиж» і залишок під −1300 ккал/добу). Стала політика
            # діє на все вікно за побудовою, тому питання стає осмисленим: чи дає план той
            # тренд, який обіцяє. І це `target_deficit_kcal`, а не `deficit_kcal_applied`:
            # зрізаний дефіцит дня низького recovery — поправка на день, а не план.
            plan_kcal_per_day = policy.target_deficit_kcal * _GOAL_SIGN[profile.goal]
            predicted = round(-plan_kcal_per_day * 7 / policy.energy_density_kcal_per_kg, 2)
            reconciliation = Reconciliation(
                observed_trend_kg_per_week=observed,
                predicted_trend_kg_per_week=predicted,
                # Залишок рахується з ОПУБЛІКОВАНИХ, уже округлених трендів, а не з
                # внутрішніх: інакше «звідки +103» не сходиться на числах, які видно на
                # екрані, а це єдина причина, чому обидва тренди взагалі у виході.
                # Ціна — квантування до 0.01 кг/тиж (≈11 ккал/добу) у величині, чия
                # довіра й так `medium`; вигода — вихід, замкнутий на себе.
                #
                # Знак: обидва тренди негативні на схудненні, тому «худне повільніше за
                # передбачене» = observed вище за predicted = позитивний залишок, і саме
                # це означає «витрати завищені або лог занижений».
                residual_kcal_per_day=_kcal(
                    (observed - predicted) * policy.energy_density_kcal_per_kg / 7
                ),
                days_used=span_days,
                confidence=_trend_confidence(in_window, span_days, policy.trend_window_days),
            )
        else:
            # «Не читалося» і «нуль» — різні твердження, тому режим без CSV каже саме це,
            # а не «0 циклів у вікні», що читалося б як факт про дані.
            if reads_csv:
                window = loaders.whoop_window(day_key, policy.trend_window_days)
                expenditure_side = f"{len(window)} повних циклів витрат"
            else:
                expenditure_side = "цикли витрат не читалися (mifflin_only)"
            if not in_window:
                weight_side = (
                    "0 датованих вимірювань ваги у вікні — калібрування не робиться"
                )
            else:
                weight_side = (
                    f"{len(in_window)} вимірювань ваги на проміжку {span_days} дн., "
                    f"потрібно щонайменше 2 на {MIN_TREND_SPAN_DAYS} дн. — добовий шум ваги "
                    "більший за тижневу реальну зміну, тому нахил не публікується"
                )
            flags.append(
                EnergyFlag(
                    code=EnergyFlagCode.TREND_WINDOW_TOO_SHORT,
                    detail=f"вікно {policy.trend_window_days} дн.: {expenditure_side}, {weight_side}",
                )
            )

        return DailyEnergyModelResult(
            date=date,
            cycle_key=cycle_key,
            cycle_source=cycle_source,
            expenditure=Expenditure(
                model=policy.expenditure_model,
                bmr_kcal=bmr_out,
                whoop_total_kcal=whoop_total_out,
                activity_residual_kcal=None if activity_out is None else _kcal(activity_out),
                tdee_kcal=_kcal(tdee_out),
                unit_detected=unit_detected,
                cycle_start_local=cycle_start_local,
                cycle_end_local=cycle_end_local,
                cycle_hours=cycle_hours_out,
                bmr_basis=BmrBasis(
                    weight_kg_used=weight_used,
                    weight_source=weight_source,
                    prorated_to_cycle=prorated,
                ),
            ),
            reconciliation=reconciliation,
            target=Target(
                deficit_kcal_applied=deficit_applied,
                reason=reason,
                recovery_pct=recovery_pct,
            ),
            remaining=remaining,
            flags=flags,
            policy_effective=effective,
        )
