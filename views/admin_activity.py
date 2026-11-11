"""Admin: sign-ins, analyses and account changes."""

import pandas as pd
import streamlit as st

from bluebie import auth
from bluebie.ui import fmt_dt, page_header, require_admin

require_admin()

page_header("Activity log", "Sign-ins, analyses and account changes.")

c1, c2, c3 = st.columns([2, 2, 1])
action = c1.selectbox("Action", ["(all)"] + auth.activity_actions())
search = c2.text_input("User / target contains")
limit = c3.selectbox("Rows", [100, 500, 2000], index=1)

rows = auth.recent_activity(
    limit=limit,
    action=None if action == "(all)" else action,
    search=search or None,
)

df = pd.DataFrame([{
    "Time": fmt_dt(r.created_at),
    "User": r.actor or "",
    "Action": r.action,
    "Target": r.target or "",
    "Details": r.details or "",
    "IP": r.ip or "",
} for r in rows], columns=["Time", "User", "Action", "Target", "Details", "IP"])

st.dataframe(df, hide_index=True)

st.download_button(
    "⬇️ Download as CSV", df.to_csv(index=False).encode("utf-8"),
    file_name="activity_log.csv", mime="text/csv", disabled=df.empty,
)
