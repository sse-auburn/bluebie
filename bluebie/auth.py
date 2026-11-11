"""Accounts, passwords, roles and the audit log. No Streamlit code here."""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from .db import ROLE_ADMIN, ROLES, AuditLog, User, get_sessionmaker, utcnow

log = logging.getLogger("bluebie.auth")

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256

GENERIC_LOGIN_ERROR = "Invalid email or password."

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_hasher = PasswordHasher()
# Verified against when the email is unknown, so response time does not reveal
# whether an account exists.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


class AuthError(Exception):
    """A user-facing error message."""


@dataclass(frozen=True)
class Actor:
    """Who is performing an action (for permission checks and the audit log)."""

    id: int | None
    email: str
    ip: str | None = None

    @classmethod
    def from_user(cls, user: User, ip: str | None = None) -> "Actor":
        return cls(user.id, user.email, ip)


SYSTEM = Actor(None, "system (manage.py)")


# ------------------------------------------------------------------ helpers

def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def validate_email(email: str) -> str:
    email = normalize_email(email)
    if not _EMAIL_RE.match(email) or len(email) > 255:
        raise AuthError("Enter a valid email address.")
    return email


def password_problem(password: str, email: str = "") -> str | None:
    """Returns a message describing why the password is unacceptable, or None."""

    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > MAX_PASSWORD_LENGTH:
        return "Password is too long."
    if password.isalpha() or password.isdigit():
        return "Password must mix letters with numbers or symbols."
    if email and normalize_email(email) in password.lower():
        return "Password must not contain your email address."
    return None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _verify(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def generate_temp_password() -> str:
    while True:
        pw = secrets.token_urlsafe(12)
        if password_problem(pw) is None:
            return pw


def password_fingerprint(user: User) -> str:
    """Changes whenever the password changes; used to end other sessions."""
    return user.password_hash[-16:]


def _audit(session, action: str, actor: Actor | None = None, target: str | None = None,
           details: str | None = None, ip: str | None = None) -> None:
    session.add(AuditLog(
        actor=(actor.email if actor else None),
        action=action,
        target=target[:255] if target else None,
        details=details,
        ip=(ip or (actor.ip if actor else None)),
    ))


def record_event(action: str, actor: Actor, target: str | None = None, details: str | None = None) -> None:
    """Public audit hook (e.g. analyses, sign-outs)."""
    try:
        with get_sessionmaker().begin() as s:
            _audit(s, action, actor, target, details)
    except Exception:
        log.exception("Could not write audit entry %s", action)


def _active_admin_count(session, exclude_id: int | None = None) -> int:
    q = select(func.count()).select_from(User).where(User.role == ROLE_ADMIN, User.is_active.is_(True))
    if exclude_id is not None:
        q = q.where(User.id != exclude_id)
    return session.scalar(q)


def _get(session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise AuthError("Account not found.")
    return user


# ------------------------------------------------------------------ sign-in

def authenticate(email: str, password: str, ip: str | None = None) -> User:
    """Returns the user on success, raises AuthError otherwise."""

    email = normalize_email(email)
    error: str | None = None

    with get_sessionmaker().begin() as s:
        user = s.scalar(select(User).where(User.email == email)) if email else None
        now = utcnow()

        if user is None:
            _verify(_DUMMY_HASH, password)
            _audit(s, "login_failed", target=email or None, details="unknown account", ip=ip)
            error = GENERIC_LOGIN_ERROR

        elif user.locked_until and user.locked_until > now:
            minutes = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
            _audit(s, "login_blocked", target=email, details="account locked", ip=ip)
            error = f"Too many failed attempts. Try again in about {minutes} minute(s)."

        elif not _verify(user.password_hash, password):
            user.failed_attempts += 1
            details = f"wrong password (attempt {user.failed_attempts})"
            if user.failed_attempts >= MAX_FAILED_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
                user.failed_attempts = 0
                _audit(s, "account_locked", target=email, details=f"{LOCKOUT_MINUTES} min", ip=ip)
            _audit(s, "login_failed", target=email, details=details, ip=ip)
            error = GENERIC_LOGIN_ERROR

        elif not user.is_active:
            _audit(s, "login_failed", target=email, details="account disabled", ip=ip)
            error = "This account is disabled. Contact an administrator."

        else:
            user.failed_attempts = 0
            user.locked_until = None
            user.last_login_at = now
            if _hasher.check_needs_rehash(user.password_hash):
                user.password_hash = hash_password(password)
            _audit(s, "login", actor=Actor(user.id, user.email), ip=ip)

    # raised after the transaction commits, so failed-attempt counters are saved
    if error:
        raise AuthError(error)
    return user


# ------------------------------------------------------------------ queries

def get_user(user_id: int) -> User | None:
    with get_sessionmaker()() as s:
        return s.get(User, user_id)


def get_user_by_email(email: str) -> User | None:
    with get_sessionmaker()() as s:
        return s.scalar(select(User).where(User.email == normalize_email(email)))


def list_users() -> list[User]:
    with get_sessionmaker()() as s:
        return list(s.scalars(select(User).order_by(User.email)))


def active_admin_count() -> int:
    with get_sessionmaker()() as s:
        return _active_admin_count(s)


def recent_activity(limit: int = 500, action: str | None = None, search: str | None = None) -> list[AuditLog]:
    with get_sessionmaker()() as s:
        q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
        if action:
            q = q.where(AuditLog.action == action)
        if search:
            like = f"%{search.strip().lower()}%"
            q = q.where(or_(AuditLog.actor.like(like), AuditLog.target.like(like)))
        return list(s.scalars(q))


def activity_actions() -> list[str]:
    with get_sessionmaker()() as s:
        return sorted(s.scalars(select(AuditLog.action).distinct()))


# ------------------------------------------------------------------ account management

def create_user(actor: Actor, email: str, password: str, role: str = "user",
                full_name: str = "", must_change_password: bool = True,
                check_password: bool = True) -> User:
    email = validate_email(email)
    if role not in ROLES:
        raise AuthError("Unknown role.")
    if check_password and (problem := password_problem(password, email)):
        raise AuthError(problem)

    try:
        with get_sessionmaker().begin() as s:
            if s.scalar(select(User.id).where(User.email == email)):
                raise AuthError("An account with this email already exists.")
            user = User(
                email=email,
                full_name=full_name.strip()[:255],
                password_hash=hash_password(password),
                role=role,
                must_change_password=must_change_password,
            )
            s.add(user)
            _audit(s, "user_created", actor, email, f"role={role}")
    except IntegrityError:
        raise AuthError("An account with this email already exists.") from None
    return user


def update_user(actor: Actor, user_id: int, *, email: str | None = None, full_name: str | None = None,
                role: str | None = None, is_active: bool | None = None) -> User:
    with get_sessionmaker().begin() as s:
        user = _get(s, user_id)
        changes = []

        losing_admin = user.is_admin and user.is_active and (
            (role is not None and role != ROLE_ADMIN) or is_active is False
        )
        if losing_admin:
            if actor.id == user.id:
                raise AuthError("You cannot remove your own admin access or disable your own account.")
            if _active_admin_count(s, exclude_id=user.id) == 0:
                raise AuthError("This is the last active administrator and cannot be demoted or disabled.")

        if email is not None and normalize_email(email) != user.email:
            new_email = validate_email(email)
            if s.scalar(select(User.id).where(User.email == new_email, User.id != user.id)):
                raise AuthError("An account with this email already exists.")
            changes.append(f"email {user.email} -> {new_email}")
            user.email = new_email

        if full_name is not None and full_name.strip() != user.full_name:
            changes.append("name updated")
            user.full_name = full_name.strip()[:255]

        if role is not None and role != user.role:
            if role not in ROLES:
                raise AuthError("Unknown role.")
            changes.append(f"role {user.role} -> {role}")
            user.role = role

        if is_active is not None and is_active != user.is_active:
            changes.append("activated" if is_active else "deactivated")
            user.is_active = is_active

        if changes:
            _audit(s, "user_updated", actor, user.email, "; ".join(changes))
    return user


def admin_set_password(actor: Actor, user_id: int, new_password: str,
                       must_change_password: bool = True, check_password: bool = True) -> None:
    with get_sessionmaker().begin() as s:
        user = _get(s, user_id)
        if check_password and (problem := password_problem(new_password, user.email)):
            raise AuthError(problem)
        user.password_hash = hash_password(new_password)
        user.must_change_password = must_change_password
        user.failed_attempts = 0
        user.locked_until = None
        _audit(s, "password_reset", actor, user.email)


def change_own_password(user_id: int, current_password: str, new_password: str,
                        ip: str | None = None) -> User:
    with get_sessionmaker().begin() as s:
        user = _get(s, user_id)
        if not _verify(user.password_hash, current_password):
            raise AuthError("Current password is incorrect.")
        if new_password == current_password:
            raise AuthError("New password must be different from the current one.")
        if problem := password_problem(new_password, user.email):
            raise AuthError(problem)
        user.password_hash = hash_password(new_password)
        user.must_change_password = False
        _audit(s, "password_changed", Actor(user.id, user.email, ip), user.email)
    return user


def unlock_user(actor: Actor, user_id: int) -> None:
    with get_sessionmaker().begin() as s:
        user = _get(s, user_id)
        user.failed_attempts = 0
        user.locked_until = None
        _audit(s, "user_unlocked", actor, user.email)


def delete_user(actor: Actor, user_id: int) -> None:
    with get_sessionmaker().begin() as s:
        user = _get(s, user_id)
        if actor.id == user.id:
            raise AuthError("You cannot delete your own account.")
        if user.is_admin and user.is_active and _active_admin_count(s, exclude_id=user.id) == 0:
            raise AuthError("This is the last active administrator and cannot be deleted.")
        email = user.email
        s.delete(user)
        _audit(s, "user_deleted", actor, email)
