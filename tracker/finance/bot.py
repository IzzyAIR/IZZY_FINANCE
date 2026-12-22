"""Telegram-бот: быстрый ввод трат, отчёты, платежи и напоминания."""
from __future__ import annotations

import asyncio
import logging
import secrets
from datetime import date, datetime, time, timedelta
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, CommandStart, Filter
from aiogram.types import (BotCommand, BufferedInputFile, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton, MenuButtonDefault, MenuButtonWebApp, Message,
                           ReplyKeyboardMarkup, TelegramObject, WebAppInfo)

from . import access, backup, service
from .config import TZ, settings
from .db import connect, get_owner_id, get_setting, set_owner_id, set_setting
from .parsing import aliases_from_rows, parse_amount, parse_expense
from .stats import (bank_duplicate, bank_queue, categories, day_total, fmt_date_ru, list_obligations, month_flow, month_period, month_summary,
                    nearest_payday, pay_period, salary_for, salary_record, today, usd_rate)

log = logging.getLogger(__name__)

BTN_TODAY, BTN_MONTH, BTN_PAY = "📅 Сегодня", "🗓 Месяц", "⏰ Платежи"
BTN_DASH = "📊 Дашборд"

# выбор категории для трат, где она не распозналась: token → (сумма, способ, дата, заметка)
_pending: dict[str, tuple[int, str, date, str]] = {}
# трата, похожая на операцию из банка: token → (сумма, категория, способ, дата, заметка, id операции)
_doubles: dict[str, tuple[int, str, str, date, str, int]] = {}


def fmt(n: float | int) -> str:
    return f"{int(round(n)):,}".replace(",", " ")


def short(n: float | int) -> str:
    n = int(n)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " млн"
    if abs(n) >= 1_000:
        return f"{round(n / 1_000):d} тыс"
    return str(n)


def signed_short(n: float | int) -> str:
    return ("−" if n < 0 else "+" if n > 0 else "") + short(abs(n))


class IsOwner(Filter):
    async def __call__(self, event: TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return bool(user and user.id == get_owner_id())


class IsMember(Filter):
    """Владелец или зритель."""
    async def __call__(self, event: TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return bool(user and access.role_of(user.id))


class IsViewer(Filter):
    async def __call__(self, event: TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return bool(user and access.role_of(user.id) == "viewer")


def hide_notes_for(user_id: int) -> bool:
    if access.role_of(user_id) == "owner":
        return False
    with connect() as conn:
        return not access.show_notes(conn)


def main_keyboard(viewer: bool = False) -> ReplyKeyboardMarkup:
    first_row = [KeyboardButton(text=BTN_TODAY), KeyboardButton(text=BTN_MONTH), KeyboardButton(text=BTN_PAY)]
    rows = [first_row]
    if settings.webapp_url:
        rows.append([KeyboardButton(text=BTN_DASH, web_app=WebAppInfo(url=settings.webapp_url))])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Режим просмотра" if viewer else "Например: 45к такси")


def category_keyboard(prefix: str) -> InlineKeyboardMarkup:
    with connect() as conn:
        cats = categories(conn)
    buttons = [InlineKeyboardButton(text=f"{c['emoji']} {c['name']}", callback_data=f"{prefix}:{c['key']}")
               for c in cats]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data=f"{prefix}:__cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def saved_keyboard(expense_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ Отменить", callback_data=f"del:{expense_id}"),
        InlineKeyboardButton(text="🔁 Категория", callback_data=f"chg:{expense_id}"),
    ]])


def saved_text(expense_id: int) -> str:
    with connect() as conn:
        e = service.get_expense(conn, expense_id)
        d = date.fromisoformat(e["spent_on"])
        month = month_summary(conn, d)
        day_sum, day_count = day_total(conn, d)
    cat = next(c for c in month["categories"] if c["key"] == e["category"])
    when = "сегодня" if d == today() else fmt_date_ru(d)
    lines = [f"✅ {e['emoji']} <b>{escape(e['category_name'])}</b> — {fmt(e['amount'])} сум ({when})"]
    if e["note"]:
        lines.append(f"<i>{escape(e['note'])}</i>")
    if cat["plan"]:
        pct = cat["spent"] * 100 // cat["plan"]
        warn = " ⚠️" if cat["spent"] > cat["plan"] else ""
        lines.append(f"За месяц по категории: {fmt(cat['spent'])} из {fmt(cat['plan'])} ({pct}%){warn}")
    lines.append(f"За {when}: {fmt(day_sum)} сум, записей: {day_count}")
    return "\n".join(lines)


def today_text(hide_notes: bool = False) -> str:
    d = today()
    with connect() as conn:
        rows = conn.execute(
            "SELECT e.amount, e.note, c.name, c.emoji FROM expenses e JOIN categories c ON c.key = e.category"
            " WHERE spent_on = ? ORDER BY e.id", (d.isoformat(),)).fetchall()
        flow = month_flow(conn, d, now=d)
    total = sum(r["amount"] for r in rows)
    lines = [f"📅 <b>{fmt_date_ru(d).capitalize()}</b> — {fmt(total)} сум"]
    lines += [f"{r['emoji']} {escape(r['name'])} — {fmt(r['amount'])}"
              + (f" · <i>{escape(r['note'])}</i>" if r["note"] and not hide_notes else "") for r in rows] or ["Пока ничего не записано."]
    lines.append("")
    lines += balance_brief(flow["balance"], month_period(flow, d))
    return "\n".join(lines)


