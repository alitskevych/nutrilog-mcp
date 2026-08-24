"""Реєстрація туліса `plan_gap_closing_intake` (§5.4).

Параметри оголошені верхнім рівнем, а не одним об'єктом-обгорткою: `inputSchema`
будується зі сигнатури, тому єдиний параметр-об'єкт дав би контрактну таблицю з одним
рядком `payload` замість семи оголошених входів.

Побічних ефектів немає: кандидати й констрейнти передає агент, туліс не читає ні
файлів, ні мережі.
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from server.schemas.planner import (
    MODEL_FACING_DESCRIPTION,
    BindingConstraint,
    Candidate,
    ConstraintSpec,
    Gap,
    GapClosingPlanResult,
    Infeasibility,
    SearchMethod,
    SearchStats,
    SlackNeeded,
    Tolerance,
)


def register(srv: MCPServer) -> None:
    """Реєструє рівно один туліс на переданому сервері."""

    @srv.tool(
        name="plan_gap_closing_intake",
        description=MODEL_FACING_DESCRIPTION,
        structured_output=True,
    )
    def plan_gap_closing_intake(
        gap: Annotated[
            Gap,
            Field(description="The remaining budget the plan must close: energy ceiling, protein and fiber floors."),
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
        # Списки-дефолти безпечні: pydantic віддає кожному виклику власну копію
        # дефолта, тому спільний літерал не переживає виклик.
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
        """Заглушка контракту: віддає схемо-валідний порожній успіх.

        `feasible: false` зі зв'язуючим констрейнтом — це успішний результат, тому
        заглушка не має вигадувати ні опцій, ні пояснень: вона повертає той самий
        клас відповіді, який дасть реальний пошук, коли не знайде розв'язку, і
        нулями в `search` чесно каже, що не оцінила жодної комбінації.
        """
        # TODO(T28): exhaustive-пошук по дискретних кроках мас — фільтр кандидатів за
        # exclusions і констрейнтами, скоринг комбінацій до max_items, топ-max_options
        # опцій; при порожньому результаті — виведення зв'язуючого констрейнта з
        # фактично порушеної умови (не з порядку перевірок) і мінімальних послаблень,
        # ніколи UL. Перед пошуком — відмови CONSTRAINT_NOT_EVALUABLE (констрейнт без
        # даних, щоб його обчислити), CONTRADICTORY_CONSTRAINTS і GAP_INVALID.
        return GapClosingPlanResult(
            feasible=False,
            options=[],
            infeasibility=Infeasibility(
                binding_constraint=BindingConstraint.CANDIDATE_SET_TOO_THIN,
                explanation=(
                    "Search is not implemented yet: zero combinations were evaluated, so "
                    "no candidate set can be shown to close the gap. The binding "
                    "constraint above is a placeholder for the shape of an infeasible "
                    "result, not a finding about this input."
                ),
                slack_needed=SlackNeeded(kcal=0, protein_g=0),
                relaxation_suggestions=[],
            ),
            search=SearchStats(
                candidates_considered=0,
                combinations_evaluated=0,
                method=SearchMethod.EXHAUSTIVE,
            ),
        )
