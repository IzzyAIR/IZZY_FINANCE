"""Бот: загрузка выгрузки CSV Дзен-мани и разбор операций банка (только владелец).

Состояние разбора — в базе и в данных кнопок, поэтому перезапуск бота его не теряет. Правила — docs/logic.md,
раздел «Импорт из банка».
"""
from __future__ import annotations

import logging
import re
from datetime import date
from html import escape
from io import BytesIO

from aiogram import F, Router
from aiogram.filters import Command, Filter
from aiogram.types import CallbackQuery, ForceReply, InlineKeyboardButton, InlineKeyboardMarkup, Message

from . import service
from .bankimport import FormatError, is_transfer, payee_key, rule_matches, same_amount
from .bot import IsOwner, fmt
from .db import connect
from .parsing import aliases_from_rows, parse_expense
from .stats import (bank_candidates, bank_hidden, bank_import, bank_linked, bank_op, bank_partial, bank_queue,
                    bank_rules, bank_unpaid, categories, fmt_date_ru, nearest_payday, salary_record, tracked_from, usd_rate)

log = logging.getLogger(__name__)

router = Router(name="bank")
router.message.filter(IsOwner())
router.callback_query.filter(IsOwner())

MAX_FILE = 5 * 1024 * 1024
MAX_RULES = 40
PAGE = 8                                  # операций на странице «Не учтены» и «Связаны»
# вид в кнопке → (подпись, вид поступления, комментарий; None — получатель из банка)
INCOMES = {
    "salary": ("💰 Зарплата", "salary", None), "bonus": ("🎉 Премия", "other", "премия"),
    "side": ("🛠 Подработка", "side", None), "gift": ("🎁 Подарок", "gift", None),
    "debt": ("🤝 В долг", "other", "взял в долг"), "refund": ("↩️ Возврат", "refund", None),
    "other": ("📥 Другое", "other", None),
}
TARGETS = {"e": "expense", "o": "obligation", "i": "income"}
LETTERS = {v: k for k, v in TARGETS.items()}
RULE_ACTIONS = {"own": "свой перевод", "ignore": "пропускать", "salary": "зарплата"}
_SPLIT_RE = re.compile(r"^✂️ Операция №(\d+)")
_PAYMENT_RE = re.compile(r"^#(\d+)$")


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r])


def _pairs(buttons: list[InlineKeyboardButton]) -> list[list[InlineKeyboardButton]]:
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]


def _day(iso: str) -> str:
    return fmt_date_ru(date.fromisoformat(iso))


def _op_line(op: dict) -> str:
    sign = "−" if op["direction"] == "out" else "+"
    return f"{_day(op['op_date'])} · <b>{sign}{fmt(op['amount'])}</b> сум\n{escape(op['payee'] or 'без получателя')}"


# ---------------- тексты и клавиатуры ----------------

def summary_view(s: dict) -> tuple[str, InlineKeyboardMarkup | None]:
    """Итог загрузки."""
    if not s["rows"]:
        return "В выгрузке нет операций в сумах.", None
    lines = [f"🏦 <b>Выгрузка загружена</b> ({_day(s['period'][0])} – {_day(s['period'][1])})",
             f"Новых операций: {s['added']}" + (f", уже были загружены: {s['known']}" if s["known"] else "")]
    if s["added"]:
        lines += [f"• уже записаны в боте: {s['linked']}", f"• разложены сами: {s['by_rules']}",
                  f"• переводы между своими картами: {s['own']}", f"• возвраты и пропущенные: {s['ignored']}",
                  f"• нужно разобрать: <b>{s['queue']}</b>"]
    if s["early"]:
        lines.append(f"⚠️ Раньше начала учёта: {s['early']}. Сами они не записываются: остаток на начало учёта, скорее "
                     "всего, их уже включает.")
    if s["skipped"]:
        lines.append(f"Не загружены строки: {len(s['skipped'])} — " + escape("; ".join(s["skipped"][:3])))
    lines += ["", "Последняя операция по картам:"]
    lines += [f"• {escape(acc)} — {_day(d)}" for acc, d in sorted(s["accounts"].items())]
    rows = []
    if s["queue"]:
        rows.append([_btn(f"🗂 Разобрать ({s['queue']})", "bk:open")])
    if s["added"]:
        rows.append([_btn("↩️ Отменить загрузку", f"bu:{s['import_id']}")])
    return "\n".join(lines), _kb(*rows) if rows else None


