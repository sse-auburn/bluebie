"""Saved analyses: browse, recount at any threshold, preview, export, delete."""

from datetime import datetime, time, timedelta

import pandas as pd
import streamlit as st

from bluebie import analyses
from bluebie.db import utcnow
from bluebie.detection import CONF_FLOOR, decode_jpeg, draw_detections, filter_dets
from bluebie.ui import current_actor, current_user, page_header

user = current_user()
actor = current_actor()

page_header("History",
            "Every image you analyse is saved here. Counts are recalculated for the threshold you pick.")

# ============================================================
# FILTERS
# ============================================================
f1, f2, f3 = st.columns([2, 1.3, 1.2])
today = utcnow().date()   # stored times are UTC
period = f1.date_input("Date range (UTC)", (today - timedelta(days=30), today), max_value=today)
conf = f2.slider("Confidence threshold", CONF_FLOOR, 0.95, analyses.DEFAULT_CONF, 0.05)
all_users = f3.toggle("All users", help="Admins only: include everyone's analyses.") if user.is_admin else False

if isinstance(period, tuple) and len(period) == 2:
    start, end = period
else:  # user is midway through picking a range
    start = end = period[0] if isinstance(period, tuple) else period
since = datetime.combine(start, time.min)
until = datetime.combine(end + timedelta(days=1), time.min)

rows = analyses.list_analyses(None if all_users else user.id, since=since, until=until)

if not rows:
    st.info("No analyses in this period. Analysed images appear here automatically.")
    st.stop()

data = analyses.to_csv_rows(rows, conf)
df = pd.DataFrame(data)

m1, m2, m3, m4 = st.columns(4)
m1.metric("Images", len(df))
m2.metric("🟢 Immature", int(df["Immature"].sum()))
m3.metric("🔴 Mature", int(df["Mature"].sum()))
m4.metric("Total berries", int(df["Total"].sum()))

shown_cols = ["Date (UTC)"] + (["User"] if all_users else []) + ["Image", "Immature", "Mature", "Total"]
event = st.dataframe(
    df[shown_cols], hide_index=True, width="stretch",
    on_select="rerun", selection_mode="multi-row", key="history_table",
)
selected = [rows[i] for i in event.selection.rows]

c1, c2, _ = st.columns([1, 1, 2])
c1.download_button(
    "⬇️ Export CSV", df.to_csv(index=False).encode("utf-8"),
    file_name=f"blueberry_history_{start}_{end}.csv", mime="text/csv", width="stretch",
)

with c2.popover(f"🗑️ Delete selected ({len(selected)})", disabled=not selected, width="stretch"):
    st.write(f"Permanently delete {len(selected)} saved analysis record(s)? "
             "This cannot be undone.")
    if st.button("Delete", type="primary"):
        n = analyses.delete_analyses(actor, [r.id for r in selected], is_admin=user.is_admin)
        st.session_state.pop("history_table", None)
        st.toast(f"Deleted {n} record(s).")
        st.rerun()

st.caption("Select rows to preview them or to delete them.")

# ============================================================
# PREVIEW
# ============================================================
if selected:
    r = selected[0]
    got = analyses.get_preview(r.id, None if user.is_admin else user.id)
    if got:
        jpeg, scale = got
        boxes, labels = filter_dets(r.raw, conf)
        img = draw_detections(decode_jpeg(jpeg), boxes, labels, scale)
        g, m = int((labels == 0).sum()), int((labels == 1).sum())
        st.subheader(r.filename)
        p1, p2 = st.columns([3, 1])
        p1.image(img[:, :, ::-1], width="stretch",
                 caption=f"Preview · green boxes = immature, red boxes = mature · confidence ≥ {conf:.2f}")
        with p2:
            st.metric("🟢 Immature", g)
            st.metric("🔴 Mature", m)
            st.metric("Total", g + m)
            st.caption(f"{r.width}×{r.height}px · {r.created_at:%Y-%m-%d %H:%M} UTC"
                       + (f" · {r.user_email}" if all_users else ""))
        if len(selected) > 1:
            st.caption(f"Showing the first of {len(selected)} selected images.")
