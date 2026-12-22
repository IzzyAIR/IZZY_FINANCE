"""SQLite: схема, подключение, первичное заполнение из финплана."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from .config import TZ, settings
from .seed import CATEGORIES, MONTHLY_CATEGORIES, OBLIGATIONS, SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categories (
    key          TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    emoji        TEXT NOT NULL,
    monthly_plan INTEGER NOT NULL DEFAULT 0,
    sort         INTEGER NOT NULL DEFAULT 0,
    aliases      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS expenses (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    spent_on   TEXT NOT NULL,
    amount     INTEGER NOT NULL CHECK (amount > 0),
    category   TEXT NOT NULL REFERENCES categories(key),
    method     TEXT NOT NULL DEFAULT 'card',
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_expenses_spent_on ON expenses(spent_on);
-- Платежи по графику: долги, взносы, накопления, а также ожидаемые поступления (direction='in').
CREATE TABLE IF NOT EXISTS obligations (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    due_on    TEXT NOT NULL,
    title     TEXT NOT NULL,
    kind      TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'out' CHECK (direction IN ('out', 'in')),
    amount    REAL NOT NULL CHECK (amount > 0),
    currency  TEXT NOT NULL DEFAULT 'UZS' CHECK (currency IN ('UZS', 'USD')),
    goal      TEXT,
    note      TEXT NOT NULL DEFAULT '',
    done_on   TEXT,
    done_uzs  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_obligations_due_on ON obligations(due_on);
-- Фактические поступления. Зарплата привязана к дню выплаты (payday): одна запись на каждую выплату.
CREATE TABLE IF NOT EXISTS incomes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    received_on TEXT NOT NULL,
    amount      INTEGER NOT NULL CHECK (amount > 0),
    kind        TEXT NOT NULL DEFAULT 'other',
    payday      TEXT,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_incomes_received_on ON incomes(received_on);
CREATE UNIQUE INDEX IF NOT EXISTS idx_incomes_salary_payday ON incomes(payday) WHERE kind = 'salary';
-- Движения по целям (резерв, фонд): ручные пополнения/снятия и поступления из obligations.
CREATE TABLE IF NOT EXISTS goal_moves (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    goal          TEXT NOT NULL,
    moved_on      TEXT NOT NULL,
    amount        INTEGER NOT NULL,
    note          TEXT NOT NULL DEFAULT '',
    obligation_id INTEGER REFERENCES obligations(id) ON DELETE CASCADE
);
-- Цели: накопления (save) и долги (debts). Заводятся владельцем; удаления нет — только archived.
CREATE TABLE IF NOT EXISTS goals (
    key      TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    emoji    TEXT NOT NULL DEFAULT '🎯',
    kind     TEXT NOT NULL DEFAULT 'save' CHECK (kind IN ('save', 'debts')),
    target   INTEGER NOT NULL DEFAULT 0,
    deadline TEXT,
    sort     INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0
);
-- Кому владелец открыл просмотр. Писать может только владелец (OWNER_ID / settings.owner_id).
CREATE TABLE IF NOT EXISTS members (
    user_id  INTEGER PRIMARY KEY,
    name     TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    role     TEXT NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer')),
    added_at TEXT NOT NULL
);
-- Одноразовые приглашения: ссылка t.me/<бот>?start=v_<code>, живёт сутки.
CREATE TABLE IF NOT EXISTS invites (
    code       TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_by    INTEGER,
    used_at    TEXT
);
-- Импорт из банка (выгрузка CSV Дзен-мани): операции по картам. uid — ключ строки выгрузки, повторная загрузка
-- того же периода записей не создаёт. status: new — ждёт разбора, done — связана с записями, own — перевод между
-- своими картами, ignored — блокировка с возвратом или пропущена владельцем.
-- held = 1 — разбирает только владелец, правила не применяются: операция возвращена в очередь или раньше начала учёта.
CREATE TABLE IF NOT EXISTS bank_ops (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    uid          TEXT NOT NULL UNIQUE,
    op_date      TEXT NOT NULL,
    account      TEXT NOT NULL,
    to_account   TEXT NOT NULL DEFAULT '',
    payee        TEXT NOT NULL DEFAULT '',
    amount       INTEGER NOT NULL CHECK (amount > 0),
    direction    TEXT NOT NULL CHECK (direction IN ('out', 'in')),
    zen_category TEXT NOT NULL DEFAULT '',
    comment      TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'done', 'own', 'ignored')),
    zen_created  TEXT NOT NULL DEFAULT '',
    held         INTEGER NOT NULL DEFAULT 0,
    import_id    INTEGER NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bank_ops_date ON bank_ops(op_date);
CREATE INDEX IF NOT EXISTS idx_bank_ops_status ON bank_ops(status);
-- Связь операции банка с записями. created = 1 — запись сделана из операции (загрузкой или разбором):
-- «Отменить загрузку» её удаляет (отметку платежа — снимает); 0 — запись была раньше и только связана.
-- prev — JSON прежних суммы, даты и комментария зарплаты, если операция их заменила: «Вернуть» их восстанавливает.
CREATE TABLE IF NOT EXISTS bank_links (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    bank_op_id INTEGER NOT NULL REFERENCES bank_ops(id) ON DELETE CASCADE,
    target     TEXT NOT NULL CHECK (target IN ('expense', 'income', 'obligation')),
    target_id  INTEGER NOT NULL,
    amount     INTEGER NOT NULL,
    created    INTEGER NOT NULL DEFAULT 0,
    prev       TEXT
);
CREATE INDEX IF NOT EXISTS idx_bank_links_op ON bank_links(bank_op_id);
CREATE INDEX IF NOT EXISTS idx_bank_links_target ON bank_links(target, target_id);
-- Правила по получателю: pattern — начало получателя (целыми словами), побеждает самый длинный.
CREATE TABLE IF NOT EXISTS bank_rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern     TEXT NOT NULL,
    direction   TEXT NOT NULL CHECK (direction IN ('out', 'in')),
    action      TEXT NOT NULL CHECK (action IN ('category', 'own', 'ignore', 'salary', 'income')),
    category    TEXT REFERENCES categories(key),
    income_kind TEXT,
    created_at  TEXT NOT NULL,
    UNIQUE (pattern, direction)
);
"""


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(settings.db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def init_db() -> None:
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
        if conn.execute("SELECT 1 FROM categories LIMIT 1").fetchone() is None:
            _seed(conn)
        if conn.execute("SELECT 1 FROM goals LIMIT 1").fetchone() is None:
            _seed_goals(conn)


# Новые колонки к уже существующим таблицам: только добавление, данные не трогаются.
MIGRATIONS = (
    ("members", "expires_at", "TEXT"),      # до какого момента действует просмотр; NULL — бессрочно
    ("invites", "access_days", "INTEGER"),  # на сколько дней даёт доступ приглашение; NULL — бессрочно
    ("categories", "archived", "INTEGER NOT NULL DEFAULT 0"),  # 1 — категория убрана из выбора и плана
    ("categories", "monthly", "INTEGER NOT NULL DEFAULT 0"),   # 1 — трата раз в месяц: прогноз берёт план, а не темп
)


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, decl in MIGRATIONS:
        columns = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def _seed(conn: sqlite3.Connection) -> None:
    for key, value in SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, str(value)))
    for sort, (key, name, emoji, plan, aliases) in enumerate(CATEGORIES):
        conn.execute(
            "INSERT INTO categories(key, name, emoji, monthly_plan, sort, aliases) VALUES (?, ?, ?, ?, ?, ?)",
            (key, name, emoji, plan, sort, aliases),
        )
    conn.executemany("UPDATE categories SET monthly = 1 WHERE key = ?", [(k,) for k in MONTHLY_CATEGORIES])
    for ob in OBLIGATIONS:
        conn.execute(
            "INSERT INTO obligations(due_on, title, kind, direction, amount, currency, goal, note)"
            " VALUES (:due_on, :title, :kind, :direction, :amount, :currency, :goal, :note)",
            {"direction": "out", "currency": "UZS", "goal": None, "note": "", **ob},
        )


def _seed_goals(conn: sqlite3.Connection) -> None:
    """Три прежние цели — из settings (ключи остаются в базе, но дальше не используются)."""
    def num(key: str) -> int:
        return int(float(get_setting(conn, key, "0")))
    conn.executemany(
        "INSERT INTO goals(key, name, emoji, kind, target, deadline, sort) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [("tuition", "Учёба", "🎓", "save", num("tuition_target"), get_setting(conn, "tuition_deadline"), 1),
         ("debts", "Долги", "🤝", "debts", 0, None, 2),
         ("reserve", "Резерв", "🛟", "save", num("reserve_target"), None, 3)],
    )


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: object) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def get_owner_id() -> int | None:
    if settings.owner_id:
        return settings.owner_id
    with connect() as conn:
        value = get_setting(conn, "owner_id")
    return int(value) if value and value.isdigit() else None


def set_owner_id(user_id: int) -> None:
    with connect() as conn:
        set_setting(conn, "owner_id", user_id)