INCOME_WORDS = (("зп", "salary"), ("зарплат", "salary"), ("аванс", "salary"), ("подработ", "side"),
                ("фриланс", "side"), ("заказ", "side"), ("подар", "gift"), ("возврат", "refund"),
                ("кешбэк", "refund"), ("кэшбек", "refund"), ("кешбек", "refund"), ("кэшбэк", "refund"))


def income_kind(words: list[str]) -> str:
    for w in words:
        for stem, kind in INCOME_WORDS:
            if w.startswith(stem):
                return kind
    return "other"


def salary_keyboard(payday: date, amount: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"✅ Пришла {fmt(amount)}", callback_data=f"sal:{payday.isoformat()}"),
    ]])


def income_saved_text(income_id: int) -> str:
    d = today()
    with connect() as conn:
        i = service.get_income(conn, income_id)
        flow = month_flow(conn, d, now=d)
    name = service.INCOME_KINDS.get(i["kind"], "Поступление")
    when = fmt_date_ru(date.fromisoformat(i["received_on"]))
    head = (f"💰 Зарплата за {fmt_date_ru(date.fromisoformat(i['payday']))}" if i["kind"] == "salary" and i["payday"]
            else f"➕ {name}")
    note = f"\n<i>{escape(i['note'])}</i>" if i["note"] else ""
    return f"✅ {head}: <b>+{fmt(i['amount'])}</b> сум ({when}){note}\n\n" + "\n".join(balance_brief(flow["balance"], month_period(flow, d)))


def month_text() -> str:
    d = today()
    with connect() as conn:
        m = month_summary(conn, d)
        b = month_flow(conn, d)["balance"]
    inc, exp, obl = b["income"], b["expenses"], b["obligations"]
    lines = [f"🗓 <b>{m['label']}</b> ({fmt_date_ru(date.fromisoformat(m['start']))} – "
             f"{fmt_date_ru(date.fromisoformat(m['end']))})",
             f"Останется к концу месяца: <b>{signed_short(b['expected'])}</b>"]
    if b["carry"]:
        lines.append(f"• остаток с прошлого месяца: {signed_short(b['carry'])}")
    lines += [f"• доходы: +{short(inc['total'])}" + (f" (пришло {short(inc['fact'])}, ждём {short(inc['rest'])})"
                                                    if inc["rest"] else ""),
             f"• траты по категориям: −{short(exp['total'])} (потрачено {short(exp['fact'])}, ещё {short(exp['rest'])})",
             f"• платежи по графику: −{short(obl['total'])}" + (f" (оплачено {short(obl['fact'])}, осталось "
                                                               f"{short(obl['rest'])})" if obl["rest"] else ""),
             f"Сейчас на руках: {signed_short(b['real'])}"]
    if m["forecast"]:
        lines.append(f"Прогноз трат на месяц: ~{short(m['forecast'])} из плана {short(m['plan'])}"
                     + (" ⚠️" if m["forecast"] > m["plan"] else ""))
    lines += ["", "<b>По категориям</b> — потрачено / план:"]
    for c in b["categories"]:
        pct = c["spent"] * 100 // c["plan"] if c["plan"] else 0
        mark = "🔴" if c["over"] else "✅" if c["plan"] and not c["rest"] else "🟡" if pct >= 90 else "🟢"
        tail = f"сверх на {short(c['over'])}" if c["over"] else (f"ещё {short(c['rest'])}" if c["rest"] else "готово")
        plan = short(c["plan"]) if c["plan"] else "без плана"
        lines.append(f"{mark} {c['emoji']} {escape(c['name'])}: {short(c['spent'])} / {plan} · {tail}")
    return "\n".join(lines)


def payments_view(limit: int = 8, buttons_on: bool = True) -> tuple[str, InlineKeyboardMarkup | None]:
    d = today()
    with connect() as conn:
        obs = [o for o in list_obligations(conn, d) if not o["done_on"]]
    obs = obs[:limit]
    if not obs:
        return "🎉 Все платежи по графику закрыты.", None
    lines = ["⏰ <b>Ближайшие платежи</b>"]
    buttons = []
    for o in obs:
        due = date.fromisoformat(o["due_on"])
        flag = "🔴 " if o["overdue"] else ("🟡 " if due <= d + timedelta(days=2) else "")
        amount = f"${fmt(o['amount'])} ≈ {fmt(o['uzs'])}" if o["currency"] == "USD" else fmt(o["uzs"])
        arrow = "⬇️ " if o["direction"] == "in" else ""
        lines.append(f"{flag}{arrow}{fmt_date_ru(due)} — {escape(o['title'])}: {amount} сум")
        label = "Получил" if o["direction"] == "in" else "Оплатил"
        buttons.append([InlineKeyboardButton(text=f"✅ {label}: {o['title'][:30]} ({fmt_date_ru(due)})",
                                             callback_data=f"ob:{o['id']}")])
    lines.append("\n<i>Сумма в долларах считается по курсу из настроек; точную можно поправить в дашборде.</i>")
    return "\n".join(lines), (InlineKeyboardMarkup(inline_keyboard=buttons) if buttons_on else None)


