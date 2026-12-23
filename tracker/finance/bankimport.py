"""Выгрузка CSV Дзен-мани: чтение, ключ строки и разбор без базы — свои переводы, блокировки с возвратом.

Правила разбора — docs/logic.md, раздел «Импорт из банка». Запись в базу — service.import_bank_csv.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

# колонки, без которых выгрузку не разобрать (остальные — categoryName, changedDate, qrCode — необязательны)
REQUIRED = ("date", "payee", "comment", "outcomeAccountName", "outcome", "outcomeCurrencyShortTitle",
            "incomeAccountName", "income", "incomeCurrencyShortTitle", "createdDate")

OWN_DAYS = 1         # свой перевод: расход и приход — в пределах дня
OWN_FEE = 0.01       # комиссия перевода между своими картами — до 1 %
CANCEL_DAYS = 3      # блокировка с возвратом — в пределах трёх дней
TAXI_WORDS = {"TAXI", "YANDEXGO", "YGO"}  # получатель — служба такси


class FormatError(ValueError):
    """Файл — не выгрузка Дзен-мани или в ней нет нужных колонок."""


@dataclass(frozen=True)
class Row:
    uid: str
    op_date: date
    kind: str            # out — расход, in — приход, transfer — перевод между своими счетами одной строкой
    account: str         # счёт расхода (для in — счёт прихода)
    to_account: str      # счёт прихода у transfer, иначе ''
    payee: str           # нормализованный получатель
    amount: int
    zen_category: str
    comment: str
    created: str         # createdDate Дзен-мани: не меняется, когда переименовали счёт или уточнился получатель


def normalize_payee(value: str) -> str:
    """«OOO Shop>TASHKENT   UZ» → «OOO SHOP>TASHKENT UZ»: верхний регистр, пробелы схлопнуты."""
    return " ".join((value or "").split()).upper()


def payee_key(value: str) -> str:
    """Получатель без города и сайта после «>»: «OOO SHOP>TASHKENT UZ» → «OOO SHOP». Из него — правила и комментарий."""
    return normalize_payee(value).split(">", 1)[0].strip()


def is_transfer(payee: str) -> bool:
    """Перевод на карту («P2P», «… TO …»): имени получателя в нём нет, правило по категории невозможно."""
    return "P2P" in payee or " TO " in f" {payee} "


def is_taxi(payee: str) -> bool:
    """Оплата такси: слово целиком, перевод на карту — не такси."""
    return not is_transfer(payee) and not TAXI_WORDS.isdisjoint(payee_key(payee).split())


def rule_matches(pattern: str, payee: str) -> bool:
    """Правило подходит, если получатель (без города) начинается с фрагмента целыми словами."""
    key = payee_key(payee)
    return key == pattern or key.startswith(pattern) and not key[len(pattern)].isalnum()


def same_amount(op_amount: int, rec_amount: int) -> bool:
    """Сумма операции банка и записи совпадают с точностью до комиссии и округления: до 1,2 % или 1 500 сум
    (но не больше 10 %, иначе мелкие суммы совпадали бы с чем угодно)."""
    return abs(op_amount - rec_amount) <= max(0.012 * rec_amount, min(1500, 0.1 * rec_amount))


def _amount(value: str) -> float:
    try:
        number = float((value or "0").replace(" ", "").replace(",", "."))
    except ValueError as exc:
        raise FormatError(f"Неверная сумма {value!r}") from exc
    if not math.isfinite(number):
        raise FormatError(f"Неверная сумма {value!r}")
    return number


def read_csv(data: bytes) -> tuple[list[Row], list[str]]:
    """Строки выгрузки и список пропущенных (с причиной). FormatError — если это не выгрузка Дзен-мани."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FormatError("Файл не в UTF-8") from exc
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    try:
        lines, fields = list(reader), reader.fieldnames or []
    except csv.Error as exc:
        raise FormatError("Файл повреждён или это не CSV") from exc
    missing = [c for c in REQUIRED if c not in fields]
    if missing:
        raise FormatError("Это не выгрузка Дзен-мани: нет колонок " + ", ".join(missing))
    rows: list[Row] = []
    skipped: list[str] = []
    seen: Counter[str] = Counter()
    for n, r in enumerate(lines, start=2):
        try:
            op_date = date.fromisoformat((r["date"] or "").strip())
        except ValueError:
            raise FormatError(f"Строка {n}: неверная дата {r['date']!r}") from None
        out, inc = _amount(r["outcome"]), _amount(r["income"])
        out_acc, in_acc = (r["outcomeAccountName"] or "").strip(), (r["incomeAccountName"] or "").strip()
        currencies = {c for c, v in ((r["outcomeCurrencyShortTitle"], out), (r["incomeCurrencyShortTitle"], inc)) if v}
        if currencies - {"UZS"}:
            skipped.append(f"строка {n}: валюта {', '.join(sorted(currencies))}")
            continue
        if out > 0 and inc > 0 and out_acc != in_acc:
            kind, account, to_account, amount = "transfer", out_acc, in_acc, out
        elif out > 0 and inc == 0:
            kind, account, to_account, amount = "out", out_acc, "", out
        elif inc > 0 and out == 0:
            kind, account, to_account, amount = "in", in_acc, "", inc
        else:
            skipped.append(f"строка {n}: нет суммы")
            continue
        if int(round(amount)) <= 0:
            skipped.append(f"строка {n}: сумма меньше 1 сума")
            continue
        # одинаковые строки в одном файле различаются номером повтора — так повторная загрузка их не задвоит
        base = "|".join((op_date.isoformat(), out_acc, in_acc, " ".join((r["payee"] or "").split()),
                         r["outcome"] or "", r["income"] or "", (r["createdDate"] or "").strip()))
        seen[base] += 1
        uid = hashlib.sha1(f"{base}|{seen[base]}".encode()).hexdigest()
        rows.append(Row(uid=uid, op_date=op_date, kind=kind, account=account, to_account=to_account,
                        payee=normalize_payee(r["payee"]), amount=int(round(amount)),
                        zen_category=(r.get("categoryName") or "").strip(), comment=(r["comment"] or "").strip(),
                        created=(r["createdDate"] or "").strip()))
    return rows, skipped


