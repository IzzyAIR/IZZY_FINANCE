"""Кто что может: владелец — всё, зрители — только смотреть и только до своего срока.

Приглашения — одноразовые ссылки на сутки; в каждом записано, на сколько дней оно даёт доступ.
"""
from __future__ import annotations

import secrets
import sqlite3
from datetime import date, datetime, time, timedelta

from .config import TZ
from .db import connect, get_owner_id, get_setting, now_iso, set_setting

INVITE_TTL = timedelta(hours=24)
INVITE_PREFIX = "v_"
MAX_ACTIVE_INVITES = 5
MAX_DAYS = 366
# варианты срока для кнопок; None — бессрочно
DURATIONS: tuple[tuple[int | None, str], ...] = ((1, "1 день"), (7, "неделя"), (30, "месяц"), (90, "3 месяца"),
                                                (None, "бессрочно"))


def _now() -> str:
    return now_iso()


def _check_days(days: int | None) -> None:
    if days is not None and not 1 <= days <= MAX_DAYS:
        raise ValueError(f"Срок — от 1 до {MAX_DAYS} дней или бессрочно")


def expires_after(days: int | None) -> str | None:
    _check_days(days)
    return None if days is None else (datetime.now(TZ) + timedelta(days=days)).isoformat(timespec="seconds")


def expires_through(day: date) -> str:
    """Доступ включительно по этот день — до полуночи следующего."""
    return datetime.combine(day + timedelta(days=1), time(0), TZ).isoformat(timespec="seconds")


def is_expired(expires_at: str | None) -> bool:
    return bool(expires_at) and expires_at <= _now()


def status_of(user_id: int | None) -> tuple[str | None, str | None]:
    """(роль, срок): ('owner', None) | ('viewer', срок или None) | ('expired', срок) | (None, None)."""
    if not user_id:
        return None, None
    if user_id == get_owner_id():
        return "owner", None
    with connect() as conn:
        row = conn.execute("SELECT role, expires_at FROM members WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return None, None
    if is_expired(row["expires_at"]):
        return "expired", row["expires_at"]
    return row["role"], row["expires_at"]


def role_of(user_id: int | None) -> str | None:
    """Действующая роль: у зрителя с истёкшим сроком её нет."""
    role, _ = status_of(user_id)
    return None if role == "expired" else role


def member_ids(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute("SELECT user_id FROM members")]


def list_members(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT user_id, name, username, role, added_at, expires_at FROM members ORDER BY added_at")
    return [{**dict(r), "expired": is_expired(r["expires_at"])} for r in rows]


def remove_member(conn: sqlite3.Connection, user_id: int) -> dict | None:
    row = conn.execute("SELECT user_id, name, username FROM members WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return None
    conn.execute("DELETE FROM members WHERE user_id = ?", (user_id,))
    return dict(row)


def set_member_expiry(conn: sqlite3.Connection, user_id: int, expires_at: str | None) -> bool:
    return conn.execute("UPDATE members SET expires_at = ? WHERE user_id = ?", (expires_at, user_id)).rowcount == 1


def active_invites(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT code, created_at, expires_at, access_days FROM invites WHERE used_by IS NULL AND expires_at > ?"
        " ORDER BY created_at", (_now(),)).fetchall()
    return [{**dict(r), "link": invite_link(conn, r["code"])} for r in rows]


def create_invite(conn: sqlite3.Connection, days: int | None = None) -> dict:
    _check_days(days)
    # просроченные и использованные больше не нужны
    conn.execute("DELETE FROM invites WHERE used_by IS NOT NULL OR expires_at <= ?", (_now(),))
    if len(active_invites(conn)) >= MAX_ACTIVE_INVITES:
        raise ValueError(f"Уже есть {MAX_ACTIVE_INVITES} неиспользованных ссылок — отзови лишние")
    code = secrets.token_urlsafe(12)  # 16 символов A-Za-z0-9_- — допустимо в start-параметре
    expires = (datetime.now(TZ) + INVITE_TTL).isoformat(timespec="seconds")
    conn.execute("INSERT INTO invites(code, created_at, expires_at, access_days) VALUES (?, ?, ?, ?)",
                 (code, _now(), expires, days))
    return {"code": code, "expires_at": expires, "access_days": days, "link": invite_link(conn, code)}


def revoke_invite(conn: sqlite3.Connection, code: str) -> bool:
    return conn.execute("DELETE FROM invites WHERE code = ? AND used_by IS NULL", (code,)).rowcount == 1


def accept_invite(conn: sqlite3.Connection, code: str, user_id: int, name: str, username: str) -> str:
    """'ok' | 'renewed' (уже был зрителем — срок обновлён) | 'owner' | 'invalid' (нет такой, использована, просрочена)."""
    if user_id == get_owner_id():
        return "owner"
    row = conn.execute("SELECT access_days FROM invites WHERE code = ? AND used_by IS NULL AND expires_at > ?",
                       (code, _now())).fetchone()
    if row is None:
        return "invalid"
    # атомарно «гасим» ссылку: второй раз она уже не сработает
    taken = conn.execute("UPDATE invites SET used_by = ?, used_at = ? WHERE code = ? AND used_by IS NULL",
                         (user_id, _now(), code)).rowcount
    if taken != 1:
        return "invalid"
    expires_at = expires_after(row["access_days"])
    if conn.execute("SELECT 1 FROM members WHERE user_id = ?", (user_id,)).fetchone():
        conn.execute("UPDATE members SET expires_at = ?, name = ?, username = ? WHERE user_id = ?",
                     (expires_at, name[:64], username[:64], user_id))
        return "renewed"
    conn.execute("INSERT INTO members(user_id, name, username, role, added_at, expires_at)"
                 " VALUES (?, ?, ?, 'viewer', ?, ?)", (user_id, name[:64], username[:64], _now(), expires_at))
    return "ok"


def invite_link(conn: sqlite3.Connection, code: str) -> str | None:
    username = get_setting(conn, "bot_username")
    return f"https://t.me/{username}?start={INVITE_PREFIX}{code}" if username else None


def show_notes(conn: sqlite3.Connection) -> bool:
    return get_setting(conn, "viewer_notes", "0") == "1"


def set_show_notes(conn: sqlite3.Connection, value: bool) -> None:
    set_setting(conn, "viewer_notes", "1" if value else "0")


def scrub_notes(data):
    """Комментарии к тратам и поступлениям — личное: зрителям по умолчанию не отдаём."""
    if isinstance(data, dict):
        return {k: ("" if k == "note" and isinstance(v, str) else scrub_notes(v)) for k, v in data.items()}
    if isinstance(data, list):
        return [scrub_notes(x) for x in data]
    return data
