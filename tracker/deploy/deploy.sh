#!/usr/bin/env bash
# Выкладка с ноутбука (Git Bash): сборка Mini App → код в /opt/izzy-finance, затем server-setup.sh.
# .env, data/ и backups/ на сервере не трогаются. Node.js нужен только на ноутбуке.
set -euo pipefail

cd "$(dirname "$0")/.."

# Адрес сервера и домен Mini App — в deploy/.deploy.env (не коммитится, образец — deploy/.deploy.env.example).
if [ -f deploy/.deploy.env ]; then . deploy/.deploy.env; fi
: "${DEPLOY_HOST:?Не задан DEPLOY_HOST (например root@203.0.113.10) — впиши в deploy/.deploy.env}"
: "${DOMAIN:?Не задан DOMAIN — домен Mini App, впиши в deploy/.deploy.env}"
[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "DOMAIN — только буквы, цифры, точки и дефисы" >&2; exit 1; }

# Mini App: React + TypeScript (tracker/web) → finance/static
(cd web && npm ci --no-audit --no-fund && npm run build)
test -f finance/static/index.html || { echo "Сборка Mini App не появилась в finance/static" >&2; exit 1; }

tar --exclude='__pycache__' --exclude='*.pyc' --exclude='.deploy.env' -czf - finance requirements.txt deploy \
  | ssh "$DEPLOY_HOST" "mkdir -p /opt/izzy-finance && rm -rf /opt/izzy-finance/finance/static && tar -xzf - -C /opt/izzy-finance && DOMAIN=$DOMAIN bash /opt/izzy-finance/deploy/server-setup.sh"
