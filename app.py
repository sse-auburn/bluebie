"""Entry point: database setup, sign-in, session checks and page navigation.

Production runs it through server.py (`streamlit run server.py`), which adds the
session-cookie routes, /healthz and model warm-up. `streamlit run app.py` still
works for quick local checks (sessions then do not survive a page refresh).
"""

import html
import logging
import os
import time

import streamlit as st

from bluebie.ui import FAVICON

st.set_page_config(
    page_title="BlueBie Yield Analyzer",
    page_icon=FAVICON,
    layout="wide",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("bluebie")

from bluebie import auth, sessions  # noqa: E402
from bluebie.db import init_db  # noqa: E402
from bluebie.ui import (  # noqa: E402
    APP_ENV, APP_NAME, APP_TAGLINE, CONTACT_EMAIL, LOGO, apply_branding,
    clear_session_cookie, client_ip, footer, set_session_cookie, sidebar_logo, user_agent,
)

# In-tab inactivity limit (sessions with "Keep me signed in" are exempt)
SESSION_IDLE_MINUTES = int(os.environ.get("SESSION_IDLE_MINUTES", "60"))

apply_branding()


# ============================================================
# DATABASE
# ============================================================
@st.cache_resource(show_spinner="Connecting to the database...")
def _init_database():
    init_db(retries=5)
    return True


try:
    _init_database()
except Exception:
    log.exception("Database initialisation failed")
    st.title("Service temporarily unavailable")
    st.error("The database is not reachable right now. Please try again in a few minutes.")
    st.stop()


# ============================================================
# SESSION
# ============================================================
def sign_out(reason: str | None = None):
    user = st.session_state.get("current_user")
    token = st.session_state.get("session_token")
    if user is not None and reason is None:
        auth.record_event("logout", auth.Actor.from_user(user, client_ip()))
    sessions.revoke(token)
    st.session_state.clear()
    # the cookie in this tab's connection is now dead; also remove it from the browser
    st.session_state["clear_cookie"] = True
    st.session_state["no_cookie_login"] = True
    if reason:
        st.session_state["signout_reason"] = reason


def start_session(user, token=None, persistent=False):
    st.session_state.clear()
    st.session_state["user_id"] = user.id
    st.session_state["pw_fp"] = auth.password_fingerprint(user)
    st.session_state["last_seen"] = time.time()
    st.session_state["session_token"] = token
    st.session_state["persistent"] = persistent


def restore_from_cookie():
    """New browser tab / page refresh: sign in from the HttpOnly session cookie."""
    if st.session_state.get("no_cookie_login"):
        return None
    try:
        token = st.context.cookies.get(sessions.COOKIE_NAME)
    except Exception:
        token = None
    if not isinstance(token, str) or not token:
        return None
    user = sessions.resolve_token(token)
    if user is None:
        st.session_state["clear_cookie"] = True
        return None
    start_session(user, token=token, persistent=True)
    return user


def load_session_user():
    """
    Re-reads the account from the database on every interaction, so role
    changes, deactivation and password resets take effect immediately.
    """

    user_id = st.session_state.get("user_id")
    if not user_id:
        if restore_from_cookie() is None:
            return None
        user_id = st.session_state["user_id"]

    token = st.session_state.get("session_token")
    idle = time.time() - st.session_state.get("last_seen", 0) > SESSION_IDLE_MINUTES * 60
    if idle and not st.session_state.get("persistent"):
        sign_out("You were signed out after a period of inactivity.")
        return None

    if token and not sessions.touch(token):
        sign_out("Your session has ended. Please sign in again.")
        return None

    user = auth.get_user(user_id)
    if user is None or not user.is_active:
        sign_out("Your account is no longer active.")
        return None

    if auth.password_fingerprint(user) != st.session_state.get("pw_fp"):
        sign_out("Your password was changed. Please sign in again.")
        return None

    st.session_state["last_seen"] = time.time()
    st.session_state["current_user"] = user
    return user


# ============================================================
# SIGN-IN PAGE
# ============================================================
FEATURES = [
    ("🫐", "Detect and count berries",
     "A YOLO11 model finds every berry in a plant photo and separates mature from immature fruit."),
    ("📦", "Batch analysis",
     "Upload many photos at once and get a per-image count table as CSV."),
    ("🗂️", "Your history",
     "Every analysis is saved to your account, so you can revisit results and export them later."),
]


def login_page():
    if st.session_state.pop("clear_cookie", False):
        clear_session_cookie()

    st.write("")
    left, gap, right = st.columns([1.25, 0.15, 1], vertical_alignment="center")

    with left:
        st.image(LOGO, width=260)
        st.markdown(
            '<div class="bb-hero">'
            "<h1>Know your crop before harvest.</h1>"
            f'<p class="lead">{html.escape(APP_TAGLINE)} - upload a photo of a blueberry bush and '
            "get mature and immature berry counts in seconds.</p>"
            + "".join(
                f'<div class="bb-feature"><div class="ic">{ic}</div>'
                f"<div><b>{html.escape(t)}</b><span>{html.escape(d)}</span></div></div>"
                for ic, t, d in FEATURES
            )
            + "</div>",
            unsafe_allow_html=True,
        )

    with right:
        with st.container(border=True):
            st.subheader("Sign in")
            if APP_ENV == "staging":
                st.warning("**Staging** — test environment. Data here may be reset.")
            if reason := st.session_state.pop("signout_reason", None):
                st.info(reason)

            with st.form("login_form", border=False):
                email = st.text_input("Email", placeholder="you@example.com", autocomplete="username")
                password = st.text_input("Password", type="password", autocomplete="current-password")
                remember = st.checkbox(
                    "Keep me signed in for 30 days",
                    help="Don't use this on shared or public computers.",
                )
                submitted = st.form_submit_button("Sign in", type="primary", width="stretch")

            if submitted:
                try:
                    user = auth.authenticate(email, password, ip=client_ip())
                except auth.AuthError as e:
                    st.error(str(e))
                else:
                    start_session(user, persistent=remember)
                    st.session_state["pending_handoff"] = sessions.create_handoff(
                        user, remember, ip=client_ip(), user_agent=user_agent())
                    st.rerun()

            st.caption(
                f"No account yet, or forgot your password? "
                f"[Request access]({_mailto('Access request')}) from an administrator."
            )

    footer()


def _mailto(subject: str) -> str:
    from urllib.parse import quote
    return f"mailto:{CONTACT_EMAIL}?subject={quote(f'{APP_NAME}: {subject}')}"


def forced_password_change_page(user):
    _, middle, _ = st.columns([1, 1.4, 1])

    with middle:
        st.image(LOGO, width=200)
        with st.container(border=True):
            st.subheader("Choose a new password")
            st.info("You signed in with a temporary password. Please choose your own password to continue.")
            with st.form("force_pw_form", border=False):
                current = st.text_input("Temporary password", type="password", autocomplete="current-password")
                new = st.text_input(
                    "New password", type="password", autocomplete="new-password",
                    help=f"At least {auth.MIN_PASSWORD_LENGTH} characters, mixing letters with numbers or symbols.",
                )
                confirm = st.text_input("Confirm new password", type="password", autocomplete="new-password")
                submitted = st.form_submit_button("Save password", type="primary", width="stretch")

            if submitted:
                if new != confirm:
                    st.error("The new passwords do not match.")
                else:
                    try:
                        updated = auth.change_own_password(user.id, current, new, ip=client_ip())
                    except auth.AuthError as e:
                        st.error(str(e))
                    else:
                        st.session_state["pw_fp"] = auth.password_fingerprint(updated)
                        sessions.refresh_fingerprint(st.session_state.get("session_token"), updated)
                        st.rerun()

            st.button("Sign out", on_click=sign_out)
    footer()


# ============================================================
# ROUTING
# ============================================================
user = load_session_user()

if user is None:
    login_page()
    st.stop()

# Just signed in: let the browser fetch its HttpOnly session cookie
if code := st.session_state.pop("pending_handoff", None):
    set_session_cookie(code)

if user.must_change_password:
    forced_password_change_page(user)
    st.stop()

sidebar_logo()

pages = {
    "Analysis": [
        st.Page("views/analyzer.py", title="Analyze images", icon="🫐", default=True),
        st.Page("views/history.py", title="History", icon="🗂️", url_path="history"),
    ],
    "Account": [
        st.Page("views/account.py", title="My account", icon="👤", url_path="account"),
    ],
}

if user.is_admin:
    pages["Administration"] = [
        st.Page("views/admin_dashboard.py", title="Dashboard", icon="📊", url_path="admin-dashboard"),
        st.Page("views/admin_users.py", title="Manage users", icon="🛠️", url_path="admin-users"),
        st.Page("views/admin_activity.py", title="Activity log", icon="📜", url_path="admin-activity"),
    ]

with st.sidebar:
    if APP_ENV == "staging":
        st.warning("**STAGING** — test environment. Data here may be reset.")
    st.markdown(f"**{html.escape(user.display_name)}**  \n"
                f"<small>{html.escape(user.email)} · {user.role}</small>", unsafe_allow_html=True)
    st.button("Sign out", on_click=sign_out, width="stretch")
    st.divider()

st.navigation(pages).run()
footer()
