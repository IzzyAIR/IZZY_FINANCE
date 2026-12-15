# Сервер и выкладка

## Где работает

| Что | Где |
|-----|-----|
| Сервер | VPS: адрес для ssh — `DEPLOY_HOST` в `tracker/deploy/.deploy.env`. Журнал выкладок и реестр сервера — вне репо, путь — в `CLAUDE.local.md` |
| Код | `/opt/izzy-finance` (`finance/`, `deploy/`, `requirements.txt`, `.venv/`) |
| База | `/opt/izzy-finance/data/finance.db` (права 700/600) |
| Секреты | `/opt/izzy-finance/.env` (600): `BOT_TOKEN`, `CLAIM_CODE`, `WEBAPP_URL`, `HOST`, `PORT` |
| Процесс | systemd `izzy-finance.service`, пользователь `izzyfin` без shell, `Restart=always`, `MemoryMax=300M`, `ProtectSystem=strict` (писать можно только в `data/` и `backups/`) |
| Сеть | слушает только `127.0.0.1:8090`; наружу — Caddy, блок с доменом `DOMAIN` (HTTPS Let's Encrypt, HSTS) |
| Бэкапы | `/opt/izzy-finance/backups` (700) |

Адрес сервера и домен Mini App задаёт `tracker/deploy/.deploy.env` (не коммитится; образец —
`deploy/.deploy.env.example`). Без него `deploy.sh` останавливается с ошибкой. Если домена нет, подойдёт
`<имя>.<ip-через-дефисы>.sslip.io`. При смене домена: `DOMAIN` в `.deploy.env`, имя в Caddyfile, `WEBAPP_URL` в
`.env` на сервере, `systemctl reload caddy`, `systemctl restart izzy-finance`.

## Выкладка

1. Тесты зелёные ([development.md](development.md#тесты)).
2. **Копия базы на сервере** с подсчётом строк — перед каждой выкладкой, даже без изменений схемы:

   ```bash
   . deploy/.deploy.env && ssh "$DEPLOY_HOST" 'cd /opt/izzy-finance && f=backups/pre-deploy-$(date +%Y%m%d-%H%M%S).db && .venv/bin/python -c "import sqlite3,sys;s=sqlite3.connect(\"data/finance.db\");d=sqlite3.connect(sys.argv[1]);s.backup(d);print(sys.argv[1],[(t,d.execute(f\"select count(*) from {t}\").fetchone()[0]) for t in (\"expenses\",\"incomes\",\"obligations\",\"members\")])" $f && chown izzyfin: $f && chmod 600 $f'
   ```

3. Выкладка из `tracker/` в Git Bash:

   ```bash
   bash deploy/deploy.sh
   ```

   `deploy.sh` сначала собирает Mini App (`web/`: `npm ci && npm run build` → `finance/static/`; на ноутбуке нужен
   Node.js), затем пакует `finance/`, `requirements.txt`, `deploy/` в tar, на сервере удаляет старую
   `finance/static/`, распаковывает в `/opt/izzy-finance` и
   запускает `deploy/server-setup.sh`: пользователь и папки, venv и зависимости, `.env` (только при первом запуске,
   со случайным `CLAIM_CODE`), юниты systemd, блок Caddy (только при первом запуске, с проверкой и откатом),
   перезапуск и ожидание `/healthz` до 20 секунд. `.env`, `data/` и `backups/` не перезаписываются.

4. Проверка: `healthz OK`, `systemctl is-active izzy-finance`, нет `Traceback` в журнале, число строк в базе
   совпадает с копией.
5. Строка в журнале выкладок с именем копии. В сообщении коммита — имя копии и нужно ли при откате
   восстанавливать базу (`AGENTS.md`, раздел «Git»).

Вывод команд с токеном маскировать: `| sed -E 's/[0-9]{8,10}:[A-Za-z0-9_-]{30,}/***TOKEN***/g'`.

## Первый запуск на новом сервере

1. `cp deploy/.deploy.env.example deploy/.deploy.env`, вписать сервер и домен; `bash deploy/deploy.sh` — создаст
   `.env` с `CLAIM_CODE`.
2. Создать бота в @BotFather, вписать токен в `BOT_TOKEN` в `/opt/izzy-finance/.env`.
3. `systemctl restart izzy-finance`.
4. Открыть `https://t.me/<имя_бота>?start=<CLAIM_CODE>` — бот закрепится за владельцем.

## Бэкапы

| Копия | Когда | Где | Хранение |
|-------|-------|-----|----------|
| Ночная | 03:45, таймер `izzy-finance-backup.timer` (`python -m finance.backup`) | `backups/finance-ГГГГММДД-ЧЧММ.db` | 14 последних |
| Перед выкладкой | вручную, шаг 2 выше | `backups/pre-deploy-*.db` | не удаляются ротацией |
| В Telegram | `/backup` и по воскресеньям в 20:00 | чат владельца с ботом | облако Telegram, не зашифрованы |

Все копии — через SQLite backup API (консистентные при работающем сервисе). Копия в Telegram нужна, чтобы
данные не жили только на одном сервере.

## Восстановление

```bash
systemctl stop izzy-finance
cp /opt/izzy-finance/backups/<копия>.db /opt/izzy-finance/data/finance.db   # или присланный в Telegram файл
chown izzyfin:izzyfin /opt/izzy-finance/data/finance.db && chmod 600 /opt/izzy-finance/data/finance.db
rm -f /opt/izzy-finance/data/finance.db-wal /opt/izzy-finance/data/finance.db-shm
systemctl start izzy-finance
```

Перед восстановлением — копия текущей базы (шаг 2 выкладки): в ней могут быть записи новее копии.

## Логи и обслуживание

- `journalctl -u izzy-finance -f` — логи (токен не печатается).
- `systemctl status izzy-finance`, `ls -l /opt/izzy-finance/backups`.
- Откат Caddy: `/etc/caddy/Caddyfile.before-izzy-finance.bak`.
- Удалить проект: `systemctl disable --now izzy-finance izzy-finance-backup.timer`, убрать юниты из
  `/etc/systemd/system`, блок из Caddyfile, `/opt/izzy-finance`, пользователя `izzyfin`.
