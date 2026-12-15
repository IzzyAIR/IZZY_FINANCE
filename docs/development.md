# Разработка

Все команды — из `tracker/` в Git Bash на Windows.

## Окружение

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt httpx   # httpx — только для тестов API (TestClient)
cd web && npm ci                                       # Mini App: Node.js 20+
```

Настройки читаются из переменных окружения и `tracker/.env` (образец — `.env.example`; сам `.env` не создавать
с настоящим токеном на ноутбуке).

| Переменная | Что | По умолчанию |
|------------|-----|--------------|
| `BOT_TOKEN` | Токен бота; без него запускается только веб | — |
| `OWNER_ID` / `CLAIM_CODE` | Владелец сразу по ID или код для `/start <код>` | — |
| `WEBAPP_URL` | Публичный HTTPS-адрес Mini App (кнопка «Дашборд») | — |
| `DB_PATH` | Файл базы | `tracker/data/finance.db` |
| `HOST`, `PORT` | Адрес веб-сервера | `127.0.0.1`, `8090` |
| `APP_TZ` | Часовой пояс | `Asia/Tashkent` |
| `DEV_NO_AUTH=1` | API без подписи Telegram — **только локально** | выключено |
| `DEV_ROLE=viewer`, `DEV_EXPIRES` | С `DEV_NO_AUTH`: смотреть глазами зрителя (и с его сроком) | владелец |

## Запуск

```bash
DEV_NO_AUTH=1 .venv/Scripts/python -m finance.main                 # веб без бота: http://127.0.0.1:8090
DEV_NO_AUTH=1 DEV_ROLE=viewer .venv/Scripts/python -m finance.main  # интерфейс зрителя
```

Для проверки на отдельной базе — `DB_PATH=/путь/demo.db`; пустая база заполнится стартовыми данными. Только веб-часть
без бота можно поднять и так: `.venv/Scripts/python -m uvicorn finance.web:app --port 8092` (схему создаёт
`init_db()` из `main.py`, поэтому базу один раз инициализируют через `finance.main` или тесты).

Mini App вне Telegram открывается в обычном браузере: без `initData` работает только с `DEV_NO_AUTH=1`. Проверять
вёрстку — в ширине телефона (375×812), в светлой и тёмной теме.

## Mini App (React + TypeScript)

```bash
cd web
npm run dev     # http://localhost:5173, /api проксируется на бэкенд :8090 (запусти его с DEV_NO_AUTH=1)
npm run check   # проверка типов
npm run build   # типы + сборка в finance/static — её раздаёт FastAPI на http://127.0.0.1:8090
```

`finance/static/` — результат сборки, руками не правится. Прежний однофайловый интерфейс лежит в
`web/legacy/index.html` — только для справки и отката.

## Тесты

```bash
.venv/Scripts/python -m unittest discover -s tests
```

`tracker/tests/test_core.py` — один файл, своя временная база, токен-заглушка. Покрывает: разбор ввода и курс,
свободно до конца месяца и финансовый месяц, стартовый план против Excel, траты и отметки платежей, зарплаты
и поступления, остаток месяца (текущий, прошедший, будущий, перерасход, перенос), утреннее сообщение, подпись
`initData`, API владельца и зрителя, копию базы, приглашения и сроки доступа.

Тесты внутри класса делят одну базу: `setUp` чистит траты и поступления, но не отметки платежей — проверки
должны быть устойчивы к отметкам из соседних тестов.
