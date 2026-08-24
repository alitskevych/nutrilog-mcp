"""SQLite-сховище двох видимих побічних ефектів `resolve_food_entries` (§5.1).

Чому окремий модуль, а не частина туліса
----------------------------------------
`server/sources/loaders.py` не пише нічого й нічого не знає про стан — це його
контракт. Запис — інша відповідальність з іншим життєвим циклом: він скидається
`make reset-state`, він єдиний, через що прогін демо може «навчитися» фразуванню, і
саме його треба вміти показати як side effect на захисті. Змішати читання датасетів
із записом стану означало б, що «сервер нічого не змінює» вже не можна сказати про
модуль доступу до даних.

Дві таблиці, бо це дві різні незворотності:

* `aliases` — підтверджене людиною відображення фрази на id. Комітиться ПОРОЖНІМ:
  пре-заповнене фразами демо-днів було б чистішим прикладом забороненого
  «hard-coded demo answers», ніж сам каталог. Тому навчання показується живцем.
* `day_entries` — розв'язаний день. Запис ідемпотентний: день спершу очищається,
  потім вставляється заново, інакше повторний прогін із меншою кількістю записів
  залишив би позаду рядки, яких у відповіді вже немає.

Шлях беремо з `NUTRILOG_LEDGER` **на момент виклику**, а не на імпорті: інакше тест
не може підмінити базу, і `make reset-state` мусив би перезапускати сервер.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LEDGER_PATH = Path(__file__).resolve().parent.parent / "data" / "ledger.sqlite"
LEDGER_PATH_ENV = "NUTRILOG_LEDGER"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS aliases (
    normalized_text  TEXT PRIMARY KEY,
    raw_text         TEXT NOT NULL,
    resolved_id      TEXT NOT NULL,
    catalog_version  TEXT NOT NULL,
    confirmed_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS day_entries (
    ledger_date  TEXT    NOT NULL,
    entry_index  INTEGER NOT NULL,
    raw_text     TEXT    NOT NULL,
    resolved_id  TEXT    NOT NULL,
    name         TEXT    NOT NULL,
    source       TEXT    NOT NULL,
    provenance   TEXT    NOT NULL,
    grams        REAL    NOT NULL,
    fraction     REAL    NOT NULL,
    kcal         REAL    NOT NULL,
    protein_g    REAL    NOT NULL,
    fat_g        REAL    NOT NULL,
    carb_g       REAL    NOT NULL,
    fiber_g      REAL    NOT NULL,
    confidence   REAL    NOT NULL,
    written_at   TEXT    NOT NULL,
    PRIMARY KEY (ledger_date, entry_index)
);
"""


def ledger_path() -> Path:
    """Шлях до бази — з env, з дефолтом у `data/`, який лежить у .gitignore."""
    override = os.getenv(LEDGER_PATH_ENV)
    return Path(override).expanduser() if override else DEFAULT_LEDGER_PATH


@contextmanager
def _writable() -> Iterator[sqlite3.Connection]:
    """З'єднання, що створює файл і схему. Тільки для шляхів записи."""
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(_SCHEMA)
        yield connection
        connection.commit()
    finally:
        connection.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def lookup_aliases(normalized_texts: Sequence[str]) -> dict[str, tuple[str, str]]:
    """Підтверджені відображення для перелічених нормалізованих фраз.

    Читання НЕ створює базу: порожнє сховище — це нормальний перший прогін, і файл,
    який з'явився від самого лише читання, зробив би «сховище комітиться порожнім»
    неперевірним.
    """
    path = ledger_path()
    if not normalized_texts or not path.exists():
        return {}
    placeholders = ",".join("?" * len(normalized_texts))
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            f"SELECT normalized_text, resolved_id, catalog_version FROM aliases "  # noqa: S608 — плейсхолдери, не значення
            f"WHERE normalized_text IN ({placeholders})",
            tuple(normalized_texts),
        ).fetchall()
    except sqlite3.DatabaseError:
        # Файл є, але це не наша база або таблиці ще немає. Порожньо — це коректна
        # відповідь: жодна фраза не підтверджена. Валити виклик тут не за що.
        return {}
    finally:
        connection.close()
    return {row[0]: (row[1], row[2]) for row in rows}


def record_aliases(items: Sequence[tuple[str, str, str]], catalog_version: str) -> int:
    """Вставляє/оновлює підтверджені аліаси; повертає кількість зачеплених рядків.

    `catalog_version` зберігається разом із рядком, бо саме він робить
    `CATALOG_VERSION_MISMATCH` обчислюваним: підтвердження, зроблене проти іншої
    версії каталогу, інакше тихо вказувало б на id, якого більше не існує.
    """
    if not items:
        return 0
    now = _now()
    with _writable() as connection:
        connection.executemany(
            "INSERT INTO aliases (normalized_text, raw_text, resolved_id, catalog_version, confirmed_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(normalized_text) DO UPDATE SET "
            "raw_text=excluded.raw_text, resolved_id=excluded.resolved_id, "
            "catalog_version=excluded.catalog_version, confirmed_at=excluded.confirmed_at",
            [(normalized, raw, resolved, catalog_version, now) for normalized, raw, resolved in items],
        )
    return len(items)


def replace_day(ledger_date: str, rows: Sequence[dict]) -> int:
    """Заміняє весь день одним транзакційним кроком; повертає кількість рядків.

    Заміна, а не upsert по індексу: повторний прогін після виправлення може дати
    МЕНШЕ записів, і тоді upsert залишив би у дні рядок, якого у відповіді вже нема.
    Тобто саме delete-then-insert робить запис ідемпотентним у сенсі «база дорівнює
    останній відповіді», а не «база пам'ятає всі відповіді».
    """
    now = _now()
    with _writable() as connection:
        connection.execute("DELETE FROM day_entries WHERE ledger_date = ?", (ledger_date,))
        connection.executemany(
            "INSERT INTO day_entries (ledger_date, entry_index, raw_text, resolved_id, name, "
            "source, provenance, grams, fraction, kcal, protein_g, fat_g, carb_g, fiber_g, "
            "confidence, written_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    ledger_date, row["entry_index"], row["raw_text"], row["resolved_id"],
                    row["name"], row["source"], row["provenance"], row["grams"],
                    row["fraction"], row["kcal"], row["protein_g"], row["fat_g"],
                    row["carb_g"], row["fiber_g"], row["confidence"], now,
                )
                for row in rows
            ],
        )
    return len(rows)


def clear() -> None:
    """Обнуляє обидві таблиці — те, що викликає `make reset-state`.

    Без цього репетиція навчить систему фразувань, і на захисті гілка «спитати
    людину» не спрацює: аліас уже збережений попереднім прогоном.
    """
    if not ledger_path().exists():
        return
    with _writable() as connection:
        connection.execute("DELETE FROM aliases")
        connection.execute("DELETE FROM day_entries")


__all__ = [
    "DEFAULT_LEDGER_PATH",
    "LEDGER_PATH_ENV",
    "clear",
    "ledger_path",
    "lookup_aliases",
    "record_aliases",
    "replace_day",
]
