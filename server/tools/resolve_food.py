"""Туліс `resolve_food_entries` (§5.1) — вільний текст журналу в нормалізовані записи.

Чому цей туліс виглядає саме так
--------------------------------
Три речі в ньому не є деталями реалізації, а є самим контрактом.

**Каскад — це пріоритет точності над повнотою.** `sources` іде в оголошеному порядку,
і перше джерело, що дало матч ВИЩЕ `min_confidence`, виграє. Кураторський каталог
кейтерингу перший, бо він єдиний має канонічну вагу порції й перевірений склад;
локальний USDA другий, бо він має зважений рядок, але не знає, що таке «страва»;
жива мережа остання. Промах на всіх джерелах — це не припущення, а `unresolved[]` з
ранжованими кандидатами, з яких агент будує уточнювальний повторний виклик.

**Макро завжди складаються з `components_used[]`.** `macros_claimed` каталогу є входом
рівно однієї перевірки (`CLAIMED_VS_COMPUTED_DELTA`) і структурно не може стати
відповіддю. Саме це, а не розмір каталогу, є відповіддю на атаку «зашиті демо-відповіді»:
поверніть склад — і кожне число відтворюється з нього самого.

**Три класи результату розділені полями, а не формою відповіді.** Збій рівня виклику
(`persist` без дати, зламане сховище, аліас проти іншої версії каталогу) — це виняток.
Часткова деградація (`usda_nutrient` віддав `None` для компонента, недосяжне джерело) —
успіх із `degraded=True`, непорожнім `errors[]` і зниженим `coverage`. Порожній успіх —
`unresolved[]` із причиною і кандидатами. Найважливіша межа тут: `None` від
`usda_nutrient` НІКОЛИ не зводиться в 0.0 тихо — він або знижує `micro_coverage`, або
підіймає `COMPONENT_MISSING`.

Що тут свідомо НЕ реалізовано
-----------------------------
`off_live` (T29). Якщо джерело запитане й локальні джерела промазали, запис іде в
`unresolved[]`, а у `errors[]` з'являється `SOURCE_UNAVAILABLE` з `retryable: true` —
тобто відсутність живої мережі виглядає як відсутність живої мережі, а не як низька
впевненість. Клас «часткова деградація» від цього не залежить: його локальний носій —
`COMPONENT_MISSING`, який відтворюється без мережі взагалі.

Мережі в цьому модулі немає ні в якому вигляді. Даних він читає рівно через
`server.sources.loaders`, стану — рівно через `server.ledger`.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from server import ledger
from server.schemas.common import Basis, MassUnit, Nutrient, NutrientAmount, Pool, Severity, ToolErrorItem
from server.schemas.resolve_food import (
    DEFAULT_SOURCES,
    ISO_DATE_PATTERN,
    MODEL_FACING_DESCRIPTION,
    AliasConfirmation,
    Candidate,
    ComponentUsed,
    FoodLogEntryInput,
    FoodSource,
    MacroTotals,
    Provenance,
    ResolveDegradationCode,
    ResolveFailureCode,
    ResolveFoodEntriesResult,
    ResolveWarning,
    ResolveWarningCode,
    ResolvedEntry,
    UnresolvedEntry,
    UnresolvedReason,
)
from server.sources import loaders

# ─── оголошені пороги ────────────────────────────────────────────────────────
#
# Кожна константа тут — рішення, яке інакше було б магічним числом у гілці. Вони
# зібрані разом, бо на захисті питають не «чому 0.05», а «звідки взявся цей поріг».

# Матч у каталозі стартує високо (це власна назва страви з меню, не вгадування) і
# росте з тим, яку частку рядка ця назва пояснює. Стеля 0.99 лишає 1.0 виключно за
# підтвердженим людиною аліасом.
CATALOG_CONFIDENCE_FLOOR = 0.80
CATALOG_CONFIDENCE_SPAN = 0.19

# Два кандидати, чиї бали ближче за це, — це не «найкращий і гірший», а «нерозрізненні».
# Крок довжинної штрафної в `usda_search` — 1/60, тобто 0.05 ≈ «три слова опису».
# Нижчий поріг видавав би переможця там, де людина мусить вибрати сама.
AMBIGUITY_MARGIN = 0.05

# Матч віддається, але з попередженням: агент має повідомити інтерпретацію.
LOW_CONFIDENCE_THRESHOLD = 0.70

# Той самий продукт двічі в межах цього вікна — майже завжди дубль запису журналу,
# а не другий прийом. Ніколи не блокує, лише повідомляє.
DUPLICATE_WINDOW_MINUTES = 30

# Розходження заявлених кейтерером тоталів з обчисленими зі складу. 10% — у межах
# похибки одного зважування (±10% на компонент), вище — це вже інша страва.
CLAIMED_DELTA_THRESHOLD = 0.10
CLAIMED_DELTA_HIGH = 0.25

# Один запис журналу такої калорійності або маси — це майже завжди одиниця, прочитана
# не так («300 г оливкової олії» = 2652 ккал).
IMPLAUSIBLE_ENTRY_KCAL = 1200.0
IMPLAUSIBLE_ENTRY_GRAMS = 1500.0

# Голе число без одиниці. Малі числа — це кількість штук («авокадо 1»), великі —
# грами («хліб 60»). Ніхто не з'їдає тринадцять авокадо і ніхто не пише «5», маючи
# на увазі п'ять грамів. Межа оголошена, а обидва прочитання повідомляються:
# інтерпретація як штуки підіймає UNIT_MISMATCH_SUSPECTED.
BARE_COUNT_MAX = 12

MAX_CANDIDATES = 5

# П'ять макро, які туліс зобов'язаний віддати. Відсутність будь-якого з них для
# компонента — це не нуль, а COMPONENT_MISSING.
MACRO_KEYS: tuple[str, ...] = ("kcal", "protein_g", "fat_g", "carb_g", "fiber_g")

# Помилка рівня виклику, якої §5.1 не перелічує, бо вона не доменна: жодного з трьох
# оголошених кодів не існує для «закомміченого датасету немає на диску».
DATASET_UNAVAILABLE_CODE = "DATASET_UNAVAILABLE"


# ─── мікронутрієнти: ключ USDA → базис ───────────────────────────────────────
#
# Це найважливіші двадцять рядків файлу. Для фолату, вітаміну A і ніацину UL виражений
# в ІНШІЙ одиничній системі, ніж та, в якій трекер природно сумує, тому кількість без
# базису порівнювати ні з чим не можна. `check_supplement_stack` споживає `micros{}`
# саме як внесок їжі в конкретному базисі — без цього вся конструкція `ul_scope`
# розвалюється, і кожен TOTAL-нутрієнт іде в `scope_blocked`.

USDA_KEY_BASIS: dict[str, Basis] = {
    "preformed_retinol_ug": Basis.PREFORMED_RETINOL,
    "beta_carotene_ug": Basis.CAROTENOID,
    "alpha_carotene_ug": Basis.CAROTENOID,
    "rae_ug": Basis.RAE,
    "food_folate_ug": Basis.FOOD_FOLATE,
    "dfe_ug": Basis.DFE,
    "niacin_mg": Basis.NIACIN,
    "ne_mg": Basis.NE,
}

# Кожен елемент — група ключів ОДНОГО базису, у порядку переваги. Перший базис, який
# хоч один компонент звітує, вибирається на весь запис: змішати преформований ретинол
# одного компонента з RAE іншого означало б скласти два різні означення вітаміну A.
# Перевага віддається тому базису, в якому написаний UL (`preformed_retinol`, `niacin`),
# бо саме він придатний до порівняння; похідні (`rae`, `dfe`, `ne`) — резерв.
NUTRIENT_KEY_GROUPS: dict[Nutrient, tuple[tuple[str, ...], ...]] = {
    Nutrient.CALCIUM: (("calcium_mg",),),
    Nutrient.IRON: (("iron_mg",),),
    Nutrient.MAGNESIUM: (("magnesium_mg",),),
    Nutrient.POTASSIUM: (("potassium_mg",),),
    Nutrient.SODIUM: (("sodium_mg",),),
    Nutrient.ZINC: (("zinc_mg",),),
    Nutrient.COPPER: (("copper_mg",),),
    Nutrient.SELENIUM: (("selenium_ug",),),
    Nutrient.VITAMIN_C: (("vitamin_c_mg",),),
    Nutrient.VITAMIN_D: (("vitamin_d_ug",),),
    Nutrient.VITAMIN_E: (("vitamin_e_mg",),),
    Nutrient.VITAMIN_A: (("preformed_retinol_ug",), ("rae_ug",), ("beta_carotene_ug", "alpha_carotene_ug")),
    Nutrient.FOLATE: (("food_folate_ug",), ("dfe_ug",)),
    Nutrient.NIACIN: (("niacin_mg",), ("ne_mg",)),
}


def _basis_for(usda_key: str) -> Basis:
    """Базис ключа USDA; усе, що не має редиректу, є власною одиничною системою."""
    return USDA_KEY_BASIS.get(usda_key, Basis.AS_NUTRIENT)


def _unit_for(usda_key: str) -> MassUnit:
    """Одиниця з суфікса ключа — щоб вона не могла розійтися з самим ключем."""
    return MassUnit.MCG if usda_key.endswith("_ug") else MassUnit.MG


# ─── словник вільного тексту ─────────────────────────────────────────────────
#
# Журнал написаний українською, а описи USDA — англійською, і `usda_search` порівнює
# слова дослівно. Тому між ними потрібен шар перекладу.
#
# Чому це НЕ «зашиті відповіді»: словник відображає слово мови на англійські ТЕРМІНИ
# ПОШУКУ, а не фразу на id. Він не може повернути жодного продукту — усе, що він
# робить, це формує запит, який далі проходить те саме ранжування з тією самою
# впевненістю й може закінчитися `AMBIGUOUS_MULTI_MATCH` або `NO_MATCH`. Відображення
# фрази на id живе рівно в одному місці — у підтверджених людиною аліасах ledger'а,
# і воно комітиться порожнім.
#
# Ключі — основи слів (порівнюються префіксом), бо українська словозмінна:
# «моркви», «морквою», «моркву» — та сама морква.
UA_STEM_TO_QUERY: dict[str, tuple[str, ...]] = {
    "авокадо": ("avocados",),
    "яблук": ("apples",),
    "банан": ("bananas",),
    "мед": ("honey",),
    "огірк": ("cucumber",),
    "огірок": ("cucumber",),
    "шпинат": ("spinach",),
    "буряк": ("beets",),
    "бурячк": ("beets",),
    "часник": ("garlic",),
    "гриб": ("mushrooms",),
    "печериц": ("mushrooms",),
    "овсян": ("oats",),
    "вівсян": ("oats",),
    "овес": ("oats",),
    "геркулес": ("oats",),
    "спагет": ("pasta",),
    "макарон": ("pasta",),
    "паст": ("pasta",),
    "рис": ("rice",),
    "капуст": ("cabbage",),
    "цвітн": ("cauliflower",),
    "цибул": ("onions",),
    "картопл": ("potatoes",),
    "перц": ("peppers",),
    "перец": ("peppers",),
    "болгарськ": ("peppers",),
    "кеш": ("cashew",),
    "волоськ": ("walnuts",),
    "мигдал": ("almonds",),
    "брокол": ("broccoli",),
    "морк": ("carrots",),
    "помідор": ("tomatoes",),
    "томат": ("tomatoes",),
    "кабач": ("squash",),
    "гарбузов": ("pumpkin",),
    "насінн": ("seeds",),
    "гречк": ("buckwheat",),
    "гречан": ("buckwheat",),
    "молок": ("milk",),
    "молоц": ("milk",),
    "йогурт": ("yogurt",),
    "чедер": ("cheddar",),
    "сир": ("cheese",),
    "творог": ("cottage",),
    "яйц": ("egg",),
    "яєц": ("egg",),
    "яєчн": ("egg",),
    "олив": ("olive",),
    # Прикметникові форми («оливкова», «оливкової») довші за основу більше, ніж на
    # закінчення, і межа довжини в `_usda_query` їх не пропускає — без цього рядка
    # «оливкова олія 300 г» шукався б як просто «oil» і губився серед мигдалю в олії,
    # тобто §5-приклад IMPLAUSIBLE_PORTION був би недосяжним.
    "оливков": ("olive",),
    "олі": ("oil",),
    "куряч": ("chicken",),
    "курк": ("chicken",),
    "куриц": ("chicken",),
    "грудк": ("breast",),
    "телятин": ("beef",),
    "яловичин": ("beef",),
    "говядин": ("beef",),
    "свинин": ("pork",),
    "тріск": ("cod",),
    "мінтай": ("pollock",),
    "лосос": ("salmon",),
    "сьомг": ("salmon",),
    "сочевиц": ("lentils",),
    "квасол": ("beans",),
    "нут": ("chickpeas",),
    "хліб": ("bread",),
    "масл": ("butter",),
    "вершков": ("butter",),
    "сметан": ("sour", "cream"),
    "горіх": ("nuts",),
    "вода": (),
    "чай": (),
    "кава": (),
}

# Найдовша основа виграє: «сирник» не має ставати «сиром», а «вівсянка» — «вівсом».
_UA_STEMS_LONGEST_FIRST: tuple[str, ...] = tuple(sorted(UA_STEM_TO_QUERY, key=len, reverse=True))

# Службові слова, які прибираються ПЕРЕД зіставленням із назвами каталогу. Без цього
# «котлетки зі спагеті» не збігалося б з аліасом «котлетки з спагеті» через одну літеру.
CONNECTOR_TOKENS: frozenset[str] = frozenset(
    {"з", "зі", "із", "с", "на", "в", "у", "і", "й", "та", "до", "по", "від", "для", "без"}
)

# Маркери прямої маси й об'єму. Об'єм розпізнається саме для того, щоб НЕ вгадувати:
# без густини «100 мл» у грами не переводиться, і це PORTION_UNKNOWN, а не 100 г.
GRAM_MARKERS: frozenset[str] = frozenset({"г", "гр", "грам", "грама", "грамів", "грами", "g", "gram", "grams"})
VOLUME_MARKERS: frozenset[str] = frozenset({"мл", "ml", "л", "l", "літр", "літра"})

# Числа з десятковою частиною зберігаються цілими токенами, слова — окремими.
_TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+", re.UNICODE)


def _tokenize(text: str) -> list[str]:
    """Токени тексту журналу.

    Свідомо збігається зі нормалізацією, з якої зібраний індекс аліасів каталогу
    (не-алфанумерик → межа, нижній регістр), інакше «рибні котлетки зі спагеті» з
    журналу не знайшлося б у власному ж меню кейтерера.
    """
    return [t.replace(",", ".") for t in _TOKEN_RE.findall(text.lower())]


def _is_number(token: str) -> bool:
    try:
        float(token)
    except ValueError:
        return False
    return True


# ─── розібраний рядок журналу ────────────────────────────────────────────────


@dataclass(frozen=True)
class Quantity:
    """Кількість, вичитана з тексту, разом із тим, ЯК саме вона прочитана.

    `kind` існує тому, що подальші рішення різні: пряма маса застосовується як є,
    одиниця порції потребує таблиці порцій (і може її промазати), голе число несе
    друге прочитання, яке треба повідомити, а об'єм без густини не переводиться зовсім.
    """

    kind: str  # grams | unit | bare_count | volume | none
    count: float = 1.0
    unit: str | None = None
    grams: float | None = None


@dataclass(frozen=True)
class ParsedLine:
    """Рядок журналу, розкладений на кількість і залишок, з якого шукається продукт."""

    tokens: tuple[str, ...]
    quantity: Quantity
    food_tokens: tuple[str, ...]


def _match_alias_unit(tokens: list[str], position: int) -> tuple[str, int] | None:
    """Канонічна одиниця, що починається на `position`; повертає (одиниця, довжина).

    Спершу пробується біграма («столова ложка»), бо інакше «ложка» з'їла б уточнення
    й столова ложка стала б родовою. Основи порівнюються префіксом: «чашку», «чашки»
    і «чашка» — те саме, а українська цього сама не скаже.
    """
    aliases = loaders.portion_aliases()
    for length in (2, 1):
        if position + length > len(tokens):
            continue
        phrase_tokens = tokens[position : position + length]
        for alias, canonical in aliases.items():
            alias_tokens = alias.split()
            if len(alias_tokens) != length:
                continue
            if all(_stem_matches(alias_word, token) for alias_word, token in zip(alias_tokens, phrase_tokens)):
                return canonical, length
    return None


def _stem_matches(alias_word: str, token: str) -> bool:
    """Токен є формою слова словника — точно або з іншим закінченням.

    Різниця довжин обмежена, бо словозміна змінює кінець на один-два символи, а не на
    півслова: без цієї межі «скумбрія» була б формою «скупа», і рядок втратив би назву
    продукту, перетворивши її на одиницю виміру.
    """
    if token == alias_word:
        return True
    stem = alias_word[:-1]
    return len(stem) >= 3 and token.startswith(stem) and abs(len(token) - len(alias_word)) <= 2


# Наскільки конкретне прочитання кількості. Рядок журналу може нести більше одного
# числа («2 скибки хліба з 10 г масла», «13:10 плов 300 г»), і тоді питання не в тому,
# яке з них перше, а яке з них ЯВНО названо одиницею: голе число — це вгадування за
# оголошеною межею (`BARE_COUNT_MAX`), а «г», «мл» і слово-порція названі людиною.
# Тому явно названа одиниця перебиває голе число, а два однаково явні прочитання
# лишають перше — інакше остання цифра рядка тихо ставала б масою страви, названої на
# його початку, і навпаки, час доби всередині рядка ставав би масою.
_RANK_NONE = 0
_RANK_BARE = 1
_RANK_EXPLICIT = 2


def _parse_line(raw_text: str) -> ParsedLine:
    """Витягує кількість і залишає токени продукту.

    Кількість шукається зліва направо, бо в рукописному рядку вона трапляється і перед
    назвою («2 скибки хліба»), і після неї («авокадо 1»). Другого проходу немає, а з
    кількох знайдених прочитань лишається найконкретніше (див. `_RANK_*` вище): токени
    все одно вилучаються з тексту продукту, навіть коли їхнє прочитання не перемогло —
    інакше «г» або «мл» пішли б у пошуковий запит як слова.
    """
    tokens = _tokenize(raw_text)
    quantity = Quantity(kind="none")
    rank = _RANK_NONE
    consumed: set[int] = set()

    index = 0
    while index < len(tokens):
        token = tokens[index]
        if not _is_number(token):
            unit_hit = _match_alias_unit(tokens, index)
            if unit_hit is not None:
                canonical, length = unit_hit
                if rank < _RANK_EXPLICIT:
                    quantity, rank = Quantity(kind="unit", count=1.0, unit=canonical), _RANK_EXPLICIT
                consumed.update(range(index, index + length))
                index += length
                continue
            if token in GRAM_MARKERS:
                consumed.add(index)
            elif token in VOLUME_MARKERS:
                if rank < _RANK_EXPLICIT:
                    quantity, rank = Quantity(kind="volume", unit=token), _RANK_EXPLICIT
                consumed.add(index)
            index += 1
            continue

        value = float(token)
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        if following in GRAM_MARKERS:
            if rank < _RANK_EXPLICIT:
                quantity, rank = Quantity(kind="grams", grams=value), _RANK_EXPLICIT
            consumed.update({index, index + 1})
            index += 2
            continue
        if following in VOLUME_MARKERS:
            if rank < _RANK_EXPLICIT:
                quantity, rank = Quantity(kind="volume", count=value, unit=following), _RANK_EXPLICIT
            consumed.update({index, index + 1})
            index += 2
            continue
        unit_hit = _match_alias_unit(tokens, index + 1) if following is not None else None
        if unit_hit is not None:
            canonical, length = unit_hit
            if rank < _RANK_EXPLICIT:
                quantity, rank = Quantity(kind="unit", count=value, unit=canonical), _RANK_EXPLICIT
            consumed.update(range(index, index + 1 + length))
            index += 1 + length
            continue
        # Голе число: людина одиниці не назвала. Мале — кількість штук, велике — грами;
        # межа оголошена вище. Обидва прочитання лишаються слабшими за будь-яку явно
        # названу одиницю далі в рядку, і саме тому «13:10 плов 300 г» важить 300 г.
        if rank < _RANK_BARE:
            quantity = (
                Quantity(kind="bare_count", count=value)
                if value <= BARE_COUNT_MAX
                else Quantity(kind="grams", grams=value)
            )
            rank = _RANK_BARE
        consumed.add(index)
        index += 1

    food_tokens = tuple(t for position, t in enumerate(tokens) if position not in consumed and not _is_number(t))
    return ParsedLine(tokens=tuple(tokens), quantity=quantity, food_tokens=food_tokens)


# ─── зіставлення з джерелами ─────────────────────────────────────────────────


@dataclass(frozen=True)
class SourceMatch:
    """Один матч у джерелі — до нормалізації порції й до застосування fraction."""

    item_id: str
    name: str
    source: FoodSource
    confidence: float
    fdc_id: int | None = None
    dish_id: str | None = None


def _catalog_matches(parsed: ParsedLine) -> list[SourceMatch]:
    """Назви каталогу, знайдені в рядку, від найдовшої.

    Зіставлення підрядком, а не рівністю: людина пише «рибні котлетки зі спагеті,
    зʼїв половину», а меню знає лише саму страву. Службові слова прибираються з обох
    боків, тому «зі» проти «з» більше не є різницею між матчем і промахом.
    """
    # Саме `food_tokens`, а не всі токени: кількість і одиниця вже вилучені, і
    # лишати «г» у знаменнику означало б, що «плов з телятиною 560 г» пояснений
    # власною назвою гірше, ніж «плов з телятиною».
    text_tokens = [t for t in parsed.food_tokens if t not in CONNECTOR_TOKENS]
    if not text_tokens:
        return []
    dishes = loaders.catalog_dishes()
    best: dict[str, tuple[int, str]] = {}
    for alias, dish_id in loaders.catalog_alias_index().items():
        alias_tokens = [t for t in alias.split() if t not in CONNECTOR_TOKENS]
        if not alias_tokens or len(alias_tokens) > len(text_tokens):
            continue
        window = len(alias_tokens)
        if not any(text_tokens[i : i + window] == alias_tokens for i in range(len(text_tokens) - window + 1)):
            continue
        if dish_id not in best or window > best[dish_id][0]:
            best[dish_id] = (window, alias)

    matches: list[SourceMatch] = []
    for dish_id, (window, _alias) in best.items():
        # Впевненість росте з тим, яку частку рядка пояснює власна назва страви.
        explained = window / len(text_tokens)
        confidence = round(CATALOG_CONFIDENCE_FLOOR + CATALOG_CONFIDENCE_SPAN * explained, 3)
        matches.append(
            SourceMatch(
                item_id=dish_id,
                name=dishes[dish_id]["name"],
                source=FoodSource.OFFICE_CATALOG,
                confidence=confidence,
                dish_id=dish_id,
            )
        )
    matches.sort(key=lambda m: -m.confidence)
    return matches


def _usda_query(parsed: ParsedLine) -> str:
    """Англійський запит із українського рядка.

    Невідомі токени просто зникають: у рукописному рядку їх більшість («смачні»,
    «зʼїв»), і тягнути їх у запит означало б розмивати бал збігу шумом. Латиниця
    проходить як є — рядок англійською вже є запитом.
    """
    words: list[str] = []
    for token in parsed.food_tokens:
        if token.isascii() and token.isalpha():
            words.append(token)
            continue
        for stem in _UA_STEMS_LONGEST_FIRST:
            # Та сама межа довжини, що й в одиницях порції: основа плюс закінчення, а
            # не основа плюс інше слово («нут» не робить «нутрієнт» нутом).
            if token.startswith(stem) and len(token) - len(stem) <= 3:
                words.extend(UA_STEM_TO_QUERY[stem])
                break
    seen: set[str] = set()
    return " ".join(w for w in words if not (w in seen or seen.add(w)))


def _usda_matches(parsed: ParsedLine) -> list[SourceMatch]:
    """Ранжовані рядки USDA. Бал `usda_search` і є впевненістю — він уже нормований."""
    query = _usda_query(parsed)
    if not query:
        return []
    return [
        SourceMatch(
            item_id=f"usda:{fdc_id}",
            name=description,
            source=FoodSource.USDA_LOCAL,
            confidence=min(1.0, score),
            fdc_id=fdc_id,
        )
        for fdc_id, description, score in loaders.usda_search(query, limit=MAX_CANDIDATES)
    ]


# ─── склад і нутрієнти ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class Component:
    """Компонент запису після нормалізації порції, виключень і `fraction`."""

    fdc_id: int
    grams: float
    role: str | None = None


@dataclass
class Nutrition:
    """Обчислена нутриціологія запису плюс те, чого в джерелі не було."""

    macros: MacroTotals
    micros: dict[Nutrient, NutrientAmount] | None
    micro_coverage: float
    # Незаокруглені ккал тримаються окремо: `macros.kcal` округлені до цілого, а
    # CLAIMED_VS_COMPUTED_DELTA дiлить їх назад на множник порції — тобто на малій
    # `fraction` округлення множилося б на двадцять, і та сама страва звітувала б
    # +21% або +20% залежно від того, скільки людина з'їла.
    kcal_exact: float = 0.0
    missing_macro_cells: list[tuple[int, str]] = field(default_factory=list)
    macro_cell_count: int = 0


def _nutrition(components: list[Component]) -> Nutrition:
    """Макро й мікро зі складу — і жодного тихого нуля.

    Відсутній макро для компонента не сумується як 0, а потрапляє в
    `missing_macro_cells`, звідки викликач бачить `COMPONENT_MISSING`, `degraded=True`
    і знижений `coverage`. Відсутнє мікро знижує `micro_coverage`: мікронутрієнтні
    діри в SR Legacy — норма (селен 93%, каротини 87%), і піднімати на них деградацію
    означало б, що деградований кожен запис і сигнал не значить нічого.
    """
    totals = {key: 0.0 for key in MACRO_KEYS}
    missing: list[tuple[int, str]] = []
    foods = loaders.usda_foods()
    for component in components:
        if component.fdc_id not in foods:
            missing.extend((component.fdc_id, key) for key in MACRO_KEYS)
            continue
        for key in MACRO_KEYS:
            amount = loaders.usda_nutrient(component.fdc_id, key)
            if amount is None:
                missing.append((component.fdc_id, key))
                continue
            totals[key] += amount * component.grams / 100

    macros = MacroTotals(
        # Ккал округлюються до цілого: підкалорійна точність фальшива, коли грами
        # компонента самі оголошені як ±10%. Решта — до десятої грама.
        kcal=float(round(totals["kcal"])),
        protein_g=round(totals["protein_g"], 1),
        fat_g=round(totals["fat_g"], 1),
        carb_g=round(totals["carb_g"], 1),
        fiber_g=round(totals["fiber_g"], 1),
    )

    micros, micro_coverage = _micros(components)
    return Nutrition(
        macros=macros,
        micros=micros,
        micro_coverage=micro_coverage,
        kcal_exact=totals["kcal"],
        missing_macro_cells=missing,
        macro_cell_count=len(components) * len(MACRO_KEYS),
    )


def _micros(components: list[Component]) -> tuple[dict[Nutrient, NutrientAmount] | None, float]:
    """Внесок їжі по нутрієнтах, кожен у ЄДИНОМУ базисі на весь запис.

    Базис вибирається один раз на нутрієнт, а не на компонент: сума преформованого
    ретинолу однієї страви з RAE іншої — це складені два різні означення вітаміну A,
    тобто рівно та впевнена фальшива цифра, проти якої існує `Basis`.

    `micro_coverage` — це частка нутрієнтів, зважена масою компонентів, що їх реально
    звітують. Тобто «не проаналізовано» видно як меншу за 1.0 покритість, а не як нуль.
    """
    total_grams = sum(component.grams for component in components)
    if total_grams <= 0:
        # Нульова маса буває лише від украй малого `fraction`, який заокруглився в нуль.
        # Тоді немає ні що зважувати, ні на що ділити покритість — і це `null`, а не
        # набір нулів, які виглядали б як виміряні кількості.
        return None, 0.0

    out: dict[Nutrient, NutrientAmount] = {}
    reported_share = 0.0
    for nutrient, groups in NUTRIENT_KEY_GROUPS.items():
        for group in groups:
            amount = 0.0
            reporting_grams = 0.0
            for component in components:
                values = [loaders.usda_nutrient(component.fdc_id, key) for key in group]
                present = [value for value in values if value is not None]
                if not present:
                    continue
                reporting_grams += component.grams
                amount += sum(present) * component.grams / 100
            if reporting_grams <= 0:
                continue
            out[nutrient] = NutrientAmount(
                amount=round(amount, 4),
                unit=_unit_for(group[0]),
                basis=_basis_for(group[0]),
                pool=Pool.FOOD,
            )
            reported_share += reporting_grams / total_grams
            break

    coverage = round(min(1.0, reported_share / len(NUTRIENT_KEY_GROUPS)), 3)
    return (out or None), coverage


# ─── нормалізація порції в грами ─────────────────────────────────────────────


@dataclass(frozen=True)
class Portioned:
    """Компоненти запису після нормалізації порції — або причина, чому їх немає.

    `serving_multiplier` віддається окремо, бо `CLAIMED_VS_COMPUTED_DELTA` порівнює
    заявку кейтерера з обчисленим на ОДНУ порцію. Без нього «плов 560 г» (дві порції)
    виглядав би як розходження +122% із власним меню.
    """

    components: list[Component]
    grams: float
    serving_multiplier: float = 1.0
    unresolved_reason: UnresolvedReason | None = None
    unit_reading_note: str | None = None


def _portion_dish(dish: dict, parsed: ParsedLine, fraction: float, excluded: set[str]) -> Portioned:
    """Порція страви — кратне серверній порції, або задана маса, розкладена по складу.

    Виключення застосовуються ДО масштабування, бо «без соусу» змінює і масу порції,
    і склад: масштабувати спершу означало б повернути порцію з дірою.
    """
    kept = [c for c in dish["components"] if c["role"] not in excluded]
    if not kept:
        # Виключення прибрали всю страву. Запис із нулями був би нулем без пояснення,
        # тому це порожній успіх на рівні рядка: страву видно в кандидатах, і виклик
        # можна повторити без виключення.
        return Portioned(components=[], grams=0.0, unresolved_reason=UnresolvedReason.NO_MATCH)

    serving_grams = sum(c["grams"] for c in kept)
    quantity = parsed.quantity
    note: str | None = None
    if quantity.kind == "grams" and quantity.grams is not None:
        multiplier = quantity.grams / serving_grams if serving_grams else 0.0
    elif quantity.kind == "bare_count":
        multiplier = quantity.count
        note = (
            f"голе число {quantity.count:g} прочитане як кількість порцій "
            f"({quantity.count:g} × {serving_grams:g} г), не як {quantity.count:g} г"
        )
    elif quantity.kind == "unit":
        # Страва не має ні чашок, ні скибок: канонічна одиниця складеної страви —
        # порція. Вгадувати переклад «чашки плову» в грами ми не будемо.
        return Portioned(components=[], grams=0.0, unresolved_reason=UnresolvedReason.PORTION_UNKNOWN)
    elif quantity.kind == "volume":
        return Portioned(components=[], grams=0.0, unresolved_reason=UnresolvedReason.PORTION_UNKNOWN)
    else:
        multiplier = 1.0

    scale = multiplier * fraction
    components = [
        Component(fdc_id=c["usda_fdc_id"], grams=round(c["grams"] * scale, 3), role=c["role"]) for c in kept
    ]
    return Portioned(
        components=components,
        grams=round(sum(c.grams for c in components), 1),
        serving_multiplier=multiplier,
        unit_reading_note=note,
    )


def _portion_food(fdc_id: int, parsed: ParsedLine, fraction: float) -> Portioned:
    """Порція одного рядка USDA.

    `portion_grams` повертає `None` як справжню відповідь, і вона тут не підмінюється
    родовою вагою: одна чашка в USDA важить від 28 до 339 г залежно від продукту, тому
    промах — це `PORTION_UNKNOWN` на цьому рядку, а не вигадані грами.
    """
    quantity = parsed.quantity
    note: str | None = None
    if quantity.kind == "grams" and quantity.grams is not None:
        grams = quantity.grams
    elif quantity.kind == "volume":
        # Об'єм розпізнаний, але без густини не переводиться. Це та сама честь, що й
        # PORTION_UNKNOWN на невідомій одиниці, лише причина інша.
        return Portioned(components=[], grams=0.0, unresolved_reason=UnresolvedReason.PORTION_UNKNOWN)
    else:
        unit = quantity.unit if quantity.kind == "unit" else "piece"
        lookup = loaders.portion_grams(unit, fdc_id)
        if lookup is None:
            return Portioned(components=[], grams=0.0, unresolved_reason=UnresolvedReason.PORTION_UNKNOWN)
        per_unit, layer = lookup
        grams = per_unit * quantity.count
        if quantity.kind == "bare_count":
            note = (
                f"голе число {quantity.count:g} прочитане як {quantity.count:g} шт "
                f"({grams:g} г, шар порцій «{layer}»), не як {quantity.count:g} г"
            )

    scaled = round(grams * fraction, 1)
    return Portioned(
        components=[Component(fdc_id=fdc_id, grams=scaled)],
        grams=scaled,
        unit_reading_note=note,
    )


# ─── розв'язання одного рядка ────────────────────────────────────────────────


@dataclass
class EntryOutcome:
    """Результат одного рядка: або запис, або причина з кандидатами."""

    entry: ResolvedEntry | None = None
    reason: UnresolvedReason | None = None
    candidates: list[Candidate] = field(default_factory=list)
    warnings: list[tuple[ResolveWarningCode, Severity, str]] = field(default_factory=list)
    missing_macro_cells: list[tuple[int, str]] = field(default_factory=list)
    macro_cell_count: int = 0
    off_live_attempted: bool = False
    dish: dict | None = None
    serving_multiplier: float = 1.0


def _candidate_of(match: SourceMatch) -> Candidate:
    return Candidate(id=match.item_id, name=match.name, score=round(match.confidence, 3), source=match.source)


def _resolve_entry(
    index: int,
    entry: FoodLogEntryInput,
    sources: list[FoodSource],
    min_confidence: float,
    alias_hits: dict[str, tuple[str, str]],
) -> EntryOutcome:
    """Каскад для одного рядка: підтверджений аліас → джерела в порядку → причина.

    Підтверджений людиною аліас перебиває пошук цілком і дає впевненість 1.0 — це і є
    те «навчання», яке показується живцем замість пре-заповненого сховища. Порція при
    цьому все одно нормалізується: підтверджена ідентичність продукту не робить відому
    вагу його штуки.
    """
    parsed = _parse_line(entry.raw_text)
    excluded = {role.value for role in (entry.exclude_component_roles or [])}
    outcome = EntryOutcome()

    forced = _alias_match(parsed, alias_hits, sources)
    if forced is not None:
        return _materialise(index, entry, parsed, forced, excluded, outcome)

    seen_candidates: list[SourceMatch] = []
    for source in sources:
        if source is FoodSource.OFFICE_CATALOG:
            matches = _catalog_matches(parsed)
        elif source is FoodSource.USDA_LOCAL:
            matches = _usda_matches(parsed)
        else:
            # off_live не реалізований (T29). Спроба фіксується, щоб виклик міг
            # повідомити SOURCE_UNAVAILABLE з retryable: true, а не тиху низьку
            # впевненість — саме цю різницю §6 називає найважчим випадком.
            outcome.off_live_attempted = True
            continue

        seen_candidates.extend(matches)
        if not matches:
            continue
        best = matches[0]
        # Порядок цих двох перевірок значущий: пара кандидатів, ОБИДВА з яких нижче
        # порога, — це не «нерозрізненні», а «занадто слабкі», і причина мусить
        # називати саме поріг. Тому спершу поріг, і лише потім нерозрізненність.
        if best.confidence < min_confidence:
            continue  # наступне джерело може дати впевненіший матч
        if len(matches) > 1 and (best.confidence - matches[1].confidence) < AMBIGUITY_MARGIN:
            outcome.reason = UnresolvedReason.AMBIGUOUS_MULTI_MATCH
            outcome.candidates = [_candidate_of(m) for m in matches[:MAX_CANDIDATES]]
            return outcome
        return _materialise(index, entry, parsed, best, excluded, outcome)

    ranked = sorted(seen_candidates, key=lambda m: -m.confidence)[:MAX_CANDIDATES]
    outcome.candidates = [_candidate_of(m) for m in ranked]
    outcome.reason = UnresolvedReason.BELOW_MIN_CONFIDENCE if ranked else UnresolvedReason.NO_MATCH
    return outcome


def _alias_match(
    parsed: ParsedLine, alias_hits: dict[str, tuple[str, str]], sources: list[FoodSource]
) -> SourceMatch | None:
    """Підтверджений аліас для цього рядка, якщо його джерело досі запитане.

    Пробуються дві форми ОДНОГО рядка: цілий текст і текст без кількості («2 скибки
    хліба» → «хліба»). Обидві порівнюються дослівно, тому підтверджувати треба фразу з
    журналу, а не її словникову форму: «хліб» не є ключем до «хліба». Морфології тут
    свідомо немає — стемер, який вирішує, що дві різні фрази означають одне, повертав
    би впевненість 1.0 там, де людина її не давала.
    """
    for key in _alias_keys(parsed):
        hit = alias_hits.get(key)
        if hit is None:
            continue
        resolved_id, stored_catalog_version = hit
        if resolved_id.startswith("office:"):
            if FoodSource.OFFICE_CATALOG not in sources:
                continue
            dishes = loaders.catalog_dishes()
            if resolved_id not in dishes:
                current = loaders.catalog_version()
                raise ToolError(
                    f"{ResolveFailureCode.CATALOG_VERSION_MISMATCH.value}: a confirmed alias points to "
                    f"{resolved_id}, which was confirmed against catalog version {stored_catalog_version} and "
                    f"does not exist in the installed version {current}. Clear the alias store and confirm again."
                )
            return SourceMatch(
                item_id=resolved_id,
                name=dishes[resolved_id]["name"],
                source=FoodSource.OFFICE_CATALOG,
                confidence=1.0,
                dish_id=resolved_id,
            )
        if resolved_id.startswith("usda:"):
            if FoodSource.USDA_LOCAL not in sources:
                continue
            fdc_id = int(resolved_id.split(":", 1)[1])
            food = loaders.usda_foods().get(fdc_id)
            if food is None:
                continue
            return SourceMatch(
                item_id=resolved_id,
                name=food["description"],
                source=FoodSource.USDA_LOCAL,
                confidence=1.0,
                fdc_id=fdc_id,
            )
    return None


def _alias_keys(parsed: ParsedLine) -> tuple[str, ...]:
    """Ключі сховища аліасів для рядка — цілий текст і текст без кількості."""
    whole = " ".join(parsed.tokens)
    food_only = " ".join(parsed.food_tokens)
    return (whole, food_only) if food_only and food_only != whole else (whole,)


def _materialise(
    index: int,
    entry: FoodLogEntryInput,
    parsed: ParsedLine,
    match: SourceMatch,
    excluded: set[str],
    outcome: EntryOutcome,
) -> EntryOutcome:
    """Перетворює матч у запис: порція → склад → макро/мікро → перевірки рівня запису."""
    if match.dish_id is not None:
        dish = loaders.catalog_dishes()[match.dish_id]
        outcome.dish = dish
        portioned = _portion_dish(dish, parsed, entry.fraction, excluded)
        provenance = Provenance.ESTIMATED_FROM_COMPONENTS
    else:
        assert match.fdc_id is not None
        portioned = _portion_food(match.fdc_id, parsed, entry.fraction)
        # Зважений рядок USDA, а не оцінка зі складеного рецепта. `components_used`
        # усе одно заповнюється тим самим рядком: макро мусять відтворюватися зі
        # складу однаково для обох джерел, інакше «завжди з components[]» має виняток.
        provenance = Provenance.USDA_MEASURED

    if portioned.unresolved_reason is not None:
        outcome.reason = portioned.unresolved_reason
        outcome.candidates = [_candidate_of(match)]
        return outcome

    outcome.serving_multiplier = portioned.serving_multiplier
    nutrition = _nutrition(portioned.components)
    outcome.missing_macro_cells = nutrition.missing_macro_cells
    outcome.macro_cell_count = nutrition.macro_cell_count

    outcome.entry = ResolvedEntry(
        index=index,
        raw_text=entry.raw_text,
        resolved_id=match.item_id,
        name=match.name,
        source=match.source,
        provenance=provenance,
        grams=portioned.grams,
        fraction_applied=entry.fraction,
        macros=nutrition.macros,
        micros=nutrition.micros,
        micro_coverage=nutrition.micro_coverage,
        confidence=round(match.confidence, 3),
        # Грами віддаються РІВНО ті, з яких порахований `macros`, без другого
        # округлення. Інакше загартування №1 із §5.1 («макро відтворюються з одного
        # лише складу») перестає бути правдою на дрібних `fraction`: на 0.125 від
        # office:0142 компонент 3.125 г, показаний як 3.1, відтворює carb_g 6.9
        # замість повернутих 6.8 — тобто саме та розбіжність в одиницю, яку цей
        # список існує, щоб виключити.
        components_used=[
            ComponentUsed(usda_fdc_id=c.fdc_id, grams=c.grams) for c in portioned.components
        ],
    )

    if portioned.unit_reading_note is not None:
        outcome.warnings.append(
            (ResolveWarningCode.UNIT_MISMATCH_SUSPECTED, Severity.MEDIUM, portioned.unit_reading_note)
        )
    if match.confidence < LOW_CONFIDENCE_THRESHOLD:
        outcome.warnings.append(
            (
                ResolveWarningCode.LOW_CONFIDENCE_MATCH,
                Severity.LOW,
                f"матч «{match.name}» з балом {match.confidence:.2f} — нижче {LOW_CONFIDENCE_THRESHOLD:.2f}; "
                "варто підтвердити або уточнити рядок",
            )
        )
    _check_implausible(outcome, nutrition, portioned.grams)
    _check_claimed_delta(outcome, entry, excluded, nutrition)
    return outcome


def _check_implausible(outcome: EntryOutcome, nutrition: Nutrition, grams: float) -> None:
    """Один запис такої калорійності або маси — це майже завжди прочитана одиниця."""
    if nutrition.macros.kcal > IMPLAUSIBLE_ENTRY_KCAL:
        outcome.warnings.append(
            (
                ResolveWarningCode.IMPLAUSIBLE_PORTION,
                Severity.HIGH,
                f"{grams:g} г дають {nutrition.macros.kcal:g} ккал в одному записі "
                f"(поріг {IMPLAUSIBLE_ENTRY_KCAL:g}); перевірте одиницю в журналі",
            )
        )
    elif grams > IMPLAUSIBLE_ENTRY_GRAMS:
        outcome.warnings.append(
            (
                ResolveWarningCode.IMPLAUSIBLE_PORTION,
                Severity.HIGH,
                f"{grams:g} г в одному записі (поріг {IMPLAUSIBLE_ENTRY_GRAMS:g} г)",
            )
        )


def _check_claimed_delta(
    outcome: EntryOutcome,
    entry: FoodLogEntryInput,
    excluded: set[str],
    nutrition: Nutrition,
) -> None:
    """Заявлені кейтерером тотали проти обчислених зі складу — єдиний вхід macros_claimed.

    Порівняння робиться на ПОВНІЙ порції, а не на з'їденій частині: заявка кейтерера
    описує порцію, і масштабувати обидві сторони на `fraction` означало б порівнювати
    ту саму пропорцію двічі. При виключеннях перевірка не робиться взагалі — заявка
    описує страву зі соусом, і різниця з нею більше не є розходженням.
    """
    dish = outcome.dish
    if dish is None or excluded:
        return
    claimed = dish.get("macros_claimed")
    if not claimed or not claimed.get("kcal"):
        return
    scale = entry.fraction * outcome.serving_multiplier
    if scale <= 0:
        return
    # Незаокруглені ккал: інакше поділ назад на множник порції розтягував би
    # округлення до цілого і робив би відповідь залежною від `fraction`.
    computed_per_serving = nutrition.kcal_exact / scale
    claimed_kcal = float(claimed["kcal"])
    delta = computed_per_serving / claimed_kcal - 1
    if abs(delta) < CLAIMED_DELTA_THRESHOLD:
        return
    outcome.warnings.append(
        (
            ResolveWarningCode.CLAIMED_VS_COMPUTED_DELTA,
            Severity.HIGH if abs(delta) >= CLAIMED_DELTA_HIGH else Severity.MEDIUM,
            f"каталог заявляє {claimed_kcal:g} ккал на порцію, зі складу {computed_per_serving:.0f} "
            f"({delta:+.0%}); повернуті макро — обчислені",
        )
    )


# ─── перевірка дублів ────────────────────────────────────────────────────────


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _duplicate_warnings(
    resolved: list[tuple[int, FoodLogEntryInput, ResolvedEntry]],
) -> list[ResolveWarning]:
    """Той самий продукт двічі — або в межах вікна, або без часу взагалі.

    Без часу перевірка не зникає, а слабшає: два однакові рядки за день без часу — це
    все ще ймовірний дубль журналу, лише severity нижча. Мовчати про це означало б,
    що `logged_at` є обов'язковим для коректності, а він опційний.
    """
    warnings: list[ResolveWarning] = []
    for position, (index, entry, resolved_entry) in enumerate(resolved):
        for earlier_index, earlier_entry, earlier_resolved in resolved[:position]:
            if earlier_resolved.resolved_id != resolved_entry.resolved_id:
                continue
            if entry.logged_at and earlier_entry.logged_at:
                gap = abs(_minutes(entry.logged_at) - _minutes(earlier_entry.logged_at))
                if gap > DUPLICATE_WINDOW_MINUTES:
                    continue
                detail = (
                    f"{resolved_entry.resolved_id} вже є в записі {earlier_index} "
                    f"({earlier_entry.logged_at} проти {entry.logged_at}, {gap} хв "
                    f"≤ {DUPLICATE_WINDOW_MINUTES})"
                )
                severity = Severity.MEDIUM
            elif entry.logged_at or earlier_entry.logged_at:
                continue
            else:
                detail = (
                    f"{resolved_entry.resolved_id} вже є в записі {earlier_index}; часу в жодному "
                    "з рядків немає, тому вікно не перевіряється"
                )
                severity = Severity.LOW
            warnings.append(
                ResolveWarning(
                    code=ResolveWarningCode.DUPLICATE_ENTRY,
                    entry_index=index,
                    severity=severity,
                    detail=detail,
                )
            )
            break
    return warnings


# ─── орієнтація виклику ──────────────────────────────────────────────────────


def _ordered_sources(sources: list[FoodSource]) -> list[FoodSource]:
    """Порядок як прийшов, без повторів: він і є пріоритетом.

    Значення приводяться до члена enum, а не беруться як прийшли. Причина не
    косметична: каскад розрізняє джерела через `is`, а `"office_catalog"` — це рівний,
    але НЕ той самий об'єкт, що `FoodSource.OFFICE_CATALOG`. Без приведення прямий
    виклик `resolve()` рядками (а саме так його кличе тест) тихо провалював би кожне
    джерело в гілку `off_live` і віддавав би SOURCE_UNAVAILABLE замість матчів.
    Невідоме значення тут падає гучно — `ValueError` від самого enum.
    """
    ordered: list[FoodSource] = []
    for source in sources:
        member = FoodSource(source)
        if member not in ordered:
            ordered.append(member)
    return ordered


def resolve(
    entries: list[FoodLogEntryInput],
    sources: list[FoodSource],
    confirmations: list[AliasConfirmation] | None,
    min_confidence: float,
    persist: bool,
    ledger_date: str | None,
) -> ResolveFoodEntriesResult:
    """Уся логіка туліса, окремо від декоратора — щоб її можна було викликати з тесту.

    Перевірки рівня виклику стоять першими й піднімають виняток: §6 забороняє віддавати
    збій успішним payload'ом із нулями, а `persist` без дати неможливо виразити в
    JSON Schema, згенерованій зі сигнатури.
    """
    if persist and ledger_date is None:
        raise ToolError(
            f"{ResolveFailureCode.PERSIST_WITHOUT_DATE.value}: persist=true requires "
            "ledger_date ('YYYY-MM-DD'); nothing was written."
        )
    try:
        return _resolve_impl(entries, sources, confirmations, min_confidence, persist, ledger_date)
    except loaders.DatasetUnavailable as exc:
        # Закоммічений датасет відсутній — це не доменний результат, а зламана
        # інсталяція, тому збій, а не порожній успіх із нулями. §5.1 коду для цього не
        # оголошує: усі три його коди доменні.
        raise ToolError(f"{DATASET_UNAVAILABLE_CODE}: {exc}") from exc


def _resolve_impl(
    entries: list[FoodLogEntryInput],
    sources: list[FoodSource],
    confirmations: list[AliasConfirmation] | None,
    min_confidence: float,
    persist: bool,
    ledger_date: str | None,
) -> ResolveFoodEntriesResult:
    """Каскад по всіх записах.

    Порядок кроків не довільний: аліаси пишуться ДО розв'язання, тому підтвердження
    діє вже в тому виклику, у якому воно прийшло, і демонстрація «підтвердив →
    впевненість 1.0» не вимагає другого раунд-трипу.
    """
    ordered = _ordered_sources(sources)
    catalog_version = loaders.catalog_version() if FoodSource.OFFICE_CATALOG in ordered else ""
    _record_confirmations(confirmations)
    alias_hits = ledger.lookup_aliases(_all_alias_keys(entries))

    resolved_entries: list[ResolvedEntry] = []
    resolved_pairs: list[tuple[int, FoodLogEntryInput, ResolvedEntry]] = []
    unresolved: list[UnresolvedEntry] = []
    warnings: list[ResolveWarning] = []
    missing_by_food: dict[int, list[int]] = {}
    off_live_indices: list[int] = []
    credits: list[float] = []

    for index, entry in enumerate(entries):
        outcome = _resolve_entry(index, entry, ordered, min_confidence, alias_hits)
        # Спроба недосяжного джерела реєструється незалежно від того, чи розв'язало
        # рядок ЯКЕСЬ інше джерело далі в каскаді. §5.1 каже дослівно: SOURCE_UNAVAILABLE
        # «ставить degraded: true, решта записів розв'язується нормально» — тобто
        # успішна решта саме й є нормою класу, а не причиною змовчати. Інакше
        # `sources: ["off_live", "usda_local"]` віддавав би coverage 1.0 і degraded
        # false, приховавши, що запитане джерело не відповідало.
        if outcome.off_live_attempted:
            off_live_indices.append(index)
        if outcome.entry is None:
            unresolved.append(
                UnresolvedEntry(
                    index=index,
                    raw_text=entry.raw_text,
                    reason=outcome.reason or UnresolvedReason.NO_MATCH,
                    candidates=outcome.candidates,
                )
            )
            credits.append(0.0)
            continue

        resolved_entries.append(outcome.entry)
        resolved_pairs.append((index, entry, outcome.entry))
        for code, severity, detail in outcome.warnings:
            warnings.append(
                ResolveWarning(code=code, entry_index=index, severity=severity, detail=detail)
            )
        for fdc_id, _key in outcome.missing_macro_cells:
            missing_by_food.setdefault(fdc_id, []).append(index)
        # Кредит запису — частка клітинок «компонент × макро», які джерело реально
        # звітує. Тому виклик із відсутнім компонентом структурно не може віддати
        # coverage 1.0, і `degraded` не залежить від того, чи хтось не забув поле.
        credits.append(
            1.0
            if not outcome.macro_cell_count
            else 1.0 - len(outcome.missing_macro_cells) / outcome.macro_cell_count
        )

    warnings.extend(_duplicate_warnings(resolved_pairs))
    warnings.sort(key=lambda w: (w.entry_index, w.code.value))

    errors = _build_errors(missing_by_food, off_live_indices)
    coverage = round(sum(credits) / len(entries), 3) if entries else 0.0

    persisted = False
    if persist and ledger_date is not None:
        # OSError разом із sqlite3.Error, бо недоступна на запис БАЗА і недоступний на
        # запис КАТАЛОГ — той самий збій для викликача, і саме друге трапляється
        # частіше (змонтований read-only том, чужий шлях у NUTRILOG_LEDGER).
        try:
            written = ledger.replace_day(ledger_date, _ledger_rows(resolved_pairs))
        except (sqlite3.Error, OSError) as exc:
            raise ToolError(
                f"{ResolveFailureCode.LEDGER_WRITE_FAILED.value}: {ledger.ledger_path()} is not writable "
                f"({exc}); no day rows were stored."
            ) from exc
        persisted = written > 0

    return ResolveFoodEntriesResult(
        entries=resolved_entries,
        unresolved=unresolved,
        warnings=warnings,
        coverage=coverage,
        degraded=bool(errors),
        errors=errors,
        persisted=persisted,
        catalog_version=catalog_version,
        reference_dates=_reference_dates(ordered),
    )


def _all_alias_keys(entries: list[FoodLogEntryInput]) -> list[str]:
    keys: list[str] = []
    for entry in entries:
        for key in _alias_keys(_parse_line(entry.raw_text)):
            if key not in keys:
                keys.append(key)
    return keys


def _record_confirmations(confirmations: list[AliasConfirmation] | None) -> int:
    """Записує підтверджені аліаси. Це side effect №1 і він оголошений у контракті.

    Версія каталогу пишеться завжди — навіть коли `office_catalog` не був у `sources`.
    Вона потрібна не для відповіді, а для того, щоб наступний прогін міг сказати, ПРОТИ
    ЯКОЇ версії підтверджували; порожнє значення зробило б `CATALOG_VERSION_MISMATCH`
    неінформативним саме тоді, коли він і потрібен.
    """
    if not confirmations:
        return 0
    rows = [
        (" ".join(_tokenize(item.raw_text)), item.raw_text, item.resolved_id) for item in confirmations
    ]
    try:
        return ledger.record_aliases(rows, loaders.catalog_version())
    except (sqlite3.Error, OSError) as exc:
        raise ToolError(
            f"{ResolveFailureCode.LEDGER_WRITE_FAILED.value}: {ledger.ledger_path()} is not writable "
            f"({exc}); no aliases were stored."
        ) from exc


def _build_errors(missing_by_food: dict[int, list[int]], off_live_indices: list[int]) -> list[ToolErrorItem]:
    """Непровальні збої джерел — рівно те, через що `degraded` стає true.

    `COMPONENT_MISSING` — локальний носій класу «часткова деградація»: він живий без
    мережі й переживе викидання T29. `SOURCE_UNAVAILABLE` — retryable, бо повторна
    спроба справді могла б спрацювати; відсутній рядок USDA — ні.
    """
    errors: list[ToolErrorItem] = []
    for fdc_id in sorted(missing_by_food):
        indices = sorted(set(missing_by_food[fdc_id]))
        errors.append(
            ToolErrorItem(
                source=FoodSource.USDA_LOCAL.value,
                code=ResolveDegradationCode.COMPONENT_MISSING.value,
                message=(
                    f"USDA fdc_id {fdc_id} does not report every macronutrient; the affected values were "
                    f"left out of the totals rather than counted as zero. Entries: {indices}."
                ),
                retryable=False,
            )
        )
    if off_live_indices:
        errors.append(
            ToolErrorItem(
                source=FoodSource.OFF_LIVE.value,
                code=ResolveDegradationCode.SOURCE_UNAVAILABLE.value,
                message=(
                    "off_live was requested but no Open Food Facts lookup is available in this build; "
                    f"it contributed no match for entries {off_live_indices}, which fell through to the "
                    "remaining sources or were left unresolved instead of guessed."
                ),
                retryable=True,
            )
        )
    return errors


def _ledger_rows(
    resolved_pairs: list[tuple[int, FoodLogEntryInput, ResolvedEntry]],
) -> list[dict]:
    return [
        {
            "entry_index": index,
            "raw_text": resolved.raw_text,
            "resolved_id": resolved.resolved_id,
            "name": resolved.name,
            "source": resolved.source.value,
            "provenance": resolved.provenance.value,
            "grams": resolved.grams,
            "fraction": resolved.fraction_applied,
            "kcal": resolved.macros.kcal,
            "protein_g": resolved.macros.protein_g,
            "fat_g": resolved.macros.fat_g,
            "carb_g": resolved.macros.carb_g,
            "fiber_g": resolved.macros.fiber_g,
            "confidence": resolved.confidence,
        }
        for index, _entry, resolved in resolved_pairs
    ]


def _reference_dates(sources: list[FoodSource]) -> dict[str, str]:
    """Вік кожного використаного джерела — щоб «наскільки старе це число» не було другим викликом."""
    dates: dict[str, str] = {}
    if FoodSource.OFFICE_CATALOG in sources:
        dates["office_catalog"] = loaders.catalog_version()
    if FoodSource.USDA_LOCAL in sources:
        dates["usda_sr_legacy"] = loaders.usda_dataset_date()
    return dates


# ─── реєстрація ──────────────────────────────────────────────────────────────


def register(srv: MCPServer) -> None:
    """Реєструє рівно один туліс на переданому сервері.

    Параметри оголошені верхнім рівнем, а не одним об'єктом-payload, свідомо: SDK
    будує `inputSchema` з параметрів функції, і обгортка загорнула б увесь контракт у
    `{"payload": {...}}`, зіпсувавши контрактну таблицю Part C.
    """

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
            # Список будується ОДИН раз, на визначенні функції, зі спільного кортежу
            # словника. Він спільний для всіх викликів, тому ніде не мутується: порядок
            # джерел читається через `_ordered_sources`, який повертає новий список.
        ] = list(DEFAULT_SOURCES),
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
        return resolve(
            entries=entries,
            sources=sources,
            confirmations=confirmations,
            min_confidence=min_confidence,
            persist=persist,
            ledger_date=ledger_date,
        )
