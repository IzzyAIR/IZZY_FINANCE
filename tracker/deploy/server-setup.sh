#!/usr/bin/env bash
# Установка/обновление на сервере. Запускается от root ИЗ /opt/izzy-finance после выгрузки кода (deploy.sh).
# Повторный запуск безопасен: .env и база не перезаписываются.
set -euo pipefail

APP=/opt/izzy-finance
DOMAIN="${DOMAIN:?Не задан DOMAIN — домен Mini App (передаёт deploy.sh из deploy/.deploy.env)}"
PORT=8090

id izzyfin >/dev/null 2>&1 || useradd --system --shell /usr/sbin/nologin --home-dir "$APP" izzyfin
mkdir -p "$APP/data" "$APP/backups"

if ! python3 -m venv --help >/dev/null 2>&1 || ! python3 -c "import ensurepip" >/dev/null 2>&1; then
  apt-get update -q && apt-get install -y -q python3-venv
fi
[ -x "$APP/.venv/bin/python" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

if [ ! -f "$APP/.env" ]; then
  cat > "$APP/.env" <<EOF
# Токен от @BotFather — вставь сюда и перезапусти: systemctl restart izzy-finance
BOT_TOKEN=
# Первый /start с этим кодом закрепит бота за тобой: https://t.me/<имя_бота>?start=<код>
CLAIM_CODE=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)
WEBAPP_URL=https://$DOMAIN
HOST=127.0.0.1
PORT=$PORT
EOF
fi

chown -R izzyfin:izzyfin "$APP"
chmod 700 "$APP/data" "$APP/backups"
chmod 600 "$APP/.env"

install -m 644 "$APP/deploy/izzy-finance.service" /etc/systemd/system/izzy-finance.service
install -m 644 "$APP/deploy/izzy-finance-backup.service" /etc/systemd/system/izzy-finance-backup.service
install -m 644 "$APP/deploy/izzy-finance-backup.timer" /etc/systemd/system/izzy-finance-backup.timer
systemctl daemon-reload
systemctl enable --now izzy-finance-backup.timer
systemctl enable izzy-finance.service
systemctl restart izzy-finance.service

# Caddy: отдельный блок для домена, прежний конфиг — в копию
if ! grep -q "^$DOMAIN" /etc/caddy/Caddyfile; then
  cp /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.before-izzy-finance.bak"
  cat >> /etc/caddy/Caddyfile <<EOF

$DOMAIN {
	encode zstd gzip
	header {
		Strict-Transport-Security "max-age=31536000"
		X-Content-Type-Options nosniff
		Referrer-Policy no-referrer
		-Server
	}
	reverse_proxy 127.0.0.1:$PORT
}
EOF
  if caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
    systemctl reload caddy
  else
    echo "Caddyfile не прошёл проверку — возвращаю прежний" >&2
    cp "/etc/caddy/Caddyfile.before-izzy-finance.bak" /etc/caddy/Caddyfile
    exit 1
  fi
fi

for _ in $(seq 1 20); do
  curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && { echo "healthz OK ← сервис отвечает"; exit 0; }
  sleep 1
done
systemctl --no-pager --lines=20 status izzy-finance.service || true
echo "Сервис не ответил за 20 секунд" >&2
exit 1
