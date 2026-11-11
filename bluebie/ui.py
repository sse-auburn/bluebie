"""Streamlit helpers shared by the entry point and the pages."""

from __future__ import annotations

import os

import streamlit as st

from . import auth
from .db import User

APP_TITLE = "🫐 Blueberry Detection and Maturity Assessment"
APP_ENV = os.environ.get("APP_ENV", "local").strip().lower()

CSS = """
<style>
.main-title {
    font-size: clamp(26px, 5vw, 42px);
    font-weight: 700;
    text-align: center;
    margin-bottom: 5px;
}
.subtitle {
    text-align: center;
    font-size: clamp(14px, 2.5vw, 18px);
    color: #666;
    margin-bottom: 30px;
}
/* Always reserve scrollbar space so the layout never jumps sideways */
[data-testid="stMain"], section.main {
    overflow-y: scroll !important;
    scrollbar-gutter: stable;
}
</style>
"""


def page_header(subtitle: str) -> None:
    st.markdown(f'<div class="main-title">{APP_TITLE}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="subtitle">{subtitle}</div>', unsafe_allow_html=True)


def client_ip() -> str | None:
    """Real client IP when behind nginx (X-Forwarded-For), else the socket address."""
    try:
        fwd = st.context.headers.get("X-Forwarded-For")
        if isinstance(fwd, str) and fwd:
            return fwd.split(",")[0].strip()[:64]
        ip = st.context.ip_address
        return ip[:64] if isinstance(ip, str) else None
    except Exception:
        return None


def current_user() -> User:
    """The signed-in user (set by app.py on every run)."""
    user = st.session_state.get("current_user")
    if user is None:
        st.error("Please sign in.")
        st.stop()
    return user


def current_actor() -> auth.Actor:
    return auth.Actor.from_user(current_user(), client_ip())


def require_admin() -> User:
    """Second line of defence: admin pages re-check the role themselves."""
    user = current_user()
    if not user.is_admin:
        st.error("You do not have permission to view this page.")
        st.stop()
    return user


def fmt_dt(dt) -> str:
    return dt.strftime("%Y-%m-%d %H:%M UTC") if dt else "—"
