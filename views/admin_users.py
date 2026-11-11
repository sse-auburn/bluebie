"""Admin: create, edit, deactivate, unlock, reset and delete accounts."""

import pandas as pd
import streamlit as st

from bluebie import auth, sessions
from bluebie.db import ROLES, utcnow
from bluebie.ui import current_actor, fmt_dt, page_header, require_admin

admin = require_admin()
actor = current_actor()

page_header("Manage users", "Create accounts, change roles, reset passwords and unlock users.")


def show_temp_password(email: str, password: str):
    """Shown once after create/reset. The password is never stored in plain text."""
    st.session_state["temp_pw_notice"] = (email, password)


if notice := st.session_state.pop("temp_pw_notice", None):
    email, pw = notice
    st.success(f"Temporary password for **{email}** — copy it now, it will not be shown again:")
    st.code(pw, language=None)
    st.caption("Send it to the user over a private channel. They must change it at first sign-in.")

if msg := st.session_state.pop("admin_flash", None):
    st.success(msg)


def flash(msg: str):
    st.session_state["admin_flash"] = msg


users = auth.list_users()
session_counts = sessions.active_session_counts()
now = utcnow()


def is_locked(u):
    return bool(u.locked_until and u.locked_until > now)


m1, m2, m3, m4 = st.columns(4)
m1.metric("Accounts", len(users))
m2.metric("Active", sum(u.is_active for u in users))
m3.metric("Admins", sum(u.is_admin and u.is_active for u in users))
m4.metric("Locked now", sum(is_locked(u) for u in users))

tab_list, tab_create = st.tabs(["Accounts", "➕ Create account"])

# ============================================================
# CREATE
# ============================================================
with tab_create:
    with st.form("create_user", clear_on_submit=True):
        c1, c2 = st.columns(2)
        new_email = c1.text_input("Email *")
        new_name = c2.text_input("Full name")
        new_role = c1.selectbox("Role", ROLES, help="Admins can manage all accounts and see the activity log.")
        pw_mode = c2.radio("Password", ["Generate a temporary password", "Set a password"])
        manual_pw = st.text_input(
            "Password (only if 'Set a password' is selected)", type="password",
            help=f"At least {auth.MIN_PASSWORD_LENGTH} characters, mixing letters with numbers or symbols.",
        )
        must_change = st.checkbox("Require password change at first sign-in", value=True)
        create = st.form_submit_button("Create account", type="primary")

    if create:
        generated = pw_mode.startswith("Generate")
        password = auth.generate_temp_password() if generated else manual_pw
        try:
            auth.create_user(actor, new_email, password, role=new_role, full_name=new_name,
                             must_change_password=must_change)
        except auth.AuthError as e:
            st.error(str(e))
        else:
            email = auth.normalize_email(new_email)
            if generated:
                show_temp_password(email, password)
            flash(f"Account {email} created.")
            st.rerun()

# ============================================================
# LIST + EDIT
# ============================================================
with tab_list:
    search = st.text_input("Search", placeholder="Filter by email or name").strip().lower()
    shown = [u for u in users if search in u.email or search in (u.full_name or "").lower()]

    def status(u):
        if not u.is_active:
            return "disabled"
        if is_locked(u):
            return "locked"
        if u.must_change_password:
            return "pending password change"
        return "active"

    st.dataframe(
        pd.DataFrame([{
            "Email": u.email,
            "Name": u.full_name,
            "Role": u.role,
            "Status": status(u),
            "Last sign-in": fmt_dt(u.last_login_at),
            "Sessions": session_counts.get(u.id, 0),
            "Created": fmt_dt(u.created_at),
        } for u in shown]),
        hide_index=True,
    )

    if not shown:
        st.stop()

    st.subheader("Edit account")

    by_id = {u.id: u for u in shown}
    sel_id = st.selectbox(
        "Account", list(by_id), format_func=lambda i: f"{by_id[i].email} ({by_id[i].role})",
    )
    u = by_id[sel_id]
    is_self = u.id == admin.id

    with st.form(f"edit_{u.id}"):
        c1, c2 = st.columns(2)
        e_email = c1.text_input("Email", u.email)
        e_name = c2.text_input("Full name", u.full_name)
        e_role = c1.selectbox("Role", ROLES, index=ROLES.index(u.role), disabled=is_self)
        e_active = c2.checkbox("Account active", value=u.is_active, disabled=is_self)
        if is_self:
            st.caption("You cannot change your own role or disable your own account.")
        save = st.form_submit_button("Save changes", type="primary")

    if save:
        try:
            auth.update_user(
                actor, u.id, email=e_email, full_name=e_name,
                role=None if is_self else e_role,
                is_active=None if is_self else e_active,
            )
        except auth.AuthError as e:
            st.error(str(e))
        else:
            flash("Changes saved.")
            st.rerun()

    a1, a2, a3, a4 = st.columns(4)

    with a1:
        st.markdown("**Reset password**")
        st.caption(
            "Use 'My account' to change your own password." if is_self else
            "Generates a new temporary password and signs the user out everywhere."
        )
        if st.button("Reset password", key=f"reset_{u.id}", disabled=is_self):
            pw = auth.generate_temp_password()
            auth.admin_set_password(actor, u.id, pw, must_change_password=True)
            show_temp_password(u.email, pw)
            st.rerun()

    with a2:
        st.markdown("**Unlock**")
        st.caption(
            f"Locked until {fmt_dt(u.locked_until)}." if is_locked(u)
            else "Account is not locked."
        )
        if st.button("Unlock account", key=f"unlock_{u.id}", disabled=not is_locked(u)):
            auth.unlock_user(actor, u.id)
            flash(f"{u.email} unlocked.")
            st.rerun()

    with a3:
        st.markdown("**Sign out everywhere**")
        n_sess = session_counts.get(u.id, 0)
        st.caption(f"{n_sess} saved browser session(s).")
        if st.button("End sessions", key=f"endsess_{u.id}", disabled=is_self or n_sess == 0):
            removed = sessions.revoke_all(u.id)
            auth.record_event("sessions_revoked", actor, u.email, f"{removed} session(s) by admin")
            flash(f"Signed {u.email} out of {removed} session(s).")
            st.rerun()

    with a4:
        st.markdown("**Delete**")
        st.caption("Permanent. Prefer deactivating to keep the account history.")
        confirm = st.checkbox(f"I want to delete {u.email}", key=f"del_confirm_{u.id}", disabled=is_self)
        if st.button("Delete account", key=f"del_{u.id}", type="secondary", disabled=is_self or not confirm):
            try:
                auth.delete_user(actor, u.id)
            except auth.AuthError as e:
                st.error(str(e))
            else:
                flash(f"{u.email} deleted.")
                st.rerun()