def bank_view() -> tuple[str, InlineKeyboardMarkup | None]:
    """/bank: сколько ждёт разбора, правила."""
    with connect() as conn:
        queue, rules, hidden = len(bank_queue(conn)), len(bank_rules(conn)), len(bank_hidden(conn))
        partial, linked = bank_partial(conn), len(bank_linked(conn))
    text = (f"🏦 <b>Операции из банка</b>\nНужно разобрать: <b>{queue}</b>\n\n"
            "Пришли сюда выгрузку CSV из Дзен-мани — загружу только новые операции.")
    if partial:
        text += "\n\n⚠️ Записаны не полностью — часть записей удалена:"
    rows = [[_btn(f"🗂 Разобрать ({queue})", "bk:open")] if queue else []]
    rows += [[_btn(f"⚠️ {_day(o['op_date'])} · {fmt(o['linked'])} из {fmt(o['amount'])}", f"bv:{o['id']}")]
             for o in partial[:10]]
    rows += [[_btn(f"🔗 Связаны с записями ({linked})", "bt:0")] if linked else [],
             [_btn(f"📒 Правила ({rules})", "bk:rules")] if rules else [],
             [_btn(f"🙈 Не учтены ({hidden})", "bh:0")] if hidden else []]
    return text, _kb(*rows) if any(rows) else None


