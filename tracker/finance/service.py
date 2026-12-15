"""Изменения данных — общие для бота и Mini App."""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date

from .db import now_iso, set_setting
from .stats import nearest_payday, obligation_dict, paydays_in_month, today, usd_rate

METHODS = {"card": "Карта", "cash": "Наличные", "transfer": "Перевод"}


class NotFound(Exception):
    pass


class Invalid(Exception):
    pass


def _check_category(conn: sqlite3.Connection, key: str) -> None:
    if conn.execute("SELECT 1 FROM categories WHERE key = ? AND archived = 0", (key,)).fetchone() is None:
        raise Invalid(f"Нет категории {key!r}")


def add_expense(conn: sqlite3.Connection, amount: int, category: str, method: str = "card",
                note: str = "", spent_on: date | None = None) -> int:
    if amount <= 0:
        raise Invalid("Сумма должна быть больше нуля")
    if method not in METHODS:
        raise Invalid("Неизвестный способ оплаты")
    _check_category(conn, category)
    cur = conn.execute(
        "INSERT INTO expenses(spent_on, amount, category, method, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        ((spent_on or today()).isoformat(), int(amount), category, method, note.strip()[:200], now_iso()),
    )
    return int(cur.lastrowid)


def get_expense(conn: sqlite3.Connection, expense_id: int) -> dict:
    row = conn.execute(
        "SELECT e.*, c.name AS category_name, c.emoji FROM expenses e JOIN categories c ON c.key = e.category"
        " WHERE e.id = ?", (expense_id,)).fetchone()
    if row is None:
        raise NotFound
    return dict(row)


def delete_expense(conn: sqlite3.Connection, expense_id: int) -> None:
    if conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,)).rowcount == 0:
        raise NotFound


def set_expense_category(conn: sqlite3.Connection, expense_id: int, category: str) -> None:
    _check_category(conn, category)
    if conn.execute("UPDATE expenses SET category = ? WHERE id = ?", (category, expense_id)).rowcount == 0:
        raise NotFound


def last_expense_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM expenses ORDER BY id DESC LIMIT 1").fetchone()
    return int(row["id"]) if row else None


INCOME_KINDS = {"salary": "Зарплата", "side": "Подработка", "gift": "Подарок", "refund": "Возврат", "other": "Другое"}


def record_salary(conn: sqlite3.Connection, payday: date, amount: int, received_on: date | None = None,
                  note: str = "") -> int:
    """Отметить, что зарплата за выплату payday пришла (повторная отметка обновляет сумму/дату)."""
    if amount <= 0:
        raise Invalid("Сумма должна быть больше нуля")
    if payday not in paydays_in_month(payday):
        raise Invalid("Зарплата бывает 15-го и в последний день месяца")
    when = (received_on or today()).isoformat()
    row = conn.execute("SELECT id FROM incomes WHERE kind = 'salary' AND payday = ?", (payday.isoformat(),)).fetchone()
    if row:
        conn.execute("UPDATE incomes SET amount = ?, received_on = ?, note = ? WHERE id = ?",
                     (int(amount), when, note.strip()[:200], row["id"]))
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO incomes(received_on, amount, kind, payday, note, created_at) VALUES (?, ?, 'salary', ?, ?, ?)",
        (when, int(amount), payday.isoformat(), note.strip()[:200], now_iso()),
    )
    return int(cur.lastrowid)


def add_income(conn: sqlite3.Connection, amount: int, kind: str = "other", received_on: date | None = None,
               note: str = "") -> int:
    if kind not in INCOME_KINDS:
        raise Invalid("Неизвестный вид поступления")
    received_on = received_on or today()
    if kind == "salary":
        return record_salary(conn, nearest_payday(received_on), amount, received_on, note)
    if amount <= 0:
        raise Invalid("Сумма должна быть больше нуля")
    cur = conn.execute(
        "INSERT INTO incomes(received_on, amount, kind, note, created_at) VALUES (?, ?, ?, ?, ?)",
        (received_on.isoformat(), int(amount), kind, note.strip()[:200], now_iso()),
    )
    return int(cur.lastrowid)


def get_income(conn: sqlite3.Connection, income_id: int) -> dict:
    row = conn.execute("SELECT * FROM incomes WHERE id = ?", (income_id,)).fetchone()
    if row is None:
        raise NotFound
    return dict(row)


def delete_income(conn: sqlite3.Connection, income_id: int) -> None:
    if conn.execute("DELETE FROM incomes WHERE id = ?", (income_id,)).rowcount == 0:
        raise NotFound


def get_obligation(conn: sqlite3.Connection, ob_id: int) -> dict:
    row = conn.execute("SELECT * FROM obligations WHERE id = ?", (ob_id,)).fetchone()
    if row is None:
        raise NotFound
    return obligation_dict(row, usd_rate(conn), today())