public = Router(name="public")
member = Router(name="member")  # только чтение: владелец и зрители
member.message.filter(IsMember())
owner = Router(name="owner")
owner.message.filter(IsOwner())
owner.callback_query.filter(IsOwner())

OWNER_HELP = (
    "Привет! Я записываю траты и слежу за платежами.\n\n"
    "Просто пиши сумму и на что:\n"
    "• <code>45к такси</code>\n"
    "• <code>родным 1 млн</code>\n"
    "• <code>кофе 25000 нал вчера</code>\n"
    "• <code>$112 claude</code>\n"
    "Несколько трат — каждую с новой строки в одном сообщении.\n\n"
    "Поступления — с плюсом: <code>+500к подработка</code>, <code>+200к подарок</code>.\n"
    "Пришла зарплата — <code>/zp</code> (по плану) или <code>/zp 20 000 000</code>.\n\n"
    "Траты по картам — пришли выгрузку CSV из Дзен-мани, разберу её вместе с тобой: /bank.\n\n"
    "Команды: /today, /month, /pay, /zp, /bank, /undo, /reserve 500000, /rate 12300, /export\n"
    "Копия базы — /backup (и сама каждое воскресенье в 20:00).\n"
    "Доступ на просмотр: /invite — ссылка-приглашение, /access — кто смотрит."
)
VIEWER_HELP = (
    "👀 У тебя доступ <b>на просмотр</b> к финансам владельца — {until}.\n\n"
    "Дашборд — кнопкой «Дашборд» внизу. Ещё: /today — траты за сегодня, /month — месяц, "
    "/pay — ближайшие платежи.\nМенять данные может только владелец."
)


def viewer_help(user_id: int) -> str:
    _, expires_at = access.status_of(user_id)
    return VIEWER_HELP.format(until=until_text(expires_at))


def until_text(expires_at: str | None) -> str:
    """'бессрочно' | 'по 7 декабря' | 'до 7 декабря, 18:05' | 'истёк 7 декабря'."""
    if not expires_at:
        return "бессрочно"
    dt = datetime.fromisoformat(expires_at)
    if access.is_expired(expires_at):
        return f"истёк {fmt_date_ru(dt.date())}"
    if dt.time() == time(0):
        return f"по {fmt_date_ru(dt.date() - timedelta(days=1))}"
    return f"до {fmt_date_ru(dt.date())}, {dt:%H:%M}"


def days_text(days: int | None) -> str:
    return dict(access.DURATIONS).get(days, f"{days} дн.") if days else "бессрочно"


