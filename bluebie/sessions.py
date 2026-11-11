"""
Browser sign-in sessions that survive a page refresh.

Flow
  1. After a successful sign-in the app calls create_handoff(), which returns a
     one-time code valid for 2 minutes.
  2. The page calls POST /session/start with that code (same-origin fetch).
     The server redeems it and answers with an HttpOnly, SameSite=Lax cookie
     holding a random 256-bit token. JavaScript can never read that cookie.
  3. On every new page load the app reads the cookie (st.context.cookies) and
     resolve_token() turns it back into the user - or rejects it if it expired,
     the account was disabled, or the password changed since.
  4. Sign-out deletes the row (server side, immediately) and clears the cookie.

Only SHA-256 hashes of codes and tokens are stored in the database.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from datetime import timedelta

from sqlalchemy import delete, func, select

from .auth import password_fingerprint
from .db import User, UserSession, get_sessionmaker, utcnow

COOKIE_NAME = "bluebie_session_" + os.environ.get("APP_ENV", "local").strip().lower()

# "Keep me signed in" lifetime
REMEMBER_DAYS = int(os.environ.get("REMEMBER_DAYS", "30"))
# Without "keep me signed in": signed out after this much inactivity...
IDLE_MINUTES = int(os.environ.get("SESSION_IDLE_MINUTES", "60"))
# ...and in any case after this long
SESSION_MAX_HOURS = 12

HANDOFF_SECONDS = 120
# last_used_at is only written this often, to avoid a DB write per click
TOUCH_EVERY = timedelta(minutes=2)


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def create_handoff(user: User, remember: bool, ip: str | None = None,
                   user_agent: str | None = None) -> str:
    code = secrets.token_urlsafe(32)
    now = utcnow()
    life = timedelta(days=REMEMBER_DAYS) if remember else timedelta(hours=SESSION_MAX_HOURS)
    with get_sessionmaker().begin() as s:
        # housekeeping: drop expired sessions and unused hand-offs
        s.execute(delete(UserSession).where(UserSession.expires_at < now))
        s.execute(delete(UserSession).where(
            UserSession.token_hash.is_(None), UserSession.handoff_expires < now))
        s.add(UserSession(
            user_id=user.id,
            handoff_hash=_h(code),
            handoff_expires=now + timedelta(seconds=HANDOFF_SECONDS),
            persistent=remember,
            pw_fp=password_fingerprint(user),
            expires_at=now + life,
            ip=ip,
            user_agent=(user_agent or "")[:255] or None,
        ))
    return code


def redeem_handoff(code: str) -> tuple[str, int | None] | None:
    """
    Exchanges a one-time code for (token, cookie max-age in seconds or None for a
    browser-session cookie). Returns None if the code is unknown/used/expired.
    """

    if not code or len(code) > 100:
        return None
    now = utcnow()
    with get_sessionmaker().begin() as s:
        row = s.scalar(select(UserSession).where(UserSession.handoff_hash == _h(code)))
        if row is None or row.handoff_expires is None or row.handoff_expires < now:
            return None
        token = secrets.token_urlsafe(32)
        row.token_hash = _h(token)
        row.handoff_hash = None
        row.handoff_expires = None
        row.last_used_at = now
        max_age = int((row.expires_at - now).total_seconds()) if row.persistent else None
    return token, max_age


def resolve_token(token: str | None) -> User | None:
    """The signed-in user for a cookie token, or None (and the row is removed if stale)."""

    if not token or len(token) > 100:
        return None
    now = utcnow()
    with get_sessionmaker().begin() as s:
        row = s.scalar(select(UserSession).where(UserSession.token_hash == _h(token)))
        if row is None:
            return None
        user = s.get(User, row.user_id)
        stale = (
            user is None
            or not user.is_active
            or row.expires_at < now
            or row.pw_fp != password_fingerprint(user)
            or (not row.persistent and now - row.last_used_at > timedelta(minutes=IDLE_MINUTES))
        )
        if stale:
            s.delete(row)
            return None
        if now - row.last_used_at > TOUCH_EVERY:
            row.last_used_at = now
        return user


def touch(token: str | None) -> bool:
    """Keeps an idle-limited session alive while the user is active. False if it is gone."""
    return resolve_token(token) is not None


def refresh_fingerprint(token: str | None, user: User) -> None:
    """After a user changes their own password, keep the current browser signed in."""
    if not token:
        return
    with get_sessionmaker().begin() as s:
        row = s.scalar(select(UserSession).where(UserSession.token_hash == _h(token)))
        if row is not None:
            row.pw_fp = password_fingerprint(user)


def revoke(token: str | None) -> None:
    if not token:
        return
    with get_sessionmaker().begin() as s:
        s.execute(delete(UserSession).where(UserSession.token_hash == _h(token)))


def revoke_all(user_id: int, except_token: str | None = None) -> int:
    with get_sessionmaker().begin() as s:
        q = delete(UserSession).where(UserSession.user_id == user_id)
        if except_token:
            q = q.where(UserSession.token_hash != _h(except_token))
        return s.execute(q).rowcount or 0


def active_session_counts() -> dict[int, int]:
    """user_id -> number of live browser sessions."""
    now = utcnow()
    with get_sessionmaker()() as s:
        rows = s.execute(
            select(UserSession.user_id, func.count())
            .where(UserSession.token_hash.is_not(None), UserSession.expires_at > now)
            .group_by(UserSession.user_id)
        )
        return {uid: n for uid, n in rows}
