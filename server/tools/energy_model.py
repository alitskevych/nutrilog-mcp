"""Реєстрація туліса `evaluate_daily_energy_model` (§5.2).

**Side effects: немає.** Реалізація (T26) читатиме лише `data/whoop/*.csv`, нічого не
писатиме й не торкатиметься мережі. Це навмисна властивість: при фіксованому датасеті
туліс функціонально чистий, тому детермінованість доводиться повторним викликом, а не
обіцянкою.

Тіло — заглушка каркасу T13. Вона повертає схемо-валідний результат класу «порожній
успіх» і не вигадує даних: жодного читання файлів, жодного числа, якого немає у вході.
Єдине, що заглушка справді доводить — що задокументовані дефолти політики саме такі,
бо `policy_effective` збирається з реально застосованих значень.
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from server.schemas.energy_model import (
    MODEL_FACING_DESCRIPTION,
    BmrBasis,
    CycleSource,
    DailyEnergyModelResult,
    DATE_PATTERN,
    EnergyPolicy,
    EnergyPolicyEffective,
    EnergyProfile,
    Expenditure,
    ExpenditureModel,
    IntakeTotals,
    Remaining,
    Target,
    TargetReason,
    WeightSource,
)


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
    ) -> DailyEnergyModelResult:
        # TODO(T26): три режими expenditure_model; ключ дня = локальна дата Wake onset;
        # детекція одиниці заголовка Energy burned із гучним падінням на невідомій;
        # калібрування за трендом ваги у вікні trend_window_days; strict_cycles →
        # WHOOP_CYCLE_AMBIGUOUS проти флага TWO_CYCLES_FOR_DATE + найдовший цикл.
        #
        # Заглушка нічого не читає, тому єдина вага, яку вона може назвати, — та, що
        # прийшла аргументом. Порожні поля циклу — null, не нулі: «не прочитано» тут
        # не те саме, що «нуль».
        #
        # `expenditure.model` — mifflin_only, а НЕ відлуння запитаної політики: поле
        # описує модель, яка справді дала ці числа, і жодна колонка CSV не читалася.
        # `reconciled` тут був би твердженням про Whoop-тотал, який у тому ж об'єкті
        # null, — станом, який §5 оголошує неможливим. Запитана політика не губиться:
        # вона повністю є в `policy_effective.expenditure_model`.
        effective = EnergyPolicyEffective(**policy.model_dump())
        return DailyEnergyModelResult(
            date=date,
            cycle_key=date,
            cycle_source=CycleSource.MIFFLIN_FALLBACK,
            expenditure=Expenditure(
                model=ExpenditureModel.MIFFLIN_ONLY,
                bmr_kcal=0.0,
                whoop_total_kcal=None,
                activity_residual_kcal=None,
                tdee_kcal=0.0,
                unit_detected=None,
                cycle_start_local=None,
                cycle_end_local=None,
                cycle_hours=None,
                bmr_basis=BmrBasis(
                    weight_kg_used=profile.weight_kg,
                    weight_source=WeightSource.PROFILE_ARG,
                    prorated_to_cycle=False,
                ),
            ),
            reconciliation=None,
            target=Target(
                deficit_kcal_applied=0,
                reason=TargetReason.DEFAULT,
                recovery_pct=None,
            ),
            remaining=Remaining(kcal=0.0, protein_g=0.0, fiber_g=0.0),
            flags=[],
            policy_effective=effective,
        )
