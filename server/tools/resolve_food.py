"""Реєстрація туліса `resolve_food_entries` (§5.1).

Тут навмисно немає нічого, крім контракту: сигнатура функції — це `inputSchema`,
анотація повернення — це `outputSchema`, а тіло — заглушка класу «порожній успіх».
Каскад джерел, нормалізація порцій і запис у ledger приходять у T25.

Параметри оголошені верхнім рівнем, а не одним об'єктом-payload, свідомо: SDK будує
`inputSchema` з параметрів функції, і об'єкт-обгортка загорнула б увесь контракт у
`{"payload": {...}}`, зіпсувавши контрактну таблицю Part C.
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from server.schemas.resolve_food import (
    DEFAULT_SOURCES,
    ISO_DATE_PATTERN,
    MODEL_FACING_DESCRIPTION,
    AliasConfirmation,
    FoodLogEntryInput,
    FoodSource,
    ResolveFailureCode,
    ResolveFoodEntriesResult,
)


def register(srv: MCPServer) -> None:
    """Реєструє рівно один туліс на переданому сервері."""

    @srv.tool(
        name="resolve_food_entries",
        description=MODEL_FACING_DESCRIPTION,
        structured_output=True,
    )
    def resolve_food_entries(
        entries: Annotated[
            list[FoodLogEntryInput],
            Field(
                min_length=1,
                max_length=40,
                description="Food log lines to resolve, in journal order. One day of a hand-written log.",
            ),
        ],
        sources: Annotated[
            list[FoodSource],
            Field(
                min_length=1,
                max_length=3,
                description="Sources to try, in order; ORDER IS PRECEDENCE, the first match wins. Defaults to all three: office_catalog, then usda_local, then off_live. Curated catalog first is precision over completeness — it carries a canonical portion weight and a verified composition.",
            ),
        ] = list(DEFAULT_SOURCES),  # свіжий список зі спільного кортежу-словника
        confirmations: Annotated[
            list[AliasConfirmation] | None,
            Field(
                default=None,
                description="Human-confirmed phrase-to-id mappings. Non-empty writes alias rows (a side effect) and makes the same phrase resolve at confidence 1.0 next run.",
            ),
        ] = None,
        min_confidence: Annotated[
            float,
            Field(
                default=0.55,
                ge=0,
                le=1,
                description="Matches scoring below this go to `unresolved` with reason BELOW_MIN_CONFIDENCE instead of being returned as a guess.",
            ),
        ] = 0.55,
        persist: Annotated[
            bool,
            Field(default=False, description="Write the resolved entries to the day ledger. Requires `ledger_date`."),
        ] = False,
        ledger_date: Annotated[
            str | None,
            Field(
                default=None,
                pattern=ISO_DATE_PATTERN,
                description="Journal day the ledger rows belong to, 'YYYY-MM-DD'. Required when `persist` is true.",
            ),
        ] = None,
    ) -> ResolveFoodEntriesResult:
        # `ledger_date` required iff persist=true — крос-полева умова, яку JSON Schema,
        # згенерована зі сигнатури, виразити не може. Тому вона живе тут і живе ВЖЕ:
        # §5.1 називає PERSIST_WITHOUT_DATE помилкою рівня виклику, а §6 забороняє
        # віддавати збій успішним payload'ом із нулями. Перевірка не читає ні каталогу,
        # ні бази, тому не чекає на T25.
        if persist and ledger_date is None:
            raise ToolError(
                f"{ResolveFailureCode.PERSIST_WITHOUT_DATE.value}: persist=true requires "
                "ledger_date ('YYYY-MM-DD'); nothing was written."
            )

        # TODO(T25): каскад office_catalog → usda_local → off_live → unresolved;
        # нормалізація порцій через portion_table (промах → PORTION_UNKNOWN на рядку);
        # fraction і exclude_component_roles; ранжовані кандидати; п'ять warnings;
        # макро з components[]; COMPONENT_MISSING → degraded=True; запис аліасів і ledger;
        # CATALOG_VERSION_MISMATCH і LEDGER_WRITE_FAILED як помилки рівня виклику.
        #
        # Заглушка не бачила входу, тому не має права ні на розв'язаний запис, ні на
        # причину в unresolved[]: обидва списки порожні, coverage=0.0, версія каталогу
        # порожня, бо каталог не завантажувався.
        return ResolveFoodEntriesResult(
            entries=[],
            unresolved=[],
            warnings=[],
            coverage=0.0,
            degraded=False,
            errors=[],
            persisted=False,
            catalog_version="",
            reference_dates={},
        )
