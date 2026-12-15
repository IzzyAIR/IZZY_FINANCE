"""Настройки приложения: читаются из переменных окружения и файла .env рядом с проектом."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(BASE_DIR / ".env")


def _int_or_none(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


@dataclass(frozen=True)
class Settings:
    bot_token: str = os.getenv("BOT_TOKEN", "").strip()
    # ID владельца в Telegram. Если не задан — владелец закрепляется командой /start <CLAIM_CODE>.
    owner_id: int | None = _int_or_none(os.getenv("OWNER_ID"))
    claim_code: str = os.getenv("CLAIM_CODE", "").strip()
    # Публичный HTTPS-адрес Mini App, например https://finance.example.com
    webapp_url: str = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
    db_path: str = os.getenv("DB_PATH", str(BASE_DIR / "data" / "finance.db"))
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = int(os.getenv("PORT", "8090"))
    # Только для локальной разработки: API без проверки Telegram.
    dev_no_auth: bool = os.getenv("DEV_NO_AUTH", "") == "1"


settings = Settings()
TZ = ZoneInfo(os.getenv("APP_TZ", "Asia/Tashkent"))