def durations_keyboard(prefix: str, back: str | None = None) -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(text=label, callback_data=f"{prefix}:{days or 0}") for days, label in access.DURATIONS]
    rows = [buttons[:3], buttons[3:]]
    if back:
        rows.append([InlineKeyboardButton(text="← Назад", callback_data=back)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _display_name(user) -> str:
    return " ".join(x for x in (user.first_name, user.last_name) if x) or (user.username or str(user.id))


@public.message(CommandStart())
async def on_start(message: Message, command: CommandObject) -> None:
    args = (command.args or "").strip()
    if args.startswith(access.INVITE_PREFIX):
        await accept_invite(message, args[len(access.INVITE_PREFIX):])
        return
    role, expires_at = access.status_of(message.from_user.id)
    if role == "expired":
        await message.answer(f"⏳ Срок доступа на просмотр закончился ({until_text(expires_at)}). "
                             "Попроси владельца продлить или прислать новое приглашение.")
        return
    if role == "viewer":
        await set_menu_button(message.bot, message.chat.id)
        await message.answer(viewer_help(message.from_user.id), reply_markup=main_keyboard(viewer=True))
        return
    current = get_owner_id()
    if current is None:
        if settings.claim_code and args and secrets.compare_digest(args, settings.claim_code):
            set_owner_id(message.from_user.id)
            current = message.from_user.id
            log.info("Owner claimed: %s", current)
        else:
            await message.answer("Это личный бот. Доступ закрыт.")
            return
    if message.from_user.id != current:
        await message.answer("Это личный бот. Доступ закрыт.")
        return
    await set_menu_button(message.bot, message.chat.id)
    await message.answer(OWNER_HELP, reply_markup=main_keyboard())


async def accept_invite(message: Message, code: str) -> None:
    user = message.from_user
    with connect() as conn:
        result = access.accept_invite(conn, code, user.id, _display_name(user), user.username or "")
    if result == "owner":
        await message.answer("Это твоё приглашение — перешли ссылку тому, кому открываешь просмотр.")
        return
    if result == "invalid":
        await message.answer("Ссылка не работает: она одноразовая и живёт сутки. Попроси новую.")
        return
    await set_menu_button(message.bot, message.chat.id)
    await message.answer(viewer_help(user.id), reply_markup=main_keyboard(viewer=True))
    log.info("Viewer %s: %s", result, user.id)
    owner_id = get_owner_id()
    if owner_id:
        who = escape(_display_name(user)) + (f" (@{escape(user.username)})" if user.username else "")
        _, expires_at = access.status_of(user.id)
        verb = "снова видит" if result == "renewed" else "теперь видит"
        try:
            await message.bot.send_message(owner_id, f"👀 {who} {verb} твои финансы (только просмотр), "
                                                     f"{until_text(expires_at)}.\nИзменить срок или убрать — /access.")
        except Exception:
            log.exception("notify owner failed")


@member.message(Command("help"))
async def on_help(message: Message) -> None:
    if access.role_of(message.from_user.id) == "owner":
        await message.answer(OWNER_HELP, reply_markup=main_keyboard())
    else:
        await message.answer(viewer_help(message.from_user.id), reply_markup=main_keyboard(viewer=True))


@member.message(Command("today"))
@member.message(F.text == BTN_TODAY)
async def on_today(message: Message) -> None:
    await message.answer(today_text(hide_notes=hide_notes_for(message.from_user.id)))


@member.message(Command("month"))
@member.message(F.text == BTN_MONTH)
async def on_month(message: Message) -> None:
    await message.answer(month_text())


@member.message(Command("pay"))
@member.message(F.text == BTN_PAY)
async def on_pay(message: Message) -> None:
    text, kb = payments_view(buttons_on=access.role_of(message.from_user.id) == "owner")
    await message.answer(text, reply_markup=kb)


@member.message(IsViewer())
async def on_viewer_other(message: Message) -> None:
    await message.answer("👀 Режим просмотра: записывать и менять может только владелец. "
                         "Смотри «Дашборд», /today, /month или /pay.")


# ---------------- доступ на просмотр (владелец) ----------------

def access_view() -> tuple[str, InlineKeyboardMarkup | None]:
    with connect() as conn:
        members = access.list_members(conn)
        invites = access.active_invites(conn)
    if not members and not invites:
        return "Никто, кроме тебя, не видит финансы. Пригласить — /invite.", None
    lines = ["👀 <b>Доступ на просмотр</b>"]
    rows = []
    for m in members:
        uname = f" @{escape(m['username'])}" if m["username"] else ""
        mark = "⏳ " if m["expired"] else ""
        lines.append(f"• {mark}{escape(m['name'])}{uname} — {until_text(m['expires_at'])}")
        rows.append([InlineKeyboardButton(text=f"⏱ Срок: {m['name'][:22]}", callback_data=f"exm:{m['user_id']}"),
                     InlineKeyboardButton(text="✖️ Убрать", callback_data=f"rmv:{m['user_id']}")])
    if invites:
        lines.append(f"\nНеиспользованных ссылок: {len(invites)} (каждая живёт сутки).")
        rows.append([InlineKeyboardButton(text="Отозвать все ссылки", callback_data="rmi:all")])
    lines.append("\nЗрители видят дашборд и отчёты, но ничего не могут менять.")
    return "\n".join(lines), (InlineKeyboardMarkup(inline_keyboard=rows) if rows else None)


@owner.message(Command("invite"))
async def on_invite(message: Message) -> None:
    await message.answer("🔗 На сколько открыть просмотр?", reply_markup=durations_keyboard("inv"))


@owner.callback_query(F.data.startswith("inv:"))
async def on_invite_days(cb: CallbackQuery) -> None:
    days = int(cb.data.split(":")[1]) or None
    with connect() as conn:
        try:
            invite = access.create_invite(conn, days)
        except ValueError as exc:
            await cb.message.edit_text(escape(str(exc)) + " — /access.")
            await cb.answer()
            return
    if not invite["link"]:
        await cb.message.edit_text("Не знаю имени бота — перезапусти сервис и попробуй ещё раз.")
        await cb.answer()
        return
    await cb.message.edit_text(
        f"🔗 Приглашение на просмотр, срок — <b>{days_text(days)}</b> (отсчёт с момента, как человек откроет ссылку). "
        "Перешли его тому, кому доверяешь:\n\n"
        f"{invite['link']}\n\n"
        "Ссылка одноразовая и сама живёт сутки. Человек увидит дашборд и отчёты, но менять ничего не сможет. "
        "Список, сроки и отзыв доступа — /access.", disable_web_page_preview=True)
    await cb.answer()


@owner.callback_query(F.data.startswith("exm:"))
async def on_expiry_menu(cb: CallbackQuery) -> None:
    user_id = int(cb.data.split(":")[1])
    with connect() as conn:
        m = next((x for x in access.list_members(conn) if x["user_id"] == user_id), None)
    if m is None:
        await cb.answer("Уже убран", show_alert=True)
        return
    await cb.message.edit_text(f"⏱ <b>{escape(m['name'])}</b> — сейчас {until_text(m['expires_at'])}.\n"
                               "Новый срок, считая с этой минуты:",
                               reply_markup=durations_keyboard(f"exs:{user_id}", back="acc:back"))
    await cb.answer()


@owner.callback_query(F.data.startswith("exs:"))
async def on_expiry_set(cb: CallbackQuery) -> None:
    _, user_id, days = cb.data.split(":")
    days_n = int(days) or None
    with connect() as conn:
        ok = access.set_member_expiry(conn, int(user_id), access.expires_after(days_n))
    text, kb = access_view()
    await cb.message.edit_text((f"✅ Срок изменён: {days_text(days_n)}\n\n" if ok else "") + text, reply_markup=kb)
    await cb.answer("Готово" if ok else "Уже убран")


@owner.callback_query(F.data == "acc:back")
async def on_access_back(cb: CallbackQuery) -> None:
    text, kb = access_view()
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@owner.message(Command("access"))
async def on_access(message: Message) -> None:
    text, kb = access_view()
    await message.answer(text, reply_markup=kb)


@owner.callback_query(F.data.startswith("rmv:"))
async def on_remove_member(cb: CallbackQuery) -> None:
    user_id = int(cb.data.split(":")[1])
    with connect() as conn:
        removed = access.remove_member(conn, user_id)
    if removed:
        await reset_menu_button(cb.bot, user_id)
    text, kb = access_view()
    head = f"✖️ Доступ убран: {escape(removed['name'])}\n\n" if removed else ""
    await cb.message.edit_text(head + text, reply_markup=kb)
    await cb.answer("Готово")


@owner.callback_query(F.data == "rmi:all")
async def on_revoke_invites(cb: CallbackQuery) -> None:
    with connect() as conn:
        for inv in access.active_invites(conn):
            access.revoke_invite(conn, inv["code"])
    text, kb = access_view()
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer("Ссылки отозваны")


async def reset_menu_button(bot: Bot, chat_id: int) -> None:
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=MenuButtonDefault())
    except Exception:
        log.exception("reset menu button failed")


@owner.message(Command("undo"))
async def on_undo(message: Message) -> None:
    with connect() as conn:
        last = service.last_expense_id(conn)
        if last is None:
            await message.answer("Удалять нечего.")
            return
        e = service.get_expense(conn, last)
        service.delete_expense(conn, last)
    await message.answer(f"↩️ Удалил: {e['emoji']} {escape(e['category_name'])} — {fmt(e['amount'])} сум")


@owner.message(Command("reserve"))
async def on_reserve(message: Message, command: CommandObject) -> None:
    found = parse_amount(command.args or "")
    if not found:
        await message.answer("Напиши сумму: <code>/reserve 2 млн</code> (снять: <code>/reserve -500к</code>)")
        return
    value, currency, _ = found
    with connect() as conn:
        uzs = int(value * usd_rate(conn)) if currency == "USD" else int(value)
        if (command.args or "").strip().startswith("-"):
            uzs = -uzs
        if conn.execute("SELECT 1 FROM goals WHERE key = 'reserve' AND archived = 0").fetchone() is None:
            await message.answer("Цели «Резерв» нет или она убрана в архив — пополнять нечего.")
            return
        service.goal_move(conn, "reserve", uzs, "из бота")
        total = conn.execute("SELECT COALESCE(SUM(amount),0) FROM goal_moves WHERE goal='reserve'").fetchone()[0]
    verb = "Пополнил" if uzs > 0 else "Снял из"
    await message.answer(f"🛟 {verb} резерв: {fmt(abs(uzs))} сум. В резерве: <b>{fmt(total)}</b> сум")


@owner.message(Command("rate"))
async def on_rate(message: Message, command: CommandObject) -> None:
    found = parse_amount(command.args or "")
    with connect() as conn:
        if not found:
            await message.answer(f"Курс сейчас: {fmt(usd_rate(conn))} сум за $1. Поменять: <code>/rate 12150</code>")
            return
        set_setting(conn, "usd_rate", found[0])
    await message.answer(f"💱 Курс обновлён: {fmt(found[0])} сум за $1")


@owner.message(Command("export"))
async def on_export(message: Message) -> None:
    with connect() as conn:
        data = service.export_csv(conn)
    await message.answer_document(BufferedInputFile(data, filename=f"expenses_{today().isoformat()}.csv"),
                                  caption="Все траты (открывается в Excel)")


async def send_backup(bot: Bot, chat_id: int, weekly: bool = False) -> None:
    data, name, counts = await asyncio.to_thread(backup.snapshot)
    await bot.send_document(chat_id, BufferedInputFile(data, filename=name), caption=backup.caption(counts, weekly),
                            disable_notification=weekly)


@owner.message(Command("backup"))
async def on_backup(message: Message) -> None:
    await send_backup(message.bot, message.chat.id)


@owner.message(Command("zp"))
async def on_salary(message: Message, command: CommandObject) -> None:
    d = today()
    payday = nearest_payday(d)
    found = parse_amount(command.args or "")
    with connect() as conn:
        amount = int(found[0]) if found else salary_for(conn, payday)
        income_id = service.record_salary(conn, payday, amount, d)
    await message.answer(income_saved_text(income_id), reply_markup=income_keyboard(income_id))


def income_keyboard(income_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ Отменить", callback_data=f"dinc:{income_id}")]])


@owner.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message) -> None:
    lines = [line for line in message.text.splitlines() if line.strip()]
    for line in lines[:20]:
        if line.lstrip().startswith("+"):
            await handle_income_line(message, line.lstrip()[1:])
        else:
            await handle_expense_line(message, line)


async def handle_income_line(message: Message, text: str) -> None:
    with connect() as conn:
        rate = usd_rate(conn)
    p = parse_expense(text, {})
    amount = p.amount_uzs(rate)
    if not amount:
        await message.answer(f"Не нашёл сумму в «+{escape(text[:60])}» 🤔 Пример: <code>+500к подработка</code>")
        return
    received_on = today() - timedelta(days=p.days_ago)
    kind = income_kind(p.words)
    note = " ".join(p.words)
    with connect() as conn:
        income_id = service.add_income(conn, amount, kind, received_on, note)
    await message.answer(income_saved_text(income_id), reply_markup=income_keyboard(income_id))


@owner.callback_query(F.data.startswith("sal:"))
async def on_salary_button(cb: CallbackQuery) -> None:
    payday = date.fromisoformat(cb.data.split(":", 1)[1])
    with connect() as conn:
        income_id = service.record_salary(conn, payday, salary_for(conn, payday), today())
    await cb.message.answer(income_saved_text(income_id), reply_markup=income_keyboard(income_id))
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.answer("Отмечено")


@owner.callback_query(F.data.startswith("dinc:"))
async def on_delete_income(cb: CallbackQuery) -> None:
    income_id = int(cb.data.split(":")[1])
    try:
        with connect() as conn:
            i = service.get_income(conn, income_id)
            service.delete_income(conn, income_id)
        await cb.message.edit_text(f"↩️ Отменено поступление: {fmt(i['amount'])} сум")
    except service.NotFound:
        await cb.message.edit_text("Это поступление уже удалено.")
    await cb.answer()


async def handle_expense_line(message: Message, text: str) -> None:
    with connect() as conn:
        aliases = aliases_from_rows(conn.execute("SELECT key, aliases FROM categories WHERE archived = 0").fetchall())
        rate = usd_rate(conn)
    p = parse_expense(text, aliases)
    amount = p.amount_uzs(rate)
    if not amount:
        await message.answer(f"Не нашёл сумму в «{escape(text[:60])}» 🤔 Пример: <code>45к такси</code>")
        return
    spent_on = today() - timedelta(days=p.days_ago)
    note = p.note if p.category else " ".join(p.words)
    if p.currency == "USD":
        note = (f"${fmt(p.amount)} " + note).strip()
    if not p.category:
        token = secrets.token_hex(4)
        _pending[token] = (amount, p.method, spent_on, note)
        await message.answer(f"{fmt(amount)} сум — какая категория?", reply_markup=category_keyboard(f"pc:{token}"))
        return
    text, kb = save_expense(amount, p.category, p.method, spent_on, note)
    await message.answer(text, reply_markup=kb)


def save_expense(amount: int, category: str, method: str, spent_on: date, note: str) -> tuple[str, InlineKeyboardMarkup]:
    """Записать трату. Похожая операция уже пришла из банка — сначала спросить, чтобы не посчитать её дважды."""
    with connect() as conn:
        op = bank_duplicate(conn, amount, spent_on) if method != "cash" else None
        if op is None:
            new_id = service.add_expense(conn, amount, category, method, note, spent_on)
    if op is None:
        return saved_text(new_id), saved_keyboard(new_id)
    token = secrets.token_hex(4)
    _doubles[token] = (amount, category, method, spent_on, note, op["id"])
    state = "ждёт разбора" if op["status"] == "new" else "уже записана"
    return (f"🤔 Похоже, эта трата уже пришла из банка ({state}):\n{fmt_date_ru(date.fromisoformat(op['op_date']))} · "
            f"{fmt(op['amount'])} сум · {escape(op['payee'])}\n\nТы написал: {fmt(amount)} сум. Это она?",
            InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Да, это она", callback_data=f"dbl:{token}:y"),
                InlineKeyboardButton(text="➕ Нет, другая", callback_data=f"dbl:{token}:n")]]))


