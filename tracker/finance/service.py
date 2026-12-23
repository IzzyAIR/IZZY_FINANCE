"""Изменения данных — общие для бота и Mini App."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import date, timedelta

from . import bankimport
from .bankimport import is_transfer, rule_matches, same_amount
from .db import now_iso, set_setting
from .stats import bank_rules, nearest_payday, obligation_dict, paydays_in_month, today, tracked_from, usd_rate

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
    _release(conn, "expense", expense_id)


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
    _release(conn, "income", income_id)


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
    _release(conn, "obligation", ob_id)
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
    _release(conn, "obligation", ob_id)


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


# ---------------- импорт из банка (выгрузка CSV Дзен-мани) ----------------
# Порядок разбора — docs/logic.md, раздел «Импорт из банка». Шаги 1–3 — bankimport.classify, 4–6 — здесь.

MATCH_DAYS = 3                                    # связь с записью бота: разница дат до трёх дней
CASHBACK = ("CASHBACK", "КЕШБЭК", "КЭШБЭК", "КЕШБЕК", "КЭШБЕК")
RULE_ACTIONS = ("category", "own", "ignore", "salary", "income")


def _bank_op(conn: sqlite3.Connection, op_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM bank_ops WHERE id = ?", (op_id,)).fetchone()
    if row is None:
        raise NotFound
    return row


def _new_op(conn: sqlite3.Connection, op_id: int, direction: str | None = None) -> sqlite3.Row:
    op = _bank_op(conn, op_id)
    if op["status"] != "new":
        raise Invalid("Операция уже разобрана")
    if direction and op["direction"] != direction:
        raise Invalid("Это расход" if op["direction"] == "out" else "Это поступление")
    return op


def _link(conn: sqlite3.Connection, op_id: int, target: str, target_id: int, amount: int, created: bool,
          prev: dict | None = None) -> None:
    conn.execute("INSERT INTO bank_links(bank_op_id, target, target_id, amount, created, prev) VALUES (?, ?, ?, ?, ?, ?)",
                 (op_id, target, target_id, int(amount), int(created), json.dumps(prev) if prev else None))
    conn.execute("UPDATE bank_ops SET status = 'done' WHERE id = ?", (op_id,))


def _release(conn: sqlite3.Connection, target: str, target_id: int) -> None:
    """Запись удалена или отметка снята: связь убирается, операция без связей снова ждёт разбора владельцем."""
    ops = [r[0] for r in conn.execute("SELECT bank_op_id FROM bank_links WHERE target = ? AND target_id = ?",
                                      (target, target_id))]
    if not ops:
        return
    conn.execute("DELETE FROM bank_links WHERE target = ? AND target_id = ?", (target, target_id))
    conn.executemany("UPDATE bank_ops SET status = 'new', held = 1 WHERE id = ? AND status = 'done'"
                     " AND NOT EXISTS (SELECT 1 FROM bank_links WHERE bank_op_id = bank_ops.id)", [(i,) for i in ops])


def _note(op: sqlite3.Row) -> str:
    return bankimport.payee_key(op["payee"])[:60]


def _method(op: sqlite3.Row) -> str:
    return "transfer" if is_transfer(op["payee"]) else "card"


def import_bank_csv(conn: sqlite3.Connection, data: bytes) -> dict:
    """Загрузить выгрузку: новые строки в bank_ops, затем разбор. Ошибка формата — bankimport.FormatError, без записи."""
    rows, skipped = bankimport.read_csv(data)
    known = {r[0] for r in conn.execute("SELECT uid FROM bank_ops")}
    fresh = _refresh_changed(conn, rows, [r for r in rows if r.uid not in known])
    # номер загрузки — из счётчика id операций: после отмены он не повторяется, и старая кнопка не отменит новую загрузку
    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'bank_ops'").fetchone()
    import_id = int(seq[0] if seq else 0) + 1
    start = tracked_from(conn)
    status = bankimport.classify(fresh)
    now = now_iso()
    conn.executemany(
        "INSERT INTO bank_ops(uid, op_date, account, to_account, payee, amount, direction, zen_category, comment,"
        " status, zen_created, held, import_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(r.uid, r.op_date.isoformat(), r.account, r.to_account, r.payee[:120], r.amount,
          "in" if r.kind == "in" else "out", r.zen_category[:60], r.comment[:200], status.get(r.uid, "new"),
          r.created, int(r.op_date.isoformat() < start), import_id, now) for r in fresh])
    linked = _match_records(conn, _queue(conn, import_id))
    _apply_rules(conn, [op for op in _queue(conn, import_id) if not op["held"]])
    counts = dict(conn.execute("SELECT status, COUNT(*) FROM bank_ops WHERE import_id = ? GROUP BY status",
                               (import_id,)).fetchall())
    accounts: dict[str, str] = {}
    for r in rows:
        for acc in (r.account, r.to_account):
            if acc and accounts.get(acc, "") < r.op_date.isoformat():
                accounts[acc] = r.op_date.isoformat()
    return {
        "import_id": import_id, "rows": len(rows), "known": len(rows) - len(fresh), "added": len(fresh),
        "own": counts.get("own", 0), "ignored": counts.get("ignored", 0), "linked": linked,
        "by_rules": counts.get("done", 0) - linked, "queue": counts.get("new", 0), "skipped": skipped,
        "early": conn.execute("SELECT COUNT(*) FROM bank_ops WHERE import_id = ? AND status = 'new' AND op_date < ?",
                              (import_id, start)).fetchone()[0],
        "period": [min(r.op_date for r in rows).isoformat(), max(r.op_date for r in rows).isoformat()] if rows else None,
        "accounts": accounts,
    }


def _queue(conn: sqlite3.Connection, import_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM bank_ops WHERE import_id = ? AND status = 'new' ORDER BY op_date, id",
                        (import_id,)).fetchall()


def _refresh_changed(conn: sqlite3.Connection, rows: list[bankimport.Row],
                     fresh: list[bankimport.Row]) -> list[bankimport.Row]:
    """Операция уже загружена, но в Дзен-мани у неё сменилось название счёта или получатель: обновить ключ, не задвоить.

    Та же операция — прежний ключ пропал из файла, хотя файл охватывает её дату; совпали createdDate, направление и
    сумма, дата — до трёх дней, и не изменилось хотя бы одно из двух: счёт или получатель. → действительно новые строки.
    """
    if not fresh:
        return fresh
    uids = {r.uid for r in rows}
    lo, hi = min(r.op_date for r in rows).isoformat(), max(r.op_date for r in rows).isoformat()
    gone: dict[tuple, list[sqlite3.Row]] = {}
    for op in conn.execute("SELECT * FROM bank_ops WHERE zen_created <> '' AND op_date BETWEEN ? AND ?", (lo, hi)):
        if op["uid"] not in uids:
            gone.setdefault((op["zen_created"], op["direction"], op["amount"]), []).append(op)
    new = []
    for r in fresh:
        old = gone.get((r.created, "in" if r.kind == "in" else "out", r.amount), [])
        op = next((o for o in old if abs((date.fromisoformat(o["op_date"]) - r.op_date).days) <= MATCH_DAYS
                   and (o["account"] == r.account or bankimport.payee_key(o["payee"]) == bankimport.payee_key(r.payee))),
                  None)
        if op is None:
            new.append(r)
            continue
        old.remove(op)
        conn.execute("UPDATE bank_ops SET uid = ?, account = ?, to_account = ?, payee = ? WHERE id = ?",
                     (r.uid, r.account, r.to_account, r.payee[:120], op["id"]))
    return new


def _match_records(conn: sqlite3.Connection, ops: list[sqlite3.Row]) -> int:
    """Шаг 4: связать операции с записями, которых ещё нет в bank_links (трата, оплаченный платёж, поступление).

    Наличные не подходят: в банке их нет. Поездка на такси — только с тратой категории «Такси». ±3 дня, сумма — same_amount. Пары подбираются по ближайшей дате, затем по меньшей разнице суммы: так две одинаковые
    траты одного дня связываются с двумя операциями, а не остаются в очереди.
    """
    if not ops:
        return 0
    lo = (date.fromisoformat(min(o["op_date"] for o in ops)) - timedelta(days=MATCH_DAYS)).isoformat()
    hi = (date.fromisoformat(max(o["op_date"] for o in ops)) + timedelta(days=MATCH_DAYS)).isoformat()
    unlinked = "NOT EXISTS (SELECT 1 FROM bank_links l WHERE l.target = '{t}' AND l.target_id = x.id)"
    records = {
        "out": [("expense", r) for r in conn.execute(
            "SELECT id, spent_on AS d, amount AS a, category FROM expenses x WHERE method <> 'cash'"
            " AND spent_on BETWEEN ? AND ? AND "
            + unlinked.format(t="expense"), (lo, hi))]
        + [("obligation", r) for r in conn.execute(
            "SELECT id, done_on AS d, done_uzs AS a FROM obligations x WHERE direction = 'out' AND done_on IS NOT NULL"
            " AND done_uzs > 0 AND done_on BETWEEN ? AND ? AND " + unlinked.format(t="obligation"), (lo, hi))],
        "in": [("income", r) for r in conn.execute(
            "SELECT id, received_on AS d, amount AS a FROM incomes x WHERE received_on BETWEEN ? AND ? AND "
            + unlinked.format(t="income"), (lo, hi))],
    }
    pairs = []
    for op in ops:
        d = date.fromisoformat(op["op_date"])
        taxi = op["direction"] == "out" and bankimport.is_taxi(op["payee"])
        for target, r in records[op["direction"]]:
            if taxi and not (target == "expense" and r["category"] == "taxi"):
                continue
            days = abs((date.fromisoformat(r["d"]) - d).days)
            if days <= MATCH_DAYS and same_amount(op["amount"], r["a"]):
                pairs.append((days, abs(op["amount"] - r["a"]) / r["a"], op["id"], target, r["id"]))
    taken_ops: set[int] = set()
    taken: set[tuple[str, int]] = set()
    for _, _, op_id, target, rec_id in sorted(pairs):
        if op_id in taken_ops or (target, rec_id) in taken:
            continue
        taken_ops.add(op_id)
        taken.add((target, rec_id))
        amount = next(o["amount"] for o in ops if o["id"] == op_id)
        _link(conn, op_id, target, rec_id, amount, created=False)
    return len(taken_ops)


def _find_rule(rules: list[dict], op: sqlite3.Row) -> dict | None:
    """Правило для операции: то же направление, самое длинное начало получателя (rules уже отсортированы)."""
    return next((r for r in rules if r["direction"] == op["direction"] and rule_matches(r["pattern"], op["payee"])), None)


def _apply_rules(conn: sqlite3.Connection, ops: list[sqlite3.Row]) -> None:
    """Шаг 5: кешбэк — поступлением «Возврат», остальное — по правилу."""
    rules = bank_rules(conn)
    for op in ops:
        if op["direction"] == "in" and any(w in op["payee"] for w in CASHBACK):
            income_id = add_income(conn, op["amount"], "refund", date.fromisoformat(op["op_date"]), "кешбэк")
            _link(conn, op["id"], "income", income_id, op["amount"], created=True)
        elif rule := _find_rule(rules, op):
            _apply_rule(conn, op, rule)


def _apply_rule(conn: sqlite3.Connection, op: sqlite3.Row, rule: sqlite3.Row) -> bool:
    action, when = rule["action"], date.fromisoformat(op["op_date"])
    if action not in ("own", "ignore") and is_transfer(op["payee"]):  # короткое правило подошло к переводу на карту
        return False
    if action in ("own", "ignore"):
        conn.execute("UPDATE bank_ops SET status = ? WHERE id = ?", ("own" if action == "own" else "ignored", op["id"]))
        return True
    if action == "category" and op["direction"] == "out":
        try:
            expense_id = add_expense(conn, op["amount"], rule["category"], _method(op), _note(op), when)
        except Invalid:  # категория убрана в архив — операция ждёт разбора
            return False
        _link(conn, op["id"], "expense", expense_id, op["amount"], created=True)
        return True
    if action == "income" and op["direction"] == "in":
        income_id = add_income(conn, op["amount"], rule["income_kind"] or "other", when, _note(op))
        _link(conn, op["id"], "income", income_id, op["amount"], created=True)
        return True
    if action == "salary" and op["direction"] == "in":
        payday = nearest_payday(when)
        rec = conn.execute(
            "SELECT i.id, i.amount, EXISTS (SELECT 1 FROM bank_links l WHERE l.target = 'income' AND l.target_id = i.id)"
            " AS linked FROM incomes i WHERE kind = 'salary' AND payday = ?", (payday.isoformat(),)).fetchone()
        if rec is None:
            income_id = record_salary(conn, payday, op["amount"], when)
            _link(conn, op["id"], "income", income_id, op["amount"], created=True)
            return True
        if not rec["linked"] and same_amount(op["amount"], rec["amount"]):
            _link(conn, op["id"], "income", rec["id"], op["amount"], created=False)
            return True
        return False  # выплата уже отмечена другой суммой или связана: заменить сумму, премия или другое — решает владелец
    return False


def add_bank_rule(conn: sqlite3.Connection, pattern: str, action: str, category: str | None = None,
                  income_kind: str | None = None, direction: str | None = None) -> int:
    """Правило по получателю и направлению (own и ignore — только с direction: возврат и покупка — разные операции). Для переводов на карту — только «свой перевод» или «пропустить»: получателя в них нет."""
    pattern = bankimport.payee_key(pattern)
    if len(pattern) < 3:
        raise Invalid("Фрагмент получателя — от 3 символов")
    if action not in RULE_ACTIONS:
        raise Invalid("Неизвестное действие правила")
    if action in ("category", "income", "salary") and is_transfer(pattern):
        raise Invalid("У переводов на карту нет получателя — правило по категории для них не работает")
    direction = {"category": "out", "income": "in", "salary": "in"}.get(action, direction)
    if direction not in ("out", "in"):
        raise Invalid("Укажи направление правила")
    if action == "category":
        _check_category(conn, category or "")
    else:
        category = None
    if action == "income":
        if income_kind not in INCOME_KINDS or income_kind == "salary":
            raise Invalid("Неизвестный вид поступления")
    else:
        income_kind = None
    conn.execute(
        "INSERT INTO bank_rules(pattern, direction, action, category, income_kind, created_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(pattern, direction) DO UPDATE SET action = excluded.action, category = excluded.category,"
        " income_kind = excluded.income_kind", (pattern, direction, action, category, income_kind, now_iso()))
    return int(conn.execute("SELECT id FROM bank_rules WHERE pattern = ? AND direction = ?",
                            (pattern, direction)).fetchone()[0])


def delete_bank_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    if conn.execute("DELETE FROM bank_rules WHERE id = ?", (rule_id,)).rowcount == 0:
        raise NotFound


def bank_to_expense(conn: sqlite3.Connection, op_id: int, category: str, note: str | None = None,
                    remember: bool = False) -> int:
    """Расход из банка → трата банковской суммой (с комиссией). remember — правило по получателю."""
    op = _new_op(conn, op_id, "out")
    expense_id = add_expense(conn, op["amount"], category, _method(op),
                             _note(op) if note is None else note, date.fromisoformat(op["op_date"]))
    _link(conn, op_id, "expense", expense_id, op["amount"], created=True)
    if remember:
        add_bank_rule(conn, op["payee"], "category", category)
    return expense_id


def bank_to_income(conn: sqlite3.Connection, op_id: int, kind: str, note: str | None = None,
                   remember: bool = False) -> int:
    """Поступление из банка. kind='salary' — к ближайшему дню выплаты; уже отмеченная выплата получает сумму банка."""
    op = _new_op(conn, op_id, "in")
    when = date.fromisoformat(op["op_date"])
    note = _note(op) if note is None else note
    if kind == "salary":
        payday = nearest_payday(when)
        rec = conn.execute(
            "SELECT i.*, EXISTS (SELECT 1 FROM bank_links l WHERE l.target = 'income' AND l.target_id = i.id) AS linked"
            " FROM incomes i WHERE kind = 'salary' AND payday = ?", (payday.isoformat(),)).fetchone()
        if rec is not None and rec["linked"]:
            raise Invalid("Эта выплата уже связана с другой операцией — это премия или другое поступление?")
        prev = {k: rec[k] for k in ("amount", "received_on", "note")} if rec is not None else None
        income_id = record_salary(conn, payday, op["amount"], when, note)
        # прежняя отметка выплаты при возврате и отмене загрузки восстанавливается (prev), новая — удаляется
        _link(conn, op_id, "income", income_id, op["amount"], created=prev is None, prev=prev)
    else:
        income_id = add_income(conn, op["amount"], kind, when, note)
        _link(conn, op_id, "income", income_id, op["amount"], created=True)
    if remember:
        add_bank_rule(conn, op["payee"], "salary" if kind == "salary" else "income", income_kind=kind)
    return income_id


def bank_to_obligation(conn: sqlite3.Connection, op_id: int, ob_id: int) -> dict:
    """Расход из банка — оплата платежа по графику: фактическая сумма — сумма банка."""
    op = _new_op(conn, op_id, "out")
    ob = get_obligation(conn, ob_id)
    if ob["direction"] != "out" or ob["done_on"]:
        raise Invalid("Платёж уже отмечен или это ожидаемое поступление")
    mark_obligation(conn, ob_id, op["amount"], date.fromisoformat(op["op_date"]))
    _link(conn, op_id, "obligation", ob_id, op["amount"], created=True)
    return get_obligation(conn, ob_id)


def bank_split(conn: sqlite3.Connection, op_id: int, parts: list[tuple[int, str, str]],
               obligation_ids: list[int] | tuple[int, ...] = ()) -> list[int]:
    """Один расход банка → несколько трат (сумма, категория, комментарий) и оплат платежей.

    Остаток в пределах same_amount — комиссия: добавляется к первой трате (без трат — к первому платежу).
    """
    op = _new_op(conn, op_id, "out")
    obs = [get_obligation(conn, i) for i in obligation_ids]
    if any(o["direction"] != "out" or o["done_on"] for o in obs):
        raise Invalid("Платёж уже отмечен или это ожидаемое поступление")
    if not parts and not obs:
        raise Invalid("Нужна хотя бы одна часть")
    if any(int(a) <= 0 for a, _, _ in parts):
        raise Invalid("Сумма части должна быть больше нуля")
    total = sum(int(a) for a, _, _ in parts) + sum(o["uzs"] for o in obs)
    rest = op["amount"] - total
    if rest < 0:
        raise Invalid(f"Части больше суммы операции на {-rest:,}".replace(",", " "))
    if not same_amount(op["amount"], total):
        raise Invalid(f"Не хватает {rest:,} — добавь часть".replace(",", " "))
    when = date.fromisoformat(op["op_date"])
    ids = []
    for n, (amount, category, note) in enumerate(parts):
        amount = int(amount) + (rest if n == 0 else 0)
        expense_id = add_expense(conn, amount, category, _method(op), note, when)
        _link(conn, op_id, "expense", expense_id, amount, created=True)
        ids.append(expense_id)
    for n, o in enumerate(obs):
        amount = o["uzs"] + (rest if n == 0 and not parts else 0)
        mark_obligation(conn, o["id"], amount, when)
        _link(conn, op_id, "obligation", o["id"], amount, created=True)
    return ids


def bank_link(conn: sqlite3.Connection, op_id: int, targets: list[tuple[str, int]]) -> None:
    """Операция банка уже записана вручную: связать с записями, ничего не создавая.

    Одна запись — операция может быть её частью (долг пришёл двумя переводами). Несколько записей — вместе они
    должны дать сумму операции (один перевод записан тремя строками).
    """
    op = _new_op(conn, op_id)
    allowed = ("income",) if op["direction"] == "in" else ("expense", "obligation")
    if not targets or len(set(targets)) != len(targets) or any(t not in allowed for t, _ in targets):
        raise Invalid("Неверный набор записей")
    left = [_unlinked_amount(conn, t, i) for t, i in targets]
    total = sum(left)
    if op["amount"] > total and not same_amount(op["amount"], total):
        raise Invalid(f"Записей не хватает на {op['amount'] - total:,}".replace(",", " "))
    if len(targets) > 1 and not same_amount(op["amount"], total):
        raise Invalid(f"Записи больше суммы операции на {total - op['amount']:,}".replace(",", " "))
    for (target, target_id), amount in zip(targets, left):
        _link(conn, op_id, target, target_id, op["amount"] if len(targets) == 1 else amount, created=False)


def _unlinked_amount(conn: sqlite3.Connection, target: str, target_id: int) -> int:
    """Сколько от записи ещё не связано с операциями банка. Invalid — если связана целиком."""
    sql = {"expense": "SELECT amount FROM expenses WHERE id = ?",
           "income": "SELECT amount FROM incomes WHERE id = ?",
           "obligation": "SELECT done_uzs FROM obligations WHERE id = ? AND direction = 'out' AND done_on IS NOT NULL"}
    row = conn.execute(sql[target], (target_id,)).fetchone()
    if row is None:
        raise NotFound
    linked = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM bank_links WHERE target = ? AND target_id = ?",
                          (target, target_id)).fetchone()[0]
    if linked and same_amount(linked, row[0]) or linked >= row[0]:
        raise Invalid("Эта запись уже связана с другой операцией")
    return int(row[0] - linked)


def bank_skip(conn: sqlite3.Connection, op_id: int, own: bool = False, remember: bool = False) -> None:
    """Не учитывать операцию: own — перевод между своими картами, иначе — пропустить."""
    op = _new_op(conn, op_id)
    conn.execute("UPDATE bank_ops SET status = ? WHERE id = ?", ("own" if own else "ignored", op_id))
    if remember:
        add_bank_rule(conn, op["payee"], "own" if own else "ignore", direction=op["direction"])


def bank_remember(conn: sqlite3.Connection, op_id: int) -> tuple[str, int]:
    """«Запомнить»: правило по тому, как разобрана операция, и сразу — к операциям этого получателя в очереди.

    Сначала — сверка с записями (шаг 4): трату могли внести, пока операция ждала. Операции, которые владелец вернул
    в очередь, не трогаются. → (получатель, сколько разобрано).
    """
    op = _bank_op(conn, op_id)
    links = conn.execute("SELECT * FROM bank_links WHERE bank_op_id = ?", (op_id,)).fetchall()
    if op["status"] == "ignored":
        rule_id = add_bank_rule(conn, op["payee"], "ignore", direction=op["direction"])
    elif len(links) == 1 and links[0]["target"] == "expense":
        rule_id = add_bank_rule(conn, op["payee"], "category", get_expense(conn, links[0]["target_id"])["category"])
    elif len(links) == 1 and links[0]["target"] == "income":
        kind = get_income(conn, links[0]["target_id"])["kind"]
        rule_id = add_bank_rule(conn, op["payee"], "salary" if kind == "salary" else "income", income_kind=kind)
    else:
        raise Invalid("По этой операции правило не составить")
    rules = bank_rules(conn)
    ops = [o for o in conn.execute("SELECT * FROM bank_ops WHERE status = 'new' AND held = 0 ORDER BY op_date, id")
           if (r := _find_rule(rules, o)) and r["id"] == rule_id]
    _match_records(conn, ops)
    _apply_rules(conn, [o for o in ops if _bank_op(conn, o["id"])["status"] == "new"])
    return bankimport.payee_key(op["payee"]), sum(_bank_op(conn, o["id"])["status"] != "new" for o in ops)


def _unsort(conn: sqlite3.Connection, op_id: int) -> dict[str, int]:
    """Убрать результат разбора: созданные записи удалить (отметки платежей — снять), заменённую зарплату восстановить."""
    removed = {"expense": 0, "income": 0, "obligation": 0}
    for ln in conn.execute("SELECT * FROM bank_links WHERE bank_op_id = ?", (op_id,)).fetchall():
        if ln["created"]:
            {"expense": delete_expense, "income": delete_income, "obligation": unmark_obligation}[ln["target"]](
                conn, ln["target_id"])
            removed[ln["target"]] += 1
        elif ln["prev"]:
            p = json.loads(ln["prev"])
            # если владелец потом сам поправил сумму, его правка важнее
            conn.execute("UPDATE incomes SET amount = ?, received_on = ?, note = ? WHERE id = ? AND amount = ?",
                         (p["amount"], p["received_on"], p["note"], ln["target_id"], ln["amount"]))
    conn.execute("DELETE FROM bank_links WHERE bank_op_id = ?", (op_id,))
    return removed


def bank_reopen(conn: sqlite3.Connection, op_id: int) -> None:
    """Вернуть разобранную операцию в очередь: записи из неё удаляются, связи с прежними записями снимаются."""
    if _bank_op(conn, op_id)["status"] == "new":
        raise Invalid("Операция уже в очереди")
    _unsort(conn, op_id)
    conn.execute("UPDATE bank_ops SET status = 'new', held = 1 WHERE id = ?", (op_id,))


def undo_bank_import(conn: sqlite3.Connection, import_id: int) -> dict:
    """Отменить загрузку: удалить её операции и записи, сделанные из них (отметки платежей — снять).

    Записи, которые были раньше и только связаны с операциями, остаются.
    """
    ops = [r[0] for r in conn.execute("SELECT id FROM bank_ops WHERE import_id = ?", (import_id,))]
    if not ops:
        raise NotFound
    removed = {"expense": 0, "income": 0, "obligation": 0}
    for op_id in ops:
        for target, n in _unsort(conn, op_id).items():
            removed[target] += n
    conn.execute("DELETE FROM bank_ops WHERE import_id = ?", (import_id,))
    return {"ops": len(ops), "expenses": removed["expense"], "incomes": removed["income"],
            "obligations": removed["obligation"]}
