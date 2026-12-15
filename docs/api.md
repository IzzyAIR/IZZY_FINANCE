# HTTP API

FastAPI-приложение `tracker/finance/web.py`. Слушает `127.0.0.1:8090`, наружу — через Caddy по HTTPS.
Документация OpenAPI отключена (`/docs`, `/openapi.json` не отдаются).

## Авторизация

Каждый запрос к `/api/*` несёт заголовок:

```
Authorization: tma <initData>
```

`initData` — строка, которую Telegram передаёт Mini App. Сервер на каждый запрос проверяет HMAC-подпись токеном
бота и возраст (`auth_date` не старше 7 дней), затем роль пользователя (`access.status_of`).

| Ответ | Когда |
|-------|-------|
| 401 «Откройте страницу из Telegram-бота» | Нет заголовка или не задан `BOT_TOKEN` |
| 401 «Подпись Telegram не прошла проверку» | Неверная или устаревшая подпись |
| 403 «Срок доступа закончился…» | Зритель с истёкшим сроком |
| 403 «Доступа нет…» | Не владелец и не зритель |
| 403 «Режим просмотра…» | Зритель вызывает изменяющий эндпоинт |
| 400 | Ошибка проверки данных (`service.Invalid`) — текст для пользователя |
| 404 «Не найдено» | Нет такой записи |
| 422 | Тело или параметры не прошли валидацию FastAPI |

`DEV_NO_AUTH=1` отключает проверку: все запросы — владелец (или `DEV_ROLE=viewer`). Только локально.

Зрителю ответы отдаются без полей `note`, пока владелец не включил «Показывать комментарии».

## Эндпоинты

`member` — владелец и зритель, `owner` — только владелец.

| Метод и путь | Кто | Что |
|--------------|-----|-----|
| `GET /`, `/assets/*` | все | Mini App (собранная `static/`) |
| `GET /healthz` | все | `{"ok": true}` — проверка живости |
| `GET /api/dashboard` | member | Всё для «Обзора»: `today`, `month`, `balance`, `period`, `obligations`, `goals`, `daily`, `tracking`, `recent`, `categories`, `settings`, `me` (роль и срок) |
| `GET /api/flow?month=YYYY-MM` | member | Финансовый месяц для «Истории»: `month`, `label`, `start`, `end`, `paydays`, `incomes`, `expenses`, `obligations` (оплаченные), `totals`, `balance` |
| `GET /api/expenses?month=YYYY-MM` | member | Траты финансового месяца |
| `POST /api/expenses` | owner | Новая трата `{amount, category, method, note, spent_on}`; дата не позже завтра |
| `PATCH /api/expenses/{id}` | owner | Сменить категорию `{category}` |
| `DELETE /api/expenses/{id}` | owner | Удалить трату |
| `POST /api/incomes` | owner | Поступление `{amount, kind, received_on, note}` |
| `POST /api/salary` | owner | Отметить выплату `{payday, amount, received_on, note}`; `payday` — 15-е или последний день месяца |
| `DELETE /api/incomes/{id}` | owner | Удалить поступление |
| `POST /api/obligations` | owner | Новый платёж `{due_on, title, amount, currency, goal, direction, note}` (`kind='custom'`) |
| `DELETE /api/obligations/{id}` | owner | Удалить платёж |
| `POST /api/obligations/{id}/done` | owner | Отметить оплаченным `{done_uzs, done_on}` (по умолчанию — сумма по курсу и сегодня) |
| `DELETE /api/obligations/{id}/done` | owner | Снять отметку |
| `POST /api/goals` | owner | Новая цель `{name, emoji, kind, target, deadline}` → `{key}`; `kind` — `save` (нужна `target` > 0) или `debts` |
| `PUT /api/goals/{key}` | owner | Правка `{name?, emoji?, target?, deadline?}`; `deadline: null` или `""` — сбросить, нет поля — не трогать |
| `DELETE /api/goals/{key}` | owner | В архив (платежи и движения остаются) |
| `POST /api/goals/{goal}/move` | owner | Движение по цели `{amount, note}`; только неархивная цель-накопление (`save`), сумма ≠ 0 |
| `POST /api/categories` | owner | Новая категория `{name, emoji, plan, aliases, monthly}` → `{key}`; `aliases` — основы слов через запятую |
| `PUT /api/categories/{key}` | owner | Правка `{name?, emoji?, plan?, aliases?, monthly?}`; `monthly` — трата раз в месяц (для прогноза) |
| `DELETE /api/categories/{key}` | owner | В архив (нельзя — последнюю активную); траты остаются |
| `PUT /api/settings` | owner | `{values: {...}, plans: {категория: сумма}}` — список ключей в [data.md](data.md#настройки-settings) |
| `GET /api/export.csv` | owner | Все траты в CSV |
| `GET /api/access` | owner | Зрители, активные приглашения, `show_notes` |
| `POST /api/access/invites` | owner | Новое приглашение `{days}` (1–366 или `null` — бессрочно); не больше 5 активных |
| `DELETE /api/access/invites/{code}` | owner | Отозвать неиспользованное приглашение |
| `PUT /api/access/members/{user_id}` | owner | Срок зрителя: `{days}`, `{until}` (по дату включительно) или `{}` — бессрочно |
| `DELETE /api/access/members/{user_id}` | owner | Убрать зрителя |
| `PUT /api/access/notes` | owner | `{show: true/false}` — показывать ли зрителям комментарии |

В `GET /api/dashboard`: `goals` — неархивные цели `[{key, name, emoji, kind, target, current, deadline, hint}]`;
`categories` — неархивные `[{key, name, emoji, plan, aliases, monthly}]`; `settings` — только `usd_rate`, `salary_main`,
`salary_mid`, `tracking_start`, `opening_balance` (`null`, если не задан).
`paydays` — выплаты текущего финансового месяца `[{payday, expected, received}]`, как в `GET /api/flow`.

Параметр `month` — `YYYY-MM` (иначе 422); без него — текущий финансовый месяц. Формулы полей `balance` и `period` (свободно до конца месяца; не показывается ни в Mini App, ни в боте) —
в [logic.md](logic.md).
