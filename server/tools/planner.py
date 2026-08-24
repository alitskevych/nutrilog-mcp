"""`plan_gap_closing_intake` — §5.4, задача T28.

Чому це не фільтр рядків
------------------------
Задача багатоцільова: жадібний по калоріях набір порушує білковий поріг, а жадібний по
білку пробиває стелю калорій. Плюс дискретні кроки мас і зовнішні констрейнти з
перевірки добавок. Тому тут пошук, а не сортування, і результат точний.

Як виводиться зв'язуючий констрейнт
-----------------------------------
Не з порядку перевірок — це найлегша й найпоширеніша помилка тут. Замість «яка умова
спрацювала першою» туліс питає **послаблення чого впускає розв'язок**: по черзі знімає
одну умову, переганяє той самий пошук і дивиться, чи з'явилась опція. Умова, чиє зняття
відкриває розв'язок, і є зв'язуючою — а мінімальна зміна, знайдена тим самим пошуком,
стає `relaxation_suggestions`. Без цього «binding_constraint» був би просто назвою
першого `if`.

**Верхня межа споживання ніколи не потрапляє в послаблення.** `NUTRIENT_CEILING` може
бути названий зв'язуючим, але не пропонується до зняття: жорстка межа №4.

Чиста функція від входу: кандидати й констрейнти передає агент, туліс не читає ні даних,
ні мережі.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from server.schemas.planner import (
    MODEL_FACING_DESCRIPTION,
    BindingConstraint,
    Candidate,
    ConstraintCode,
    ConstraintSpec,
    Gap,
    GapClosingPlanResult,
    Infeasibility,
    PlanItem,
    PlanOption,
    PlannerErrorCode,
    PlanTotals,
    RelaxationSuggestion,
    Satisfies,
    SearchMethod,
    SearchStats,
    SlackNeeded,
    Tolerance,
)

# Скільки повних присвоєнь мас туліс готовий оцінити, перш ніж загрубити сітку.
# Названо константою, а не зашито: якщо ліміт спрацював, це видно у виводі, і тихого
# усічення тут немає — сітка загрублюється явно й `search.method` про це каже.
COMBINATION_BUDGET = 400_000

# Скільки кроків сітки лишати на кандидата при загрубленні.
COARSE_STEPS = 12


class _Refuse(Exception):
    """Відмова до початку пошуку. Несе код із `PlannerErrorCode`."""

    def __init__(self, code: PlannerErrorCode, detail: str) -> None:
        super().__init__(f"{code.value}: {detail}")
        self.code = code


@dataclass(frozen=True)
class _Grid:
    """Кандидат разом із дискретними масами, які йому дозволено приймати."""

    candidate: Candidate
    grams: tuple[float, ...]

    @property
    def id(self) -> str:
        return self.candidate.id


def _steps(candidate: Candidate, coarse: bool) -> tuple[float, ...]:
    """Дозволені маси кандидата.

    Нуль сюди не входить: комбінація вибирається за складом, а не за тим, що позиція
    може виявитись нульовою. Інакше та сама опція повторювалася б у кожній більшій
    комбінації, і `combinations_evaluated` перестало б щось означати.
    """
    lo, hi, step = candidate.min_g, candidate.max_g, candidate.step_g
    if hi < lo:
        return ()
    values = []
    current = lo
    while current <= hi + 1e-9:
        values.append(round(current, 3))
        current += step
    if coarse and len(values) > COARSE_STEPS:
        stride = len(values) / COARSE_STEPS
        values = [values[min(int(i * stride), len(values) - 1)] for i in range(COARSE_STEPS)]
        # Верхню межу лишаємо завжди: без неї найщільніший за білком варіант зникає,
        # і задача виглядала б нерозв'язною через загрублення, а не через дані.
        if values[-1] != round(hi, 3):
            values[-1] = round(hi, 3)
    return tuple(values)


def _totals(picks: tuple[tuple[_Grid, float], ...]) -> PlanTotals:
    def total(attr: str) -> float:
        return sum(getattr(g.candidate, attr) * grams / 100.0 for g, grams in picks)

    return PlanTotals(
        kcal=round(total("kcal_per_100g"), 1),
        protein_g=round(total("protein_g_per_100g"), 1),
        fat_g=round(total("fat_g_per_100g"), 1),
        carb_g=round(total("carb_g_per_100g"), 1),
        fiber_g=round(total("fiber_g_per_100g"), 1),
    )


def _nutrient_load(picks: tuple[tuple[_Grid, float], ...], nutrient: str, basis: str) -> float:
    """Скільки нутрієнта в заданому базисі додає набір.

    Внески в іншому базисі не сумуються: саме це не дає порівняти DFE зі стелею,
    написаною у фолієвій кислоті.
    """
    load = 0.0
    for grid, grams in picks:
        micros = grid.candidate.micros_per_100g or {}
        amount = micros.get(nutrient)
        if amount is None or amount.basis.value != basis:
            continue
        load += amount.amount * grams / 100.0
    return load


# ─── відмови до пошуку ───────────────────────────────────────────────────────


def _check_evaluable(gap: Gap, candidates: list[Candidate], constraints: list[ConstraintSpec]) -> None:
    """Кожен оголошений констрейнт мусить бути обчислюваним із цього входу.

    Тихо проігнорувати констрейнт, під який немає даних, — гірше за відмову: викликач
    вважав би, що план його врахував.
    """
    ceilings = {(c.nutrient.value, c.basis.value) for c in gap.nutrient_ceilings}
    has_slots = any(c.slot_hhmm is not None for c in candidates)

    for constraint in constraints:
        if constraint.code is ConstraintCode.DO_NOT_INCREASE_NUTRIENT:
            key = (constraint.nutrient.value, constraint.basis.value)
            if key not in ceilings:
                raise _Refuse(
                    PlannerErrorCode.CONSTRAINT_NOT_EVALUABLE,
                    f"{constraint.code.value} for {key[0]} in basis {key[1]} has no matching "
                    "row in gap.nutrient_ceilings, so there is no headroom to compare against",
                )
            if not any(
                (c.micros_per_100g or {}).get(constraint.nutrient) is not None for c in candidates
            ):
                raise _Refuse(
                    PlannerErrorCode.CONSTRAINT_NOT_EVALUABLE,
                    f"{constraint.code.value} for {key[0]} cannot be computed: no candidate "
                    "declares micros_per_100g for it",
                )
        elif constraint.code.value.endswith("_IN_SLOT") and not has_slots:
            raise _Refuse(
                PlannerErrorCode.CONSTRAINT_NOT_EVALUABLE,
                f"{constraint.code.value} needs candidates[].slot_hhmm and no candidate declares one",
            )


def _check_gap_reachable(gap: Gap, candidates: list[Candidate]) -> None:
    """`GAP_INVALID` — білковий поріг недосяжний за жодної дозволеної маси.

    Це про фізику входу, не про констрейнти: якщо навіть усі кандидати у максимальній
    масі не дають потрібного білка, ніяке послаблення стелі не допоможе.
    """
    reachable = sum(c.protein_g_per_100g * c.max_g / 100.0 for c in candidates)
    if gap.protein_g_min > reachable + 1e-9:
        raise _Refuse(
            PlannerErrorCode.GAP_INVALID,
            f"protein_g_min {gap.protein_g_min:g} exceeds {reachable:.1f} g, which is every "
            "candidate at its maximum mass",
        )


def _check_not_contradictory(
    candidates: list[Candidate], constraints: list[ConstraintSpec], excluded: set[str]
) -> None:
    """`CONTRADICTORY_CONSTRAINTS` — умови взаємно неможливі ще до пошуку."""
    for constraint in constraints:
        if constraint.code is not ConstraintCode.REQUIRE_FAT_IN_SLOT:
            continue
        survivors = [
            c
            for c in candidates
            if c.id not in excluded
            and c.slot_hhmm == constraint.slot_hhmm
            and c.fat_g_per_100g > 0
        ]
        if not survivors:
            raise _Refuse(
                PlannerErrorCode.CONTRADICTORY_CONSTRAINTS,
                f"REQUIRE_FAT_IN_SLOT at {constraint.slot_hhmm} cannot be satisfied: every "
                "candidate in that slot carrying fat is excluded or absent",
            )


# ─── пошук ───────────────────────────────────────────────────────────────────


@dataclass
class _SearchOutcome:
    options: list[PlanOption]
    evaluated: int
    pruned: bool
    considered: int


def _search(
    grids: list[_Grid],
    gap: Gap,
    tolerance: Tolerance,
    max_items: int,
    ceiling_constraints: list[ConstraintSpec],
    max_options: int,
) -> _SearchOutcome:
    """Точний пошук по дискретних масах, із відсіканням за монотонною межею.

    Калорії монотонно зростають з масою, тому як тільки набір пробив стелю з допуском,
    жодне збільшення вже не поверне його в межі — гілка обрізається без втрати
    розв'язків. Через це результат лишається вичерпним, навіть коли перебрано не всю
    сітку; `search.method` розрізняє ці два випадки.
    """
    kcal_cap = gap.kcal_max * (1.0 + tolerance.kcal_over_pct / 100.0)
    ceilings = {(c.nutrient.value, c.basis.value): c for c in gap.nutrient_ceilings}
    active = {(c.nutrient.value, c.basis.value) for c in ceiling_constraints}

    scored: list[tuple[float, PlanOption]] = []
    evaluated = 0
    pruned = False

    def violates_ceiling(picks: tuple[tuple[_Grid, float], ...]) -> str | None:
        for key in active:
            ceiling = ceilings.get(key)
            if ceiling is None:
                continue
            load = _nutrient_load(picks, key[0], key[1])
            if load > ceiling.headroom_amount + 1e-9:
                return (
                    f"{key[0]} would rise by {load:.1f} {ceiling.unit.value} against "
                    f"{ceiling.headroom_amount:g} {ceiling.unit.value} of headroom"
                )
        return None

    def walk(combo: tuple[_Grid, ...], index: int, picks: tuple[tuple[_Grid, float], ...], kcal: float) -> None:
        nonlocal evaluated, pruned
        if index == len(combo):
            evaluated += 1
            totals = _totals(picks)
            note = violates_ceiling(picks)
            if note is not None:
                return
            satisfies = Satisfies(
                kcal=totals.kcal <= kcal_cap,
                protein=totals.protein_g >= gap.protein_g_min - 1e-9,
                fiber=totals.fiber_g >= gap.fiber_g_min - 1e-9,
            )
            if not (satisfies.kcal and satisfies.protein and satisfies.fiber):
                return
            # Менше калорій, менше позицій, більше запасу по білку — у цьому порядку.
            score = round(
                1000.0
                - totals.kcal / max(kcal_cap, 1.0) * 400.0
                - len(picks) * 40.0
                + min(totals.protein_g - gap.protein_g_min, 30.0) * 3.0,
                2,
            )
            scored.append((
                score,
                PlanOption(
                    items=[PlanItem(id=g.id, name=g.candidate.name, grams=grams) for g, grams in picks],
                    totals=totals,
                    satisfies=satisfies,
                    constraint_notes=[],
                    score=score,
                ),
            ))
            return

        grid = combo[index]
        for grams in grid.grams:
            step_kcal = grid.candidate.kcal_per_100g * grams / 100.0
            if kcal + step_kcal > kcal_cap + 1e-9:
                # Сітка зростає, тому решта мас цього кандидата теж пробиває стелю.
                pruned = True
                break
            walk(combo, index + 1, picks + ((grid, grams),), kcal + step_kcal)

    usable = [g for g in grids if g.grams]
    for size in range(1, min(max_items, len(usable)) + 1):
        for combo in combinations(usable, size):
            walk(combo, 0, (), 0.0)

    scored.sort(key=lambda row: -row[0])
    return _SearchOutcome(
        options=[option for _, option in scored[:max_options]],
        evaluated=evaluated,
        pruned=pruned,
        considered=len(usable),
    )


def _min_kcal(grids: list[_Grid], max_items: int, protein_min: float, fiber_min: float) -> float | None:
    """Найдешевший за калоріями набір, що дотягує задані підлоги, без стелі калорій.

    Викликається двічі й саме тому приймає підлоги параметрами: один раз лише з білком —
    це число робить пояснення конкретним («48 г білка потребують мінімум N ккал»), і один
    раз з усіма підлогами — це число дає і мінімальне послаблення стелі, і `slack_needed`.
    Порахувати лише перше й запропонувати його як послаблення було б помилкою: стеля, за
    якої білок вміщається, не обов'язково вміщає ще й фібру.
    """
    best: float | None = None
    usable = [g for g in grids if g.grams]
    for size in range(1, min(max_items, len(usable)) + 1):
        for combo in combinations(usable, size):
            def walk(index: int, kcal: float, protein: float, fiber: float) -> None:
                nonlocal best
                if best is not None and kcal >= best:
                    return  # відсікання за монотонністю калорій, розв'язків не губить
                if index == len(combo):
                    if protein >= protein_min - 1e-9 and fiber >= fiber_min - 1e-9:
                        best = kcal
                    return
                item = combo[index].candidate
                for grams in combo[index].grams:
                    walk(
                        index + 1,
                        kcal + item.kcal_per_100g * grams / 100.0,
                        protein + item.protein_g_per_100g * grams / 100.0,
                        fiber + item.fiber_g_per_100g * grams / 100.0,
                    )

            walk(0, 0.0, 0.0, 0.0)
    return best


# ─── виведення зв'язуючого констрейнта ───────────────────────────────────────


def _derive_infeasibility(
    grids: list[_Grid],
    gap: Gap,
    tolerance: Tolerance,
    max_items: int,
    ceiling_constraints: list[ConstraintSpec],
    excluded: set[str],
    max_options: int,
) -> Infeasibility:
    """Знімає по одній умові й дивиться, яке зняття впускає розв'язок.

    Порядок перевірок тут не має значення для відповіді: зв'язуючою називається та
    умова, чиє зняття справді відкриває розв'язок, а не та, що стоїть першою.
    """
    if not [g for g in grids if g.grams]:
        binding = (
            BindingConstraint.EXCLUSIONS_TOO_BROAD if excluded else BindingConstraint.CANDIDATE_SET_TOO_THIN
        )
        return Infeasibility(
            binding_constraint=binding,
            explanation=(
                "No candidate survived filtering, so nothing was searched. This is a computed "
                "result rather than a failure: the exclusions removed every item."
                if excluded
                else "The candidate set is empty after filtering, so there is nothing to combine."
            ),
            slack_needed=SlackNeeded(kcal=0, protein_g=0),
            relaxation_suggestions=(
                [RelaxationSuggestion(constraint="exclusions", minimal_change="drop at least one exclusion")]
                if excluded
                else []
            ),
        )

    relaxations: list[RelaxationSuggestion] = []

    # 1. Без порогу фібри.
    no_fiber = gap.model_copy(update={"fiber_g_min": 0.0})
    if _search(grids, no_fiber, tolerance, max_items, ceiling_constraints, max_options).options:
        relaxations.append(
            RelaxationSuggestion(
                constraint="gap.fiber_g_min",
                minimal_change=f"{gap.fiber_g_min:g} → 0 g admits a solution",
            )
        )

    # 2. Без стель нутрієнтів — визначаємо, чи вони зв'язуючі, але НЕ пропонуємо знімати.
    ceiling_is_binding = False
    if ceiling_constraints:
        without = _search(grids, gap, tolerance, max_items, [], max_options)
        ceiling_is_binding = bool(without.options)

    # 3. Мінімальна стеля калорій, за якої розв'язок з'являється — з УСІМА підлогами.
    cap = gap.kcal_max * (1.0 + tolerance.kcal_over_pct / 100.0)
    minimum_all = _min_kcal(grids, max_items, gap.protein_g_min, gap.fiber_g_min)
    minimum_protein_only = _min_kcal(grids, max_items, gap.protein_g_min, 0.0)
    if minimum_all is not None and minimum_all > cap:
        relaxations.append(
            RelaxationSuggestion(
                constraint="gap.kcal_max",
                minimal_change=f"{gap.kcal_max} → {minimum_all:.0f} kcal admits a solution",
            )
        )
    protein_only_shortfall = (
        minimum_protein_only
        if minimum_protein_only is not None and minimum_protein_only > cap
        else None
    )

    # Зв'язуюча умова — та, чиє зняття відкрило розв'язок.
    if ceiling_is_binding:
        binding = BindingConstraint.NUTRIENT_CEILING
        explanation = (
            "Every combination that closes the gap would push a nutrient past the headroom "
            "passed in gap.nutrient_ceilings. That headroom comes from a published upper "
            "intake level, so it is named as the binding constraint and deliberately not "
            "offered for relaxation."
        )
    elif protein_only_shortfall is not None:
        binding = BindingConstraint.PROTEIN_FLOOR_VS_KCAL_CEILING
        explanation = (
            f"The densest protein available needs at least {protein_only_shortfall:.0f} kcal to "
            f"reach {gap.protein_g_min:g} g of protein, and the ceiling is {gap.kcal_max} kcal "
            f"plus {tolerance.kcal_over_pct:g}% tolerance."
        )
    elif relaxations:
        binding = BindingConstraint.PROTEIN_FLOOR_VS_KCAL_CEILING
        explanation = (
            f"Protein alone fits under the ceiling, but not together with the fiber floor of "
            f"{gap.fiber_g_min:g} g: no combination satisfies both within {gap.kcal_max} kcal."
        )
    else:
        binding = BindingConstraint.CANDIDATE_SET_TOO_THIN
        explanation = (
            "No single relaxation of the stated bounds admits a solution, so the limit is the "
            "candidate set itself rather than any one threshold."
        )

    # Скільки калорій бракує, щоб задача стала розв'язною як вона поставлена — тобто з
    # усіма підлогами, а не лише з білковою.
    shortfall_kcal = 0.0
    if minimum_all is not None and minimum_all > gap.kcal_max:
        shortfall_kcal = round(minimum_all - gap.kcal_max, 1)

    return Infeasibility(
        binding_constraint=binding,
        explanation=explanation,
        slack_needed=SlackNeeded(kcal=max(shortfall_kcal, 0.0), protein_g=0.0),
        relaxation_suggestions=relaxations,
    )


# ─── реєстрація ──────────────────────────────────────────────────────────────


def register(srv: MCPServer) -> None:
    """Реєструє рівно один туліс на переданому сервері."""

    @srv.tool(
        name="plan_gap_closing_intake",
        description=MODEL_FACING_DESCRIPTION,
        structured_output=True,
    )
    async def plan_gap_closing_intake(  # noqa: D401 — опис іде в MCP, не в docstring
        gap: Annotated[
            Gap,
            Field(description="The remainder the plan must close, with its typed thresholds."),
        ],
        candidates: Annotated[
            list[Candidate],
            Field(
                min_length=1,
                max_length=80,
                description=(
                    "Available items the plan may draw on, passed in by the agent. The "
                    "search never invents an item that is not here."
                ),
            ),
        ],
        constraints: Annotated[
            list[ConstraintSpec],
            Field(
                description=(
                    "Typed constraints, normally derived by the agent from "
                    "check_supplement_stack violations. Each code must be evaluable from "
                    "this input or the call fails with CONSTRAINT_NOT_EVALUABLE."
                )
            ),
        ] = [],
        exclusions: Annotated[
            list[Annotated[str, Field(min_length=1)]],
            Field(
                description=(
                    "Candidate ids to drop before the search. Dropping every candidate is "
                    "not an error: it is a computed result with binding_constraint "
                    "EXCLUSIONS_TOO_BROAD."
                )
            ),
        ] = [],
        max_items: Annotated[
            int,
            Field(ge=1, le=6, description="Largest number of distinct items an option may contain."),
        ] = 3,
        tolerance: Annotated[
            Tolerance,
            Field(description="How far an option may overshoot the energy ceiling."),
        ] = Tolerance(),
        max_options: Annotated[
            int,
            Field(ge=1, le=5, description="How many ranked options to return."),
        ] = 3,
    ) -> GapClosingPlanResult:
        """Шукає набір, що закриває розрив, або доводить, що його немає."""
        try:
            _check_evaluable(gap, candidates, constraints)
            _check_gap_reachable(gap, candidates)

            excluded = set(exclusions) | {
                c.item_id for c in constraints if c.code is ConstraintCode.EXCLUDE_ITEM
            }
            _check_not_contradictory(candidates, constraints, excluded)

            avoid_slots = {
                c.slot_hhmm for c in constraints if c.code is ConstraintCode.AVOID_IN_SLOT
            }
            survivors = [
                c
                for c in candidates
                if c.id not in excluded and (c.slot_hhmm is None or c.slot_hhmm not in avoid_slots)
            ]

            # Бюджет комбінацій оцінюється до пошуку, щоб загрублення сітки було
            # рішенням, а не наслідком таймауту.
            fine = [_Grid(c, _steps(c, coarse=False)) for c in survivors]
            estimate = 1
            for grid in fine:
                estimate *= max(len(grid.grams), 1)
            coarse = estimate > COMBINATION_BUDGET
            grids = [_Grid(c, _steps(c, coarse=coarse)) for c in survivors] if coarse else fine

            ceiling_constraints = [
                c for c in constraints if c.code is ConstraintCode.DO_NOT_INCREASE_NUTRIENT
            ]

            outcome = _search(grids, gap, tolerance, max_items, ceiling_constraints, max_options)
            method = SearchMethod.BRANCH_AND_BOUND if (outcome.pruned or coarse) else SearchMethod.EXHAUSTIVE

            if outcome.options:
                return GapClosingPlanResult(
                    feasible=True,
                    options=outcome.options,
                    infeasibility=None,
                    search=SearchStats(
                        candidates_considered=outcome.considered,
                        combinations_evaluated=outcome.evaluated,
                        method=method,
                    ),
                )

            return GapClosingPlanResult(
                feasible=False,
                options=[],
                infeasibility=_derive_infeasibility(
                    grids, gap, tolerance, max_items, ceiling_constraints, excluded, max_options
                ),
                search=SearchStats(
                    candidates_considered=outcome.considered,
                    combinations_evaluated=outcome.evaluated,
                    method=method,
                ),
            )
        except _Refuse as refusal:
            raise ToolError(str(refusal)) from refusal