def _is_p2p(payee: str) -> bool:
    return "P2P" in payee


def _own_fee_ok(out: int, inc: int) -> bool:
    return 0 <= out - inc <= max(1, round(inc * OWN_FEE))


def classify(rows: list[Row]) -> dict[str, str]:
    """Шаги 1–3 разбора: uid → own (свой перевод) или ignored (блокировка с возвратом). Остальных строк нет в ответе.

    1. Перевод между своими счетами одной строкой.
    2. Расход P2P на одной своей карте и приход P2P / «… TO …» на другой: ±1 день, расход больше на комиссию до 1 %.
    3. Расход и приход на одном счёте у одного (непустого) получателя на одну сумму, приход — в тот же день или до
       трёх дней позже.
    Все счета из выгрузки — счета владельца. Пары подбираются по ближайшей дате, затем по меньшей разнице.
    """
    status = {r.uid: "own" for r in rows if r.kind == "transfer"}
    outs = [r for r in rows if r.kind == "out"]
    ins = [r for r in rows if r.kind == "in"]

    by_day: dict[date, list[Row]] = defaultdict(list)      # индексы — чтобы большой файл не разбирался минутами
    same: dict[tuple, list[Row]] = defaultdict(list)
    for i in ins:
        if is_transfer(i.payee):
            by_day[i.op_date].append(i)
        if i.payee:
            same[i.account, i.payee, i.amount].append(i)

    pairs = []
    for o in outs:
        if not _is_p2p(o.payee):
            continue
        for shift in range(-OWN_DAYS, OWN_DAYS + 1):
            for i in by_day.get(o.op_date + timedelta(days=shift), ()):
                if i.account != o.account and _own_fee_ok(o.amount, i.amount):
                    pairs.append((abs(shift), o.amount - i.amount, o, i))
    _take(pairs, status, "own")

    pairs = []
    for o in outs:
        for i in same.get((o.account, o.payee, o.amount), ()):
            days = (i.op_date - o.op_date).days
            if 0 <= days <= CANCEL_DAYS:
                pairs.append((days, 0, o, i))
    _take(pairs, status, "ignored")
    return status


def _take(pairs: list, status: dict[str, str], value: str) -> None:
    for _, _, o, i in sorted(pairs, key=lambda p: (p[0], p[1], p[2].op_date, p[2].uid)):
        if o.uid not in status and i.uid not in status:
            status[o.uid] = status[i.uid] = value
