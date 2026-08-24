"""Реалізація `check_supplement_stack` — §5.3.

Весь туліс тримається на одному твердженні: одиниця, у якій написаний ліміт, майже
ніколи не є одиницею, у якій накопичується прийом. Тому тут немає жодної «просто
кількості» — кожна кількість несе трійку (нутрієнт, `basis`, `pool`), і з лімітом
порівнюється лише той акумулятор, чий `basis` дослівно дорівнює `limit.basis`, а `pool`
дозволений областю дії ліміту. Похідні базиси (`dfe`, `rae`, `ne`) обчислюються для
читача й не порівнюються з лімітом ніколи.

Три класи результату розділені навмисно: збій — це виняток (`ToolError`), відмова
оцінити правило — це успішний `scope_blocked[]` із причиною, а відсутність ліміту —
`no_reference[]`. Порожній список тут є змістовною відповіддю, тому нуль ніколи не
віддається без явного маркера, який його пояснює.

UL — популяційна референсна величина, сліпа до медикаментів і супутніх станів, тому
порушення завжди попередження з дослівною зноскою й застереженням про виключення,
ніколи не заборона. Ані дат, ані назв файлів, ані демо-продуктів у жодній умові
цього модуля немає (жорстка межа №7). Дані читаються тільки через `server.sources.loaders`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from server.schemas.common import (
    Basis,
    DoseUnit,
    Endpoint,
    EvidenceTier,
    MassUnit,
    Nutrient,
    NutrientAmount,
    Pool,
    Severity,
)
from server.schemas.supplements import (
    MODEL_FACING_DESCRIPTION,
    Accumulator,
    Adherence,
    IntakeItem,
    ProductAdherence,
    ScopeBlocked,
    ScopeBlockedReason,
    SupplementProfile,
    SupplementStackResult,
    Violation,
    ViolationCode,
    WithinLimit,
)
from server.sources import loaders


class _FailureCode(str, Enum):
    """Коди рівня виклику з §5.3 — саме вони летять як `ToolError`.

    Enum, а не рядки в місці підняття: §6 вимагає, щоб викликач відрізняв збій від
    порожнього успіху, і стабільний код — єдине, за чим це можна зробити машинно.
    `check_supplement_stack` не має власного enum'а в `server/schemas`, тому він живе тут.
    """

    PROFILE_INCOMPLETE = "PROFILE_INCOMPLETE"
    UNIT_UNCONVERTIBLE = "UNIT_UNCONVERTIBLE"
    REFERENCE_TABLE_UNAVAILABLE = "REFERENCE_TABLE_UNAVAILABLE"
    LEDGER_UNREADABLE = "LEDGER_UNREADABLE"


class _Unconvertible(Exception):
    """Внутрішній сигнал «цю кількість не можна виразити в потрібній одиниці».

    Ловиться на межі туліса й перетворюється на `UNIT_UNCONVERTIBLE`: тихий дефолт тут
    коштував би шестикратної помилки (2 vs 12 мкг β-каротину) або 1.5× (0.67 vs 0.45).
    """


# Маси взаємно конвертуються без знання нутрієнта; МО — ні, і саме тому вони окремо.
_MASS_TO_MCG: dict[str, float] = {"g": 1_000_000.0, "mg": 1_000.0, "mcg": 1.0}

# Базиси, які є окремими системами одиниць для свого нутрієнта. Усе інше — «нутрієнт є
# власною одиницею»: `supplemental_alpha_tocopherol` із таблиці лімітів і `as_nutrient`
# з етикетки — це ті самі міліграми α-токоферолу, і розводити їх означало б не порівняти
# вітамін E ні з чим.
_BASIS_WITH_OWN_UNIT_SYSTEM = frozenset(
    {
        Basis.FOLIC_ACID.value,
        Basis.FOOD_FOLATE.value,
        Basis.DFE.value,
        Basis.PREFORMED_RETINOL.value,
        Basis.CAROTENOID.value,
        Basis.RAE.value,
        Basis.NIACIN.value,
        Basis.NE.value,
    }
)

# Похідний базис на нутрієнт: існує для читача, з лімітом не порівнюється ніколи.
_DERIVED_BASIS: dict[str, str] = {
    Nutrient.FOLATE.value: Basis.DFE.value,
    Nutrient.VITAMIN_A.value: Basis.RAE.value,
    Nutrient.NIACIN.value: Basis.NE.value,
}

# Область дії, яку можна оцінити самим добавковим пулом: внесок їжі для неї не потрібен
# за визначенням («intake from a pharmacological agent only», «synthetic forms obtained
# from supplements, fortified foods»).
_SUPPLEMENTAL_SCOPES = frozenset({"PHARMACOLOGICAL_ONLY", "SUPPLEMENT_AND_FORTIFIED"})

_DOSAGE_FORM_UNITS = frozenset({DoseUnit.CAPSULE.value, DoseUnit.TABLET.value, DoseUnit.ML.value})

# Вага одного нутрієнта у `micro_coverage`: оцінений = 1, названий але не оцінений = 0.5,
# нерозкладений продукт = 0. Половина за `scope_blocked`/`no_reference` — це те, що
# відтворює 0.67 канонічного прикладу §5.3 (магній оцінено, вітамін D заблоковано,
# омега-3 без референсу).
_COVERAGE_PARTIAL = 0.5

# 545 із 792 рядків таблиці не мають власної зноски: пояснення для них лежить у примітці
# до самої таблиці, якої `loaders.upper_limits` не віддає. Маркер у дужках сказано так,
# щоб його не можна було прочитати як цитату — вигадана «дослівна зноска» була б гіршою
# за визнану відсутність.
_FOOTNOTE_ABSENT = "[the source table carries no nutrient-specific footnote for this row]"


@dataclass(frozen=True)
class _Contribution:
    """Один нутрієнт з одного прийому, у тій одиниці, у якій його оголосила етикетка.

    Несе `form`, `with_fat` і `time_hhmm` не для звіту: від форми залежить сама конверсія
    МО, від часу — правила
    таймінгу. `item_index` прив'язує внесок до конкретного прийому, а не до продукту:
    той самий продукт у вікні міг бути прийнятий двічі в різні години.
    """

    nutrient: str
    basis: str
    pool: str
    amount: float
    unit: str
    form: str | None
    product_id: str | None
    item_index: int
    time_hhmm: str | None
    with_fat: bool


# ─── одиниці ─────────────────────────────────────────────────────────────────


def _canonical_basis(raw: str) -> str:
    """Зводить базис до внутрішнього ключа порівняння, не змінюючи його змісту.

    Потрібне тому, що таблиця лімітів пише базис вітаміну E як
    `supplemental_alpha_tocopherol`, а етикетки — як власну одиницю нутрієнта; без
    зведення 400 МО вітаміну E не порівнялися б з лімітом узагалі.
    """
    return raw if raw in _BASIS_WITH_OWN_UNIT_SYSTEM else Basis.AS_NUTRIENT.value


def _iu_conversion(nutrient: str, form: str | None) -> tuple[float, str]:
    """Коефіцієнт МО→маса для нутрієнта з таблиці конверсій, або `_Unconvertible`.

    Форма обов'язкова саме там, де таблиця містить форм-специфічні рядки: для вітаміну E
    це два різні коефіцієнти (0.67 і 0.45 мг/МО), а не один із похибкою.
    """
    conversions = loaders.unit_conversions()
    form_specific = sorted(
        key for key in conversions if key.startswith(f"{nutrient}_") and _iu_factor(conversions[key])
    )
    if form_specific:
        if form is None:
            raise _Unconvertible(
                f"{nutrient} declared in IU has form-specific conversions "
                f"({', '.join(form_specific)}); without `form` the two coefficients differ by "
                "about 1.5x, so no conversion is applied"
            )
        keyed = _iu_factor(conversions.get(f"{nutrient}_{form}", {}))
        if keyed is None:
            raise _Unconvertible(f"no IU conversion is published for {nutrient} in form {form!r}")
        return keyed

    plain = _iu_factor(conversions.get(nutrient, {}))
    if plain is None:
        raise _Unconvertible(
            f"no IU-to-mass coefficient is published for {nutrient}; an IU amount for it "
            "cannot be expressed as a mass"
        )
    return plain


def _iu_factor(entry: dict) -> tuple[float, str] | None:
    """Витягує (множник, цільова одиниця) з рядка конверсій за іменем ключа `iu_to_<unit>`.

    Читається з даних, а не зашивається: множник 0.025 в коді означав би, що зміна
    таблиці конверсій не змінює поведінку туліса.
    """
    for key, value in entry.items():
        if key.startswith("iu_to_"):
            unit = key.removeprefix("iu_to_")
            if unit in _MASS_TO_MCG and isinstance(value, (int, float)):
                return float(value), unit
    return None


def _convert(amount: float, from_unit: str, to_unit: str, nutrient: str, form: str | None) -> float:
    """Переводить кількість між одиницями, включно з МО в обидві сторони."""
    if from_unit == to_unit:
        return amount
    if from_unit in _MASS_TO_MCG and to_unit in _MASS_TO_MCG:
        return amount * _MASS_TO_MCG[from_unit] / _MASS_TO_MCG[to_unit]
    if from_unit == MassUnit.IU.value:
        factor, target = _iu_conversion(nutrient, form)
        return _convert(amount * factor, target, to_unit, nutrient, form)
    if to_unit == MassUnit.IU.value:
        factor, target = _iu_conversion(nutrient, form)
        return _convert(amount, from_unit, target, nutrient, form) / factor
    raise _Unconvertible(f"cannot express {amount} {from_unit} of {nutrient} in {to_unit}")


def _minutes(time_hhmm: str) -> int:
    hours, minutes = time_hhmm.split(":")
    return int(hours) * 60 + int(minutes)


# ─── розклад продукт → нутрієнт ──────────────────────────────────────────────


def _supplement_basis(nutrient: str, limits: dict[str, loaders.UpperLimit]) -> str:
    """Базис за замовчуванням для складу, оголошеного без базису (`ad_hoc`).

    Беремо базис ліміту цього нутрієнта: панель Supplement Facts декларує саме ту
    синтетичну форму, на яку написаний UL (фолієва кислота, преформований ретинол,
    ніацин). Інакше добавковий прийом опинився б у базисі, з яким ліміт не порівнюється,
    і тихо зник би з оцінювання.
    """
    limit = limits.get(nutrient)
    return _canonical_basis(limit.basis) if limit else Basis.AS_NUTRIENT.value


def _decompose(
    intake: list[IntakeItem], limits: dict[str, loaders.UpperLimit]
) -> tuple[list[_Contribution], list[str]]:
    """Розкладає прийоми на внески нутрієнтів за складом етикетки.

    `dose` + `unit` — це кількість прийнятих форм випуску або маса самого нутрієнта, а
    не кількість нутрієнта в довільній одиниці; склад однієї форми приходить із каталогу
    (де `serving_size` — кількість форм на порцію) або з `ad_hoc`.
    """
    products = loaders.supplement_products()
    contributions: list[_Contribution] = []
    unmatched: list[str] = []

    for index, item in enumerate(intake):
        if item.ad_hoc is not None:
            # Склад оголошено на одну форму випуску, тому загальне = dose × amount.
            contributions.append(
                _Contribution(
                    nutrient=item.ad_hoc.nutrient.value,
                    basis=_supplement_basis(item.ad_hoc.nutrient.value, limits),
                    pool=Pool.SUPPLEMENTAL.value,
                    amount=item.dose * item.ad_hoc.amount,
                    unit=item.ad_hoc.unit.value,
                    form=item.ad_hoc.form.value if item.ad_hoc.form else None,
                    product_id=None,
                    item_index=index,
                    time_hhmm=item.time_hhmm,
                    with_fat=item.with_fat,
                )
            )
            continue

        product = products.get(item.product_id or "")
        if product is None:
            # Порожній успіх, не збій: решта стеку оцінюється, а цей продукт названий
            # явно й знижує micro_coverage.
            if item.product_id and item.product_id not in unmatched:
                unmatched.append(item.product_id)
            continue

        rows = product["label_composition"]
        servings = _servings(item, product, rows)
        for row in rows:
            contributions.append(
                _Contribution(
                    nutrient=row["nutrient"],
                    basis=_canonical_basis(row.get("basis") or Basis.AS_NUTRIENT.value),
                    pool=row.get("pool") or Pool.SUPPLEMENTAL.value,
                    amount=row["amount"] * servings,
                    unit=row["unit"],
                    form=row.get("form"),
                    product_id=item.product_id,
                    item_index=index,
                    time_hhmm=item.time_hhmm,
                    with_fat=item.with_fat,
                )
            )
    return contributions, unmatched


def _servings(item: IntakeItem, product: dict, rows: list[dict]) -> float:
    """Скільки етикеткових порцій становить цей прийом.

    Форма випуску масштабується через `serving_size` (400 мг магнію — це на дві капсули,
    не на одну). Маса ж означає масу самого нутрієнта, тому вона має сенс лише для
    однокомпонентного продукту: етикетка не публікує повної маси форми, і розкладати
    «400 мг мультивітаміну» по дев'яти нутрієнтах не з чого.
    """
    unit = item.unit.value
    if unit in _DOSAGE_FORM_UNITS:
        return item.dose / float(product["serving_size"])
    if len(rows) != 1:
        raise _Unconvertible(
            f"{product['product_id']} declares {len(rows)} nutrients, so a dose given as "
            f"{item.dose} {unit} of product cannot be split between them; give the dose in "
            "dosage forms instead"
        )
    row = rows[0]
    dose_in_row_unit = _convert(item.dose, unit, row["unit"], row["nutrient"], row.get("form"))
    return dose_in_row_unit / float(row["amount"])


# ─── акумулятори ─────────────────────────────────────────────────────────────


def _canonical_unit(nutrient: str, limits: dict[str, loaders.UpperLimit], seen: list[str]) -> str:
    """Одиниця, у якій накопичується цей нутрієнт.

    Якщо ліміт існує — його одиниця, щоб порівняння не потребувало жодної конверсії в
    момент рішення. Інакше найдрібніша побачена, щоб не втратити точність на округленні.
    """
    limit = limits.get(nutrient)
    if limit and limit.unit in _MASS_TO_MCG:
        return limit.unit
    masses = [unit for unit in seen if unit in _MASS_TO_MCG]
    if masses:
        return min(masses, key=lambda unit: _MASS_TO_MCG[unit])
    return MassUnit.MCG.value


def _food_contributions(
    food_micronutrients: dict[Nutrient, NutrientAmount] | None,
) -> list[_Contribution]:
    """Внесок їжі як окремий пул.

    Оголошений `pool` тут навмисно не читається: сам аргумент називається
    `food_micronutrients`, а `Pool.TOTAL` — це просто дефолт моделі, тому трактувати його
    як заяву «тут уже й добавки» означало б подвоїти добавковий пул при складанні.
    """
    if not food_micronutrients:
        return []
    return [
        _Contribution(
            nutrient=nutrient.value,
            basis=_canonical_basis(amount.basis.value),
            pool=Pool.FOOD.value,
            amount=amount.amount,
            unit=amount.unit.value,
            form=None,
            product_id=None,
            item_index=-1,
            time_hhmm=None,
            with_fat=False,
        )
        for nutrient, amount in food_micronutrients.items()
    ]


def _accumulate(
    contributions: list[_Contribution], limits: dict[str, loaders.UpperLimit]
) -> tuple[dict[tuple[str, str, str], float], dict[str, str]]:
    """Незалежні суми за (нутрієнт, базис, пул) плюс похідні базиси й пул `total`.

    Це серце туліса: фолат, вітамін A і ніацин з'являються тут більше одного разу, і
    жодна сума не «підсумовує все» — інакше UL порівнювався б із чужою одиницею.
    """
    units: dict[str, str] = {}
    by_nutrient: dict[str, list[str]] = defaultdict(list)
    for contribution in contributions:
        by_nutrient[contribution.nutrient].append(contribution.unit)
    for nutrient, seen in by_nutrient.items():
        units[nutrient] = _canonical_unit(nutrient, limits, seen)

    totals: dict[tuple[str, str, str], float] = defaultdict(float)
    for contribution in contributions:
        totals[(contribution.nutrient, contribution.basis, contribution.pool)] += _normalised(
            contribution, units
        )

    _add_derived(contributions, units, totals)

    # Пул `total` існує лише там, де їжа справді дала цей нутрієнт у цьому базисі:
    # «немає внеску» — це не нуль, і сумувати добавки з нічим означало б назвати
    # добавковий тотал повнораціонним.
    food_keys = {(n, b) for (n, b, pool) in list(totals) if pool == Pool.FOOD.value}
    for nutrient, basis in food_keys:
        food = totals.get((nutrient, basis, Pool.FOOD.value), 0.0)
        supplemental = totals.get((nutrient, basis, Pool.SUPPLEMENTAL.value), 0.0)
        totals[(nutrient, basis, Pool.TOTAL.value)] = food + supplemental

    return dict(totals), units


def _normalised(contribution: _Contribution, units: dict[str, str]) -> float:
    """Кількість внеску в канонічній одиниці нутрієнта.

    Форма для конверсії МО береться з самого внеску, а не з каталогу: 400 МО натурального
    і 400 МО синтетичного вітаміну E — це 268 і 180 мг, тому вгадана форма тут була б
    півторакратною помилкою.
    """
    return _convert(
        contribution.amount,
        contribution.unit,
        units[contribution.nutrient],
        contribution.nutrient,
        contribution.form,
    )


def _add_derived(
    contributions: list[_Contribution],
    units: dict[str, str],
    totals: dict[tuple[str, str, str], float],
) -> None:
    """Похідні базиси — DFE, RAE, NE — для кожного пулу окремо.

    Множник залежить від пулу й від умов прийому: добавковий β-каротин 2 мкг/RAE проти
    харчового 12 (шестикратна різниця), фолієва кислота з їжею ×1.7 проти натщесерце
    ×2.0. Ці числа читаються з таблиці конверсій, а результат нікуди не порівнюється.
    """
    conversions = loaders.unit_conversions()
    folate = conversions.get(Nutrient.FOLATE.value, {})
    vitamin_a = conversions.get(Nutrient.VITAMIN_A.value, {})

    derived: dict[tuple[str, str, str], float] = defaultdict(float)
    for contribution in contributions:
        nutrient = contribution.nutrient
        target = _DERIVED_BASIS.get(nutrient)
        if target is None:
            continue
        weight = _derived_weight(contribution, folate, vitamin_a)
        if weight is None:
            continue
        derived[(nutrient, target, contribution.pool)] += _normalised(contribution, units) * weight

    for key, amount in derived.items():
        totals[key] += amount


def _derived_weight(contribution: _Contribution, folate: dict, vitamin_a: dict) -> float | None:
    """Вага внеску в похідному базисі, або None якщо цей базис у похідний не входить."""
    if contribution.nutrient == Nutrient.FOLATE.value:
        if contribution.basis == Basis.FOLIC_ACID.value:
            # Always the with-food multiplier, and deliberately not keyed off `with_fat`.
            # Those are different questions: `with_fat` is about dietary fat, which is what
            # matters for A/D/E/K absorption, while the folate multiplier turns on fasting
            # versus with food. A fat-free breakfast is still with food, so reading
            # `with_fat: false` as fasting would apply 2.0 to the ordinary case.
            #
            # §5.3 declares no fasting field, so the distinction is not expressible on the
            # input. Choosing the with-food value is safe here because DFE is a *derived*
            # basis: it is reported for the reader and never compared to the limit, which is
            # written in folic acid. If fasting ever needs to matter, it needs a field in the
            # contract rather than a reused one.
            return float(folate["folic_acid_with_food_dfe_multiplier"])
        if contribution.basis == Basis.FOOD_FOLATE.value:
            return 1.0
        return None
    if contribution.nutrient == Nutrient.VITAMIN_A.value:
        if contribution.basis == Basis.PREFORMED_RETINOL.value:
            return 1.0 / float(vitamin_a["retinol_mcg_per_rae"])
        if contribution.basis == Basis.CAROTENOID.value:
            key = (
                "dietary_beta_carotene_mcg_per_rae"
                if contribution.pool == Pool.FOOD.value
                else "supplemental_beta_carotene_mcg_per_rae"
            )
            return 1.0 / float(vitamin_a[key])
        return None
    if contribution.nutrient == Nutrient.NIACIN.value:
        # Триптофанової складової на вході немає, тому NE тут — це ніацин як такий,
        # і саме тому NE ніколи не порівнюється з лімітом, написаним у ніацині.
        return 1.0 if contribution.basis == Basis.NIACIN.value else None
    return None


# ─── ліміти ──────────────────────────────────────────────────────────────────


def _evaluate_limits(
    nutrients: list[str],
    totals: dict[tuple[str, str, str], float],
    units: dict[str, str],
    limits: dict[str, loaders.UpperLimit],
    food_bases: dict[str, set[str]],
    window_days: int,
    overridden: set[str],
) -> tuple[list[Violation], list[WithinLimit], list[Nutrient], list[ScopeBlocked], set[str]]:
    """Порівнює кожен нутрієнт стеку з його лімітом — або називає, чому не порівнює.

    Порядок перевірок і є контрактом: спершу чи ліміт узагалі існує, потім чи дозволяє
    область дії ліміту той пул, який ми маємо, і лише потім арифметика. Зворотний
    порядок дає впевнене фальшиве порушення на звичайному раціоні.
    """
    violations: list[Violation] = []
    within: list[WithinLimit] = []
    no_reference: list[Nutrient] = []
    blocked: list[ScopeBlocked] = []
    evaluated: set[str] = set()

    for nutrient in nutrients:
        if nutrient in overridden:
            # Ліміт має власне застереження саме про цей випадок, тому нутрієнт
            # знімається з оцінювання, а не оцінюється й прощається.
            evaluated.add(nutrient)
            continue

        limit = limits.get(nutrient)
        if limit is None:
            no_reference.append(Nutrient(nutrient))
            continue

        basis = _canonical_basis(limit.basis)
        unit = units[nutrient]
        # Нуль тут — це справді нуль, а не «не аналізовано»: панель Supplement Facts
        # перелічує все, що в продукті є, тому нутрієнт, оголошений лише в іншому базисі
        # (β-каротин без ретинолу), дає в базисі ліміту рівно нуль. Для їжі така сама
        # підстановка заборонена нижче, бо аналіз продукту вичерпним не буває.
        supplemental = totals.get((nutrient, basis, Pool.SUPPLEMENTAL.value), 0.0)

        if limit.scope in _SUPPLEMENTAL_SCOPES:
            observed, pool = supplemental, Pool.SUPPLEMENTAL
        else:
            available = food_bases.get(nutrient)
            if not available:
                blocked.append(
                    ScopeBlocked(
                        nutrient=Nutrient(nutrient),
                        ul_scope=limit.scope,
                        reason=ScopeBlockedReason.TOTAL_SCOPE_REQUIRES_FOOD_CONTRIBUTION,
                        detail=(
                            f"the {nutrient} limit is {_fmt(limit.value)} {limit.unit} with {limit.scope} "
                            f"scope; supplements alone contribute {_fmt(supplemental)} {unit}, and no food "
                            f"contribution was supplied, so the rule is not evaluated instead of comparing "
                            f"a supplement-only total against a whole-diet ceiling. Pass "
                            f"food_micronutrients.{nutrient} in basis {basis!r} to evaluate it."
                        ),
                    )
                )
                continue
            if basis not in available:
                blocked.append(
                    ScopeBlocked(
                        nutrient=Nutrient(nutrient),
                        ul_scope=limit.scope,
                        reason=ScopeBlockedReason.BASIS_UNAVAILABLE_IN_FOOD_CONTRIBUTION,
                        detail=(
                            f"the {nutrient} limit is written in basis {basis!r}, but the food "
                            f"contribution arrived only in {sorted(available)}; substituting one basis "
                            f"for another would be a silent unit change. Pass "
                            f"food_micronutrients.{nutrient} in basis {basis!r}."
                        ),
                    )
                )
                continue
            observed, pool = totals.get((nutrient, basis, Pool.TOTAL.value), 0.0), Pool.TOTAL

        evaluated.add(nutrient)
        if observed > limit.value:
            violations.append(
                Violation(
                    code=ViolationCode.UL_EXCEEDED,
                    severity=Severity.HIGH,
                    nutrient=Nutrient(nutrient),
                    basis=Basis(basis),
                    observed=round(observed, 4),
                    limit=limit.value,
                    unit=MassUnit(unit),
                    ul_scope=limit.scope,
                    # UL встановлюється з даних про несприятливі ефекти, тому саме
                    # клінічний результат є його ендпоінтом — на відміну від правил
                    # взаємодій, три з яких зупиняються на абсорбції.
                    evidence_tier=EvidenceTier.CLINICAL,
                    endpoint=Endpoint.CLINICAL_OUTCOME,
                    reference_id=limit.reference_id,
                    footnote_verbatim=" ".join(limit.footnote_verbatim) or _FOOTNOTE_ABSENT,
                    exclusion_clause=limit.exclusion_clause,
                    window_days=window_days,
                    detail=(
                        f"{_fmt(observed)} {unit} of the {pool.value} pool against {_fmt(limit.value)} "
                        f"{limit.unit} ({limit.report}, {limit.year}); a population reference value, "
                        f"not a statement about this person"
                    ),
                )
            )
        else:
            within.append(
                WithinLimit(
                    nutrient=Nutrient(nutrient),
                    basis=Basis(basis),
                    observed=round(observed, 4),
                    limit=limit.value,
                    unit=MassUnit(unit),
                    headroom_pct=round((limit.value - observed) / limit.value * 100, 1),
                )
            )
    return violations, within, no_reference, blocked, evaluated


def _fmt(value: float) -> str:
    return f"{value:g}"


# ─── правила: перекриття й взаємодії ────────────────────────────────────────


def _overlap_violations(
    contributions: list[_Contribution],
    totals: dict[tuple[str, str, str], float],
    units: dict[str, str],
    exceeded: set[str],
) -> list[Violation]:
    """Один нутрієнт із двох і більше джерел складу.

    Найзвичайніший спосіб перевищити ліміт — мульти плюс B-комплекс, тому перекриття
    називається окремо, ще до того як сума десь перевищить UL.

    Джерелом рахується прийом, а не лише рядок каталогу: `ad_hoc` — це теж продукт із
    полиці, і пропускати його означало б, що ніацин 20+20 віддає UL_EXCEEDED без
    єдиної згадки про подвоєння, яке його створило.
    """
    sources: dict[str, set[str]] = defaultdict(set)
    for contribution in contributions:
        sources[contribution.nutrient].add(
            contribution.product_id or f"ad-hoc item #{contribution.item_index + 1}"
        )

    violations: list[Violation] = []
    for nutrient, products in sorted(sources.items()):
        if len(products) < 2:
            continue
        # Розбивка за базисами, а не одна сума: 750 мкг преформованого ретинолу плюс
        # 1800 мкг β-каротину — це не 2550 мкг чогось, і подавати їх одним числом
        # означало б відтворити ту саму помилку, від якої існує весь туліс.
        breakdown = ", ".join(
            f"{_fmt(amount)} {units[nutrient]} ({basis})"
            for (n, basis, pool), amount in sorted(totals.items())
            if n == nutrient and pool == Pool.SUPPLEMENTAL.value and basis not in _DERIVED_BASIS.values()
        )
        violations.append(
            Violation(
                code=ViolationCode.NUTRIENT_OVERLAP,
                severity=Severity.MEDIUM if nutrient in exceeded else Severity.LOW,
                nutrient=Nutrient(nutrient),
                # Перекриття — арифметичний факт про етикетки; tier і endpoint тут ті,
                # що належать ліміту, з яким порівнюється сума, бо саме він робить
                # подвоєння значущим.
                evidence_tier=EvidenceTier.CLINICAL,
                endpoint=Endpoint.CLINICAL_OUTCOME,
                window_days=None,
                detail=(
                    f"{nutrient} comes from {len(products)} products ({', '.join(sorted(products))}); "
                    f"supplemental total per basis: {breakdown}"
                ),
            )
        )
    return violations


def _clusters(items: list[IntakeItem], span_minutes: int) -> list[list[int]]:
    """Групує індекси прийомів у часові вікна ширини `span_minutes`.

    Прийом без часу навмисно не потрапляє нікуди: `time_hhmm` оголошений як «пропусти
    правила таймінгу, а не припусти час». Вікно рахується від першого прийому групи, а не
    транзитивно, щоб довгий ланцюжок прийомів не з'їхав в одну «одночасність».
    """
    timed = sorted(
        (index for index, item in enumerate(items) if item.time_hhmm),
        key=lambda index: _minutes(items[index].time_hhmm or ""),
    )
    clusters: list[list[int]] = []
    for index in timed:
        anchor = clusters[-1][0] if clusters else None
        if anchor is not None and _minutes(items[index].time_hhmm or "") - _minutes(
            items[anchor].time_hhmm or ""
        ) <= span_minutes:
            clusters[-1].append(index)
        else:
            clusters.append([index])
    return clusters


def _rule_violations(
    items: list[IntakeItem],
    contributions: list[_Contribution],
    totals: dict[tuple[str, str, str], float],
    units: dict[str, str],
    food_bases: dict[str, set[str]],
    limits: dict[str, loaders.UpperLimit],
    evidence_tier_min: int,
) -> list[Violation]:
    """Правила взаємодій із каталогу — форма тригера вирішує, як правило оцінюється.

    Диспетчер за формою тригера, а не за `rule_id`: інакше додане в дані правило нічого
    не робило б, поки хтось не допише про нього умову в код.
    """
    by_item: dict[int, list[_Contribution]] = defaultdict(list)
    for contribution in contributions:
        by_item[contribution.item_index].append(contribution)

    violations: list[Violation] = []
    for rule in loaders.interaction_rules():
        # Фільтр читається арифметично — за номером рівня, — бо саме так його описує
        # оголошена схема: «default 1 reports every tier». Протилежне (числово) читання
        # «щонайменше така сила доказів» на дефолті 1 віддавало б лише Tier 1 і глушило
        # б чотири з шести кодів на звичайному виклику. Розбіжність назви й поведінки
        # виписана у звіті; сама схема тут не редагується.
        if int(rule["evidence_tier"]) < evidence_tier_min:
            continue
        trigger = rule["trigger"]
        if "with_food_containing" in trigger:
            # Потрібен таймінг напоїв з харчового лога, якого цей вхід не несе; правило
            # не оцінюється, а не оцінюється припущенням.
            continue
        if "nutrient_in" in trigger:
            violations.extend(_per_item_rule(rule, items))
        elif "threshold_amount" in trigger:
            violations.extend(_threshold_rule(rule, totals, units, food_bases, limits))
        elif "co_administered" in trigger:
            violations.extend(_co_administration_rule(rule, items, by_item, units, limits))
    return violations


def _per_item_rule(rule: dict, items: list[IntakeItem]) -> list[Violation]:
    """Правило на один прийом — жиророзчинні без жиру.

    Первинна стаття про вітамін D прямо каже, що умови прийому впливають на абсорбцію
    дози, але не на відповідь 25(OH)D, тому це info з ендпоінтом абсорбції, не статус.
    """
    trigger = rule["trigger"]
    wanted = set(trigger["nutrient_in"])
    products = loaders.supplement_products()
    out: list[Violation] = []
    for item in items:
        if item.time_hhmm is None or item.with_fat != bool(trigger["with_fat"]):
            continue
        if item.ad_hoc is not None:
            present = sorted(wanted & {item.ad_hoc.nutrient.value})
        else:
            product = products.get(item.product_id or "")
            if product is None:
                continue
            present = sorted({row["nutrient"] for row in product["label_composition"]} & wanted)
        for nutrient in present:
            out.append(
                Violation(
                    code=ViolationCode(rule["code"]),
                    severity=Severity(rule["severity"]),
                    nutrient=Nutrient(nutrient),
                    evidence_tier=EvidenceTier(int(rule["evidence_tier"])),
                    endpoint=Endpoint(rule["endpoint"]),
                    detail=(
                        f"{item.product_id or 'ad-hoc item'} taken at {item.time_hhmm} without fat. "
                        f"{rule['statement']} This is about absorption of that dose, not about status."
                    ),
                )
            )
    return out


def _threshold_rule(
    rule: dict,
    totals: dict[tuple[str, str, str], float],
    units: dict[str, str],
    food_bases: dict[str, set[str]],
    limits: dict[str, loaders.UpperLimit],
) -> list[Violation]:
    """Правило «багато X при відсутньому Y» — цинк проти міді, єдиний тут Tier 1.

    Порушеним вважається стан кофактора, а не тригера: саме мідь тут страждає, і саме
    тому `nutrient` — мідь, а кількість цинку йде в `detail`.
    """
    trigger = rule["trigger"]
    driver = trigger["nutrient"]
    cofactor = trigger["and_nutrient_absent_or_below"]

    driver_pool, driver_amount = _best_pool(driver, totals, food_bases, limits)
    threshold = _convert(
        float(trigger["threshold_amount"]),
        trigger["threshold_unit"],
        units.get(driver, trigger["threshold_unit"]),
        driver,
        None,
    )
    if driver_amount < threshold:
        return []

    cofactor_name = cofactor["nutrient"]
    cofactor_unit = cofactor["unit"]
    cofactor_basis = _rule_basis(cofactor_name, limits)
    cofactor_amount = sum(
        _convert(
            totals.get((cofactor_name, cofactor_basis, pool), 0.0),
            units.get(cofactor_name, cofactor_unit),
            cofactor_unit,
            cofactor_name,
            None,
        )
        for pool in (Pool.SUPPLEMENTAL.value, Pool.FOOD.value)
    )
    if cofactor_amount >= float(cofactor["amount"]):
        return []

    # «Внесок їжі є» перевіряється в базисі, у якому правило читає кофактор: внесок,
    # що прийшов в іншому базисі, у сумі вище не врахований, тому назвати його
    # врахованим означало б збрехати саме в тому рядку, який читає людина.
    food_note = (
        "food contribution supplied"
        if cofactor_basis in food_bases.get(cofactor_name, frozenset())
        else f"no food contribution for {cofactor_name} in basis {cofactor_basis!r} was supplied, "
        "so this counts label amounts only"
    )
    return [
        Violation(
            code=ViolationCode(rule["code"]),
            severity=Severity(rule["severity"]),
            nutrient=Nutrient(cofactor_name),
            evidence_tier=EvidenceTier(int(rule["evidence_tier"])),
            endpoint=Endpoint(rule["endpoint"]),
            detail=(
                f"{driver} {_fmt(driver_amount)} {units.get(driver, trigger['threshold_unit'])} "
                f"({driver_pool} pool) at or above {_fmt(float(trigger['threshold_amount']))} "
                f"{trigger['threshold_unit']}, with {cofactor_name} {_fmt(cofactor_amount)} {cofactor_unit} "
                f"below {_fmt(float(cofactor['amount']))} {cofactor_unit} — {food_note}. {rule['statement']}"
            ),
        )
    ]


def _rule_basis(nutrient: str, limits: dict[str, loaders.UpperLimit]) -> str:
    """Базис, у якому правило читає кількість — той самий, у якому написаний ліміт.

    Правила взаємодій оперують елементною кількістю, і брати «усі недохідні базиси
    разом» означало б скласти преформований ретинол із β-каротином в одне число.
    """
    limit = limits.get(nutrient)
    return _canonical_basis(limit.basis) if limit else Basis.AS_NUTRIENT.value


def _best_pool(
    nutrient: str,
    totals: dict[tuple[str, str, str], float],
    food_bases: dict[str, set[str]],
    limits: dict[str, loaders.UpperLimit],
) -> tuple[str, float]:
    """Найповніший пул, який реально є: `total` коли їжа його дала, інакше добавковий.

    «Дала» перевіряється саме в базисі, у якому правило читає кількість, а не за самою
    присутністю нутрієнта у внеску їжі. Інакше внесок, що прийшов в іншому базисі
    (їжа в RAE проти ліміту в преформованому ретинолі), вибирав би пул `total`, якого в
    цьому базисі не існує, і правило читало б нуль — тобто додавання даних тихо гасило б
    висновок Tier 1 замість того, щоб його уточнити.
    """
    basis = _rule_basis(nutrient, limits)
    preferred = Pool.TOTAL.value if basis in food_bases.get(nutrient, frozenset()) else Pool.SUPPLEMENTAL.value
    return preferred, totals.get((nutrient, basis, preferred), 0.0)


def _co_administration_rule(
    rule: dict,
    items: list[IntakeItem],
    by_item: dict[int, list[_Contribution]],
    units: dict[str, str],
    limits: dict[str, loaders.UpperLimit],
) -> list[Violation]:
    """Правило спільного прийому у вікні — кальцій↔залізо, вітамін C↔залізо.

    Дозовий поріг (`*_dose_min_mg`) робить правило застосовним лише до терапевтичної
    дози: сама присутність заліза не є входом до правила про терапевтичне залізо.
    """
    trigger = rule["trigger"]
    required = list(trigger["co_administered"])
    span = int(trigger["same_slot_minutes"])

    out: list[Violation] = []
    for cluster in _clusters(items, span):
        present: dict[str, float] = defaultdict(float)
        for index in cluster:
            for contribution in by_item.get(index, []):
                # Рівно той базис, у якому написаний ліміт цього нутрієнта, а не «всі
                # недохідні базиси разом»: 750 мкг преформованого ретинолу плюс 1800 мкг
                # β-каротину — це не 2550 мкг чогось, і дозовий поріг, прочитаний з такої
                # суми, спрацював би на кількості, якої не існує.
                if contribution.basis != _rule_basis(contribution.nutrient, limits):
                    continue
                present[contribution.nutrient] += _normalised(contribution, units)
        if not set(required) <= set(present):
            continue

        dose_gate_failed = False
        gates: list[str] = []
        for key, minimum in trigger.items():
            if not key.endswith("_dose_min_mg"):
                continue
            # Поріг, названий у міліграмах елемента, застосовний лише до нутрієнта з
            # однією системою одиниць — власне тому тригер і пишеться як `_dose_min_mg`.
            gated = key.removesuffix("_dose_min_mg")
            amount_mg = _convert(present.get(gated, 0.0), units.get(gated, "mg"), "mg", gated, None)
            gates.append(f"{gated} {_fmt(amount_mg)} mg vs the {_fmt(float(minimum))} mg threshold")
            if amount_mg < float(minimum):
                dose_gate_failed = True
        if dose_gate_failed:
            continue

        # Уражена сторона — не тригер, а той нутрієнт, чия абсорбція змінюється; для
        # обох правил цієї форми це останній названий у парі.
        affected = required[-1]
        first, last = items[cluster[0]].time_hhmm, items[cluster[-1]].time_hhmm
        window = str(first) if first == last else f"{first}-{last}"
        detail = f"{', '.join(required)} co-administered within {span} min ({window}). {rule['statement']}"
        if gates:
            detail += " Dose gate: " + "; ".join(gates) + "."
        if int(rule["evidence_tier"]) >= EvidenceTier.ABSORPTION_LARGE:
            detail += " Single-meal absorption; this is a timing suggestion, not a status claim."
        out.append(
            Violation(
                code=ViolationCode(rule["code"]),
                severity=Severity(rule["severity"]),
                nutrient=Nutrient(affected),
                evidence_tier=EvidenceTier(int(rule["evidence_tier"])),
                endpoint=Endpoint(rule["endpoint"]),
                detail=detail,
            )
        )
    return out


# ─── вікно й покриття ────────────────────────────────────────────────────────


def _adherence(items: list[IntakeItem], window_days: int) -> Adherence | None:
    """Регулярність за вікном, або `None` на одному дні.

    Один день не має регулярності, тому `null` тут — оголошений порожній успіх, а не
    відсутнє поле. Для ширшого вікна лічильником є сам `intake`: у ньому немає дат, а
    єдине джерело даних цього сервера ledger'а не віддає, тому days_taken — це кількість
    прийомів продукту, обмежена довжиною вікна.
    """
    if window_days < 2:
        return None
    counts: dict[str, int] = defaultdict(int)
    for item in items:
        if item.product_id:
            counts[item.product_id] += 1
    return Adherence(
        window_days=window_days,
        per_product=[
            ProductAdherence(
                product_id=product_id,
                days_taken=min(count, window_days),
                days_expected=window_days,
                pct=round(min(count, window_days) / window_days * 100, 1),
            )
            for product_id, count in sorted(counts.items())
        ],
    )


def _coverage(
    nutrients: list[str],
    evaluated: set[str],
    partial: set[str],
    unmatched: list[str],
) -> float:
    """Частка стеку, для якої склад справді розкладено й правило справді оцінено.

    Кожен нерозкладений продукт важить нуль, кожен `scope_blocked`/`no_reference` —
    половину: саме ця вага відтворює 0.67 канонічного прикладу §5.3, де з трьох
    нутрієнтів один оцінено, один заблоковано і один без референсу.
    """
    weights = [1.0 if n in evaluated else _COVERAGE_PARTIAL if n in partial else 0.0 for n in nutrients]
    weights.extend(0.0 for _ in unmatched)
    if not weights:
        return 0.0
    return round(sum(weights) / len(weights), 4)


# ─── реєстрація ──────────────────────────────────────────────────────────────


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
                description="Filters interaction rules by evidence tier number: 1 clinical outcome, 2 large single-meal absorption effect, 3 informational. Rules with a tier below this value are omitted, so the default of 1 reports every tier, each labelled with its own endpoint. Upper-limit comparisons and nutrient overlaps are not evidence-tiered claims and are always reported regardless of this value.",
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
        """Оцінює стек проти лімітів і правил взаємодій, або називає, чого для цього бракує.

        Порядок кроків тут і є контрактом: спершу профіль (від нього залежить сам рядок
        ліміту), потім розклад складу з нормалізацією одиниць, потім незалежні
        акумулятори — і лише в кінці порівняння, кожне зі своєю областю дії. Будь-який
        інший порядок дає порівняння двох різних одиниць з упевненим виглядом.
        """
        try:
            limits = loaders.upper_limits(profile.sex.value, profile.age_years, profile.life_stage.value)
            reference_version = loaders.dri_reference_version()
        except loaders.DatasetUnavailable as exc:
            raise ToolError(f"{_FailureCode.REFERENCE_TABLE_UNAVAILABLE.value}: {exc}") from exc

        if not limits:
            # Збій, а не порожній успіх: без застосовного рядка кожне порівняння нижче
            # було б оцінюванням проти середнього дорослого замість цього профілю.
            raise ToolError(
                f"{_FailureCode.PROFILE_INCOMPLETE.value}: no published upper limit applies to "
                f"sex={profile.sex.value}, age_years={profile.age_years}, "
                f"life_stage={profile.life_stage.value}; upper limits are published per age band, "
                "sex and life stage, so no rule can be evaluated for this profile"
            )

        try:
            supplemental, unmatched = _decompose(intake, limits)
            food = _food_contributions(food_micronutrients)
            totals, units = _accumulate(supplemental + food, limits)
        except _Unconvertible as exc:
            raise ToolError(f"{_FailureCode.UNIT_UNCONVERTIBLE.value}: {exc}") from exc

        food_bases: dict[str, set[str]] = defaultdict(set)
        for contribution in food:
            food_bases[contribution.nutrient].add(contribution.basis)

        # Оцінюються нутрієнти самого стеку: внесок їжі тут — контекст для області дії
        # ліміту, а не окремий предмет оцінювання.
        stack_nutrients = sorted({contribution.nutrient for contribution in supplemental})
        overridden = {nutrient.value for nutrient in (clinician_override or [])}

        try:
            ul_violations, within, no_reference, blocked, evaluated = _evaluate_limits(
                stack_nutrients, totals, units, limits, dict(food_bases), window_days, overridden
            )
            exceeded = {v.nutrient.value for v in ul_violations}
            violations = list(ul_violations)
            violations += _overlap_violations(supplemental, totals, units, exceeded)
            violations += _rule_violations(
                intake, supplemental, totals, units, dict(food_bases), limits, int(evidence_tier_min)
            )
        except _Unconvertible as exc:
            raise ToolError(f"{_FailureCode.UNIT_UNCONVERTIBLE.value}: {exc}") from exc

        violations = [v for v in violations if v.nutrient.value not in overridden]
        violations.sort(key=lambda v: (v.nutrient.value, v.code.value, v.detail or ""))

        partial = {n.value for n in no_reference} | {b.nutrient.value for b in blocked}
        accumulators = [
            Accumulator(
                nutrient=Nutrient(nutrient),
                basis=Basis(basis),
                pool=Pool(pool),
                amount=round(amount, 4),
                unit=MassUnit(units[nutrient]),
            )
            for (nutrient, basis, pool), amount in sorted(totals.items())
        ]

        return SupplementStackResult(
            accumulators=accumulators,
            violations=violations,
            within_limits=sorted(within, key=lambda row: row.nutrient.value),
            no_reference=sorted(no_reference, key=lambda nutrient: nutrient.value),
            scope_blocked=sorted(blocked, key=lambda row: row.nutrient.value),
            unmatched_products=unmatched,
            adherence=_adherence(intake, window_days),
            micro_coverage=_coverage(stack_nutrients, evaluated, partial, unmatched),
            reference_version=reference_version,
        )


__all__ = ["register"]