def hidden_view(offset: int) -> tuple[str, InlineKeyboardMarkup]:
    """Свои переводы, возвраты и пропущенные: проверить и вернуть в очередь."""
    with connect() as conn:
        ops = bank_hidden(conn)
    offset = max(0, min(offset, (len(ops) - 1) // PAGE * PAGE))
    page = ops[offset:offset + PAGE]
    lines = [f"🙈 <b>Не учтены в тратах и поступлениях</b> ({len(ops)})"]
    lines += [f"{'🔁' if o['status'] == 'own' else '🚫'} {_op_line(o)}" for o in page]
    lines.append("🔁 — свой перевод, 🚫 — возврат или пропущена. Нажми операцию, чтобы разобрать её заново.")
    nav = ([_btn("← Новее", f"bh:{offset - PAGE}")] if offset else []) + (
        [_btn("Старше →", f"bh:{offset + PAGE}")] if offset + PAGE < len(ops) else [])
    return "\n\n".join(lines), _kb(
        *[[_btn(f"↩️ {_day(o['op_date'])} · {'−' if o['direction'] == 'out' else '+'}{fmt(o['amount'])}", f"bz:{o['id']}")]
          for o in page], nav, [_btn("← Назад", "bk:home")])


def linked_view(offset: int) -> tuple[str, InlineKeyboardMarkup]:
    """Операции, связанные с прежними записями: проверить и снять ошибочную связь."""
    with connect() as conn:
        ops = bank_linked(conn)
    offset = max(0, min(offset, (len(ops) - 1) // PAGE * PAGE))
    page = ops[offset:offset + PAGE]
    lines = [f"🔗 <b>Связаны с твоими записями</b> ({len(ops)})"]
    for o in page:
        recs = []
        for r in o["records"]:
            title = r["title"] or service.INCOME_KINDS.get(r["kind"] or "", "Запись")
            note = f" · {r['note'][:40]}" if r["note"] else ""
            recs.append(f"→ {_day(r['date'])} · {fmt(r['amount'])} · {escape(title[:40] + note)}")
        lines.append("\n".join([_op_line(o), *recs]))
    lines.append("Если связь неверная, нажми операцию: она вернётся в очередь, а твоя запись останется.")
    nav = ([_btn("← Новее", f"bt:{offset - PAGE}")] if offset else []) + (
        [_btn("Старше →", f"bt:{offset + PAGE}")] if offset + PAGE < len(ops) else [])
    return "\n\n".join(lines), _kb(
        *[[_btn(f"↩️ Вернуть: {_day(o['op_date'])} · {'−' if o['direction'] == 'out' else '+'}{fmt(o['amount'])}",
                f"btz:{o['id']}:{offset}")] for o in page], nav, [_btn("← Назад", "bk:home")])


def rules_view() -> tuple[str, InlineKeyboardMarkup]:
    with connect() as conn:
        rules = sorted(bank_rules(conn), key=lambda r: r["pattern"])
        names = {c["key"]: f"{c['emoji']} {c['name']}" for c in categories(conn, with_archived=True)}
    lines = ["📒 <b>Правила по получателю</b>"]
    for r in rules[:MAX_RULES]:
        what = (names.get(r["category"], "?") if r["action"] == "category" else
                service.INCOME_KINDS.get(r["income_kind"], "?") if r["action"] == "income" else RULE_ACTIONS[r["action"]])
        lines.append(f"• {'−' if r['direction'] == 'out' else '+'} {escape(r['pattern'][:40])} → {escape(what)}")
    if len(rules) > MAX_RULES:
        lines.append(f"…и ещё {len(rules) - MAX_RULES}")
    lines.append("\nУдаление правила не меняет уже записанное." if rules else "\nПравил нет.")
    return "\n".join(lines), _kb(*[[_btn(f"✖️ {r['pattern'][:40]}", f"brd:{r['id']}")] for r in rules[:MAX_RULES]],
                                 [_btn("← Назад", "bk:home")])


def card_view(op: dict, left: int) -> tuple[str, InlineKeyboardMarkup]:
    """Карточка операции: что это и кнопки разбора."""
    i = op["id"]
    lines = [f"🏦 Разобрать: {left}", "", _op_line(op), f"<i>{escape(op['account'])}</i>"]
    with connect() as conn:
        start = tracked_from(conn)
    if op["op_date"] < start:
        lines.append("\n⚠️ Операция раньше начала учёта: остаток на начало учёта, скорее всего, её уже включает.")
    if op["direction"] == "out":
        with connect() as conn:
            cats = categories(conn)
        rows = _pairs([_btn(f"{c['emoji']} {c['name']}", f"bc:{i}:{c['key']}") for c in cats])
        rows += [[_btn("✂️ Разделить", f"bs:{i}"), _btn("📌 Платёж", f"bp:{i}")]]
    else:
        payday = nearest_payday(date.fromisoformat(op["op_date"]))
        with connect() as conn:
            rec = salary_record(conn, payday)
        if rec:
            lines.append(f"\nЗарплата за {_day(payday.isoformat())} уже отмечена: {fmt(rec['amount'])}. "
                         "«Зарплата» заменит сумму на банковскую.")
        rows = _pairs([_btn(label, f"bi:{i}:{key}") for key, (label, _, _) in INCOMES.items()])
    rows += [[_btn("🔗 Уже записано", f"bl:{i}:"), _btn("🔁 Свой перевод", f"bx:{i}:own")],
             [_btn("🚫 Не учитывать", f"bx:{i}:ign"), _btn("⏭ Позже", f"bn:{i}")]]
    return "\n".join(lines), _kb(*rows)


def next_card(after: dict | None = None) -> tuple[str, InlineKeyboardMarkup | None]:
    """Следующая карточка очереди после операции after (по дате)."""
    with connect() as conn:
        queue = bank_queue(conn)
    if not queue:
        return "🎉 Все операции из банка разобраны.", None
    rest = [o for o in queue if after is None or (o["op_date"], o["id"]) > (after["op_date"], after["id"])]
    if not rest:
        return f"Это был конец списка. Отложено: {len(queue)}.", _kb([_btn("🗂 С начала", "bk:open")])
    return card_view(rest[0], len(queue))


def link_view(op: dict, chosen: list[tuple[str, int]]) -> tuple[str, InlineKeyboardMarkup]:
    """«Уже записано»: записи рядом по дате; можно выбрать несколько."""
    with connect() as conn:
        found = bank_candidates(conn, op)
    chosen = [c for c in chosen if any((f["target"], f["id"]) == c for f in found)]
    total = sum(f["amount"] for f in found if (f["target"], f["id"]) in chosen)
    lines = [_op_line(op), "", "Какая это запись? Можно выбрать несколько — например, если один перевод записан частями."
             if found else "Рядом по дате (±7 дней) подходящих записей нет."]
    if chosen:
        lines.append(f"Выбрано: {fmt(total)} из {fmt(op['amount'])}")
    rows = []
    for f in found:
        key = (f["target"], f["id"])
        title = f["title"] or service.INCOME_KINDS.get(f["kind"] or "", "Запись")
        picked = [c for c in chosen if c != key] if key in chosen else [*chosen, key]
        data = f"bl:{op['id']}:" + _pack(picked)
        if len(data) <= 64:  # предел Telegram на данные кнопки
            rows.append([_btn(f"{'☑️' if key in chosen else '▫️'} {_day(f['date'])} · {fmt(f['amount'])} · {title[:24]}",
                              data)])
    enough = same_amount(op["amount"], total) or len(chosen) == 1 and op["amount"] < total
    if chosen and enough:
        rows.append([_btn("✅ Связать", f"bk{op['id']}:" + _pack(chosen))])
    rows.append([_btn("← Назад", f"bo:{op['id']}")])
    return "\n".join(lines), _kb(*rows)


def _pack(items: list[tuple[str, int]]) -> str:
    return ",".join(f"{LETTERS[t]}{i}" for t, i in items)


def _unpack(value: str) -> list[tuple[str, int]]:
    return [(TARGETS[x[0]], int(x[1:])) for x in value.split(",") if x]


def unpaid_view(op: dict) -> tuple[str, InlineKeyboardMarkup]:
    with connect() as conn:
        obs = bank_unpaid(conn, op)
    rows = [[_btn(f"{_day(o['due_on'])} · {fmt(o['uzs'])} · {o['title'][:28]}", f"bpo:{op['id']}:{o['id']}")] for o in obs]
    text = _op_line(op) + "\n\n" + ("Какой платёж оплачен? Запишу сумму из банка." if obs else "Неоплаченных платежей нет.")
    return text, _kb(*rows, [_btn("← Назад", f"bo:{op['id']}")])


def split_text(op: dict) -> str:
    """Номер операции в первой строке — по нему ответ находит операцию."""
    with connect() as conn:
        obs = bank_unpaid(conn, op, part=True)
    lines = [f"✂️ Операция №{op['id']}", _op_line(op), "",
             "Ответь на это сообщение: каждая часть — с новой строки, как обычная трата. Например:",
             "<code>300к продукты</code>", "<code>150к такси</code>"]
    if obs:
        lines += ["", "Платёж по графику — его номер отдельной строкой:"]
        lines += [f"<code>#{o['id']}</code> {escape(o['title'])} — {fmt(o['uzs'])}" for o in obs]
    lines += ["", "Комиссию банка добавлю к первой части."]
    return "\n".join(lines)


def split_apply(op_id: int, text: str) -> str:
    """Разделить операцию по строкам ответа. service.Invalid — с пояснением, ничего не записано."""
    parts, payments = [], []
    with connect() as conn:
        aliases = aliases_from_rows(conn.execute("SELECT key, aliases FROM categories WHERE archived = 0").fetchall())
        rate = usd_rate(conn)
        for line in (x.strip() for x in text.splitlines() if x.strip()):
            if m := _PAYMENT_RE.match(line):
                payments.append(int(m.group(1)))
                continue
            p = parse_expense(line, aliases)
            amount = p.amount_uzs(rate)
            if not amount:
                raise service.Invalid(f"Не нашёл сумму в «{line[:40]}»")
            if not p.category:
                raise service.Invalid(f"Не понял категорию в «{line[:40]}»")
            parts.append((amount, p.category, p.note))
        if len(set(payments)) != len(payments):
            raise service.Invalid("Один платёж указан дважды")
        try:
            service.bank_split(conn, op_id, parts, payments)
        except service.NotFound:
            raise service.Invalid("Нет такой операции или платежа") from None
    return result_text(op_id)


def result_text(op_id: int) -> str:
    """Чем стала операция."""
    with connect() as conn:
        op = bank_op(conn, op_id)
        links = conn.execute("SELECT * FROM bank_links WHERE bank_op_id = ? ORDER BY id", (op_id,)).fetchall()
        lines = [_op_line(op)]
        if op["status"] == "own":
            lines.append("🔁 Перевод между своими картами")
        elif op["status"] == "ignored":
            lines.append("🚫 Не учитывается")
        for ln in links:
            if ln["target"] == "expense":
                e = service.get_expense(conn, ln["target_id"])
                name = f"{e['emoji']} {e['category_name']}"
            elif ln["target"] == "income":
                name = service.INCOME_KINDS.get(service.get_income(conn, ln["target_id"])["kind"], "Поступление")
            else:
                name = "📌 " + service.get_obligation(conn, ln["target_id"])["title"]
            lines.append(f"{'✅' if ln['created'] else '🔗'} {escape(name)} — {fmt(ln['amount'])}")
    return "\n".join(lines)


def result_keyboard(op_id: int, remember: bool) -> InlineKeyboardMarkup:
    """После разбора: «Запомнить» — только если у операции есть получатель и для него ещё нет правила."""
    with connect() as conn:
        op, rules = bank_op(conn, op_id), bank_rules(conn)
    key = payee_key(op["payee"])
    can = remember and len(key) >= 3 and not is_transfer(op["payee"]) and not any(
        r["direction"] == op["direction"] and rule_matches(r["pattern"], op["payee"]) for r in rules)
    return _kb([_btn(f"🧠 Всегда так для {key[:30]}", f"br:{op_id}")] if can else [],
               [_btn("↩️ Вернуть", f"bz:{op_id}"), _btn("➡️ Дальше", f"bg:{op_id}")])


# ---------------- обработчики ----------------

@router.message(F.document)
async def on_document(message: Message) -> None:
    doc = message.document
    if not (doc.file_name or "").lower().endswith(".csv"):
        await message.answer("Я понимаю только выгрузку CSV из Дзен-мани.")
        return
    if (doc.file_size or 0) > MAX_FILE:
        await message.answer("Файл больше 5 МБ — выгрузи период поменьше.")
        return
    buf = BytesIO()
    await message.bot.download(doc, destination=buf)
    try:
        with connect() as conn:
            summary = service.import_bank_csv(conn, buf.getvalue())
    except FormatError as exc:
        await message.answer(f"Не загрузил: {escape(str(exc)[:300])}. В базе ничего не изменилось.")
        return
    text, kb = summary_view(summary)
    await message.answer(text, reply_markup=kb)


@router.message(Command("bank"))
async def on_bank(message: Message) -> None:
    text, kb = bank_view()
    await message.answer(text, reply_markup=kb)


class SplitReply(Filter):
    """Ответ на сообщение бота «✂️ Операция №N»."""
    async def __call__(self, message: Message) -> bool | dict:
        src = message.reply_to_message
        if not (message.text and src and src.from_user and src.from_user.id == message.bot.id):
            return False
        m = _SPLIT_RE.match(src.text or "")
        return {"op_id": int(m.group(1))} if m else False


@router.message(SplitReply())
async def on_split_reply(message: Message, op_id: int) -> None:
    try:
        text = split_apply(op_id, message.text)
    except service.Invalid as exc:
        await message.answer(f"{escape(str(exc))}. Ничего не записано — ответь на то же сообщение ещё раз.")
        return
    await message.answer(text, reply_markup=result_keyboard(op_id, remember=False))


async def _act(cb: CallbackQuery, op_id: int, action, remember: bool = False) -> None:
    """Выполнить разбор и показать результат на месте карточки. Устаревшая кнопка — всплывающее пояснение."""
    try:
        with connect() as conn:
            action(conn)
    except service.Invalid as exc:
        await cb.answer(str(exc)[:190], show_alert=True)
        return
    except service.NotFound:
        await cb.answer("Операция или запись уже удалена", show_alert=True)
        return
    await cb.message.edit_text(result_text(op_id), reply_markup=result_keyboard(op_id, remember))
    await cb.answer("Готово")


async def _open_op(cb: CallbackQuery, op_id: int) -> dict | None:
    """Операция из кнопки, если она ещё ждёт разбора."""
    with connect() as conn:
        op = bank_op(conn, op_id)
    if op is None or op["status"] != "new":
        await cb.answer("Операция уже разобрана" if op else "Операция удалена", show_alert=True)
        return None
    return op


@router.callback_query(F.data.in_({"bk:open", "bk:rules", "bk:home"}))
async def on_menu(cb: CallbackQuery) -> None:
    if cb.data == "bk:open":  # новым сообщением: итог загрузки с кнопкой отмены остаётся в чате
        text, kb = next_card()
        await cb.message.answer(text, reply_markup=kb)
    else:
        text, kb = rules_view() if cb.data == "bk:rules" else bank_view()
        await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("bh:"))
async def on_hidden(cb: CallbackQuery) -> None:
    text, kb = hidden_view(int(cb.data.split(":")[1]))
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("bt:"))
async def on_linked(cb: CallbackQuery) -> None:
    text, kb = linked_view(int(cb.data.split(":")[1]))
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("btz:"))
async def on_unlink(cb: CallbackQuery) -> None:
    """Снять связь: список обновляется на месте, карточка операции — новым сообщением."""
    op_id, offset = map(int, cb.data.split(":")[1:])
    with connect() as conn:
        linked = any(o["id"] == op_id for o in bank_linked(conn))
        if linked:
            service.bank_reopen(conn, op_id)
            op, left = bank_op(conn, op_id), len(bank_queue(conn))
    if not linked:
        await cb.answer("Эта связь уже снята", show_alert=True)
        return
    text, kb = linked_view(offset)
    await cb.message.edit_text(text, reply_markup=kb)
    text, kb = card_view(op, left)
    await cb.message.answer(text, reply_markup=kb)
    await cb.answer("Вернул в очередь")


@router.callback_query(F.data.startswith("bv:"))
async def on_view(cb: CallbackQuery) -> None:
    op_id = int(cb.data.split(":")[1])
    with connect() as conn:
        op = bank_op(conn, op_id)
    if op is None or op["status"] == "new":
        await cb.answer("Операция снова в очереди" if op else "Операция удалена", show_alert=True)
        return
    await cb.message.edit_text(result_text(op_id), reply_markup=result_keyboard(op_id, remember=False))
    await cb.answer()


@router.callback_query(F.data.startswith("brd:"))
async def on_rule_delete(cb: CallbackQuery) -> None:
    try:
        with connect() as conn:
            service.delete_bank_rule(conn, int(cb.data.split(":")[1]))
    except service.NotFound:
        await cb.answer("Правило уже удалено", show_alert=True)
        return
    text, kb = rules_view()
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer("Правило удалено")


@router.callback_query(F.data.regexp(r"^b[on]:\d+$"))
async def on_card(cb: CallbackQuery) -> None:
    """bo — вернуться к карточке, bn — «Позже»: следующая карточка на том же месте."""
    op = await _open_op(cb, int(cb.data.split(":")[1]))
    if op is None:
        return
    if cb.data.startswith("bn"):
        text, kb = next_card(op)
    else:
        with connect() as conn:
            left = len(bank_queue(conn))
        text, kb = card_view(op, left)
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("bc:"))
async def on_category(cb: CallbackQuery) -> None:
    _, op_id, key = cb.data.split(":", 2)
    await _act(cb, int(op_id), lambda conn: service.bank_to_expense(conn, int(op_id), key), remember=True)


