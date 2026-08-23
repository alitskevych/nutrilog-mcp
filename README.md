# Nutrilog MCP

Агент, що читає рукописний харчовий журнал з Obsidian-vault, розв'язує його в
перевірений ledger через власний MCP-сервер, і дописує вердикт назад у ту саму нотатку.

Навчальна робота для KSE AI Agentic School — тема MCP Integration.

## Стан

🚧 Проєктування завершено, реалізація не починалась.

- **`docs/SPEC.html`** — повна специфікація: контракти чотирьох туліс, матриця
  відповідності умовам завдання, чекліст захисту. Відкрити в браузері.
- **`CLAUDE.md`** — контекст для агента: верифіковані факти, жорсткі межі, чого не робити.
- **`TASKS.md`** — задачі в порядку «бали / година», з критеріями готовності.

## Архітектура

```
demo-vault/ ──► Obsidian «Local REST API with MCP» ──► агент (CLI) ──► nutrilog-mcp
   (нотатки)      Streamable HTTP :27124/mcp/          MCP-клієнт ×2     :8931/mcp
                                                                            │
                          office_catalog · usda_sr_legacy · nih_dri_ul ◄────┘
                          whoop (синтетичний) · portion_table · off_live
```

Два MCP-сервери, обидва на Streamable HTTP, обидва стартують незалежно від агента.

## Швидкий старт

> Заповнюється в T40. Обов'язково **дві окремі команди** — сервера й агента.

```bash
cp .env.example .env    # заповнити OBSIDIAN_API_KEY
uv sync
```

## Дані та ліцензії

| Джерело | Ліцензія |
|---|---|
| USDA FoodData Central (SR Legacy) | public domain — див. `data/usda_sr_legacy/NOTICE` |
| Open Food Facts | ODbL + DbCL — окремо, `data/off/LICENSE`, **не змішувати з USDA** |
| NASEM Appendix J (DRI/UL) | урядова публікація |
| Whoop | у репо **тільки синтетичний генератор** |

## Приватність

Репозиторій не містить персональних даних. `demo-vault/` — вигадана персона,
Whoop-дані генеруються скриптом із seed. Реальні дані живуть у `data/private/`
і не комітяться.

## Future work

Telegram-бот як тонкий адаптер, що дописує в daily note; push-нотифікації про
недобір нутрієнтів; тижневі rollup-нотатки з ledger; повне покриття мікронутрієнтів
з їжі (обмежене доступними джерелами — див. `DESIGN_RATIONALE.md`).
