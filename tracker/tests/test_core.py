"""Тесты: разбор ввода, расчёты периода и целей, подпись Telegram, API.

Запуск: python -m unittest discover -s tests
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from datetime import date
from urllib.parse import urlencode

_tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(_tmp, "test.db")
os.environ["BOT_TOKEN"] = "123456:TEST-TOKEN"
os.environ["OWNER_ID"] = "42"
os.environ.pop("DEV_NO_AUTH", None)

from finance import service  # noqa: E402
from finance.db import connect, init_db  # noqa: E402
from finance.parsing import aliases_from_rows, parse_amount, parse_expense  # noqa: E402
from finance.stats import bank_candidates, dashboard, expense_rows, pay_period  # noqa: E402
from finance import web  # noqa: E402
from finance.web import validate_init_data  # noqa: E402

init_db()


def aliases():
    with connect() as conn:
        return aliases_from_rows(conn.execute("SELECT key, aliases FROM categories WHERE archived = 0").fetchall())


def sign(data: dict, token: str = "123456:TEST-TOKEN") -> str:
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return urlencode({**data, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


class ParsingTest(unittest.TestCase):
    def test_amounts(self):
        cases = {
            "45к такси": (45_000, "UZS"), "такси 45 000": (45_000, "UZS"), "1.2м аренда": (1_200_000, "UZS"),
            "родным 1 млн": (1_000_000, "UZS"), "1,5 млн": (1_500_000, "UZS"), "$112 claude": (112, "USD"),
            "7 usd chatgpt": (7, "USD"), "45.000 кофе": (45_000, "UZS"), "1 200 000 гап": (1_200_000, "UZS"),
            "25000 кино": (25_000, "UZS"), "100тыс продукты": (100_000, "UZS"),
        }
        for text, (value, cur) in cases.items():
            with self.subTest(text=text):
                got = parse_amount(text)
                self.assertIsNotNone(got)
                self.assertAlmostEqual(got[0], value)
                self.assertEqual(got[1], cur)

    def test_no_amount(self):
        self.assertIsNone(parse_amount("такси"))

    def test_categories_and_flags(self):
        a = aliases()
        cases = [
            ("45к такси", "taxi", "card", 0), ("родным 1 млн", "family", "card", 0),
            ("кофе 25000 нал вчера", "food", "cash", 1), ("аренда 1.4м перевод", "rent", "transfer", 0),
            ("аптека лекарства 300к", "health", "card", 0), ("кино 25к", "fun", "card", 0),
            ("продукты 350к", "groceries", "card", 0), ("$112 claude", "subs", "card", 0),
            ("50к что-то", None, "card", 0),
        ]
        for text, cat, method, days in cases:
            with self.subTest(text=text):
                p = parse_expense(text, a)
                self.assertEqual(p.category, cat)
                self.assertEqual(p.method, method)
                self.assertEqual(p.days_ago, days)

    def test_usd_conversion(self):
        p = parse_expense("$112 claude", aliases())
        self.assertEqual(p.amount_uzs(12300), 1_377_600)


class PeriodTest(unittest.TestCase):
    def test_pay_period(self):
        self.assertEqual(pay_period(date(2026, 11, 30)), (date(2026, 11, 30), date(2026, 12, 15)))
        self.assertEqual(pay_period(date(2026, 12, 10)), (date(2026, 11, 30), date(2026, 12, 15)))
        self.assertEqual(pay_period(date(2026, 12, 15)), (date(2026, 12, 15), date(2026, 12, 31)))
        self.assertEqual(pay_period(date(2027, 2, 20)), (date(2027, 2, 15), date(2027, 2, 28)))
        self.assertEqual(pay_period(date(2026, 12, 31)), (date(2026, 12, 31), date(2027, 1, 15)))


class DashboardTest(unittest.TestCase):
    def setUp(self):
        with connect() as conn:
            conn.execute("DELETE FROM expenses")
            conn.execute("DELETE FROM goal_moves")
            conn.execute("UPDATE obligations SET done_on = NULL, done_uzs = NULL")

    def test_initial_plan(self):
        with connect() as conn:
            d = dashboard(conn, date(2026, 11, 30))
        p, b = d["period"], d["balance"]
        # свободно до конца месяца (30.12): перенос + доходы месяца − траты − все платежи месяца по графику
        self.assertEqual((p["start"], p["end"], p["days_left"]), ("2026-11-30", "2026-12-30", 31))
        self.assertEqual(p["income"], b["income"]["total"])
        self.assertEqual(p["due"], b["obligations"]["rest"])
        self.assertGreater(p["due"], 0)
        self.assertEqual(p["free"], p["carry"] + p["income"] - p["spent"] - p["paid"] - p["due"])
        self.assertEqual(p["free"], b["real"] + b["income"]["rest"] - b["obligations"]["rest"])
        self.assertEqual(d["month"]["plan"], 17_100_000)
        goals = {g["key"]: g for g in d["goals"]}
        self.assertEqual(goals["tuition"]["target"], 15_000_000)
        self.assertEqual(goals["debts"]["target"], 5 * 1_500_000 + 500 * 12300)

    def test_expense_and_obligation_flow(self):
        with connect() as conn:
            service.add_expense(conn, 45_000, "taxi", spent_on=date(2026, 12, 1))
            ob = conn.execute("SELECT id FROM obligations WHERE title = 'Кредит (1/5)'").fetchone()["id"]
            service.mark_obligation(conn, ob, done_on=date(2026, 12, 1))
            payout = conn.execute("SELECT id FROM obligations WHERE kind = 'payout'").fetchone()["id"]
            service.mark_obligation(conn, payout, done_uzs=12_000_000, done_on=date(2027, 2, 2))
            d = dashboard(conn, date(2026, 12, 1))
        p = d["period"]
        self.assertEqual(p["spent"], 45_000)
        self.assertEqual(p["paid"], 1_500_000)
        goals = {g["key"]: g for g in d["goals"]}
        self.assertEqual(goals["debts"]["current"], 1_500_000)
        self.assertEqual(goals["reserve"]["current"], 12_000_000)
        with connect() as conn:
            service.unmark_obligation(conn, payout)
            d = dashboard(conn, date(2026, 12, 1))
        self.assertEqual({g["key"]: g for g in d["goals"]}["reserve"]["current"], 0)

    def test_invalid(self):
        with connect() as conn:
            with self.assertRaises(service.Invalid):
                service.add_expense(conn, 100, "nope")
            with self.assertRaises(service.Invalid):
                service.update_settings(conn, {"owner_id": "1"})


class GoalsAndCategoriesTest(unittest.TestCase):
    def setUp(self):
        with connect() as conn:
            conn.execute("DELETE FROM expenses")
            conn.execute("DELETE FROM goal_moves")
            conn.execute("UPDATE obligations SET done_on = NULL, done_uzs = NULL")

    def test_goals_seeded_from_settings(self):
        with connect() as conn:
            rows = conn.execute("SELECT * FROM goals WHERE key IN ('tuition','debts','reserve') ORDER BY sort").fetchall()
            self.assertEqual([r["key"] for r in rows], ["tuition", "debts", "reserve"])
            self.assertEqual((rows[0]["target"], rows[0]["deadline"], rows[0]["kind"]), (15_000_000, "2027-06-01", "save"))
            self.assertEqual((rows[1]["kind"], rows[2]["target"]), ("debts", 20_000_000))
            d = dashboard(conn, date(2026, 12, 1))
        g = {x["key"]: x for x in d["goals"]}
        self.assertEqual(g["reserve"]["target"], 20_000_000)
        self.assertEqual(g["debts"]["hint"], "закрыто 0 из 10")
        self.assertEqual(g["reserve"]["hint"], "")
        for gone in ("tuition_target", "tuition_deadline", "reserve_target"):
            self.assertNotIn(gone, d["settings"])
            with connect() as conn, self.assertRaises(service.Invalid):
                service.update_settings(conn, {gone: 1})

    def test_goal_values_match_old_logic(self):
        with connect() as conn:
            tuition = conn.execute("SELECT id FROM obligations WHERE kind = 'tuition'").fetchone()["id"]
            service.mark_obligation(conn, tuition, done_uzs=1_000_000, done_on=date(2026, 12, 1))
            service.goal_move(conn, "tuition", 500_000)
            service.goal_move(conn, "reserve", 2_000_000)
            service.goal_move(conn, "reserve", -300_000)
            g = {x["key"]: x for x in dashboard(conn, date(2026, 12, 1))["goals"]}
        self.assertEqual(g["tuition"]["current"], 1_500_000)  # оплачено + отложено
        self.assertEqual(g["reserve"]["current"], 1_700_000)

    def test_goal_crud_and_moves(self):
        with connect() as conn:
            key = service.add_goal(conn, " Ноутбук ", "💻", "save", 15_000_000, date(2027, 5, 1))
            ob = service.add_obligation(conn, date(2026, 12, 20), "Взнос", 2_000_000, goal=key)
            service.mark_obligation(conn, ob, done_on=date(2026, 12, 20))
            service.goal_move(conn, key, 1_000_000)
            g = {x["key"]: x for x in dashboard(conn, date(2026, 12, 21))["goals"]}[key]
            self.assertEqual((g["name"], g["target"], g["current"], g["deadline"]),
                             ("Ноутбук", 15_000_000, 3_000_000, "2027-05-01"))
            service.update_goal(conn, key, name="Мак", target=20_000_000, deadline=None)
            g = {x["key"]: x for x in dashboard(conn, date(2026, 12, 21))["goals"]}[key]
            self.assertEqual((g["name"], g["target"], g["deadline"]), ("Мак", 20_000_000, None))
            service.update_goal(conn, key, emoji="🖥")
            with self.assertRaises(service.Invalid):
                service.add_goal(conn, "Без суммы")
            with self.assertRaises(service.Invalid):
                service.add_goal(conn, "", target=1)
            with self.assertRaises(service.Invalid):
                service.goal_move(conn, "debts", 1000)
            with self.assertRaises(service.Invalid):
                service.goal_move(conn, key, 0)
            with self.assertRaises(service.NotFound):
                service.update_goal(conn, "nope", name="x")
            service.archive_goal(conn, key)
            self.assertNotIn(key, [x["key"] for x in dashboard(conn, date(2026, 12, 21))["goals"]])
            with self.assertRaises(service.Invalid):
                service.goal_move(conn, key, 1000)
            with self.assertRaises(service.Invalid):
                service.add_obligation(conn, date(2026, 12, 20), "x", 1, goal=key)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM goal_moves WHERE goal = ?", (key,)).fetchone()[0], 1)

    def test_debts_goal_kind(self):
        with connect() as conn:
            key = service.add_goal(conn, "Рассрочка", kind="debts", target=999)
            service.add_obligation(conn, date(2026, 12, 20), "Платёж 1", 100_000, goal=key)
            ob = service.add_obligation(conn, date(2027, 1, 20), "Платёж 2", 200_000, goal=key)
            service.mark_obligation(conn, ob, done_uzs=150_000, done_on=date(2026, 12, 21))
            g = {x["key"]: x for x in dashboard(conn, date(2026, 12, 21))["goals"]}[key]
            self.assertEqual((g["target"], g["current"], g["hint"]), (250_000, 150_000, "закрыто 1 из 2"))
            with self.assertRaises(service.Invalid):
                service.goal_move(conn, key, 5)
            service.archive_goal(conn, key)

    def test_category_crud_and_archive(self):
        d0, d1 = date(2026, 12, 5), date(2026, 12, 1)
        with connect() as conn:
            plan_before = dashboard(conn, d1)["month"]["plan"]
            key = service.add_category(conn, "Спорт", "🏋", 500_000, " Гантел, ШТАНГ ,")
            self.assertEqual(conn.execute("SELECT aliases FROM categories WHERE key = ?", (key,)).fetchone()[0],
                             "гантел,штанг")
            self.assertEqual(dashboard(conn, d1)["month"]["plan"], plan_before + 500_000)
        self.assertEqual(parse_expense("30к штанга", aliases()).category, key)
        with connect() as conn:
            service.update_category(conn, key, name="Спортзал", plan=600_000, aliases="качалк")
            eid = service.add_expense(conn, 30_000, key, spent_on=d0)
            self.assertEqual(dashboard(conn, d1)["month"]["plan"], plan_before + 600_000)
            service.archive_category(conn, key)
            d = dashboard(conn, d1)
            self.assertEqual(d["month"]["plan"], plan_before)
            self.assertNotIn(key, [c["key"] for c in d["categories"]])
            cat = next(c for c in d["month"]["categories"] if c["key"] == key)
            self.assertEqual((cat["plan"], cat["spent"]), (0, 30_000))  # траты видны, плана нет
            bal = next(c for c in d["balance"]["categories"] if c["key"] == key)
            self.assertEqual((bal["plan"], bal["expected"]), (0, 30_000))
            self.assertEqual(d["balance"]["plan_spend"], sum(c["plan"] for c in d["balance"]["categories"]))
            self.assertEqual([r["category_name"] for r in expense_rows(conn, date(2026, 12, 1), date(2026, 12, 31))],
                             ["Спортзал"])
            with self.assertRaises(service.Invalid):
                service.add_expense(conn, 100, key)
            with self.assertRaises(service.Invalid):
                service.set_expense_category(conn, eid, key)
            with self.assertRaises(service.NotFound):
                service.archive_category(conn, "nope")
        self.assertIsNone(parse_expense("30к качалка", aliases()).category)

    def test_cannot_archive_last_category(self):
        with connect() as conn:
            keys = [r["key"] for r in conn.execute("SELECT key FROM categories WHERE archived = 0")]
            try:
                conn.execute("UPDATE categories SET archived = 1 WHERE key != ?", (keys[0],))
                with self.assertRaises(service.Invalid):
                    service.archive_category(conn, keys[0])
            finally:
                conn.execute("UPDATE categories SET archived = 0 WHERE key IN (%s)" % ",".join("?" * len(keys)), keys)


class IncomeTest(unittest.TestCase):
    def setUp(self):
        with connect() as conn:
            conn.execute("DELETE FROM incomes")
            conn.execute("DELETE FROM expenses")
            conn.execute("UPDATE obligations SET done_on = NULL, done_uzs = NULL")

    def test_nearest_payday(self):
        from finance.stats import nearest_payday
        self.assertEqual(nearest_payday(date(2026, 11, 30)), date(2026, 11, 30))
        self.assertEqual(nearest_payday(date(2026, 12, 1)), date(2026, 11, 30))
        self.assertEqual(nearest_payday(date(2026, 12, 14)), date(2026, 12, 15))
        self.assertEqual(nearest_payday(date(2027, 2, 27)), date(2027, 2, 28))

    def test_salary_changes_period_income(self):
        with connect() as conn:
            p = dashboard(conn, date(2026, 12, 2))["period"]
            self.assertEqual(p["received"], 0)
            waiting = p["waiting"]
            sid = service.record_salary(conn, date(2026, 11, 30), 19_800_000, date(2026, 12, 1))
            # повторная отметка той же выплаты обновляет, а не дублирует
            self.assertEqual(service.record_salary(conn, date(2026, 11, 30), 19_900_000, date(2026, 12, 1)), sid)
            service.add_income(conn, 500_000, "side", date(2026, 12, 3), "сайт")
            dash = dashboard(conn, date(2026, 12, 4))
            p, b = dash["period"], dash["balance"]
            conn.execute("DELETE FROM incomes")
        self.assertEqual(p["received"], 19_900_000 + 500_000)
        self.assertEqual(p["waiting"], waiting - 20_000_000)
        # свободно из пришедших = свободно до конца месяца без ожидаемых доходов
        self.assertEqual(b["free_now"], b["real"] - b["obligations"]["rest"])
        self.assertEqual(b["free_now"], p["free"] - p["waiting"])

    def test_salary_kind_routes_to_payday(self):
        with connect() as conn:
            sid = service.add_income(conn, 8_000_000, "salary", date(2026, 12, 14))
            self.assertEqual(service.get_income(conn, sid)["payday"], "2026-12-15")
            with self.assertRaises(service.Invalid):
                service.record_salary(conn, date(2026, 12, 10), 1_000)

    def test_month_flow(self):
        from finance.stats import month_flow
        with connect() as conn:
            service.record_salary(conn, date(2026, 12, 15), 8_000_000, date(2026, 12, 15))
            service.add_income(conn, 200_000, "gift", date(2026, 12, 20))
            service.add_expense(conn, 45_000, "taxi", spent_on=date(2026, 12, 16))
            ob = conn.execute("SELECT id FROM obligations WHERE title = 'Гап — взнос' ORDER BY due_on").fetchone()["id"]
            service.mark_obligation(conn, ob, done_on=date(2026, 12, 5))
            f = month_flow(conn, date(2026, 12, 10))
        # декабрь = зарплата 30 ноября + аванс 15 декабря
        self.assertEqual([p["payday"] for p in f["paydays"]], ["2026-11-30", "2026-12-15"])
        self.assertIsNone(f["paydays"][0]["received"])
        self.assertIsNotNone(f["paydays"][1]["received"])
        self.assertEqual(f["totals"], {"in": 8_200_000, "expenses": 45_000, "obligations": 1_000_000,
                                       "net": 8_200_000 - 45_000 - 1_000_000})
        self.assertEqual(f["balance"]["net"], f["totals"]["net"])
        self.assertEqual(f["balance"]["real"], f["balance"]["carry"] + f["totals"]["net"])

    def test_fin_month(self):
        from finance.stats import fin_month, fin_month_paydays, fin_month_range
        # месяц — с последнего дня прошлого месяца: зарплата в последний день — уже следующий месяц
        self.assertEqual(fin_month(date(2026, 11, 29)), date(2026, 11, 1))
        self.assertEqual(fin_month(date(2026, 11, 30)), date(2026, 12, 1))
        self.assertEqual(fin_month(date(2026, 12, 30)), date(2026, 12, 1))
        self.assertEqual(fin_month(date(2026, 12, 31)), date(2027, 1, 1))
        self.assertEqual(fin_month(date(2027, 2, 27)), date(2027, 2, 1))
        self.assertEqual(fin_month(date(2027, 2, 28)), date(2027, 3, 1))
        self.assertEqual(fin_month_range(date(2026, 12, 10)), (date(2026, 11, 30), date(2026, 12, 31)))
        self.assertEqual(fin_month_range(date(2027, 1, 5)), (date(2026, 12, 31), date(2027, 1, 31)))
        self.assertEqual(fin_month_range(date(2027, 2, 10)), (date(2027, 1, 31), date(2027, 2, 28)))
        self.assertEqual(fin_month_range(date(2027, 3, 1)), (date(2027, 2, 28), date(2027, 3, 31)))
        self.assertEqual(fin_month_paydays(date(2026, 12, 1)), [date(2026, 11, 30), date(2026, 12, 15)])
        self.assertEqual(fin_month_paydays(date(2027, 1, 10)), [date(2026, 12, 31), date(2027, 1, 15)])

    def test_month_balance_carry_over(self):
        from finance.stats import month_flow
        with connect() as conn:
            paid_before = conn.execute("SELECT COALESCE(SUM(done_uzs), 0) FROM obligations WHERE direction = 'out'"
                                       " AND done_on < '2026-11-30'").fetchone()[0]
            # ноябрь: зарплата 31 октября, траты и оплата в ноябре
            service.record_salary(conn, date(2026, 10, 31), 20_000_000, date(2026, 10, 31))
            service.add_expense(conn, 1_200_000, "family", spent_on=date(2026, 11, 10))
            ob = conn.execute("SELECT id FROM obligations WHERE direction = 'out' AND done_on IS NULL"
                              " ORDER BY due_on").fetchone()["id"]
            service.mark_obligation(conn, ob, done_on=date(2026, 11, 10))
            paid = conn.execute("SELECT done_uzs FROM obligations WHERE id = ?", (ob,)).fetchone()[0]
            # декабрьская зарплата пришла на день раньше, 29 ноября, — всё равно декабрь
            service.record_salary(conn, date(2026, 11, 30), 19_500_000, date(2026, 11, 29))
            service.add_expense(conn, 86_000, "taxi", spent_on=date(2026, 12, 1))
            now = date(2026, 12, 1)
            dec = month_flow(conn, now, now)["balance"]
            nov = month_flow(conn, date(2026, 11, 1), now)["balance"]
            jan = month_flow(conn, date(2027, 1, 1), now)["balance"]
        carry = 20_000_000 - 1_200_000 - paid - paid_before
        # что осталось от ноября, переходит в декабрь
        self.assertEqual(dec["carry"], carry)
        self.assertEqual(dec["income"]["fact"], 19_500_000)
        self.assertEqual(dec["real"], carry + 19_500_000 - 86_000)
        self.assertEqual(dec["expected"], dec["real"] + dec["income"]["rest"] - dec["expenses"]["rest"]
                         - dec["obligations"]["rest"])
        # прошедший месяц заканчивается тем, с чего начинается следующий
        self.assertEqual(nov["state"], "past")
        self.assertEqual(nov["real"], carry)
        # будущий месяц начинается с ожидаемого остатка текущего
        self.assertEqual(jan["carry"], dec["expected"])

    def test_month_forecast(self):
        from finance.stats import month_forecast
        cats = [{"key": "food", "monthly_plan": 2_000_000, "monthly": 0},
                {"key": "family", "monthly_plan": 4_500_000, "monthly": 1},
                {"key": "rent", "monthly_plan": 1_400_000, "monthly": 1},
                {"key": "gym", "monthly_plan": 0, "monthly": 1}]
        spent = {"food": 1_000_000, "family": 1_500_000, "rent": 1_450_000}
        # ежедневные — по темпу (1 млн за 5 дней → 6,2 млн за 31 день), раз в месяц — план или факт, если больше
        self.assertEqual(month_forecast(cats, spent, 5, 31), 6_200_000 + 4_500_000 + 1_450_000 + 0)
        self.assertIsNone(month_forecast(cats, spent, 2, 31))
        # закрытый месяц — ровно потраченное
        self.assertEqual(month_forecast(cats, spent, 31, 31), 3_950_000)
        # признак «раз в месяц» — в seed и меняется через сервис
        with connect() as conn:
            flags = {r["key"]: r["monthly"] for r in conn.execute("SELECT key, monthly FROM categories")}
            self.assertEqual((flags["family"], flags["utilities"], flags["food"], flags["taxi"]), (1, 1, 0, 0))
            service.update_category(conn, "food", monthly=True)
            on = conn.execute("SELECT monthly FROM categories WHERE key = 'food'").fetchone()[0]
            service.update_category(conn, "food", monthly=False)
            self.assertTrue(dashboard(conn, date(2026, 12, 4))["categories"][0].get("monthly") is not None)
        self.assertEqual(on, 1)

    def test_opening_balance(self):
        from finance.db import get_setting
        from finance.stats import month_flow
        now = date(2026, 12, 10)
        with connect() as conn:
            before = month_flow(conn, now, now)["balance"]
            service.update_settings(conn, {"opening_balance": 1_500_000})
            after = month_flow(conn, now, now)["balance"]
            jan = month_flow(conn, date(2027, 1, 10), now)["balance"]
            period = dashboard(conn, now)["period"]
            with self.assertRaises(service.Invalid):
                service.update_settings(conn, {"opening_balance": -1})
            service.update_settings(conn, {"opening_balance": 0})  # ноль — можно: остатка нет
            self.assertEqual(get_setting(conn, "opening_balance"), "0")
            reset = month_flow(conn, now, now)["balance"]
        # остаток на начало учёта переходит в перенос и дальше — в «на руках», «останется» и «свободно»
        self.assertEqual(after["carry"], before["carry"] + 1_500_000)
        self.assertEqual(after["real"], before["real"] + 1_500_000)
        self.assertEqual(after["expected"], before["expected"] + 1_500_000)
        self.assertEqual(jan["carry"], after["expected"])
        self.assertEqual(period["carry"], after["carry"])
        self.assertEqual(reset["carry"], before["carry"])

    def test_month_balance(self):
        from finance.stats import categories, list_obligations, month_balance, month_flow, salary_for
        with connect() as conn:
            service.record_salary(conn, date(2026, 12, 15), 10_000_000, date(2026, 12, 15))
            service.add_expense(conn, 45_000, "taxi", spent_on=date(2026, 12, 3))
            f = month_flow(conn, date(2026, 12, 1))
            t = f["totals"]
            plan = sum(c["monthly_plan"] for c in categories(conn))
            open_dec = sum(o["uzs"] for o in list_obligations(conn, date(2026, 12, 10))
                           if o["direction"] == "out" and not o["done_on"] and o["due_on"] < "2026-12-31")
            now = date(2026, 12, 10)
            b = month_balance(conn, date(2026, 12, 1), f["paydays"], t["in"], t["expenses"], t["obligations"], now)
            past = month_balance(conn, date(2026, 12, 1), f["paydays"], t["in"], t["expenses"], t["obligations"],
                                 date(2027, 1, 5))
            future = month_balance(conn, date(2026, 12, 1), f["paydays"], t["in"], t["expenses"], t["obligations"],
                                   date(2026, 11, 20))
            sal30 = salary_for(conn, date(2026, 11, 30))
        self.assertEqual(b["state"], "current")
        self.assertEqual(b["income"], {"fact": 10_000_000, "rest": sal30, "total": 10_000_000 + sal30})
        # по категориям ожидается план, превышенная — сколько потрачено
        self.assertEqual(b["expenses"], {"fact": 45_000, "rest": plan - 45_000, "total": plan})
        taxi = next(c for c in b["categories"] if c["key"] == "taxi")
        self.assertEqual((taxi["spent"], taxi["rest"], taxi["over"]), (45_000, taxi["plan"] - 45_000, 0))
        self.assertGreater(open_dec, 0)
        self.assertEqual(b["obligations"]["rest"], open_dec)
        self.assertEqual(b["real"], b["carry"] + 10_000_000 - 45_000)
        self.assertEqual(b["expected"], b["real"] + b["income"]["rest"] - b["expenses"]["rest"]
                         - b["obligations"]["rest"])
        self.assertEqual(past["state"], "past")
        self.assertEqual((past["expected"], past["income"]["rest"], past["expenses"]["rest"]), (past["real"], 0, 0))
        self.assertEqual(future["state"], "future")
        self.assertEqual(future["expenses"]["total"], plan)

    def test_dashboard_has_month_balance(self):
        from finance.stats import dashboard, month_flow
        with connect() as conn:
            service.add_expense(conn, 45_000, "taxi", spent_on=date(2026, 12, 3))
            d = dashboard(conn, date(2026, 12, 10))
            f = month_flow(conn, date(2026, 12, 1), now=date(2026, 12, 10))
        self.assertEqual(d["balance"], f["balance"])
        self.assertEqual(d["balance"]["state"], "current")

    def test_month_balance_overspent_category(self):
        from finance.stats import categories, month_flow
        with connect() as conn:
            taxi_plan = next(c["monthly_plan"] for c in categories(conn) if c["key"] == "taxi")
            plan = sum(c["monthly_plan"] for c in categories(conn))
            service.add_expense(conn, taxi_plan + 300_000, "taxi")
            b = month_flow(conn, date.today())["balance"]
        taxi = next(c for c in b["categories"] if c["key"] == "taxi")
        self.assertEqual((taxi["over"], taxi["rest"], taxi["expected"]), (300_000, 0, taxi_plan + 300_000))
        self.assertEqual(b["expenses"]["total"], plan + 300_000)

    def test_bot_income_kind_and_morning(self):
        from finance.bot import income_kind, morning_text
        self.assertEqual(income_kind(["зп"]), "salary")
        self.assertEqual(income_kind(["подработка", "сайт"]), "side")
        self.assertEqual(income_kind(["кешбэк"]), "refund")
        self.assertEqual(income_kind(["что-то"]), "other")
        # утреннее сообщение приходит каждый день и показывает остаток месяца
        from finance.bot import short
        from finance.stats import categories, month_flow
        d = date(2026, 12, 10)
        with connect() as conn:
            taxi_plan = next(c["monthly_plan"] for c in categories(conn) if c["key"] == "taxi")
            service.add_expense(conn, taxi_plan + 300_000, "taxi", spent_on=date(2026, 12, 3))
            b = month_flow(conn, d, now=d)["balance"]
        text, _ = morning_text(d)
        self.assertIn("Останется к концу месяца", text)
        self.assertIn(short(abs(b["expected"])), text)
        self.assertIn("Сверх плана", text)
        self.assertIn("+300 тыс", text)
        self.assertIn("Останется к концу месяца (30 декабря, 21 дн.)", text)
        self.assertNotIn("свободно", text)


ZEN_HEAD = ("date;categoryName;payee;comment;outcomeAccountName;outcome;outcomeCurrencyShortTitle;"
            "incomeAccountName;income;incomeCurrencyShortTitle;createdDate;changedDate;qrCode")
CARD_A, CARD_B, CARD_T = "CARD A *0001", "CARD B *0002", "TAXI CARD *0003"


def zen_out(d, payee, amount, acc=CARD_A, t="12:00:00", cur="UZS"):
    return (d, payee, acc, amount, acc, 0, t, cur)


def zen_in(d, payee, amount, acc=CARD_A, t="12:00:00"):
    return (d, payee, acc, 0, acc, amount, t, "UZS")


def zen_csv(*rows) -> bytes:
    """Выдуманная выгрузка Дзен-мани в её формате: `;`, UTF-8 с BOM."""
    lines = [ZEN_HEAD] + [
        f'{d};"Демо";"{payee}";;"{oa}";"{o}";{cur};"{ia}";"{i}";{cur};"{d} {t}";"{d} {t}";'
        for d, payee, oa, o, ia, i, t, cur in rows]
    return ("\ufeff" + "\n".join(lines) + "\n").encode("utf-8")


class BankImportTest(unittest.TestCase):
    """Импорт из выгрузки Дзен-мани: logic.md, раздел «Импорт из банка»."""

    def setUp(self):
        with connect() as conn:
            for table in ("bank_links", "bank_ops", "bank_rules", "expenses", "incomes", "goal_moves"):
                conn.execute(f"DELETE FROM {table}")
            conn.execute("UPDATE obligations SET done_on = NULL, done_uzs = NULL")

    def tearDown(self):
        with connect() as conn:
            conn.execute("DELETE FROM obligations WHERE kind = 'custom'")

    def ops(self, conn):
        return {r["payee"]: dict(r) for r in conn.execute("SELECT * FROM bank_ops")}

    def test_read_csv_format(self):
        from finance.bankimport import FormatError, normalize_payee, payee_key, read_csv
        self.assertEqual(normalize_payee("OOO  Shop>TASHKENT   UZ"), "OOO SHOP>TASHKENT UZ")
        self.assertEqual(payee_key("OOO  Shop>TASHKENT   UZ"), "OOO SHOP")
        with self.assertRaises(FormatError):
            read_csv("date;payee\n2026-12-01;x\n".encode("utf-8"))
        with self.assertRaises(FormatError):
            read_csv("дата".encode("cp1251"))
        rows, skipped = read_csv(zen_csv(zen_out("2026-12-08", "SHOP", 100), zen_out("2026-12-08", "SHOP", 100),
                                         zen_out("2026-12-08", "APP STORE", 5, cur="USD")))
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0].uid, rows[1].uid)  # одинаковые строки различаются номером повтора
        self.assertEqual(len(skipped), 1)

    def test_classify_own_and_cancelled(self):
        from finance.bankimport import classify, read_csv
        rows, _ = read_csv(zen_csv(
            ("2026-12-08", "CARD A TO CARD B", CARD_A, 500_000, CARD_B, 500_000, "10:00:00", "UZS"),
            zen_out("2026-12-08", "P2P CARD A TO TAXI>CITY UZ", 50_100),       # своя карта, комиссия 0,2 %
            zen_in("2026-12-08", "DEMO VISA TO TAXI P2P", 50_000, CARD_T),
            zen_out("2026-12-09", "TAXI DEMO OPLATA", 30_000, CARD_T),          # блокировка
            zen_in("2026-12-10", "TAXI DEMO OPLATA", 30_000, CARD_T),           # и возврат
            zen_out("2026-12-09", "P2P CARD A TO OTHER>CITY UZ", 1_002_000),   # перевод человеку — не свой
        ))
        status = classify(rows)
        by_payee = {r.payee: status.get(r.uid) for r in rows}
        self.assertEqual(by_payee["CARD A TO CARD B"], "own")
        self.assertEqual(by_payee["P2P CARD A TO TAXI>CITY UZ"], "own")
        self.assertEqual(by_payee["DEMO VISA TO TAXI P2P"], "own")
        self.assertEqual(by_payee["TAXI DEMO OPLATA"], "ignored")
        self.assertIsNone(by_payee["P2P CARD A TO OTHER>CITY UZ"])

    def test_import_matches_bot_records_and_is_idempotent(self):
        data = zen_csv(zen_out("2026-12-08", "P2P CARD A TO OTHER>CITY UZ", 1_002_000),
                       zen_out("2026-12-08", "TAXI DEMO OPLATA", 40_000, CARD_T),
                       zen_out("2026-12-08", "TAXI DEMO OPLATA", 40_000, CARD_T, t="18:00:00"),
                       zen_out("2026-12-09", "NEW SHOP", 77_000))
        with connect() as conn:
            e1 = service.add_expense(conn, 1_000_000, "family", "transfer", "", date(2026, 12, 8))
            service.add_expense(conn, 40_000, "taxi", "card", "", date(2026, 12, 7))
            service.add_expense(conn, 40_000, "taxi", "card", "", date(2026, 12, 8))
            s = service.import_bank_csv(conn, data)
            self.assertEqual((s["added"], s["linked"], s["queue"]), (4, 3, 1))
            link = conn.execute("SELECT * FROM bank_links WHERE target = 'expense' AND target_id = ?", (e1,)).fetchone()
            self.assertEqual((link["amount"], link["created"]), (1_002_000, 0))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0], 3)  # ничего не задвоилось
            again = service.import_bank_csv(conn, data)
        self.assertEqual((again["added"], again["known"]), (0, 4))

    def test_rules_and_cashback(self):
        with connect() as conn:
            service.add_bank_rule(conn, "shop demo", "category", "groceries")
            with self.assertRaises(service.Invalid):
                service.add_bank_rule(conn, "P2P CARD A TO OTHER", "category", "family")
            service.add_bank_rule(conn, "P2P CARD A TO OTHER", "own", direction="out")  # «свой перевод» для P2P — можно
            s = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-08", "SHOP DEMO>CITY UZ", 100_500),
                                                      zen_in("2026-12-08", "DEMOBANK>Cashback", 1_700),
                                                      zen_out("2026-12-09", "P2P CARD A TO OTHER", 300_000)))
            e = conn.execute("SELECT * FROM expenses").fetchone()
            i = conn.execute("SELECT * FROM incomes").fetchone()
            ops = self.ops(conn)
        self.assertEqual((s["by_rules"], s["own"]), (2, 1))
        self.assertEqual((e["category"], e["amount"], e["spent_on"]), ("groceries", 100_500, "2026-12-08"))
        self.assertEqual((i["kind"], i["amount"]), ("refund", 1_700))
        self.assertEqual(ops["P2P CARD A TO OTHER"]["status"], "own")

    def test_salary_rule_and_premium(self):
        with connect() as conn:
            service.add_bank_rule(conn, "EMPLOYER BANK", "salary")
            s = service.import_bank_csv(conn, zen_csv(zen_in("2026-12-15", "EMPLOYER BANK OFFICE", 8_200_000),
                                                      zen_in("2026-12-18", "EMPLOYER BANK OFFICE", 5_000_000)))
            salary = conn.execute("SELECT * FROM incomes WHERE kind = 'salary'").fetchone()
            premium = [o for o in service_queue(conn)][0]
            with self.assertRaises(service.Invalid):  # выплата 15-го уже связана — это премия, а не зарплата
                service.bank_to_income(conn, premium["id"], "salary")
            service.bank_to_income(conn, premium["id"], "other", "премия")
            kinds = sorted(r["kind"] for r in conn.execute("SELECT kind FROM incomes"))
        self.assertEqual((s["by_rules"], s["queue"]), (1, 1))
        self.assertEqual((salary["payday"], salary["amount"]), ("2026-12-15", 8_200_000))
        self.assertEqual(kinds, ["other", "salary"])

    def test_salary_marked_with_other_amount(self):
        with connect() as conn:
            sid = service.record_salary(conn, date(2026, 12, 15), 7_900_000, date(2026, 12, 15))
            service.add_bank_rule(conn, "EMPLOYER BANK", "salary")
            s = service.import_bank_csv(conn, zen_csv(zen_in("2026-12-15", "EMPLOYER BANK", 8_200_000)))
            self.assertEqual(s["queue"], 1)  # отмечена другой суммой — решает владелец
            op = service_queue(conn)[0]
            self.assertEqual(service.bank_to_income(conn, op["id"], "salary"), sid)
            self.assertEqual(service.get_income(conn, sid)["amount"], 8_200_000)
            service.undo_bank_import(conn, s["import_id"])
            # прежняя отметка выплаты восстановлена
            self.assertEqual(service.get_income(conn, sid)["amount"], 7_900_000)

    def test_split_obligations_and_fee(self):
        with connect() as conn:
            ob1 = service.add_obligation(conn, date(2026, 12, 1), "Тестовый долг", 900_000)
            ob2 = service.add_obligation(conn, date(2026, 12, 1), "Тестовый взнос", 600_000)
            s = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-01", "P2P CARD A TO OTHER", 2_204_000)))
            op = service_queue(conn)[0]
            with self.assertRaises(service.Invalid):  # части больше суммы
                service.bank_split(conn, op["id"], [(800_000, "family", "")], [ob1, ob2])
            with self.assertRaises(service.Invalid):  # не хватает — это не комиссия
                service.bank_split(conn, op["id"], [(500_000, "family", "")], [ob1, ob2])
            ids = service.bank_split(conn, op["id"], [(700_000, "family", "родным")], [ob1, ob2])
            e = service.get_expense(conn, ids[0])
            o1, o2 = service.get_obligation(conn, ob1), service.get_obligation(conn, ob2)
            status = service._bank_op(conn, op["id"])["status"]
            undo = service.undo_bank_import(conn, s["import_id"])
            after = service.get_obligation(conn, ob1)
        self.assertEqual(e["amount"], 704_000)  # комиссия — в первой трате
        self.assertEqual((o1["done_uzs"], o1["done_on"], o2["done_uzs"]), (900_000, "2026-12-01", 600_000))
        self.assertEqual(status, "done")
        self.assertEqual((undo["expenses"], undo["obligations"]), (1, 2))
        self.assertIsNone(after["done_on"])

    def test_release_on_delete_and_undo_keeps_manual(self):
        with connect() as conn:
            manual = service.add_expense(conn, 77_000, "food", "card", "", date(2026, 12, 9))
            s = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-09", "CAFE DEMO", 77_000),
                                                      zen_out("2026-12-10", "PHARMACY DEMO", 61_000)))
            op = service_queue(conn)[0]
            eid = service.bank_to_expense(conn, op["id"], "health")
            with self.assertRaises(service.Invalid):
                service.bank_to_expense(conn, op["id"], "health")  # уже разобрана
            service.delete_expense(conn, eid)
            self.assertEqual(service._bank_op(conn, op["id"])["status"], "new")  # снова ждёт разбора
            service.bank_to_expense(conn, op["id"], "health", remember=True)
            rule = conn.execute("SELECT * FROM bank_rules").fetchone()
            undo = service.undo_bank_import(conn, s["import_id"])
            left = [r["id"] for r in conn.execute("SELECT id FROM expenses")]
            ops = conn.execute("SELECT COUNT(*) FROM bank_ops").fetchone()[0]
        self.assertEqual((rule["pattern"], rule["category"]), ("PHARMACY DEMO", "health"))
        self.assertEqual(undo["expenses"], 1)
        self.assertEqual(left, [manual])  # запись, которую ввели вручную, осталась
        self.assertEqual(ops, 0)

    def spent(self, conn):
        return sorted((r["category"], r["amount"]) for r in conn.execute("SELECT * FROM expenses"))

    def test_import_number_never_repeats(self):
        data = zen_csv(zen_out("2026-12-08", "SHOP DEMO", 100_000))
        with connect() as conn:
            first = service.import_bank_csv(conn, data)["import_id"]
            service.undo_bank_import(conn, first)
            self.assertNotEqual(service.import_bank_csv(conn, data)["import_id"], first)
            with self.assertRaises(service.NotFound):  # старая кнопка не отменяет новую загрузку
                service.undo_bank_import(conn, first)

    def test_reopen_restores_replaced_salary(self):
        with connect() as conn:
            sid = service.record_salary(conn, date(2026, 12, 15), 7_900_000, date(2026, 12, 15), "план")
            service.import_bank_csv(conn, zen_csv(zen_in("2026-12-16", "EMPLOYER BANK", 5_000_000)))
            op = service_queue(conn)[0]
            service.bank_to_income(conn, op["id"], "salary")
            service.bank_reopen(conn, op["id"])
            i = service.get_income(conn, sid)
            self.assertEqual((i["amount"], i["received_on"], i["note"]), (7_900_000, "2026-12-15", "план"))

    def test_match_skips_cash_and_small_amounts(self):
        with connect() as conn:
            service.add_expense(conn, 45_000, "food", "cash", "", date(2026, 12, 8))
            service.add_expense(conn, 1_000, "food", "card", "", date(2026, 12, 8))
            s = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-10", "TAXI DEMO", 45_000),
                                                      zen_out("2026-12-10", "KIOSK DEMO", 2_500)))
        self.assertEqual((s["linked"], s["queue"]), (0, 2))

    def test_taxi_links_only_with_taxi_expense(self):
        from finance.bankimport import is_taxi
        for payee, expected in (("TAXI DEMO OPLATA", True), ("DEMO YGO UB", True), ("YANDEXGO>CITY UZ", True),
                                ("TAXIDERMY SHOP", False), ("SHOP>TAXI CITY", False), ("P2P CARD A TO TAXI", False)):
            self.assertEqual(is_taxi(payee), expected, payee)
        with connect() as conn:
            ob = service.add_obligation(conn, date(2026, 12, 8), "Тестовый взнос", 40_000)
            service.mark_obligation(conn, ob, 40_000, date(2026, 12, 8))
            service.add_expense(conn, 40_000, "food", "card", "", date(2026, 12, 8))
            ride = service.add_expense(conn, 41_000, "taxi", "card", "", date(2026, 12, 6))
            s = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-08", "TAXI DEMO OPLATA", 40_000, CARD_T),
                                                      zen_out("2026-12-08", "TAXI DEMO OPLATA", 40_000, CARD_T, t="18:00:00")))
            self.assertEqual((s["linked"], s["queue"]), (1, 1))  # ближе по дате и сумме — еда и платёж, но это не такси
            self.assertEqual([tuple(r) for r in conn.execute("SELECT target, target_id FROM bank_links")],
                             [("expense", ride)])

    def test_changed_row_is_not_loaded_twice(self):
        with connect() as conn:
            service.add_bank_rule(conn, "SHOP DEMO", "category", "groceries")
            service.import_bank_csv(conn, zen_csv(zen_out("2026-12-08", "SHOP DEMO", 100_000)))
            again = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-08", "SHOP DEMO>CITY UZ", 100_000)))
            renamed = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-08", "SHOP DEMO>CITY UZ", 100_000, "NEW NAME")))
            self.assertEqual((again["added"], renamed["added"], self.spent(conn)), (0, 0, [("groceries", 100_000)]))
            # прежняя строка на месте — значит, это вторая покупка
            both = service.import_bank_csv(conn, zen_csv(zen_out("2026-12-08", "SHOP DEMO>CITY UZ", 100_000, "NEW NAME"),
                                                         zen_out("2026-12-08", "SHOP DEMO>TOWN UZ", 100_000, "NEW NAME")))
            self.assertEqual(both["added"], 1)

    def test_rule_direction_words_and_transfers(self):
        with connect() as conn:
            service.import_bank_csv(conn, zen_csv(zen_in("2026-12-08", "TAXI DEMO", 7_000),
                                                  zen_out("2026-12-09", "TAXI DEMO", 45_000)))
            refund, ride = service_queue(conn)
            service.bank_skip(conn, refund["id"])
            self.assertEqual(service.bank_remember(conn, refund["id"])[1], 0)  # расходы получателя не выключены
            self.assertEqual([o["id"] for o in service_queue(conn)], [ride["id"]])
            service.add_bank_rule(conn, "MARKET", "category", "groceries")
            service.add_bank_rule(conn, "CLICK", "category", "food")
            s = service.import_bank_csv(conn, zen_csv(
                zen_out("2026-12-10", "AVTOMARKET SERVICE", 90_000), zen_out("2026-12-10", "MARKETING DEMO", 80_000),
                zen_out("2026-12-10", "CLICK P2P CARD A TO OTHER", 3_000_000), zen_out("2026-12-10", "MARKET 24>CITY", 70_000)))
            self.assertEqual((s["by_rules"], self.spent(conn)), (1, [("groceries", 70_000)]))

    def test_remember_checks_records_and_keeps_returned(self):
        with connect() as conn:
            service.add_bank_rule(conn, "SHOP DEMO", "category", "groceries")
            service.import_bank_csv(conn, zen_csv(
                zen_out("2026-12-08", "SHOP DEMO", 100_000), zen_out("2026-12-08", "TAXI DEMO", 45_000),
                zen_out("2026-12-14", "TAXI DEMO", 30_000)))
            shop = conn.execute("SELECT id FROM expenses").fetchone()[0]
            service.delete_expense(conn, shop)                               # владелец удалил — само не вернётся
            service.add_expense(conn, 45_000, "taxi", "card", "", date(2026, 12, 8))  # внёс, пока операция ждала
            other = next(o for o in service_queue(conn) if o["amount"] == 30_000)
            service.bank_to_expense(conn, other["id"], "taxi")
            self.assertEqual(service.bank_remember(conn, other["id"]), ("TAXI DEMO", 1))
            self.assertEqual(self.spent(conn), [("taxi", 30_000), ("taxi", 45_000)])
            self.assertEqual([o["payee"] for o in service_queue(conn)], ["SHOP DEMO"])

    def test_early_operations_wait_for_owner(self):
        from finance.db import get_setting, set_setting
        with connect() as conn:
            old = get_setting(conn, "tracking_start", "")
            set_setting(conn, "tracking_start", "2026-12-01")
            service.add_bank_rule(conn, "SHOP DEMO", "category", "groceries")
            s = service.import_bank_csv(conn, zen_csv(zen_out("2026-10-20", "SHOP DEMO", 100_000),
                                                      zen_out("2026-11-30", "SHOP DEMO", 20_000),  # уже декабрь
                                                      zen_out("2026-12-08", "SHOP DEMO", 50_000)))
            set_setting(conn, "tracking_start", old)
            self.assertEqual((s["early"], s["queue"], self.spent(conn)), (1, 1, [("groceries", 20_000), ("groceries", 50_000)]))

    def test_cancel_needs_payee_and_order(self):
        from finance.bankimport import classify, read_csv
        rows, _ = read_csv(zen_csv(zen_out("2026-12-08", "", 50_000), zen_in("2026-12-08", "", 50_000),
                                   zen_in("2026-12-08", "SHOP DEMO", 60_000), zen_out("2026-12-09", "SHOP DEMO", 60_000)))
        self.assertEqual(classify(rows), {})

    def test_link_partial_and_many(self):
        with connect() as conn:
            loan = service.add_income(conn, 2_400_000, "other", date(2026, 12, 11), "демо")
            e = service.add_expense(conn, 900_000, "family", "transfer", "", date(2026, 12, 4))
            ob = service.add_obligation(conn, date(2026, 12, 4), "Тестовый взнос", 700_000)
            service.mark_obligation(conn, ob, 700_000, date(2026, 12, 4))
            service.import_bank_csv(conn, zen_csv(
                zen_out("2026-12-04", "P2P CARD A TO OTHER", 1_603_000),
                zen_in("2026-12-11", "DEMO P2P", 1_200_000), zen_in("2026-12-11", "DEMO2 P2P", 1_200_000)))
            out, in1, in2 = service_queue(conn)
            self.assertEqual({(c["target"], c["id"]) for c in bank_candidates(conn, out)},
                             {("expense", e), ("obligation", ob)})
            with self.assertRaises(service.Invalid):  # одной записи не хватает
                service.bank_link(conn, out["id"], [("expense", e)])
            service.bank_link(conn, out["id"], [("expense", e), ("obligation", ob)])
            service.bank_link(conn, in1["id"], [("income", loan)])  # долг пришёл двумя переводами
            self.assertEqual(bank_candidates(conn, in2)[0]["amount"], 1_200_000)  # остаток записи
            service.bank_link(conn, in2["id"], [("income", loan)])
            self.assertEqual((service_queue(conn), bank_candidates(conn, in2)), ([], []))
            service.bank_reopen(conn, out["id"])  # связь снята, записи и отметка платежа на месте
            self.assertEqual(service.get_expense(conn, e)["amount"], 900_000)
            self.assertEqual(service.get_obligation(conn, ob)["done_uzs"], 700_000)
            self.assertEqual([o["id"] for o in service_queue(conn)], [out["id"]])

    def test_remember_applies_to_queue(self):
        with connect() as conn:
            service.import_bank_csv(conn, zen_csv(
                zen_out("2026-12-08", "SHOP DEMO>CITY UZ", 100_000), zen_out("2026-12-10", "SHOP DEMO>TOWN UZ", 50_000),
                zen_out("2026-12-10", "CARD A TO SOMEONE", 70_000)))
            first, second, transfer = service_queue(conn)
            service.bank_to_expense(conn, first["id"], "groceries")
            self.assertEqual(service.bank_remember(conn, first["id"]), ("SHOP DEMO", 1))
            self.assertEqual([o["id"] for o in service_queue(conn)], [transfer["id"]])
            service.bank_reopen(conn, second["id"])  # запись из операции удалена
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0], 1)
            service.bank_to_expense(conn, transfer["id"], "family")
            with self.assertRaises(service.Invalid):  # перевод на карту: получателя нет
                service.bank_remember(conn, transfer["id"])


class BankBotTest(unittest.TestCase):
    """Разбор банка через диспетчер бота: сеть Telegram подменена."""

    @classmethod
    def setUpClass(cls):
        from aiogram.client.session.base import BaseSession
        from finance import bot as bot_module

        class FakeSession(BaseSession):
            sent: list = []
            file = b""

            async def close(self):
                pass

            async def make_request(self, bot, method, timeout=None):
                from aiogram.types import File, Message
                self.sent.append(method)
                name = type(method).__name__
                if name == "GetFile":
                    return File(file_id="f", file_unique_id="u", file_path="x.csv")
                if name == "AnswerCallbackQuery":
                    return True
                return Message(message_id=1000 + len(self.sent), date=1, chat={"id": 42, "type": "private"})

            async def stream_content(self, *args, **kwargs):
                yield self.file

        cls.bot, cls.dp = bot_module.build()
        cls.session = cls.bot.session = FakeSession()

    def setUp(self):
        BankImportTest.setUp(self)
        self.session.sent.clear()
        self.n = 0

    tearDown = BankImportTest.tearDown

    def feed(self, **event):
        import asyncio
        from aiogram.types import Update
        self.n += 1
        update = Update.model_validate({"update_id": self.n, **event}, context={"bot": self.bot})
        before = len(self.session.sent)
        asyncio.run(self.dp.feed_update(self.bot, update))
        return self.session.sent[before:]

    def msg(self, user=42, **fields):
        return {"message_id": 1, "date": 1, "chat": {"id": user, "type": "private"},
                "from": {"id": user, "is_bot": False, "first_name": "T"}, **fields}

    def say(self, text, user=42, **fields):
        return self.feed(message=self.msg(user, text=text, **fields))

    def upload(self, data, user=42, name="zen.csv"):
        self.session.file = data
        return self.feed(message=self.msg(user, document={"file_id": "f", "file_unique_id": "u", "file_name": name,
                                                         "file_size": len(data)}))

    def tap(self, data):
        self.assertLessEqual(len(data.encode()), 64)
        return self.feed(callback_query={"id": "1", "from": {"id": 42, "is_bot": False, "first_name": "T"},
                                         "chat_instance": "1", "data": data, "message": self.msg(text="карточка")})

    def buttons(self, calls):
        """Подпись → данные кнопки последнего сообщения с клавиатурой."""
        for m in reversed(calls):
            kb = getattr(m, "reply_markup", None)
            if hasattr(kb, "inline_keyboard"):
                return {b.text: b.callback_data for row in kb.inline_keyboard for b in row}
        return {}

    def press(self, calls, label):
        data = next(d for t, d in self.buttons(calls).items() if label in t)
        return self.tap(data)

    def rows(self, sql):
        with connect() as conn:
            return [tuple(r) for r in conn.execute(sql)]

    def test_upload_sort_remember_undo(self):
        calls = self.upload(zen_csv(zen_out("2026-12-08", "SHOP <DEMO>", 100_000), zen_out("2026-12-09", "SHOP <DEMO>", 50_000),
                                    zen_out("2026-12-10", "P2P CARD A TO OTHER", 300_000),
                                    zen_in("2026-12-15", "EMPLOYER BANK", 8_000_000)))
        summary = calls
        self.assertIn("нужно разобрать: <b>4</b>", calls[-1].text)
        card = self.press(calls, "Разобрать")
        self.assertIn("SHOP &lt;DEMO&gt;", card[0].text)
        done = self.press(card, "Продукты")
        done = self.press(done, "Всегда так")
        self.assertIn("Ещё разложил операций: 1", done[0].text)
        card = self.press(done, "Дальше")
        self.assertIn("P2P CARD A TO OTHER", card[-2].text)
        done = self.press(card, "Помощь родным")
        self.assertFalse(any("Всегда так" in b for b in self.buttons(done)))  # перевод — без правила
        card = self.press(done, "Вернуть")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(2,)])
        card = self.press(card, "Позже")
        done = self.press(card, "Зарплата")
        self.assertEqual(self.rows("SELECT kind, payday, amount FROM incomes"), [("salary", "2026-12-15", 8_000_000)])
        again = self.press(card, "Зарплата")  # старая кнопка
        self.assertTrue(again[-1].show_alert)
        ask = self.press(summary, "Отменить загрузку")
        self.press(ask, "Да, отменить")
        self.assertEqual(self.rows("SELECT (SELECT COUNT(*) FROM expenses), (SELECT COUNT(*) FROM incomes),"
                                   " (SELECT COUNT(*) FROM bank_ops)"), [(0, 0, 0)])

    def test_split_by_reply(self):
        with connect() as conn:
            ob = service.add_obligation(conn, date(2026, 12, 4), "Тестовый долг", 700_000)
        card = self.press(self.upload(zen_csv(zen_out("2026-12-04", "P2P CARD A TO OTHER", 1_603_000))), "Разобрать")
        prompt = self.press(card, "Разделить")[0]
        self.assertIn(f"#{ob}", prompt.text)
        src = {**self.msg(text=prompt.text), "from": {"id": self.bot.id, "is_bot": True, "first_name": "B"}}
        bad = self.say(f"900к непонятно\n#{ob}", reply_to_message=src)
        self.assertIn("Не понял категорию", bad[0].text)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(0,)])
        self.say(f"900к родным\n#{ob}", reply_to_message=src)
        self.assertEqual(self.rows("SELECT category, amount FROM expenses"), [("family", 903_000)])
        self.assertEqual(self.rows(f"SELECT done_uzs FROM obligations WHERE id = {ob}"), [(700_000,)])

    def test_link_and_payment_screens(self):
        with connect() as conn:
            ob = service.add_obligation(conn, date(2026, 12, 20), "Тестовый взнос", 990_000)
            service.add_expense(conn, 900_000, "family", "transfer", "", date(2026, 12, 4))
            service.add_expense(conn, 700_000, "family", "transfer", "", date(2026, 12, 4))
        card = self.press(self.upload(zen_csv(zen_out("2026-12-04", "P2P CARD A TO OTHER", 1_603_000),
                                              zen_out("2026-12-19", "P2P CARD A TO OTHER", 1_000_000))), "Разобрать")
        menu = self.press(card, "Уже записано")
        menu = self.press(menu, "900 000")
        self.assertFalse(any("Связать" in b for b in self.buttons(menu)))
        menu = self.press(menu, "700 000")
        done = self.press(menu, "Связать")
        self.assertEqual(self.rows("SELECT COUNT(*), SUM(created) FROM bank_links"), [(2, 0)])
        card = self.press(done, "Дальше")
        self.press(self.press(card, "Платёж"), "Тестовый взнос")
        self.assertEqual(self.rows(f"SELECT done_on, done_uzs FROM obligations WHERE id = {ob}"), [("2026-12-19", 1_000_000)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(2,)])

    def test_manual_entry_warns_about_bank(self):
        from finance.stats import today
        d = today().isoformat()
        self.upload(zen_csv(zen_out(d, "TAXI DEMO", 45_500)))
        ask = self.say("45к такси")
        self.assertIn("уже пришла из банка", ask[0].text)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(0,)])
        self.press(ask, "это она")  # операция ждала разбора: стала тратой с банковской суммой
        self.assertEqual(self.rows("SELECT category, amount FROM expenses"), [("taxi", 45_500)])
        self.press(self.say("45к такси"), "это она")  # уже записана — второй раз не пишется
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(1,)])
        self.press(self.say("45к такси"), "другая")
        self.say("45к такси нал")  # наличных в банке нет — без вопроса
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(3,)])

    def test_hidden_partial_and_stale_buttons(self):
        from finance.stats import today
        d = today().isoformat()
        with connect() as conn:
            ob = service.add_obligation(conn, date(2026, 12, 20), "Тестовый взнос", 990_000)
            service.mark_obligation(conn, ob, 1_000_000, date(2026, 12, 9))
        self.assertTrue(self.tap(f"ob:{ob}")[-1].show_alert)  # старая кнопка не переписывает оплату
        self.assertEqual(self.rows(f"SELECT done_on, done_uzs FROM obligations WHERE id = {ob}"), [("2026-12-09", 1_000_000)])
        self.upload(zen_csv(zen_out("2026-12-04", "P2P CARD A TO OTHER", 1_600_000), zen_out(d, "TAXI DEMO", 45_000)))
        with connect() as conn:
            big, ride = sorted(service_queue(conn), key=lambda o: -o["amount"])
            ids = service.bank_split(conn, big["id"], [(900_000, "family", ""), (700_000, "food", "")])
            service.delete_expense(conn, ids[1])
        home = self.say("/bank")
        self.assertIn("900 000", self.press(home, "900 000 из 1 600 000")[0].text)
        ask = self.say("45к такси")
        self.tap(f"bx:{ride['id']}:ign")
        self.assertIn("изменилась", self.press(ask, "это она")[0].text)  # операция уже не учитывается
        hidden = self.press(self.say("/bank"), "Не учтены")
        self.assertIn("TAXI DEMO", hidden[0].text)
        self.press(hidden, "45 000")
        ask = self.say("45к такси")
        self.press(ask, "другая")
        again = self.press(ask, "другая")  # двойное нажатие не затирает подтверждение
        self.assertEqual([type(c).__name__ for c in again], ["AnswerCallbackQuery"])

    def test_linked_list_and_unlink(self):
        with connect() as conn:
            for day in range(1, 10):
                service.add_expense(conn, 100_000 + day * 10_000, "food", "card", "<обед>", date(2026, 12, day))
            service.add_income(conn, 500_000, "gift", date(2026, 12, 10), "")
            ob = service.add_obligation(conn, date(2026, 12, 11), "Тестовый взнос", 990_000)
            service.mark_obligation(conn, ob, 990_000, date(2026, 12, 11))
        self.upload(zen_csv(*[zen_out(f"2026-12-{day:02}", f"SHOP {day}", 100_000 + day * 10_000) for day in range(1, 10)],
                            zen_in("2026-12-10", "SENDER", 500_000), zen_out("2026-12-11", "CLUB", 990_000)))
        self.assertEqual(self.rows("SELECT COUNT(*), SUM(created) FROM bank_links"), [(11, 0)])
        first = self.press(self.say("/bank"), "Связаны с записями (11)")
        for part in ("Тестовый взнос", "Подарок", "&lt;обед&gt;"):
            self.assertIn(part, first[0].text)
        self.assertNotIn("SHOP 1\n", first[0].text)
        second = self.press(first, "Старше")
        self.assertIn("SHOP 1\n", second[0].text)
        back = self.press(second, "110 000")  # связь снята: список на месте, карточка — новым сообщением
        self.assertEqual([type(c).__name__ for c in back], ["EditMessageText", "SendMessage", "AnswerCallbackQuery"])
        self.assertIn("(10)", back[0].text)
        self.assertNotIn("SHOP 1\n", back[0].text)
        self.assertIn("SHOP 1", back[1].text)
        self.assertEqual(self.rows("SELECT status, held FROM bank_ops WHERE payee = 'SHOP 1'"), [("new", 1)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(9,)])  # запись осталась
        self.press(back, "Продукты")  # разобрана заново: появилась трата из банка
        again = self.press(second, "110 000")  # старая кнопка не трогает новый разбор
        self.assertEqual([type(c).__name__ for c in again], ["AnswerCallbackQuery"])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM expenses"), [(10,)])

    def test_bad_file_viewer_and_morning(self):
        from finance.bot import morning_text
        self.assertIn("не изменилось", self.upload(b"a;b\n1;2\n")[-1].text)
        self.assertIn("не изменилось", self.upload(b"date;payee\n1;a\rb\n")[-1].text)  # csv.Error
        self.assertIn("только выгрузку CSV", self.upload(b"x", name="photo.pdf")[-1].text)
        self.assertEqual(self.upload(zen_csv(zen_out("2026-12-08", "SHOP", 100_000)), user=777), [])  # чужой
        self.assertEqual(self.rows("SELECT COUNT(*) FROM bank_ops"), [(0,)])
        self.assertNotIn("/bank", morning_text(date(2026, 12, 10))[0])
        self.upload(zen_csv(zen_out("2026-12-08", "SHOP", 100_000)))
        self.assertIn("Из банка не разобрано: 1", morning_text(date(2026, 12, 10))[0])
        self.assertIn("Нужно разобрать: <b>1</b>", self.say("/bank")[0].text)


def service_queue(conn):
    from finance.stats import bank_queue
    return bank_queue(conn)


class InitDataTest(unittest.TestCase):
    def test_valid_and_tampered(self):
        user = json.dumps({"id": 42, "first_name": "I"})
        raw = sign({"auth_date": str(int(time.time())), "user": user, "query_id": "x"})
        self.assertEqual(json.loads(validate_init_data(raw, "123456:TEST-TOKEN")["user"])["id"], 42)
        with self.assertRaises(ValueError):
            validate_init_data(raw.replace("42", "43"), "123456:TEST-TOKEN")
        with self.assertRaises(ValueError):
            validate_init_data(raw, "other:token")
        old = sign({"auth_date": str(int(time.time()) - 30 * 86400), "user": user})
        with self.assertRaises(ValueError):
            validate_init_data(old, "123456:TEST-TOKEN")


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from finance.web import app
        cls.client = TestClient(app)

    def auth(self, user_id=42):
        raw = sign({"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id})})
        return {"Authorization": "tma " + raw}

    def test_auth_required(self):
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
        self.assertEqual(self.client.get("/api/dashboard", headers=self.auth(7)).status_code, 403)
        self.assertEqual(self.client.get("/api/dashboard", headers=self.auth()).status_code, 200)

    def test_crud(self):
        h = self.auth()
        r = self.client.post("/api/expenses", json={"amount": 30000, "category": "food", "note": "кофе"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        eid = r.json()["id"]
        self.assertEqual(self.client.patch(f"/api/expenses/{eid}", json={"category": "other"}, headers=h).json()["category"], "other")
        self.assertEqual(self.client.delete(f"/api/expenses/{eid}", headers=h).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/expenses/{eid}", headers=h).status_code, 404)
        self.assertEqual(self.client.post("/api/expenses", json={"amount": 0, "category": "food"}, headers=h).status_code, 422)
        r = self.client.put("/api/settings", json={"values": {"usd_rate": 12150}, "plans": {"taxi": 1_800_000}}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        d = self.client.get("/api/dashboard", headers=h).json()
        self.assertEqual(d["rate"], 12150)
        self.client.put("/api/settings", json={"values": {"usd_rate": 12300}, "plans": {"taxi": 2_000_000}}, headers=h)
        # Страница Mini App есть только после `npm run build`: в свежем клоне её нет.
        if (web.STATIC / "index.html").exists():
            self.assertEqual(self.client.get("/").status_code, 200)

    def test_goal_and_category_endpoints(self):
        h = self.auth()

        def goals():
            return {x["key"]: x for x in self.client.get("/api/dashboard", headers=h).json()["goals"]}

        r = self.client.post("/api/goals", json={"name": "Отпуск", "emoji": "🏝", "target": 9_000_000,
                                                 "deadline": "2027-07-01"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        gk = r.json()["key"]
        self.assertEqual(self.client.post("/api/goals", json={"name": "Пусто"}, headers=h).status_code, 400)
        self.assertEqual(self.client.post(f"/api/goals/{gk}/move", json={"amount": 1_000_000}, headers=h).status_code, 200)
        g = goals()[gk]
        self.assertEqual((g["current"], g["deadline"], g["kind"]), (1_000_000, "2027-07-01", "save"))
        self.assertEqual(self.client.put(f"/api/goals/{gk}", json={"name": "Море"}, headers=h).status_code, 200)
        self.assertEqual((goals()[gk]["name"], goals()[gk]["deadline"]), ("Море", "2027-07-01"))  # срок не тронут
        self.client.put(f"/api/goals/{gk}", json={"deadline": "", "target": 5_000_000}, headers=h)
        self.assertEqual((goals()[gk]["deadline"], goals()[gk]["target"]), (None, 5_000_000))
        self.assertEqual(self.client.put("/api/goals/nope", json={"name": "x"}, headers=h).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/goals/{gk}", headers=h).status_code, 200)
        self.assertNotIn(gk, goals())

        r = self.client.post("/api/categories", json={"name": "Хобби", "plan": 100_000, "aliases": "Хобби"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        ck = r.json()["key"]
        self.assertEqual(self.client.put(f"/api/categories/{ck}", json={"plan": 200_000}, headers=h).status_code, 200)

        def cats():
            return {c["key"]: c for c in self.client.get("/api/dashboard", headers=h).json()["categories"]}

        self.assertEqual((cats()[ck]["plan"], cats()[ck]["aliases"], cats()[ck]["name"]), (200_000, "хобби", "Хобби"))
        self.assertEqual(self.client.delete(f"/api/categories/{ck}", headers=h).status_code, 200)
        self.assertNotIn(ck, cats())
        self.assertEqual(self.client.post("/api/expenses", json={"amount": 5, "category": ck}, headers=h).status_code, 400)
        self.assertEqual(self.client.delete("/api/categories/nope", headers=h).status_code, 404)

    def test_income_endpoints(self):
        h = self.auth()
        r = self.client.post("/api/salary", json={"payday": "2026-11-30", "amount": 20_000_000,
                                                   "received_on": "2026-11-30"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        r = self.client.post("/api/incomes", json={"amount": 300_000, "kind": "gift", "received_on": "2026-11-29"},
                             headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        f = self.client.get("/api/flow?month=2026-11", headers=h).json()
        # зарплата 30 ноября — деньги на декабрь; в ноябре остаётся подарок 29 ноября,
        # а выплаты 31 октября и 15 ноября — до начала учёта и не отмечены → скрыты
        self.assertEqual(f["totals"]["in"], 300_000)
        self.assertEqual(f["paydays"], [])
        f = self.client.get("/api/flow?month=2026-12", headers=h).json()
        self.assertEqual((f["start"], f["end"]), ("2026-11-30", "2026-12-30"))
        self.assertEqual(f["totals"]["in"], 20_000_000)
        self.assertEqual([p["payday"] for p in f["paydays"]], ["2026-11-30", "2026-12-15"])
        self.assertEqual(f["paydays"][0]["received"]["id"], sid)
        self.assertEqual(self.client.post("/api/incomes", json={"amount": 1, "kind": "bad"}, headers=h).status_code, 400)
        self.assertEqual(self.client.delete(f"/api/incomes/{sid}", headers=h).status_code, 200)
        self.assertEqual(self.client.get("/api/flow?month=2026-13", headers=h).status_code, 422)
        with connect() as conn:
            conn.execute("DELETE FROM incomes")

    def test_backup_snapshot(self):
        import sqlite3

        from finance import backup
        data, name, counts = backup.snapshot()
        self.assertTrue(name.startswith("finance-") and name.endswith(".db"))
        self.assertTrue(data.startswith(b"SQLite format 3\x00"))
        restored = sqlite3.connect(":memory:")
        restored.deserialize(data)
        with connect() as conn:
            for table in ("expenses", "incomes", "obligations", "categories"):
                self.assertEqual(restored.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
                                 conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        self.assertEqual(counts["obligations"], restored.execute("SELECT COUNT(*) FROM obligations").fetchone()[0])
        restored.close()
        self.assertIn("не пересылай", backup.caption(counts, weekly=True))

    def test_viewer_expiry(self):
        from datetime import timedelta

        from finance import access
        from finance.db import set_setting
        from finance.stats import today
        owner, viewer = self.auth(), self.auth(88)
        with connect() as conn:
            set_setting(conn, "bot_username", "test_bot")
        self.assertEqual(self.client.post("/api/access/invites", json={"days": 0}, headers=owner).status_code, 422)
        inv = self.client.post("/api/access/invites", json={"days": 7}, headers=owner).json()
        self.assertEqual(inv["access_days"], 7)
        with connect() as conn:
            self.assertEqual(access.accept_invite(conn, inv["code"], 88, "Гость", ""), "ok")
        me = self.client.get("/api/dashboard", headers=viewer).json()["me"]
        self.assertEqual(me["role"], "viewer")
        self.assertIsNotNone(me["expires_at"])

        # срок вышел → 403 с понятным текстом, в боте роли тоже нет
        with connect() as conn:
            access.set_member_expiry(conn, 88, "2020-01-01T00:00:00+05:00")
        r = self.client.get("/api/dashboard", headers=viewer)
        self.assertEqual(r.status_code, 403)
        self.assertIn("Срок", r.json()["detail"])
        self.assertIsNone(access.role_of(88))
        self.assertEqual(access.status_of(88)[0], "expired")
        self.assertTrue(self.client.get("/api/access", headers=owner).json()["members"][0]["expired"])

        # владелец продлевает: по дату включительно, на N дней, бессрочно
        tomorrow = (today() + timedelta(days=1)).isoformat()
        h = {"headers": owner}
        self.assertEqual(self.client.put("/api/access/members/88", json={"until": "2020-01-01"}, **h).status_code, 400)
        self.assertEqual(self.client.put("/api/access/members/88", json={"until": tomorrow}, **h).status_code, 200)
        self.assertEqual(self.client.get("/api/dashboard", headers=viewer).status_code, 200)
        self.assertEqual(self.client.put("/api/access/members/88", json={"days": 30}, **h).status_code, 200)
        self.assertEqual(self.client.put("/api/access/members/88", json={}, **h).json()["members"][0]["expires_at"], None)
        self.assertEqual(self.client.put("/api/access/members/88", json={"days": 1}, headers=viewer).status_code, 403)
        self.assertEqual(self.client.put("/api/access/members/99", json={"days": 1}, **h).status_code, 404)

        # повторное приглашение тому же человеку обновляет срок
        inv = self.client.post("/api/access/invites", json={"days": 1}, headers=owner).json()
        with connect() as conn:
            self.assertEqual(access.accept_invite(conn, inv["code"], 88, "Гость", ""), "renewed")
        self.assertIsNotNone(self.client.get("/api/access", headers=owner).json()["members"][0]["expires_at"])
        # бессрочное приглашение
        inv = self.client.post("/api/access/invites", headers=owner).json()
        self.assertIsNone(inv["access_days"])
        self.client.delete(f"/api/access/invites/{inv['code']}", headers=owner)
        self.client.delete("/api/access/members/88", headers=owner)

    def test_bot_until_text(self):
        from finance.access import expires_through
        from finance.bot import until_text
        self.assertEqual(until_text(None), "бессрочно")
        self.assertTrue(until_text("2020-01-01T00:00:00+05:00").startswith("истёк"))
        self.assertTrue(until_text(expires_through(date(2099, 12, 7))).startswith("по 7 декабря"))

    def test_viewer_access(self):
        from finance import access
        from finance.db import set_setting
        owner, viewer = self.auth(), self.auth(77)
        with connect() as conn:
            set_setting(conn, "bot_username", "test_bot")
        self.assertEqual(self.client.get("/api/dashboard", headers=viewer).status_code, 403)

        # приглашение создаёт только владелец
        self.assertEqual(self.client.post("/api/access/invites", headers=viewer).status_code, 403)
        inv = self.client.post("/api/access/invites", headers=owner).json()
        self.assertTrue(inv["link"].startswith("https://t.me/test_bot?start=v_"))
        with connect() as conn:
            self.assertEqual(access.accept_invite(conn, inv["code"], 42, "Я", ""), "owner")
            self.assertEqual(access.accept_invite(conn, "nope", 77, "Гость", ""), "invalid")
            self.assertEqual(access.accept_invite(conn, inv["code"], 77, "Гость", "guest"), "ok")
            # ссылка одноразовая
            self.assertEqual(access.accept_invite(conn, inv["code"], 78, "Ещё", ""), "invalid")
            # просроченная не срабатывает
            conn.execute("INSERT INTO invites(code, created_at, expires_at) VALUES ('old', '2020-01-01', '2020-01-02')")
            self.assertEqual(access.accept_invite(conn, "old", 79, "Старый", ""), "invalid")

        r = self.client.post("/api/expenses", json={"amount": 15000, "category": "food", "note": "секрет"}, headers=owner)
        eid = r.json()["id"]
        d = self.client.get("/api/dashboard", headers=viewer)
        self.assertEqual(d.status_code, 200)
        self.assertEqual(d.json()["me"]["role"], "viewer")
        self.assertEqual(self.client.get("/api/dashboard", headers=owner).json()["me"]["role"], "owner")
        # комментарии скрыты, пока владелец не разрешит
        notes = [e["note"] for e in d.json()["recent"] if e["id"] == eid]
        self.assertEqual(notes, [""])
        self.client.put("/api/access/notes", json={"show": True}, headers=owner)
        notes = [e["note"] for e in self.client.get("/api/dashboard", headers=viewer).json()["recent"] if e["id"] == eid]
        self.assertEqual(notes, ["секрет"])
        self.client.put("/api/access/notes", json={"show": False}, headers=owner)
        self.assertEqual(self.client.get("/api/flow?month=2026-11", headers=viewer).status_code, 200)

        # зритель ничего не меняет
        for method, url, body in [("post", "/api/expenses", {"amount": 1, "category": "food"}),
                                  ("delete", f"/api/expenses/{eid}", None),
                                  ("post", "/api/salary", {"payday": "2026-11-30", "amount": 1}),
                                  ("put", "/api/settings", {"values": {"usd_rate": 1}}),
                                  ("post", "/api/goals/reserve/move", {"amount": 1}),
                                  ("post", "/api/goals", {"name": "x", "target": 1}),
                                  ("put", "/api/goals/reserve", {"name": "x"}),
                                  ("delete", "/api/goals/reserve", None),
                                  ("post", "/api/categories", {"name": "x"}),
                                  ("put", "/api/categories/food", {"name": "x"}),
                                  ("delete", "/api/categories/food", None),
                                  ("get", "/api/export.csv", None), ("get", "/api/access", None),
                                  ("delete", "/api/access/members/77", None)]:
            with self.subTest(method=method, url=url):
                kw = {"json": body} if body is not None else {}
                self.assertEqual(getattr(self.client, method)(url, headers=viewer, **kw).status_code, 403)

        state = self.client.get("/api/access", headers=owner).json()
        self.assertEqual([m["user_id"] for m in state["members"]], [77])
        self.assertEqual(self.client.delete("/api/access/members/77", headers=owner).status_code, 200)
        self.assertEqual(self.client.get("/api/dashboard", headers=viewer).status_code, 403)
        self.assertEqual(self.client.delete("/api/access/members/77", headers=owner).status_code, 404)
        self.client.delete(f"/api/expenses/{eid}", headers=owner)


if __name__ == "__main__":
    unittest.main()