@router.callback_query(F.data.startswith("bi:"))
async def on_income(cb: CallbackQuery) -> None:
    _, op_id, key = cb.data.split(":")
    _, kind, note = INCOMES[key]
    # премия и долг — разовые: правило по ним не предлагаем
    await _act(cb, int(op_id), lambda conn: service.bank_to_income(conn, int(op_id), kind, note), remember=note is None)


@router.callback_query(F.data.startswith("bx:"))
async def on_skip(cb: CallbackQuery) -> None:
    _, op_id, how = cb.data.split(":")
    await _act(cb, int(op_id), lambda conn: service.bank_skip(conn, int(op_id), own=how == "own"), remember=how == "ign")


@router.callback_query(F.data.startswith("bs:"))
async def on_split(cb: CallbackQuery) -> None:
    op = await _open_op(cb, int(cb.data.split(":")[1]))
    if op is None:
        return
    await cb.message.answer(split_text(op), reply_markup=ForceReply(input_field_placeholder="300к продукты"))
    await cb.answer()


@router.callback_query(F.data.startswith("bp:"))
async def on_payments(cb: CallbackQuery) -> None:
    op = await _open_op(cb, int(cb.data.split(":")[1]))
    if op is None:
        return
    text, kb = unpaid_view(op)
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("bpo:"))
async def on_payment(cb: CallbackQuery) -> None:
    _, op_id, ob_id = cb.data.split(":")
    await _act(cb, int(op_id), lambda conn: service.bank_to_obligation(conn, int(op_id), int(ob_id)))


