"""Разбор свободного ввода трат: «45к такси», «такси 45 000 вчера», «$112 claude», «родным 1 млн нал»."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_AMOUNT_RE = re.compile(
    r"(?P<cur1>\$)?\s*"
    r"(?P<num>\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"\s*(?P<suf>млн|mln|тыс|k|к|м|m|т)?\.?"
    r"\s*(?P<cur2>\$|usd|долл\w*)?"
    r"(?!\w)",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-zа-яё]+", re.IGNORECASE)
_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:[.,]\d{3})+$")

_MULTIPLIERS = {"к": 1_000, "k": 1_000, "т": 1_000, "тыс": 1_000, "м": 1_000_000, "m": 1_000_000,
                "млн": 1_000_000, "mln": 1_000_000}
_DAYS_AGO = {"вчера": 1, "позавчера": 2}
_METHODS = (("нал", "cash"), ("кеш", "cash"), ("cash", "cash"), ("карт", "card"), ("card", "card"),
            ("uzcard", "card"), ("humo", "card"), ("перевод", "transfer"))


@dataclass
class Parsed:
    amount: float | None = None
    currency: str = "UZS"
    category: str | None = None
    method: str = "card"
    days_ago: int = 0
    note: str = ""
    words: list[str] = field(default_factory=list)

    def amount_uzs(self, usd_rate: float) -> int | None:
        if self.amount is None:
            return None
        value = self.amount * usd_rate if self.currency == "USD" else self.amount
        return int(round(value))


def parse_amount(text: str) -> tuple[float, str, tuple[int, int]] | None:
    """Возвращает (сумма, валюта, позиция совпадения) для первой суммы в тексте."""
    for m in _AMOUNT_RE.finditer(text):
        raw = m.group("num").replace(" ", "").replace(" ", "").replace(" ", "")
        suffix = (m.group("suf") or "").lower()
        if not suffix and _THOUSANDS_RE.match(raw):
            raw = raw.replace(",", "").replace(".", "")
        try:
            value = float(raw.replace(",", "."))
        except ValueError:
            continue
        value *= _MULTIPLIERS.get(suffix, 1)
        if value <= 0:
            continue
        currency = "USD" if (m.group("cur1") or m.group("cur2")) else "UZS"
        return value, currency, m.span()
    return None


def match_category(words: list[str], aliases: dict[str, list[str]]) -> tuple[str | None, str | None]:
    """Первое слово, начинающееся с основы из aliases → (ключ категории, слово)."""
    for word in words:
        for key, stems in aliases.items():
            if any(word.startswith(stem) for stem in stems if stem):
                return key, word
    return None, None


def parse_expense(text: str, aliases: dict[str, list[str]]) -> Parsed:
    result = Parsed()
    found = parse_amount(text)
    rest = text
    if found:
        result.amount, result.currency, (start, end) = found
        rest = text[:start] + " " + text[end:]
    words = [w.lower() for w in _WORD_RE.findall(rest)]
    used: set[str] = set()
    for w in words:
        if w in _DAYS_AGO:
            result.days_ago = _DAYS_AGO[w]
            used.add(w)
        for stem, method in _METHODS:
            if w.startswith(stem):
                result.method = method
                used.add(w)
                break
    result.category, cat_word = match_category([w for w in words if w not in used], aliases)
    if cat_word:
        used.add(cat_word)
    result.words = words
    result.note = " ".join(w for w in words if w not in used)
    return result


def aliases_from_rows(rows) -> dict[str, list[str]]:
    return {r["key"]: [s.strip().lower() for s in r["aliases"].split(",") if s.strip()] for r in rows}