@owner.callback_query(F.data.startswith("dbl:"))
async def on_double(cb: CallbackQuery) -> None:
    _, token, answer = cb.data.split(":")
    item = _doubles.pop(token, None)
    if item is None:  # повторное нажатие или перезапуск: текст не меняем — там может быть подтверждение записи
        await cb.answer("Кнопка уже не действует. Если трата не записана, отправь её ещё раз", show_alert=True)
        return
    amount, category, method, spent_on, note, op_id = item
    expense_id = None
    try:
        with connect() as conn:
            if answer == "n":
                expense_id = service.add_expense(conn, amount, category, method, note, spent_on)
            else:
                op = conn.execute("SELECT status FROM bank_ops WHERE id = ?", (op_id,)).fetchone()
                if op is None or op["status"] in ("own", "ignored"):  # за это время её убрали из учёта
                    raise service.NotFound
                if op["status"] == "new":  # операция ждала разбора — твоя запись её и разобрала
                    expense_id = service.bank_to_expense(conn, op_id, category, note or None)
    except (service.Invalid, service.NotFound):
        await cb.message.edit_text("Операция из банка изменилась — отправь трату ещё раз.")
        await cb.answer()
        return
    if expense_id is None:
        await cb.message.edit_text("👌 Второй раз не записываю: трата из банка уже учтена.")
    else:
        await cb.message.edit_text(saved_text(expense_id), reply_markup=saved_keyboard(expense_id))
    await cb.answer("Готово")