def mark_obligation(conn: sqlite3.Connection, ob_id: int, done_uzs: int | None = None,
                    done_on: date | None = None) -> dict:
    ob = get_obligation(conn, ob_id)
    amount = int(done_uzs) if done_uzs else ob["uzs"]
    if amount <= 0:
        raise Invalid("Сумма должна быть больше нуля")
    when = (done_on or today()).isoformat()
    conn.execute("UPDATE obligations SET done_on = ?, done_uzs = ? WHERE id = ?", (when, amount, ob_id))
    conn.execute("DELETE FROM goal_moves WHERE obligation_id = ?", (ob_id,))
    if ob["direction"] == "in" and ob["goal"]:
        conn.execute(
            "INSERT INTO goal_moves(goal, moved_on, amount, note, obligation_id) VALUES (?, ?, ?, ?, ?)",
            (ob["goal"], when, amount, ob["title"], ob_id),
        )
    return get_obligation(conn, ob_id)


def unmark_obligation(conn: sqlite3.Connection, ob_id: int) -> dict:
    get_obligation(conn, ob_id)
    conn.execute("UPDATE obligations SET done_on = NULL, done_uzs = NULL WHERE id = ?", (ob_id,))
    conn.execute("DELETE FROM goal_moves WHERE obligation_id = ?", (ob_id,))
    return get_obligation(conn, ob_id)


def add_obligation(conn: sqlite3.Connection, due_on: date, title: str, amount: float, currency: str = "UZS",
                   goal: str | None = None, direction: str = "out", note: str = "") -> int:
    if amount <= 0 or not title.strip():
        raise Invalid("Нужны название и сумма больше нуля")
    if currency not in ("UZS", "USD") or direction not in ("in", "out"):
        raise Invalid("Неверная валюта или направление")
    if goal is not None:
        _check_goal(conn, goal)
    cur = conn.execute(
        "INSERT INTO obligations(due_on, title, kind, direction, amount, currency, goal, note)"
        " VALUES (?, ?, 'custom', ?, ?, ?, ?, ?)",
        (due_on.isoformat(), title.strip()[:120], direction, amount, currency, goal, note.strip()[:200]),
    )
    return int(cur.lastrowid)


def delete_obligation(conn: sqlite3.Connection, ob_id: int) -> None:
    if conn.execute("DELETE FROM obligations WHERE id = ?", (ob_id,)).rowcount == 0:
        raise NotFound


def _check_goal(conn: sqlite3.Connection, key: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM goals WHERE key = ? AND archived = 0", (key,)).fetchone()
    if row is None:
        raise Invalid("Неизвестная цель")
    return row


def goal_move(conn: sqlite3.Connection, goal: str, amount: int, note: str = "", on: date | None = None) -> int:
    if _check_goal(conn, goal)["kind"] != "save":
        raise Invalid("Пополнять можно только цель-накопление")
    if amount == 0:
        raise Invalid("Сумма не может быть нулём")
    cur = conn.execute(
        "INSERT INTO goal_moves(goal, moved_on, amount, note) VALUES (?, ?, ?, ?)",
        (goal, (on or today()).isoformat(), int(amount), note.strip()[:200]),
    )
    return int(cur.lastrowid)


def _name(value: str) -> str:
    value = (value or "").strip()
    if not 1 <= len(value) <= 40:
        raise Invalid("Название — от 1 до 40 символов")
    return value


def _new_key(conn: sqlite3.Connection, table: str, prefix: str) -> str:
    """Ключ вида g1, g2, … — следующий свободный номер."""
    taken = {r[0] for r in conn.execute(f"SELECT key FROM {table}")}
    n = 1
    while f"{prefix}{n}" in taken:
        n += 1
    return f"{prefix}{n}"


def _next_sort(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COALESCE(MAX(sort), 0) + 1 FROM {table}").fetchone()[0])


def _update(conn: sqlite3.Connection, table: str, key: str, fields: dict) -> None:
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE {table} SET {sets} WHERE key = ?", (*fields.values(), key))


_KEEP = object()  # «поле не передано» — в отличие от None («сбросить»)


def add_goal(conn: sqlite3.Connection, name: str, emoji: str = "🎯", kind: str = "save", target: int = 0,
             deadline: date | None = None) -> str:
    if kind not in ("save", "debts"):
        raise Invalid("Неизвестный вид цели")
    if kind == "save" and int(target or 0) <= 0:
        raise Invalid("Сумма цели должна быть больше нуля")
    key = _new_key(conn, "goals", "g")
    conn.execute(
        "INSERT INTO goals(key, name, emoji, kind, target, deadline, sort) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (key, _name(name), (emoji or "🎯").strip()[:8], kind, int(target) if kind == "save" else 0,
         deadline.isoformat() if deadline else None, _next_sort(conn, "goals")),
    )
    return key


def update_goal(conn: sqlite3.Connection, key: str, name: str | None = None, emoji: str | None = None,
                target: int | None = None, deadline: object = _KEEP) -> None:
    goal = conn.execute("SELECT * FROM goals WHERE key = ?", (key,)).fetchone()
    if goal is None:
        raise NotFound
    fields: dict = {}
    if name is not None:
        fields["name"] = _name(name)
    if emoji is not None:
        fields["emoji"] = emoji.strip()[:8] or "🎯"
    if target is not None:
        if goal["kind"] != "save" or int(target) <= 0:
            raise Invalid("Сумма цели — только для накоплений и больше нуля")
        fields["target"] = int(target)
    if deadline is not _KEEP:
        fields["deadline"] = deadline.isoformat() if deadline else None
    _update(conn, "goals", key, fields)


def archive_goal(conn: sqlite3.Connection, key: str) -> None:
    if conn.execute("UPDATE goals SET archived = 1 WHERE key = ?", (key,)).rowcount == 0:
        raise NotFound


def _aliases(value: str) -> str:
    return ",".join(s.strip().lower() for s in (value or "").split(",") if s.strip())


def add_category(conn: sqlite3.Connection, name: str, emoji: str = "📦", plan: int = 0, aliases: str = "",
                 monthly: bool = False) -> str:
    if int(plan) < 0:
        raise Invalid("План не может быть отрицательным")
    key = _new_key(conn, "categories", "c")
    conn.execute(
        "INSERT INTO categories(key, name, emoji, monthly_plan, sort, aliases, monthly) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (key, _name(name), (emoji or "📦").strip()[:8], int(plan), _next_sort(conn, "categories"), _aliases(aliases),
         int(bool(monthly))),
    )
    return key


