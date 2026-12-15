# Данные

Одна база SQLite — `tracker/data/finance.db` локально, `/opt/izzy-finance/data/finance.db` на сервере
(путь переопределяется `DB_PATH`). Режим WAL, внешние ключи включены. Схема и миграции — `tracker/finance/db.py`,
стартовые данные — `tracker/finance/seed.py`.

**Это личные финансовые данные владельца.** Они есть только на сервере (и в копиях, см. `deploy.md`).

## Таблицы

| Таблица | Что хранит | Ключевые поля |
|---------|-----------|---------------|
| `settings` | Настройки и служебные отметки (ключ → значение-строка) | `key`, `value` |
| `categories` | Категории трат | `key`, `name`, `emoji`, `monthly_plan` (сум в месяц), `sort`, `aliases` (основы слов через запятую), `archived` (1 — убрана из выбора и плана, траты остаются), `monthly` (1 — трата раз в месяц: прогноз берёт план, а не темп) |
| `goals` | Цели: накопления и долги | `key`, `name`, `emoji`, `kind` (`save` / `debts`), `target` (сум; у `debts` не используется), `deadline` (NULL — без срока), `sort`, `archived` |
| `expenses` | Траты | `spent_on` (дата), `amount` (сумы, > 0), `category` → `categories.key`, `method` (`card` / `cash` / `transfer`), `note`, `created_at` |
| `incomes` | Поступления | `received_on`, `amount`, `kind` (`salary` / `side` / `gift` / `refund` / `other`), `payday` (у зарплаты; уникален среди `kind='salary'`), `note`, `created_at` |
| `obligations` | Платежи по графику и ожидаемые поступления | `due_on`, `title`, `kind`, `direction` (`out` / `in`), `amount`, `currency` (`UZS` / `USD`), `goal` (`goals.key` или NULL), `note`, `done_on`, `done_uzs` (фактически оплачено в сумах) |
| `goal_moves` | Движения по целям: ручные пополнения/снятия и полученные платежи | `goal` (`goals.key`), `moved_on`, `amount` (может быть < 0), `note`, `obligation_id` (каскадное удаление) |
| `members` | Зрители | `user_id` (Telegram ID), `name`, `username`, `role` (только `viewer`), `added_at`, `expires_at` (NULL — бессрочно) |
| `invites` | Приглашения на просмотр | `code`, `created_at`, `expires_at` (сутки), `used_by`, `used_at`, `access_days` (NULL — бессрочно) |

Индексы: `expenses(spent_on)`, `obligations(due_on)`, `incomes(received_on)`, уникальный `incomes(payday)` для зарплат.

Виды платежей (`obligations.kind`) из стартовых данных: `tuition` (учёба), `debt` (долги), `gyap…` (взносы гапа),
`payout` (выплата гапа, `direction='in'`), `fund` (фонд учёбы); добавленные вручную — `custom`.

## Настройки (`settings`)

| Ключ | Что | Меняется |
|------|-----|----------|
| `usd_rate` | Курс: сум за $1 | «Ещё», `/rate` |
| `salary_main` | Зарплата в последний день месяца | «Ещё» |
| `salary_mid` | Аванс 15-го | «Ещё» |
| `tuition_target`, `tuition_deadline`, `reserve_target` | Больше не используются и не редактируются: один раз перенесены в `goals` при первом запуске; ключи остаются в базе | — |
| `tracking_start` | Начало учёта (30 дней) | «Ещё» |
| `opening_balance` | Остаток на начало учёта: сколько было на руках до первой записи; входит в перенос каждого месяца (`logic.md`). Нет ключа — 0 | «Ещё» |
| `owner_id` | Telegram ID владельца, если не задан `OWNER_ID` в `.env` | `/start <CLAIM_CODE>` |
| `bot_username` | Имя бота для ссылок-приглашений | при старте бота |
| `viewer_notes` | `1` — показывать зрителям комментарии | «Ещё» |
| `sent_morning`, `sent_evening`, `sent_backup` | Дата последней отправки напоминаний и копии | бот |

Через API (`PUT /api/settings`) меняются только `usd_rate`, `salary_main`, `salary_mid`,
`tracking_start`, `opening_balance` (может быть 0, остальные — больше нуля) и планы категорий. Цели и категории заводятся отдельными эндпоинтами (`api.md`).

## Стартовые данные

При первом запуске на **пустой** базе (нет ни одной категории) заполняются демо-данными из `seed.py`: настройки,
12 категорий с планами и основами слов, платежи по графику — кредит, рассрочка в долларах, взносы и выплата гапа,
фонд учёбы. Это пример: до первого запуска его можно заменить своим в `seed.py`, после — только в Mini App.
На непустой базе seed не выполняется никогда — правки в `seed.py` на сервер не попадают.

## Миграции

- Новые таблицы — `CREATE TABLE IF NOT EXISTS` в `SCHEMA`, создаются при старте.
- Новые колонки — кортеж `MIGRATIONS` в `db.py`: `ALTER TABLE … ADD COLUMN`, только если колонки нет.
- **Только добавление.** Никаких `DROP`, переименований и изменений существующих колонок: данные владельца должны
  пережить любую выкладку. Если без этого нельзя — сначала копия базы и отдельное согласование.

Уже добавлено: `members.expires_at`, `invites.access_days` (30.11.2026); `categories.archived` и таблица `goals`
(01.12.2026; если `goals` пуста, при старте в неё переносятся три цели из `settings`); `categories.monthly` (04.12.2026).

## Сохранность данных

- Перед каждой выкладкой — ручная копия `backups/pre-deploy-ГГГГММДД-ЧЧММСС.db` с подсчётом строк до и после
  (команда — в [deploy.md](deploy.md#выкладка)).
- Ночная копия в 03:45, 14 штук; копия владельцу в Telegram по воскресеньям.
- Код удаляет записи только по прямому действию владельца (кнопка, `/undo`, API `DELETE`).
