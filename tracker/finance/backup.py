"""Резервная копия базы: python -m finance.backup [папка] — консистентная копия через SQLite backup API.

Хранит 14 последних копий. snapshot() — та же копия в памяти, для отправки владельцу в Telegram.
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from .config import BASE_DIR, TZ, settings

KEEP = 14
COUNTED = (("expenses", "трат"), ("incomes", "поступлений"), ("obligations", "платежей в графике"))


def snapshot() -> tuple[bytes, str, dict[str, int]]:
    """Копия базы целиком (bytes), имя файла и число записей — без временных файлов на диске."""
    src = sqlite3.connect(settings.db_path)
    mem = sqlite3.connect(":memory:")
    try:
        src.backup(mem)
        counts = {table: mem.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table, _ in COUNTED}
        data = bytearray(mem.serialize())
    finally:
        src.close()
        mem.close()
    # байты 18–19 заголовка: 2 = WAL (как у боевой базы). Ставим 1 — обычный файл, открывается где угодно без -wal.
    data[18:20] = b"\x01\x01"
    return bytes(data), f"finance-{datetime.now(TZ):%Y%m%d-%H%M}.db", counts


def caption(counts: dict[str, int], weekly: bool) -> str:
    stats = ", ".join(f"{counts[t]} {label}" for t, label in COUNTED)
    head = "🗄 Еженедельная копия базы" if weekly else "🗄 Копия базы"
    return (f"{head}: {stats}.\n"
            "Храни этот чат: если сервер пропадёт, из файла всё восстанавливается. "
            "Внутри — все твои финансовые записи, не пересылай его.")


def main() -> None:
    target_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE_DIR / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"finance-{datetime.now(TZ):%Y%m%d-%H%M}.db"
    src = sqlite3.connect(settings.db_path)
    dst = sqlite3.connect(target)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    for old in sorted(target_dir.glob("finance-*.db"))[:-KEEP]:
        old.unlink()
    print(target)


if __name__ == "__main__":
    main()
