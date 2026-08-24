"""Реєстрація `check_supplement_stack` — §5.3.

Каркас: контракт повний, тіло — заглушка. Заглушка повертає найчесніший з можливих
результатів — «нічого не оцінено», — і саме тому вона схемо-валідна: у цьому тулісі
порожній успіх є оголошеним класом результату, а не наслідком того, що логіки ще немає.

Тут немає ні дат, ні назв файлів, ні демо-продуктів: жодна умова коду не має права
знати демо-день (жорстка межа №7, закріплена тестом).
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from server.schemas.common import EvidenceTier, Nutrient, NutrientAmount
from server.schemas.supplements import (
    MODEL_FACING_DESCRIPTION,
    IntakeItem,
    SupplementProfile,
    SupplementStackResult,
)

# Явний маркер порожнечі: заглушка ще не завантажувала таблиць, тому назвати тут
# будь-яку реальну версію (`nasem-appJ-2019`) означало б збрехати про провенанс.
_REFERENCE_VERSION_UNLOADED = "unloaded"


def register(srv: MCPServer) -> None:
    """Вішає рівно один туліс на переданий сервер."""

    @srv.tool(
        name="check_supplement_stack",
        description=MODEL_FACING_DESCRIPTION,
        structured_output=True,
    )
    def check_supplement_stack(
        intake: Annotated[
            list[IntakeItem],
            Field(
                min_length=1,
                max_length=30,
                description="Products taken over the window. Each item gives how many dosage forms were taken plus exactly one composition source: a catalog `product_id` or an `ad_hoc` label.",
            ),
        ],
        profile: Annotated[
            SupplementProfile,
            Field(description="Age, sex and life stage. Upper limits are published per age band, sex and life stage, so a rule is not evaluated without them."),
        ],
        food_micronutrients: Annotated[
            dict[Nutrient, NutrientAmount] | None,
            Field(
                default=None,
                description="Micronutrients from food, keyed by nutrient, each with its own basis - pass the `micros` block returned by resolve_food_entries. Without it, limits whose scope is TOTAL are reported in `scope_blocked` instead of being compared against supplement-only totals.",
            ),
        ] = None,
        window_days: Annotated[
            int,
            Field(
                ge=1,
                le=30,
                description="How many days the intake covers. Fat-soluble vitamins accumulate, so a single day says little about A/D/E/K; 1 means today only and disables the adherence block.",
            ),
        ] = 1,
        evidence_tier_min: Annotated[
            EvidenceTier,
            Field(
                description="Lowest evidence tier to report: 1 clinical outcome, 2 large single-meal absorption effect, 3 informational. Default 1 reports every tier, each labelled with its own endpoint.",
            ),
        ] = EvidenceTier.CLINICAL,
        clinician_override: Annotated[
            list[Nutrient] | None,
            Field(
                default=None,
                description="Nutrients taken under medical supervision. The published limit carries an exclusion clause for exactly this case, so these are reported with the clause attached instead of as violations.",
            ),
        ] = None,
    ) -> SupplementStackResult:
        # TODO(T27): розклад продукт→нутрієнт за складом етикетки; незалежні
        # акумулятори для фолату / вітаміну A / ніацину; конверсії одиниць (IU для D
        # і E з формою, ×1.7/×2.0 для фолієвої кислоти, 2 vs 12 для β-каротину);
        # шість кодів порушень із `evidence_tier`, `endpoint` і дослівною зноскою;
        # `scope_blocked` для TOTAL-лімітів без внеску їжі; `no_reference` для EPA/DHA;
        # `adherence` з ledger у read-only при window_days > 1.
        return SupplementStackResult(
            accumulators=[],
            violations=[],
            within_limits=[],
            no_reference=[],
            scope_blocked=[],
            unmatched_products=[],
            adherence=None,  # порожній успіх: без вікна регулярність не визначена
            micro_coverage=0.0,
            reference_version=_REFERENCE_VERSION_UNLOADED,
        )