@router.callback_query(F.data.startswith("bl:"))
async def on_link_menu(cb: CallbackQuery) -> None:
    _, op_id, chosen = cb.data.split(":")
    op = await _open_op(cb, int(op_id))
    if op is None:
        return
    text, kb = link_view(op, _unpack(chosen))
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.regexp(r"^bk\d+:"))
async def on_link(cb: CallbackQuery) -> None:
    head, chosen = cb.data.split(":")
    op_id = int(head[2:])
    await _act(cb, op_id, lambda conn: service.bank_link(conn, op_id, _unpack(chosen)))


@router.callback_query(F.data.startswith("br:"))
async def on_remember(cb: CallbackQuery) -> None:
    op_id = int(cb.data.split(":")[1])
    try:
        with connect() as conn:
            key, applied = service.bank_remember(conn, op_id)
    except (service.Invalid, service.NotFound) as exc:
        await cb.answer(str(exc)[:190] or "Операция уже удалена", show_alert=True)
        return
    more = f" Ещё разложил операций: {applied}." if applied else ""
    await cb.message.edit_text(result_text(op_id) + f"\n\n🧠 Запомнил: {escape(key)}.{more}",
                               reply_markup=result_keyboard(op_id, remember=False))
    await cb.answer("Запомнил")


@router.callback_query(F.data.startswith("bz:"))
async def on_reopen(cb: CallbackQuery) -> None:
    op_id = int(cb.data.split(":")[1])
    try:
        with connect() as conn:
            service.bank_reopen(conn, op_id)
            op, left = bank_op(conn, op_id), len(bank_queue(conn))
    except (service.Invalid, service.NotFound) as exc:
        await cb.answer(str(exc) or "Операция уже удалена", show_alert=True)
        return
    text, kb = card_view(op, left)
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer("Вернул в очередь")


