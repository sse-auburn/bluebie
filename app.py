"""Entry point: database setup, sign-in, session checks and page navigation."""

import logging
import os
import time

import streamlit as st

st.set_page_config(
    page_title="Blueberry Detection and Maturity Assessment",
    page_icon="🫐",
    layout="wide",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("bluebie")

from bluebie import auth  # noqa: E402
from bluebie.db import init_db  # noqa: E402
from bluebie.ui import APP_ENV, CSS, client_ip, page_header  # noqa: E402

# Sign users out after this many minutes without any interaction
SESSION_IDLE_MINUTES = int(os.environ.get("SESSION_IDLE_MINUTES", "60"))

st.markdown(CSS, unsafe_allow_html=True)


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
    page_header("Service temporarily unavailable")
    st.error("The database is not reachable right now. Please try again in a few minutes.")
    st.stop()


# ============================================================
# SESSION
# ============================================================
def sign_out(reason: str | None = None):
    user = st.session_state.get("current_user")
    if user is not None and reason is None:
        auth.record_event("logout", auth.Actor.from_user(user, client_ip()))
    st.session_state.clear()
    if reason:
        st.session_state["signout_reason"] = reason


def start_session(user):
    st.session_state.clear()
    st.session_state["user_id"] = user.id
    st.session_state["pw_fp"] = auth.password_fingerprint(user)
    st.session_state["last_seen"] = time.time()


def load_session_user():
    """
    Re-reads the account from the database on every interaction, so role
    changes, deactivation and password resets take effect immediately.
    """

    user_id = st.session_state.get("user_id")
    if not user_id:
        return None

    if time.time() - st.session_state.get("last_seen", 0) > SESSION_IDLE_MINUTES * 60:
        sign_out("You were signed out after a period of inactivity.")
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
# SIGN-IN AND FORCED PASSWORD CHANGE
# ============================================================
def login_page():
    page_header("Please sign in to continue")

    _, middle, _ = st.columns([1, 2, 1])

    with middle:
        if reason := st.session_state.pop("signout_reason", None):
            st.info(reason)

        with st.form("login_form"):
            email = st.text_input("Email", placeholder="you@example.com", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary")

        if submitted:
            try:
                user = auth.authenticate(email, password, ip=client_ip())
            except auth.AuthError as e:
                st.error(str(e))
            else:
                start_session(user)
                st.rerun()
                
        st.caption("Don't have an account or forgot your password? Contact Dr. Sushan Ru at szr0098@auburn.edu")

def forced_password_change_page(user):
    page_header("Choose a new password")

    _, middle, _ = st.columns([1, 2, 1])

    with middle:
        st.info(
            "You signed in with a temporary password. Please choose your own password to continue."
        )
        with st.form("force_pw_form"):
            current = st.text_input("Temporary password", type="password", autocomplete="current-password")
            new = st.text_input(
                "New password", type="password", autocomplete="new-password",
                help=f"At least {auth.MIN_PASSWORD_LENGTH} characters, mixing letters with numbers or symbols.",
            )
            confirm = st.text_input("Confirm new password", type="password", autocomplete="new-password")
            submitted = st.form_submit_button("Save password", type="primary")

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
                    st.rerun()

        st.button("Sign out", on_click=sign_out)


# ============================================================
# ROUTING
# ============================================================
user = load_session_user()

if user is None:
    login_page()
    st.stop()

if user.must_change_password:
    forced_password_change_page(user)
    st.stop()

pages = {
    "Analysis": [
        st.Page("views/analyzer.py", title="Blueberry analysis", icon="🫐", default=True),
    ],
    "Account": [
        st.Page("views/account.py", title="My account", icon="👤", url_path="account"),
    ],
}

if user.is_admin:
    pages["Administration"] = [
        st.Page("views/admin_users.py", title="Manage users", icon="🛠️", url_path="admin-users"),
        st.Page("views/admin_activity.py", title="Activity log", icon="📜", url_path="admin-activity"),
    ]

with st.sidebar:
    if APP_ENV == "staging":
        st.warning("**STAGING** — test environment. Data here may be reset.")
    st.write(f"Signed in as **{user.display_name}**")
    st.caption(f"Role: {user.role}")
    st.button("Sign out", on_click=sign_out)
    st.divider()

st.navigation(pages).run()