@owner.callback_query(F.data.startswith("pc:"))
async def on_pick_category(cb: CallbackQuery) -> None:
    _, token, key = cb.data.split(":", 2)
    pending = _pending.pop(token, None)
    if key == "__cancel" or pending is None:
        await cb.message.edit_text("Не записано." if key == "__cancel" else "Устарело — отправь трату ещё раз.")
        await cb.answer()
        return
    amount, method, spent_on, note = pending
    text, kb = save_expense(amount, key, method, spent_on, note)
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@owner.callback_query(F.data.startswith("del:"))
async def on_delete(cb: CallbackQuery) -> None:
    expense_id = int(cb.data.split(":")[1])
    try:
        with connect() as conn:
            e = service.get_expense(conn, expense_id)
            service.delete_expense(conn, expense_id)
        await cb.message.edit_text(f"↩️ Отменено: {e['emoji']} {escape(e['category_name'])} — {fmt(e['amount'])} сум")
    except service.NotFound:
        await cb.message.edit_text("Эта запись уже удалена.")
    await cb.answer()


@owner.callback_query(F.data.startswith("chg:"))
async def on_change(cb: CallbackQuery) -> None:
    expense_id = int(cb.data.split(":")[1])
    await cb.message.edit_reply_markup(reply_markup=category_keyboard(f"set:{expense_id}"))
    await cb.answer("Выбери категорию")