@router.callback_query(F.data.startswith("bg:"))
async def on_next(cb: CallbackQuery) -> None:
    """«Дальше»: результат остаётся в чате с кнопкой «Вернуть», следующая карточка — новым сообщением."""
    op_id = int(cb.data.split(":")[1])
    with connect() as conn:
        op = bank_op(conn, op_id)
    await cb.message.edit_reply_markup(reply_markup=_kb([_btn("↩️ Вернуть", f"bz:{op_id}")]) if op else None)
    text, kb = next_card(op)
    await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("bu:"))
async def on_undo_ask(cb: CallbackQuery) -> None:
    import_id = int(cb.data.split(":")[1])
    with connect() as conn:
        info = bank_import(conn, import_id)
    if info is None:
        await cb.answer("Эта загрузка уже отменена", show_alert=True)
        return
    await cb.message.answer(
        f"Отменить загрузку ({_day(info['lo'])} – {_day(info['hi'])}, операций: {info['n']})? Удалю её операции и всё, "
        "что из них записано: разобранное вручную и подтверждённое кнопкой «Да, это она». "
        "Записи, которые были раньше и только связаны с банком, останутся.",
        reply_markup=_kb([_btn("Да, отменить", f"buy:{import_id}"), _btn("Нет", "bun")]))
    await cb.answer()


@router.callback_query(F.data == "bun")
async def on_undo_no(cb: CallbackQuery) -> None:
    await cb.message.edit_text("Загрузка осталась.")
    await cb.answer()


@router.callback_query(F.data.startswith("buy:"))
async def on_undo(cb: CallbackQuery) -> None:
    try:
        with connect() as conn:
            r = service.undo_bank_import(conn, int(cb.data.split(":")[1]))
    except service.NotFound:
        await cb.message.edit_text("Эта загрузка уже отменена.")
        await cb.answer()
        return
    await cb.message.edit_text(f"↩️ Загрузка отменена. Удалено: операций {r['ops']}, трат {r['expenses']}, "
                               f"поступлений {r['incomes']}. Снято отметок с платежей: {r['obligations']}.")
    await cb.answer("Отменено")
