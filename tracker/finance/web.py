"""FastAPI: API для Mini App и раздача самой страницы."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import access, service
from .config import settings
from .db import connect
from .stats import dashboard, expense_rows, fin_month_range, month_flow, today

STATIC = Path(__file__).parent / "static"
INIT_DATA_MAX_AGE = 7 * 24 * 3600
MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"

app = FastAPI(title="IzzyFinance", docs_url=None, redoc_url=None, openapi_url=None)
# Скрипты и стили Mini App — собранные Vite (tracker/web), имена с хешем, поэтому кешируются браузером.
app.mount("/assets", StaticFiles(directory=STATIC / "assets", check_dir=False), name="assets")


def validate_init_data(init_data: str, bot_token: str, max_age: int = INIT_DATA_MAX_AGE) -> dict:
    """Проверка подписи Telegram WebApp initData (core.telegram.org/bots/webapps#validating-data)."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError as exc:
        raise ValueError("bad init data") from exc
    received = pairs.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not received or not hmac.compare_digest(expected, received):
        raise ValueError("bad hash")
    if time.time() - int(pairs.get("auth_date", "0")) > max_age:
        raise ValueError("expired")
    return pairs


@dataclass(frozen=True)
class Who:
    user_id: int
    role: str  # 'owner' | 'viewer'
    expires_at: str | None = None

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


def require_member(authorization: str = Header(default="")) -> Who:
    """Владелец или зритель. Подпись initData проверяется на каждый запрос."""
    if settings.dev_no_auth:
        return Who(0, os.getenv("DEV_ROLE", "owner"), os.getenv("DEV_EXPIRES") or None)
    if not settings.bot_token or not authorization.startswith("tma "):
        raise HTTPException(401, "Откройте страницу из Telegram-бота")
    try:
        data = validate_init_data(authorization[4:], settings.bot_token)
        user_id = int(json.loads(data["user"])["id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(401, "Подпись Telegram не прошла проверку") from None
    role, expires_at = access.status_of(user_id)
    if role == "expired":
        raise HTTPException(403, "Срок доступа закончился. Попроси владельца продлить")
    if role is None:
        raise HTTPException(403, "Доступа нет. Попроси владельца прислать приглашение")
    return Who(user_id, role, expires_at)


def require_owner(who: Who = Depends(require_member)) -> Who:
    if not who.is_owner:
        raise HTTPException(403, "Режим просмотра: менять данные может только владелец")
    return who


def for_viewer(who: Who, payload):
    """Зрителю — без комментариев к записям, если владелец не разрешил их показывать."""
    if who.is_owner:
        return payload
    with connect() as conn:
        allowed = access.show_notes(conn)
    return payload if allowed else access.scrub_notes(payload)


def _call(fn, *args, **kwargs):
    try:
        with connect() as conn:
            return fn(conn, *args, **kwargs)
    except service.NotFound:
        raise HTTPException(404, "Не найдено") from None
    except service.Invalid as exc:
        raise HTTPException(400, str(exc)) from None


class ExpenseIn(BaseModel):
    amount: int = Field(gt=0, le=1_000_000_000)
    category: str
    method: str = "card"
    note: str = ""
    spent_on: date | None = None


class IncomeIn(BaseModel):
    amount: int = Field(gt=0, le=10_000_000_000)
    kind: str = "other"
    received_on: date | None = None
    note: str = ""


class SalaryIn(BaseModel):
    payday: date
    amount: int = Field(gt=0, le=10_000_000_000)
    received_on: date | None = None
    note: str = ""


class CategoryIn(BaseModel):
    category: str


class ObligationDoneIn(BaseModel):
    done_uzs: int | None = Field(default=None, gt=0)
    done_on: date | None = None


class ObligationIn(BaseModel):
    due_on: date
    title: str = Field(min_length=1, max_length=120)
    amount: float = Field(gt=0)
    currency: str = "UZS"
    goal: str | None = None
    direction: str = "out"
    note: str = ""


class GoalMoveIn(BaseModel):
    amount: int
    note: str = ""


class GoalIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    emoji: str = "🎯"
    kind: str = "save"
    target: int = Field(default=0, ge=0, le=10_000_000_000_000)
    deadline: date | None = None


class GoalPatch(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    emoji: str | None = None
    target: int | None = Field(default=None, le=10_000_000_000_000)
    deadline: str | None = None  # null или "" — сбросить; поле не передано — не трогать


class CategoryNewIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    emoji: str = "📦"
    plan: int = Field(default=0, ge=0, le=10_000_000_000)
    aliases: str = ""
    monthly: bool = False


class CategoryPatch(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    emoji: str | None = None
    plan: int | None = Field(default=None, ge=0, le=10_000_000_000)
    aliases: str | None = None
    monthly: bool | None = None


class SettingsIn(BaseModel):
    values: dict[str, str | int | float | None] = {}
    plans: dict[str, int] | None = None


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict:
    return {"ok": True}


@app.get("/api/dashboard")
def api_dashboard(who: Who = Depends(require_member)) -> dict:
    data = for_viewer(who, _call(dashboard))
    data["me"] = {"role": who.role, "expires_at": who.expires_at}
    return data


@app.get("/api/expenses")
def api_expenses(month: str | None = Query(default=None, pattern=MONTH_RE),
                 who: Who = Depends(require_member)) -> list[dict]:
    d = date.fromisoformat(f"{month}-01") if month else today()
    m0, m1 = fin_month_range(d)
    return for_viewer(who, _call(expense_rows, m0, m1))


@app.post("/api/expenses")
def api_add_expense(body: ExpenseIn, _: Who = Depends(require_owner)) -> dict:
    if body.spent_on and body.spent_on > today() + timedelta(days=1):
        raise HTTPException(400, "Дата в будущем")

    def run(conn):
        new_id = service.add_expense(conn, body.amount, body.category, body.method, body.note, body.spent_on)
        return service.get_expense(conn, new_id)
    return _call(run)


@app.patch("/api/expenses/{expense_id}")
def api_expense_category(expense_id: int, body: CategoryIn, _: Who = Depends(require_owner)) -> dict:
    _call(service.set_expense_category, expense_id, body.category)
    return _call(service.get_expense, expense_id)


@app.delete("/api/expenses/{expense_id}")
def api_delete_expense(expense_id: int, _: Who = Depends(require_owner)) -> dict:
    _call(service.delete_expense, expense_id)
    return {"ok": True}


@app.get("/api/flow")
def api_flow(month: str | None = Query(default=None, pattern=MONTH_RE),
             who: Who = Depends(require_member)) -> dict:
    d = date.fromisoformat(f"{month}-01") if month else today()
    return for_viewer(who, _call(month_flow, d))


@app.post("/api/incomes")
def api_add_income(body: IncomeIn, _: Who = Depends(require_owner)) -> dict:
    if body.received_on and body.received_on > today() + timedelta(days=1):
        raise HTTPException(400, "Дата в будущем")

    def run(conn):
        new_id = service.add_income(conn, body.amount, body.kind, body.received_on, body.note)
        return service.get_income(conn, new_id)
    return _call(run)


@app.post("/api/salary")
def api_salary(body: SalaryIn, _: Who = Depends(require_owner)) -> dict:
    if body.received_on and body.received_on > today() + timedelta(days=1):
        raise HTTPException(400, "Дата в будущем")

    def run(conn):
        new_id = service.record_salary(conn, body.payday, body.amount, body.received_on, body.note)
        return service.get_income(conn, new_id)
    return _call(run)


@app.delete("/api/incomes/{income_id}")
def api_delete_income(income_id: int, _: Who = Depends(require_owner)) -> dict:
    _call(service.delete_income, income_id)
    return {"ok": True}


@app.post("/api/obligations")
def api_add_obligation(body: ObligationIn, _: Who = Depends(require_owner)) -> dict:
    def run(conn):
        new_id = service.add_obligation(conn, body.due_on, body.title, body.amount, body.currency,
                                        body.goal, body.direction, body.note)
        return service.get_obligation(conn, new_id)
    return _call(run)


@app.delete("/api/obligations/{ob_id}")
def api_delete_obligation(ob_id: int, _: Who = Depends(require_owner)) -> dict:
    _call(service.delete_obligation, ob_id)
    return {"ok": True}


@app.post("/api/obligations/{ob_id}/done")
def api_obligation_done(ob_id: int, body: ObligationDoneIn, _: Who = Depends(require_owner)) -> dict:
    return _call(service.mark_obligation, ob_id, body.done_uzs, body.done_on)


@app.delete("/api/obligations/{ob_id}/done")
def api_obligation_undone(ob_id: int, _: Who = Depends(require_owner)) -> dict:
    return _call(service.unmark_obligation, ob_id)


@app.post("/api/goals/{goal}/move")
def api_goal_move(goal: str, body: GoalMoveIn, _: Who = Depends(require_owner)) -> dict:
    _call(service.goal_move, goal, body.amount, body.note)
    return {"ok": True}


@app.post("/api/goals")
def api_add_goal(body: GoalIn, _: Who = Depends(require_owner)) -> dict:
    return {"key": _call(service.add_goal, body.name, body.emoji, body.kind, body.target, body.deadline)}


@app.put("/api/goals/{key}")
def api_update_goal(key: str, body: GoalPatch, _: Who = Depends(require_owner)) -> dict:
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    if "deadline" in fields:
        try:
            fields["deadline"] = date.fromisoformat(fields["deadline"]) if fields["deadline"] else None
        except ValueError:
            raise HTTPException(400, "Неверная дата") from None
    _call(service.update_goal, key, **fields)
    return {"ok": True}


@app.delete("/api/goals/{key}")
def api_archive_goal(key: str, _: Who = Depends(require_owner)) -> dict:
    _call(service.archive_goal, key)
    return {"ok": True}


@app.post("/api/categories")
def api_add_category(body: CategoryNewIn, _: Who = Depends(require_owner)) -> dict:
    return {"key": _call(service.add_category, body.name, body.emoji, body.plan, body.aliases, body.monthly)}


@app.put("/api/categories/{key}")
def api_update_category(key: str, body: CategoryPatch, _: Who = Depends(require_owner)) -> dict:
    _call(service.update_category, key, **{k: getattr(body, k) for k in body.model_fields_set})
    return {"ok": True}


@app.delete("/api/categories/{key}")
def api_archive_category(key: str, _: Who = Depends(require_owner)) -> dict:
    _call(service.archive_category, key)
    return {"ok": True}


@app.put("/api/settings")
def api_settings(body: SettingsIn, _: Who = Depends(require_owner)) -> dict:
    _call(service.update_settings, body.values, body.plans)
    return {"ok": True}


@app.get("/api/export.csv")
def api_export(_: Who = Depends(require_owner)) -> Response:
    data = _call(service.export_csv)
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="expenses.csv"'})


# ---------------- доступ: зрители и приглашения (только владелец) ----------------

class NotesIn(BaseModel):
    show: bool


class InviteIn(BaseModel):
    days: int | None = Field(default=None, ge=1, le=access.MAX_DAYS)  # None — бессрочно


class ExpiryIn(BaseModel):
    """Новый срок зрителя: на N дней от сейчас, по дату включительно или (оба пусты) бессрочно."""
    days: int | None = Field(default=None, ge=1, le=access.MAX_DAYS)
    until: date | None = None


def _access_state(conn) -> dict:
    return {"members": access.list_members(conn), "invites": access.active_invites(conn),
            "show_notes": access.show_notes(conn)}


@app.get("/api/access")
def api_access(_: Who = Depends(require_owner)) -> dict:
    return _call(_access_state)


@app.post("/api/access/invites")
def api_create_invite(body: InviteIn | None = None, _: Who = Depends(require_owner)) -> dict:
    def run(conn):
        try:
            invite = access.create_invite(conn, body.days if body else None)
        except ValueError as exc:
            raise service.Invalid(str(exc)) from None
        if not invite["link"]:
            raise service.Invalid("Бот ещё не запущен — ссылку собрать не из чего")
        return invite
    return _call(run)


@app.delete("/api/access/invites/{code}")
def api_revoke_invite(code: str, _: Who = Depends(require_owner)) -> dict:
    def run(conn):
        if not access.revoke_invite(conn, code):
            raise service.NotFound()
        return _access_state(conn)
    return _call(run)


@app.delete("/api/access/members/{user_id}")
def api_remove_member(user_id: int, _: Who = Depends(require_owner)) -> dict:
    def run(conn):
        if access.remove_member(conn, user_id) is None:
            raise service.NotFound()
        return _access_state(conn)
    return _call(run)


@app.put("/api/access/members/{user_id}")
def api_member_expiry(user_id: int, body: ExpiryIn, _: Who = Depends(require_owner)) -> dict:
    if body.until and body.until < today():
        raise HTTPException(400, "Дата уже прошла")
    if body.days and body.until:
        raise HTTPException(400, "Укажи что-то одно: дни или дату")
    expires_at = (access.expires_through(body.until) if body.until
                  else access.expires_after(body.days) if body.days else None)

    def run(conn):
        if not access.set_member_expiry(conn, user_id, expires_at):
            raise service.NotFound()
        return _access_state(conn)
    return _call(run)


@app.put("/api/access/notes")
def api_access_notes(body: NotesIn, _: Who = Depends(require_owner)) -> dict:
    def run(conn):
        access.set_show_notes(conn, body.show)
        return _access_state(conn)
    return _call(run)
