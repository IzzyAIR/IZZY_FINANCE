"""Расчёты: месяц план/факт, текущий период между зарплатами, цели, платежи."""
from __future__ import annotations

import calendar
import sqlite3
from datetime import date, datetime, timedelta

from .bankimport import same_amount
from .config import TZ
from .db import get_setting

MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь",
          "Октябрь", "Ноябрь", "Декабрь"]
MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
              "октября", "ноября", "декабря"]


def today() -> date:
    return datetime.now(TZ).date()


def month_range(d: date) -> tuple[date, date]:
    first = d.replace(day=1)
    nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return first, nxt


def _last_day(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def paydays_near(d: date) -> list[date]:
    out = []
    for shift in (-1, 0, 1):
        y, m = d.year, d.month + shift
        if m == 0:
            y, m = y - 1, 12
        elif m == 13:
            y, m = y + 1, 1
        out += [date(y, m, 15), _last_day(y, m)]
    return sorted(out)


def pay_period(d: date) -> tuple[date, date]:
    """[последняя зарплата ≤ d, следующая зарплата > d)."""
    days = paydays_near(d)
    start = max(p for p in days if p <= d)
    nxt = min(p for p in days if p > d)
    return start, nxt


def paydays_in_month(d: date) -> list[date]:
    return [date(d.year, d.month, 15), _last_day(d.year, d.month)]


# Финансовый месяц — с последнего дня прошлого месяца до последнего дня этого: зарплата в последний день — деньги
# на следующий месяц, 15-го — аванс. «Декабрь» — с 30 ноября по 30 декабря включительно; 31 декабря начинается «январь».

def fin_month(d: date) -> date:
    """Первое число месяца, к которому относится день d (последний день месяца — уже следующий месяц)."""
    last = _last_day(d.year, d.month)
    return last + timedelta(days=1) if d == last else d.replace(day=1)


def fin_month_range(d: date) -> tuple[date, date]:
    """[последний день прошлого месяца, последний день этого месяца)."""
    m = fin_month(d)
    return m - timedelta(days=1), _last_day(m.year, m.month)


def fin_month_paydays(d: date) -> list[date]:
    """Выплаты финансового месяца: зарплата в конце прошлого месяца и аванс 15-го."""
    m = fin_month(d)
    return [m - timedelta(days=1), date(m.year, m.month, 15)]


# дата, к которой относится поступление: зарплата — к своему дню выплаты, остальное — к дню получения
INCOME_DAY = "(CASE WHEN kind = 'salary' AND payday IS NOT NULL THEN payday ELSE received_on END)"


def nearest_payday(d: date) -> date:
    """День выплаты, к которому относится зарплата, пришедшая d (бывает на день-два раньше или позже)."""
    return min(paydays_near(d), key=lambda p: (abs((p - d).days), p > d))


def fmt_date_ru(d: date) -> str:
    return f"{d.day} {MONTHS_GEN[d.month - 1]}"


def usd_rate(conn: sqlite3.Connection) -> float:
    return float(get_setting(conn, "usd_rate", "12300"))


def salary_for(conn: sqlite3.Connection, payday: date) -> int:
    key = "salary_mid" if payday.day == 15 else "salary_main"
    return int(float(get_setting(conn, key, "0")))


def obligation_dict(row: sqlite3.Row, rate: float, on: date) -> dict:
    uzs = int(round(row["amount"] * rate)) if row["currency"] == "USD" else int(row["amount"])
    return {
        "id": row["id"], "due_on": row["due_on"], "title": row["title"], "kind": row["kind"],
        "direction": row["direction"], "amount": row["amount"], "currency": row["currency"],
        "uzs": uzs, "goal": row["goal"], "note": row["note"], "done_on": row["done_on"],
        "done_uzs": row["done_uzs"],
        "overdue": row["done_on"] is None and date.fromisoformat(row["due_on"]) < on,
    }


def list_obligations(conn: sqlite3.Connection, on: date | None = None) -> list[dict]:
    on = on or today()
    rate = usd_rate(conn)
    rows = conn.execute("SELECT * FROM obligations ORDER BY due_on, id").fetchall()
    return [obligation_dict(r, rate, on) for r in rows]


def categories(conn: sqlite3.Connection, with_archived: bool = False) -> list[dict]:
    """Категории по порядку; по умолчанию без архивных."""
    where = "" if with_archived else " WHERE archived = 0"
    return [dict(r) for r in conn.execute(f"SELECT * FROM categories{where} ORDER BY sort, key").fetchall()]


def _month_categories(conn: sqlite3.Connection, spent: dict[str, int]) -> list[dict]:
    """Активные категории и архивные, по которым в месяце есть траты (план архивных — 0)."""
    out = []
    for c in categories(conn, with_archived=True):
        if c["archived"]:
            if not spent.get(c["key"]):
                continue
            c = {**c, "monthly_plan": 0}
        out.append(c)
    return out


def spent_by_category(conn: sqlite3.Connection, start: date, end: date) -> dict[str, int]:
    rows = conn.execute(
        "SELECT category, SUM(amount) AS s FROM expenses WHERE spent_on >= ? AND spent_on < ? GROUP BY category",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    return {r["category"]: int(r["s"]) for r in rows}


def day_total(conn: sqlite3.Connection, d: date) -> tuple[int, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS s, COUNT(*) AS n FROM expenses WHERE spent_on = ?", (d.isoformat(),)
    ).fetchone()
    return int(row["s"]), int(row["n"])


def month_forecast(cats: list[dict], spent: dict[str, int], elapsed: int, days: int) -> int | None:
    """Сколько выйдет трат за месяц. Ежедневные категории — по темпу (потрачено ÷ прошло дней × дней в месяце),
    категории «раз в месяц» — по плану или по факту, если потрачено больше плана. С 3-го дня месяца."""
    if elapsed < 3:
        return None
    if elapsed >= days:
        return sum(spent.values())
    total = 0.0
    for c in cats:
        s = spent.get(c["key"], 0)
        total += max(s, c["monthly_plan"]) if c.get("monthly") else s / elapsed * days
    return int(total)


def month_summary(conn: sqlite3.Connection, d: date) -> dict:
    m = fin_month(d)
    m0, m1 = fin_month_range(d)
    spent = spent_by_category(conn, m0, m1)
    cats = _month_categories(conn, spent)
    days = (m1 - m0).days
    total_spent = sum(spent.values())
    total_plan = sum(c["monthly_plan"] for c in cats)
    elapsed = (d - m0).days + 1 if m0 <= d < m1 else days
    return {
        "key": m.isoformat()[:7],
        "label": f"{MONTHS[m.month - 1]} {m.year}",
        "start": m0.isoformat(),
        "end": (m1 - timedelta(days=1)).isoformat(),
        "days": days,
        "day": elapsed,
        "spent": total_spent,
        "plan": total_plan,
        "forecast": month_forecast(cats, spent, elapsed, days),
        "categories": [
            {"key": c["key"], "name": c["name"], "emoji": c["emoji"], "plan": c["monthly_plan"],
             "spent": spent.get(c["key"], 0)}
            for c in cats
        ],
    }


def salary_record(conn: sqlite3.Connection, payday: date) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM incomes WHERE kind = 'salary' AND payday = ?", (payday.isoformat(),)).fetchone()


def month_flow(conn: sqlite3.Connection, d: date, now: date | None = None) -> dict:
    """Поступления и расходы за финансовый месяц (см. fin_month): зарплаты по графику, поступления, траты,
    оплаченные платежи."""
    m = fin_month(d)
    m0, m1 = fin_month_range(d)
    s, e = m0.isoformat(), m1.isoformat()
    paydays = []
    # выплаты до начала учёта не показываем, если их не отмечали (иначе висят «не отмечена» за прошлое)
    first_tracked = pay_period(date.fromisoformat(get_setting(conn, "tracking_start", m0.isoformat())))[0]
    for p in fin_month_paydays(m):
        rec = salary_record(conn, p)
        if rec is None and p < first_tracked:
            continue
        paydays.append({"payday": p.isoformat(), "expected": salary_for(conn, p),
                        "received": dict(rec) if rec else None})
    incomes = [dict(r) for r in conn.execute(
        f"SELECT * FROM incomes WHERE {INCOME_DAY} >= ? AND {INCOME_DAY} < ?"
        " ORDER BY received_on DESC, id DESC", (s, e))]
    expenses = expense_rows(conn, m0, m1)
    paid = [o for o in list_obligations(conn, d)
            if o["direction"] == "out" and o["done_on"] and s <= o["done_on"] < e]
    total_in = sum(i["amount"] for i in incomes)
    total_exp = sum(x["amount"] for x in expenses)
    total_obl = sum(o["done_uzs"] or 0 for o in paid)
    return {
        "month": m.isoformat()[:7], "label": f"{MONTHS[m.month - 1]} {m.year}",
        "start": s, "end": (m1 - timedelta(days=1)).isoformat(),
        "paydays": paydays, "incomes": incomes, "expenses": expenses, "obligations": paid,
        "totals": {"in": total_in, "expenses": total_exp, "obligations": total_obl,
                   "net": total_in - total_exp - total_obl},
        "balance": month_balance(conn, m, paydays, total_in, total_exp, total_obl, now),
    }


def month_balance(conn: sqlite3.Connection, m0: date, paydays: list[dict], fact_in: int, fact_exp: int,
                  fact_obl: int, now: date | None = None) -> dict:
    """Остаток финансового месяца (m0 — его первое число): реальный и ожидаемый к концу месяца.

    Ожидается по каждой категории: план месяца, а если план уже превышен — сколько потрачено;
    «ещё» = ожидается − потрачено. Плюс неотмеченные зарплаты месяца и неоплаченные платежи по графику
    со сроком в этом месяце (в текущем — вместе с просроченными). Поступления по графику
    (direction='in') идут в цели, а не в кошелёк, — их здесь нет. Прошедший месяц закрыт: только факт.
    """
    now = now or today()
    m0, m1 = fin_month_range(m0)
    state = "past" if m1 <= now else ("future" if m0 > now else "current")
    spent = spent_by_category(conn, m0, m1)
    cats = []
    for c in _month_categories(conn, spent):
        s, plan = spent.get(c["key"], 0), c["monthly_plan"]
        if not s and not plan:
            continue
        expected = s if state == "past" else max(s, plan)
        cats.append({"key": c["key"], "name": c["name"], "emoji": c["emoji"], "plan": plan, "spent": s,
                     "expected": expected, "rest": expected - s, "over": max(0, s - plan) if plan else 0})
    cats.sort(key=lambda c: (-c["expected"], c["name"]))
    rest_in = rest_obl = 0
    if state != "past":
        rate = usd_rate(conn)
        start = m0.isoformat() if state == "future" else ""  # в текущем месяце — и просроченные
        rows = conn.execute("SELECT * FROM obligations WHERE direction = 'out' AND done_on IS NULL"
                            " AND due_on >= ? AND due_on < ?", (start, m1.isoformat()))
        rest_obl = sum(obligation_dict(r, rate, now)["uzs"] for r in rows)
        rest_in = sum(p["expected"] for p in paydays if not p["received"])
    rest_exp = sum(c["rest"] for c in cats)
    carry = carry_over(conn, m0, now, state)  # m0 здесь — начало финансового месяца
    net = fact_in - fact_exp - fact_obl
    real = carry + net
    return {
        "state": state, "plan_spend": sum(c["plan"] for c in cats), "categories": cats,
        "income": {"fact": fact_in, "rest": rest_in, "total": fact_in + rest_in},
        "expenses": {"fact": fact_exp, "rest": rest_exp, "total": fact_exp + rest_exp},
        "obligations": {"fact": fact_obl, "rest": rest_obl, "total": fact_obl + rest_obl},
        "carry": carry, "net": net, "real": real, "expected": real + rest_in - rest_exp - rest_obl,
        # свободно из пришедших: на руках минус ещё не оплаченные платежи месяца (без ожидаемых доходов и плана трат)
        "free_now": real - rest_obl,
    }


def month_period(flow: dict, d: date) -> dict:
    """Свободно до конца финансового месяца (flow — month_flow этого месяца на день d).

    Всё, что есть и придёт в месяце (перенос + поступления, включая неотмеченные зарплаты), минус траты, оплаченные
    и ещё не оплаченные платежи по графику месяца (с просроченными). План категорий не вычитается.
    """
    b = flow["balance"]
    inc, exp, obl = b["income"], b["expenses"], b["obligations"]
    m1 = date.fromisoformat(flow["end"]) + timedelta(days=1)
    free = b["carry"] + inc["total"] - exp["fact"] - obl["fact"] - obl["rest"]
    return {
        "start": flow["start"], "end": flow["end"], "days_left": (m1 - d).days,
        "carry": b["carry"], "income": inc["total"], "received": inc["fact"], "waiting": inc["rest"],
        "spent": exp["fact"], "paid": obl["fact"], "due": obl["rest"], "free": free,
    }


def carry_over(conn: sqlite3.Connection, m0: date, now: date, state: str) -> int:
    """Остаток на начало месяца — что перешло с прошлых месяцев.

    Для прошедшего и текущего месяца — по факту: остаток на начало учёта (opening_balance — деньги на руках до первой
    записи) плюс все поступления до начала месяца минус траты и оплаченные платежи по графику. Для будущего — сколько
    ожидается к концу предыдущего месяца.
    """
    if state == "future":
        return month_flow(conn, m0 - timedelta(days=1), now)["balance"]["expected"]
    s = m0.isoformat()
    got = conn.execute(f"SELECT COALESCE(SUM(amount), 0) FROM incomes WHERE {INCOME_DAY} < ?", (s,)).fetchone()[0]
    spent = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE spent_on < ?", (s,)).fetchone()[0]
    paid = conn.execute("SELECT COALESCE(SUM(done_uzs), 0) FROM obligations WHERE direction = 'out'"
                        " AND done_on IS NOT NULL AND done_on < ?", (s,)).fetchone()[0]
    opening = int(float(get_setting(conn, "opening_balance", "0") or 0))
    return int(opening + got - spent - paid)


def goals(conn: sqlite3.Connection, obligations: list[dict]) -> list[dict]:
    """Неархивные цели по порядку. save: оплаченные платежи цели + движения; debts: оплачено из суммы платежей."""
    moves = {r["goal"]: int(r["s"]) for r in conn.execute(
        "SELECT goal, SUM(amount) AS s FROM goal_moves GROUP BY goal").fetchall()}
    out = []
    for g in conn.execute("SELECT * FROM goals WHERE archived = 0 ORDER BY sort, key").fetchall():
        items = [o for o in obligations if o["goal"] == g["key"] and o["direction"] == "out"]
        paid = sum(o["done_uzs"] or 0 for o in items if o["done_on"])
        if g["kind"] == "debts":
            target = sum((o["done_uzs"] or o["uzs"]) if o["done_on"] else o["uzs"] for o in items)
            current = paid
            hint = f"закрыто {sum(1 for o in items if o['done_on'])} из {len(items)}"
        else:
            target, current, hint = int(g["target"]), paid + moves.get(g["key"], 0), ""
        out.append({"key": g["key"], "name": g["name"], "emoji": g["emoji"], "kind": g["kind"],
                    "target": target, "current": current, "deadline": g["deadline"], "hint": hint})
    return out


def daily_series(conn: sqlite3.Connection, d: date, days: int = 30) -> list[dict]:
    start = d - timedelta(days=days - 1)
    rows = conn.execute(
        "SELECT spent_on, SUM(amount) AS s, COUNT(*) AS n FROM expenses WHERE spent_on >= ? AND spent_on <= ?"
        " GROUP BY spent_on", (start.isoformat(), d.isoformat()),
    ).fetchall()
    by_day = {r["spent_on"]: (int(r["s"]), int(r["n"])) for r in rows}
    out = []
    for i in range(days):
        day = (start + timedelta(days=i)).isoformat()
        total, count = by_day.get(day, (0, 0))
        out.append({"date": day, "total": total, "count": count})
    return out


def tracking(conn: sqlite3.Connection, d: date) -> dict:
    start = date.fromisoformat(get_setting(conn, "tracking_start", d.isoformat()))
    end = start + timedelta(days=29)
    logged = conn.execute(
        "SELECT COUNT(DISTINCT spent_on) AS n FROM expenses WHERE spent_on >= ? AND spent_on <= ?",
        (start.isoformat(), end.isoformat()),
    ).fetchone()["n"]
    elapsed = max(0, min(30, (d - start).days + 1))
    return {"start": start.isoformat(), "end": end.isoformat(), "days_logged": int(logged),
            "days_elapsed": elapsed, "days_total": 30}


def expense_rows(conn: sqlite3.Connection, start: date, end: date) -> list[dict]:
    rows = conn.execute(
        "SELECT e.*, c.name AS category_name, c.emoji FROM expenses e JOIN categories c ON c.key = e.category"
        " WHERE spent_on >= ? AND spent_on < ? ORDER BY spent_on DESC, id DESC",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    return [dict(r) for r in rows]


def dashboard(conn: sqlite3.Connection, d: date | None = None) -> dict:
    d = d or today()
    obligations = list_obligations(conn, d)
    today_spent, today_count = day_total(conn, d)
    m0, _ = fin_month_range(d)
    flow = month_flow(conn, d, now=d)
    return {
        "today": d.isoformat(),
        "rate": usd_rate(conn),
        "month": month_summary(conn, d),
        "balance": flow["balance"],
        "paydays": flow["paydays"],
        "today_spent": today_spent,
        "today_count": today_count,
        "period": month_period(flow, d),
        "obligations": obligations,
        "goals": goals(conn, obligations),
        "daily": daily_series(conn, d),
        "tracking": tracking(conn, d),
        "recent": expense_rows(conn, m0 - timedelta(days=31), d + timedelta(days=1))[:60],
        "categories": [{"key": c["key"], "name": c["name"], "emoji": c["emoji"], "plan": c["monthly_plan"],
                        "aliases": c["aliases"], "monthly": bool(c["monthly"])} for c in categories(conn)],
        "settings": {k: get_setting(conn, k) for k in ("usd_rate", "salary_main", "salary_mid", "tracking_start",
                                                          "opening_balance")},
    }


def tracked_from(conn: sqlite3.Connection) -> str:
    """Первый день учёта — начало финансового месяца tracking_start; деньги до него — в остатке на начало учёта."""
    start = get_setting(conn, "tracking_start")
    return pay_period(date.fromisoformat(start))[0].isoformat() if start else ""


def bank_queue(conn: sqlite3.Connection) -> list[dict]:
    """Операции из банка, которые ждут разбора (status='new'), по дате."""
    return [dict(r) for r in conn.execute("SELECT * FROM bank_ops WHERE status = 'new' ORDER BY op_date, id")]


def bank_rules(conn: sqlite3.Connection) -> list[dict]:
    """Правила по получателю: самый длинный фрагмент — первым (он и срабатывает)."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM bank_rules")]
    return sorted(rows, key=lambda r: (-len(r["pattern"]), r["pattern"]))


def bank_op(conn: sqlite3.Connection, op_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM bank_ops WHERE id = ?", (op_id,)).fetchone()
    return dict(row) if row else None


def bank_hidden(conn: sqlite3.Connection) -> list[dict]:
    """Операции, которые не учитываются: свои переводы, возвраты, пропущенные. Новые — первыми."""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM bank_ops WHERE status IN ('own', 'ignored') ORDER BY op_date DESC, id DESC")]


def bank_linked(conn: sqlite3.Connection) -> list[dict]:
    """Операции, связанные с записями, которые были раньше (загрузкой или «Уже записано»). Новые — первыми.

    records — эти записи: дата, сумма, название.
    """
    ops: dict[int, dict] = {}
    for r in conn.execute(
            "SELECT o.*, COALESCE(e.spent_on, i.received_on, b.done_on) AS rec_date,"
            " COALESCE(e.amount, i.amount, b.done_uzs) AS rec_amount, COALESCE(c.name, b.title) AS rec_title,"
            " COALESCE(e.note, i.note, '') AS rec_note, i.kind AS rec_kind"
            " FROM bank_links l JOIN bank_ops o ON o.id = l.bank_op_id"
            " LEFT JOIN expenses e ON l.target = 'expense' AND e.id = l.target_id"
            " LEFT JOIN categories c ON c.key = e.category"
            " LEFT JOIN incomes i ON l.target = 'income' AND i.id = l.target_id"
            " LEFT JOIN obligations b ON l.target = 'obligation' AND b.id = l.target_id"
            " WHERE l.created = 0 ORDER BY o.op_date DESC, o.id DESC, l.id"):
        op = dict(r)
        rec = {k: op.pop(f"rec_{k}") for k in ("date", "amount", "title", "note", "kind")}
        ops.setdefault(op["id"], {**op, "records": []})["records"].append(rec)
    return list(ops.values())


def bank_partial(conn: sqlite3.Connection) -> list[dict]:
    """Разобранные операции, у которых часть записей удалена: записано меньше, чем сумма операции."""
    rows = conn.execute("SELECT o.*, SUM(l.amount) AS linked FROM bank_ops o JOIN bank_links l ON l.bank_op_id = o.id"
                        " WHERE o.status = 'done' GROUP BY o.id ORDER BY o.op_date, o.id")
    return [dict(r) for r in rows if r["linked"] < r["amount"] and not same_amount(r["amount"], r["linked"])]


def bank_import(conn: sqlite3.Connection, import_id: int) -> dict | None:
    """Период и число операций загрузки — для подтверждения отмены."""
    r = conn.execute("SELECT COUNT(*) AS n, MIN(op_date) AS lo, MAX(op_date) AS hi FROM bank_ops WHERE import_id = ?",
                     (import_id,)).fetchone()
    return dict(r) if r["n"] else None


def bank_unpaid(conn: sqlite3.Connection, op: dict, limit: int = 8, part: bool = False) -> list[dict]:
    """Неоплаченные исходящие платежи для расхода банка: сначала ближайшие по сумме.

    part — платёж как часть операции («Разделить»): не больше её суммы, сначала ближайшие по сроку.
    """
    obs = [o for o in list_obligations(conn) if o["direction"] == "out" and not o["done_on"]]
    if part:
        d = date.fromisoformat(op["op_date"])
        obs = [o for o in obs if o["uzs"] <= op["amount"]]
        return sorted(obs, key=lambda o: (abs((date.fromisoformat(o["due_on"]) - d).days), o["id"]))[:limit]
    return sorted(obs, key=lambda o: (abs(o["uzs"] - op["amount"]), o["due_on"]))[:limit]


def bank_candidates(conn: sqlite3.Connection, op: dict, days: int = 7, limit: int = 10) -> list[dict]:
    """Записи, которыми операция уже могла быть внесена: ±7 дней, не связанные с банком целиком, ближайшие по сумме.

    amount — несвязанный остаток записи: одна запись может складываться из нескольких операций.
    """
    d = date.fromisoformat(op["op_date"])
    lo, hi = (d - timedelta(days=days)).isoformat(), (d + timedelta(days=days)).isoformat()
    sql = {
        "expense": "SELECT x.id, x.spent_on AS d, x.amount AS a, c.name || CASE WHEN x.note = '' THEN '' ELSE ' · ' ||"
                   " x.note END AS title FROM expenses x JOIN categories c ON c.key = x.category"
                   " WHERE x.spent_on BETWEEN ? AND ?",
        "obligation": "SELECT x.id, x.done_on AS d, x.done_uzs AS a, x.title FROM obligations x"
                      " WHERE x.direction = 'out' AND x.done_uzs > 0 AND x.done_on BETWEEN ? AND ?",
        "income": "SELECT x.id, x.received_on AS d, x.amount AS a, x.note AS title, x.kind FROM incomes x"
                  " WHERE x.received_on BETWEEN ? AND ?",
    }
    linked = {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT target, target_id, SUM(amount) FROM bank_links GROUP BY target, target_id")}
    out = []
    for target in ("income",) if op["direction"] == "in" else ("expense", "obligation"):
        for r in conn.execute(sql[target], (lo, hi)):
            used = linked.get((target, r["id"]), 0)
            if used and same_amount(used, r["a"]) or used >= r["a"]:
                continue
            out.append({"target": target, "id": r["id"], "date": r["d"], "amount": r["a"] - used, "title": r["title"],
                        "kind": r["kind"] if target == "income" else None})
    return sorted(out, key=lambda x: (abs(x["amount"] - op["amount"]), x["date"]))[:limit]


def bank_duplicate(conn: sqlite3.Connection, amount: int, on: date) -> dict | None:
    """Расход банка, похожий на трату, которую вводят вручную: ±1 день и та же сумма (same_amount).

    Операция ждёт разбора или уже стала тратой сама. Связанные с ручными записями не считаются: они уже учтены.
    """
    rows = conn.execute(
        "SELECT o.* FROM bank_ops o WHERE o.direction = 'out' AND o.op_date BETWEEN ? AND ? AND (o.status = 'new' OR"
        " EXISTS (SELECT 1 FROM bank_links l WHERE l.bank_op_id = o.id AND l.created = 1 AND l.target = 'expense'))",
        ((on - timedelta(days=1)).isoformat(), (on + timedelta(days=1)).isoformat())).fetchall()
    found = [dict(r) for r in rows if same_amount(r["amount"], amount)]
    return min(found, key=lambda r: (r["status"] != "new", abs((date.fromisoformat(r["op_date"]) - on).days),
                                     abs(r["amount"] - amount), r["id"]), default=None)
