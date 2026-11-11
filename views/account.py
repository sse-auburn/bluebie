"""The signed-in user's own account: details and password change."""

import streamlit as st

from bluebie import auth
from bluebie.ui import client_ip, current_user, fmt_dt

user = current_user()

st.title("👤 My account")

c1, c2 = st.columns(2)
c1.text_input("Email", user.email, disabled=True)
c2.text_input("Name", user.full_name or "—", disabled=True)
c1.text_input("Role", user.role, disabled=True)
c2.text_input("Last sign-in", fmt_dt(user.last_login_at), disabled=True)
st.caption("To change your email, name or role, contact an administrator.")

st.subheader("Change password")

with st.form("change_pw", clear_on_submit=True):
    current = st.text_input("Current password", type="password", autocomplete="current-password")
    new = st.text_input(
        "New password", type="password", autocomplete="new-password",
        help=f"At least {auth.MIN_PASSWORD_LENGTH} characters, mixing letters with numbers or symbols.",
    )
    confirm = st.text_input("Confirm new password", type="password", autocomplete="new-password")
    submitted = st.form_submit_button("Update password", type="primary")

if submitted:
    if new != confirm:
        st.error("The new passwords do not match.")
    else:
        try:
            updated = auth.change_own_password(user.id, current, new, ip=client_ip())
        except auth.AuthError as e:
            st.error(str(e))
        else:
            # keep this session signed in; other sessions of this user are ended
            st.session_state["pw_fp"] = auth.password_fingerprint(updated)
            st.success("Password updated.")