@owner.callback_query(F.data.startswith("set:"))
async def on_set_category(cb: CallbackQuery) -> None:
    _, expense_id, key = cb.data.split(":", 2)
    expense_id = int(expense_id)
    try:
        if key != "__cancel":
            with connect() as conn:
                service.set_expense_category(conn, expense_id, key)
        await cb.message.edit_text(saved_text(expense_id), reply_markup=saved_keyboard(expense_id))
    except service.NotFound:
        await cb.message.edit_text("Эта запись уже удалена.")
    await cb.answer()


@owner.callback_query(F.data.startswith("ob:"))
async def on_obligation_done(cb: CallbackQuery) -> None:
    ob_id = int(cb.data.split(":")[1])
    try:
        with connect() as conn:
            ob = service.get_obligation(conn, ob_id)
            if ob["done_on"]:  # старая кнопка не должна переписать дату и сумму
                await cb.answer("Уже отмечен", show_alert=True)
                return
            ob = service.mark_obligation(conn, ob_id)
    except service.NotFound:
        await cb.answer("Платёж не найден", show_alert=True)
        return
    text, kb = payments_view()
    await cb.message.edit_text(f"✅ Отмечено: {escape(ob['title'])} — {fmt(ob['done_uzs'])} сум\n\n{text}",
                               reply_markup=kb)
    await cb.answer("Готово")


# ---------------- напоминания ----------------

def balance_brief(b: dict, p: dict | None = None) -> list[str]:
    """Короткий остаток месяца (бот: утро, /today, поступление): итог и из чего он складывается.
    p — month_period: из него только дата конца месяца и сколько дней осталось."""
    inc, exp, obl = b["income"], b["expenses"], b["obligations"]
    parts = [f"на руках {signed_short(b['real'])}"]
    if inc["rest"]:
        parts.append(f"ждём +{short(inc['rest'])}")
    if exp["rest"]:
        parts.append(f"траты по плану −{short(exp['rest'])}")
    if obl["rest"]:
        parts.append(f"платежи −{short(obl['rest'])}")
    when = f" ({fmt_date_ru(date.fromisoformat(p['end']))}, {p['days_left']} дн.)" if p else ""
    lines = [f"📊 Останется к концу месяца{when}: <b>{signed_short(b['expected'])}</b>", f"<i>{' · '.join(parts)}</i>"]
    over = [c for c in b["categories"] if c["over"]]
    if over:
        lines.append("🔴 Сверх плана: " + ", ".join(f"{c['emoji']} {escape(c['name'])} +{short(c['over'])}"
                                                    for c in over))
    return lines


def morning_text(d: date) -> tuple[str, InlineKeyboardMarkup | None]:
    with connect() as conn:
        obs = [o for o in list_obligations(conn, d) if not o["done_on"]]
        flow = month_flow(conn, d, now=d)
        start, _ = pay_period(d)  # последняя выплата (15-е или последний день месяца) не позже сегодня
        received = salary_record(conn, start) is not None
        expected = salary_for(conn, start)
        to_sort = len(bank_queue(conn))
    balance, period = flow["balance"], month_period(flow, d)
    soon = [o for o in obs if o["overdue"] or date.fromisoformat(o["due_on"]) <= d + timedelta(days=1)]
    payday = start == d
    # выплата ещё не отмечена: в день выплаты и ещё 2 дня спрашиваем, пришла ли
    ask_salary = not received and (d - start).days <= 2
    lines = [] if payday or ask_salary or soon else ["☀️ <b>Доброе утро</b>", ""]
    kb = salary_keyboard(start, expected) if ask_salary else None
    if payday:
        lines += [f"💰 <b>Сегодня зарплата: {fmt(expected)} сум</b>",
                  "Сначала обязательное и фонд — на отдельную карту, тратить то, что осталось."]
    if ask_salary:
        lines.append(("Как придёт — нажми кнопку ниже" if payday else
                      f"💰 Зарплата за {fmt_date_ru(start)} ещё не отмечена — пришла? Жми кнопку")
                     + ". Другая сумма — <code>/zp 20 000 000</code>.")
    if lines:
        lines.append("")
    if soon:
        lines.append("⏰ <b>Платежи</b>")
        for o in soon:
            due = date.fromisoformat(o["due_on"])
            when = "просрочен" if o["overdue"] else ("сегодня" if due == d else "завтра")
            arrow = "⬇️ " if o["direction"] == "in" else ""
            lines.append(f"• {arrow}{escape(o['title'])} — {fmt(o['uzs'])} сум ({when})")
        lines.append("")
    lines += balance_brief(balance, period)
    if to_sort:
        lines.append(f"\n🏦 Из банка не разобрано: {to_sort} — /bank")
    return "\n".join(lines), kb