def update_category(conn: sqlite3.Connection, key: str, name: str | None = None, emoji: str | None = None,
                    plan: int | None = None, aliases: str | None = None, monthly: bool | None = None) -> None:
    if conn.execute("SELECT 1 FROM categories WHERE key = ?", (key,)).fetchone() is None:
        raise NotFound
    fields: dict = {}
    if name is not None:
        fields["name"] = _name(name)
    if emoji is not None:
        fields["emoji"] = emoji.strip()[:8] or "📦"
    if plan is not None:
        if int(plan) < 0:
            raise Invalid("План не может быть отрицательным")
        fields["monthly_plan"] = int(plan)
    if aliases is not None:
        fields["aliases"] = _aliases(aliases)
    if monthly is not None:
        fields["monthly"] = int(bool(monthly))
    _update(conn, "categories", key, fields)


def archive_category(conn: sqlite3.Connection, key: str) -> None:
    if conn.execute("SELECT 1 FROM categories WHERE key = ?", (key,)).fetchone() is None:
        raise NotFound
    left = conn.execute("SELECT COUNT(*) FROM categories WHERE archived = 0 AND key != ?", (key,)).fetchone()[0]
    if left == 0:
        raise Invalid("Нельзя убрать последнюю категорию")
    conn.execute("UPDATE categories SET archived = 1 WHERE key = ?", (key,))


EDITABLE_SETTINGS = {"usd_rate": float, "salary_main": int, "salary_mid": int,
                     "tracking_start": date.fromisoformat, "opening_balance": int}
# могут быть нулём: остатка на начало учёта может не быть
ZERO_OK = {"opening_balance"}


def update_settings(conn: sqlite3.Connection, values: dict, plans: dict[str, int] | None = None) -> None:
    for key, value in values.items():
        if value is None:
            continue
        if key not in EDITABLE_SETTINGS:
            raise Invalid(f"Нельзя менять {key}")
        try:
            parsed = EDITABLE_SETTINGS[key](value)
        except (TypeError, ValueError) as exc:
            raise Invalid(f"Неверное значение {key}") from exc
        if isinstance(parsed, (int, float)) and (parsed < 0 or (parsed == 0 and key not in ZERO_OK)):
            raise Invalid(f"{key} должно быть больше нуля")
        set_setting(conn, key, parsed.isoformat() if isinstance(parsed, date) else parsed)
    for key, plan in (plans or {}).items():
        if int(plan) < 0:
            raise Invalid("План не может быть отрицательным")
        _check_category(conn, key)
        conn.execute("UPDATE categories SET monthly_plan = ? WHERE key = ?", (int(plan), key))


def export_csv(conn: sqlite3.Connection) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Дата", "Сумма, сум", "Категория", "Способ оплаты", "Комментарий"])
    for r in conn.execute(
        "SELECT e.spent_on, e.amount, c.name, e.method, e.note FROM expenses e"
        " JOIN categories c ON c.key = e.category ORDER BY e.spent_on, e.id"
    ):
        w.writerow([r[0], r[1], r[2], METHODS.get(r[3], r[3]), r[4]])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM — чтобы Excel открыл кириллицу
