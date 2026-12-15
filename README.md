# IzzyFinance

Личный учёт финансов одного человека: Telegram-бот для быстрого ввода трат и Telegram Mini App с дашбордом.
Работает на своём сервере, данные — в одном файле SQLite.

## Что умеет

- **Траты одной строкой** в боте: `45к такси`, `родным 1 млн`, `кофе 25000 нал вчера`, `$112 claude`; несколько —
  каждая с новой строки. Поступления — с плюсом: `+500к подработка`. Зарплата — `/zp`.
- **Остаток месяца** — сколько останется к концу месяца при тратах по плану категорий и сколько на руках сейчас,
  с переносом с прошлого месяца. Месяц считается по зарплате: зарплата в последний день месяца — деньги на
  следующий месяц.
- **Платежи по графику** — долги, взносы, накопления: отметки «оплачено», просрочки.
- **Цели** — накопления и долги.
- **Напоминания** — каждое утро в 9:00 (остаток месяца, платежи, зарплата), вечером в 21:30 — «всё ли внесено».
- **Доступ на просмотр** по приглашению со сроком.
- **Копии базы** — каждую ночь на сервере и раз в неделю владельцу в Telegram.

Стек: Python 3.12, aiogram 3, FastAPI, SQLite, один процесс; Mini App — React 18 + TypeScript + Vite.

## Быстрый старт

Локально, без бота (Git Bash или любой POSIX shell):

```bash
git clone https://github.com/IzzyAIR/IZZY_FINANCE.git && cd IZZY_FINANCE/tracker
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # в Linux/macOS: .venv/bin/
(cd web && npm ci && npm run build)                                    # Mini App, Node.js 20+
DEV_NO_AUTH=1 .venv/Scripts/python -m finance.main                     # http://127.0.0.1:8090
.venv/Scripts/python -m unittest discover -s tests                     # тесты (нужен ещё httpx)
```

Пустая база заполняется демо-данными из `tracker/finance/seed.py`. Замени их своими до первого запуска или потом в
Mini App («Ещё»).

## Развернуть у себя

Нужны VPS с Ubuntu/Debian и Caddy, доступ root по ssh и бот от @BotFather.

1. `cp tracker/deploy/.deploy.env.example tracker/deploy/.deploy.env` и впиши сервер (`DEPLOY_HOST`) и домен Mini
   App (`DOMAIN`).
2. `bash tracker/deploy/deploy.sh` — соберёт Mini App, выложит код в `/opt/izzy-finance`, создаст `.env` и юниты
   systemd.
3. На сервере впиши токен в `BOT_TOKEN` в `/opt/izzy-finance/.env` и выполни `systemctl restart izzy-finance`.
4. Открой `https://t.me/<имя_бота>?start=<CLAIM_CODE>` (код — в том же `.env`): бот закрепится за тобой.

Подробно — [docs/deploy.md](docs/deploy.md).

## Документация

Всё подробно — в [docs/](docs/README.md): устройство, логика расчётов, данные, API, доступ, дизайн, сервер.
Правила для людей и ИИ-агентов — [AGENTS.md](AGENTS.md).

## Лицензия

[MIT](LICENSE).