def evening_text(d: date) -> str:
    with connect() as conn:
        total, count = day_total(conn, d)
    if count == 0:
        return ("🌙 Сегодня не записано ни одной траты. Такси, еда, кофе, переводы семье — "
                "можно одним сообщением, каждую трату с новой строки:\n<code>такси 90к\nкофе 30к\nсиги 25к</code>")
    return f"🌙 Сегодня: {count} записей на {fmt(total)} сум. Всё внесено? Если что-то забыл — допиши сейчас."


async def reminders(bot: Bot) -> None:
    while True:
        try:
            now = datetime.now(TZ)
            owner_id = get_owner_id()
            if owner_id:
                d = now.date()
                with connect() as conn:
                    sent_morning = get_setting(conn, "sent_morning")
                    sent_evening = get_setting(conn, "sent_evening")
                if time(9, 0) <= now.time() < time(12, 0) and sent_morning != d.isoformat():
                    text, kb = morning_text(d)
                    await bot.send_message(owner_id, text, reply_markup=kb)
                    with connect() as conn:
                        set_setting(conn, "sent_morning", d.isoformat())
                # раз в неделю, в воскресенье вечером — копия базы владельцу (вне сервера)
                with connect() as conn:
                    sent_backup = get_setting(conn, "sent_backup")
                if d.weekday() == 6 and now.time() >= time(20, 0) and sent_backup != d.isoformat():
                    with connect() as conn:  # отмечаем до отправки: при сбое не повторяем каждые 30 секунд
                        set_setting(conn, "sent_backup", d.isoformat())
                    await send_backup(bot, owner_id, weekly=True)
                if now.time() >= time(21, 30) and sent_evening != d.isoformat():
                    await bot.send_message(owner_id, evening_text(d))
                    with connect() as conn:
                        set_setting(conn, "sent_evening", d.isoformat())
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("reminder failed")
        await asyncio.sleep(30)


async def setup_bot(bot: Bot) -> None:
    await bot.set_my_commands([
        BotCommand(command="today", description="Траты за сегодня"),
        BotCommand(command="month", description="Месяц: план и факт"),
        BotCommand(command="pay", description="Ближайшие платежи"),
        BotCommand(command="bank", description="Операции из банка: разобрать"),
        BotCommand(command="undo", description="Удалить последнюю трату"),
        BotCommand(command="reserve", description="Пополнить резерв: /reserve 1 млн"),
        BotCommand(command="zp", description="Зарплата пришла: /zp или /zp 20 000 000"),
        BotCommand(command="rate", description="Курс доллара: /rate 12300"),
        BotCommand(command="export", description="Выгрузить траты в CSV"),
        BotCommand(command="backup", description="Прислать копию базы"),
        BotCommand(command="invite", description="Пригласить на просмотр"),
        BotCommand(command="access", description="Кто видит финансы"),
        BotCommand(command="help", description="Как пользоваться"),
    ])
    try:
        me = await bot.get_me()
        with connect() as conn:
            set_setting(conn, "bot_username", me.username)
    except Exception:
        log.exception("get_me failed")
    await set_menu_button(bot, None)
    owner_id = get_owner_id()
    if owner_id:
        await set_menu_button(bot, owner_id)
    with connect() as conn:
        viewers = access.member_ids(conn)
    for viewer_id in viewers:
        await set_menu_button(bot, viewer_id)


async def set_menu_button(bot: Bot, chat_id: int | None) -> None:
    """Кнопка «Дашборд» слева от поля ввода: по умолчанию и отдельно для чата владельца."""
    if not settings.webapp_url:
        return
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=MenuButtonWebApp(
            text="Дашборд", web_app=WebAppInfo(url=settings.webapp_url)))
    except Exception:
        log.exception("set_chat_menu_button failed")


def build() -> tuple[Bot, Dispatcher]:
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    from . import bot_bank  # здесь, а не сверху: bot_bank сам берёт из этого модуля IsOwner и fmt
    dp = Dispatcher()
    # bank — раньше owner: ответ «Разделить» — обычный текст, иначе он записался бы новой тратой
    dp.include_routers(public, member, bot_bank.router, owner)
    return bot, dp
