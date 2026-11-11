"""Streamlit helpers shared by the entry point and the pages."""

from __future__ import annotations

import html
import json
import os

import streamlit as st

from . import auth
from .db import User

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(BASE_DIR, "assets")

APP_NAME = "BlueBie Yield Analyzer"
APP_TAGLINE = "AI-based blueberry detection and maturity assessment"
APP_ENV = os.environ.get("APP_ENV", "local").strip().lower()
APP_VERSION = os.environ.get("APP_VERSION", "dev").strip() or "dev"
ORG_NAME = os.environ.get("ORG_NAME", "Auburn University").strip()
CONTACT_EMAIL = (os.environ.get("CONTACT_EMAIL") or os.environ.get("ADMIN_EMAIL")
                 or "szr0099@auburn.edu").strip()

LOGO = os.path.join(ASSETS, "logo.svg")
ICON = os.path.join(ASSETS, "icon.svg")
FAVICON = os.path.join(ASSETS, "icon.png")

CSS = """
<style>
/* Always reserve scrollbar space so the layout never jumps sideways */
[data-testid="stMain"], section.main { overflow-y: scroll !important; scrollbar-gutter: stable; }

.bb-title { font-size: clamp(24px, 4vw, 36px); font-weight: 700; margin: 0 0 2px; line-height: 1.2; }
.bb-subtitle { font-size: clamp(14px, 2vw, 17px); opacity: .7; margin-bottom: 18px; }

.bb-hero h1 { font-size: clamp(28px, 4.5vw, 44px); line-height: 1.15; margin: 8px 0 10px; font-weight: 750; }
.bb-hero p.lead { font-size: 17px; opacity: .78; margin-bottom: 22px; max-width: 34em; }
.bb-feature { display: flex; gap: 12px; align-items: flex-start; margin: 12px 0; }
.bb-feature .ic { font-size: 20px; line-height: 1.4; }
.bb-feature b { display: block; }
.bb-feature span { opacity: .72; font-size: 14.5px; }

.bb-footer { margin-top: 48px; padding-top: 14px; border-top: 1px solid rgba(128,128,128,.25);
             font-size: 13px; opacity: .7; display: flex; flex-wrap: wrap; gap: 6px 18px; }
.bb-footer a { color: inherit; }
.bb-env { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 12px;
          font-weight: 600; background: #fab219; color: #1c2033; }
</style>
"""


def apply_branding() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def sidebar_logo() -> None:
    """Logo in the sidebar / top-left (signed-in pages; the sign-in page shows it large)."""
    st.logo(LOGO, icon_image=ICON, size="large")


def page_header(title: str, subtitle: str | None = None) -> None:
    st.markdown(f'<div class="bb-title">{html.escape(title)}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="bb-subtitle">{html.escape(subtitle)}</div>', unsafe_allow_html=True)


def footer() -> None:
    env = f'<span class="bb-env">{html.escape(APP_ENV.upper())}</span>' if APP_ENV != "production" else ""
    st.markdown(
        f'<div class="bb-footer">'
        f'<span>© {html.escape(ORG_NAME)}</span>'
        f'<span>{APP_NAME}</span>'
        f'<span>Contact: <a href="mailto:{html.escape(CONTACT_EMAIL)}">{html.escape(CONTACT_EMAIL)}</a></span>'
        f'<span>Version {html.escape(APP_VERSION)}</span>{env}'
        f'</div>',
        unsafe_allow_html=True,
    )


def run_js(script: str) -> None:
    """Runs a small script in the page (used only for the same-origin session calls)."""
    st.html(f"<script>{script}</script>", unsafe_allow_javascript=True)


def set_session_cookie(code: str) -> None:
    """Ask the server to turn a one-time code into the HttpOnly session cookie."""
    run_js(
        "fetch('/session/start', {method: 'POST', credentials: 'same-origin',"
        " headers: {'Content-Type': 'application/json'},"
        f" body: JSON.stringify({{code: {json.dumps(code)}}})}});"
    )


def clear_session_cookie() -> None:
    run_js("fetch('/session/end', {method: 'POST', credentials: 'same-origin'});")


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


def user_agent() -> str | None:
    try:
        ua = st.context.headers.get("User-Agent")
        return ua[:255] if isinstance(ua, str) else None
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
