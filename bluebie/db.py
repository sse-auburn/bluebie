"""Database models and connection handling (MySQL in production, SQLite in tests)."""

from __future__ import annotations

import functools
import logging
import os
import time
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, LargeBinary, String, Text, create_engine, event
from sqlalchemy.dialects.mysql import MEDIUMBLOB
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

log = logging.getLogger("bluebie.db")

ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLES = (ROLE_USER, ROLE_ADMIN)


def utcnow() -> datetime:
    """Naive UTC timestamp (MySQL DATETIME has no time zone)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    full_name: Mapped[str] = mapped_column(String(255), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default=ROLE_USER)
    is_active: Mapped[bool] = mapped_column(default=True)
    must_change_password: Mapped[bool] = mapped_column(default=True)
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def display_name(self) -> str:
        return self.full_name or self.email


class AuditLog(Base):
    """Who did what, when. Actor/target are stored as text so entries survive user deletion."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str | None] = mapped_column(String(255), default=None, index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str | None] = mapped_column(String(255), default=None)
    details: Mapped[str | None] = mapped_column(Text, default=None)
    ip: Mapped[str | None] = mapped_column(String(64), default=None)


# Up to 16 MB on MySQL (plain BLOB is limited to 64 KB); a normal BLOB elsewhere.
Blob = LargeBinary().with_variant(MEDIUMBLOB(), "mysql")


class UserSession(Base):
    """
    A browser sign-in, identified by an HttpOnly cookie. Only SHA-256 hashes of
    the cookie token and of the one-time hand-off code are stored.
    """

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, default=None)
    handoff_hash: Mapped[str | None] = mapped_column(String(64), unique=True, default=None)
    handoff_expires: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    persistent: Mapped[bool] = mapped_column(default=False)
    pw_fp: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    last_used_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ip: Mapped[str | None] = mapped_column(String(64), default=None)
    user_agent: Mapped[str | None] = mapped_column(String(255), default=None)


class Analysis(Base):
    """
    One analysed image. Raw detections are stored, so counts can be recomputed
    at any confidence threshold later. Only a small preview image is kept,
    never the original photo.
    """

    __tablename__ = "analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, default=None
    )
    user_email: Mapped[str] = mapped_column(String(255), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    filename: Mapped[str] = mapped_column(String(255))
    width: Mapped[int] = mapped_column()
    height: Mapped[int] = mapped_column()
    seconds: Mapped[float] = mapped_column()
    # counts at the default threshold, for fast dashboards
    default_conf: Mapped[float] = mapped_column()
    n_green: Mapped[int] = mapped_column()
    n_ripe: Mapped[int] = mapped_column()
    detections: Mapped[bytes] = mapped_column(Blob)   # compressed npz: boxes, scores, labels
    preview_jpeg: Mapped[bytes] = mapped_column(Blob)
    preview_scale: Mapped[float] = mapped_column()    # preview px / original px


def database_url() -> URL:
    """DATABASE_URL if set, otherwise built from the MYSQL_* / DB_* variables used by docker-compose."""

    if os.environ.get("DATABASE_URL"):
        return make_url(os.environ["DATABASE_URL"])

    password = os.environ.get("MYSQL_PASSWORD")
    if not password:
        raise RuntimeError(
            "Database is not configured. Set MYSQL_PASSWORD (plus DB_HOST, MYSQL_USER, "
            "MYSQL_DATABASE) or DATABASE_URL."
        )

    return URL.create(
        "mysql+pymysql",
        username=os.environ.get("MYSQL_USER", "bluebie"),
        password=password,
        host=os.environ.get("DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("DB_PORT", "3306")),
        database=os.environ.get("MYSQL_DATABASE", "bluebie"),
        query={"charset": "utf8mb4"},
    )


@functools.lru_cache(maxsize=1)
def get_engine():
    url = database_url()
    kwargs = {"pool_pre_ping": True}
    if url.get_backend_name() == "mysql":
        # MySQL closes idle connections after wait_timeout (8h default)
        kwargs.update(pool_recycle=3600, pool_size=5, max_overflow=10)
    engine = create_engine(url, **kwargs)

    if url.get_backend_name() == "sqlite":
        # SQLite ignores ON DELETE CASCADE unless asked (MySQL always enforces it)
        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


@functools.lru_cache(maxsize=1)
def get_sessionmaker() -> sessionmaker:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def init_db(retries: int = 30, delay: float = 2.0) -> None:
    """Create missing tables, waiting for the database to accept connections."""

    for attempt in range(1, retries + 1):
        try:
            Base.metadata.create_all(get_engine())
            return
        except OperationalError as e:
            if attempt == retries:
                raise
            log.warning("Database not ready (%s/%s): %s", attempt, retries, e.orig)
            time.sleep(delay)
