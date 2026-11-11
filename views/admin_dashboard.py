"""Admin: usage at a glance."""

from datetime import timedelta

import altair as alt
import pandas as pd
import streamlit as st

from bluebie import analyses
from bluebie.db import utcnow
from bluebie.detection import model_backend
from bluebie.ui import APP_VERSION, fmt_dt, page_header, require_admin

require_admin()

page_header("Dashboard", "How the analyzer is being used.")

period = st.segmented_control(
    "Period", [7, 30, 90, 365], default=30, format_func=lambda d: f"{d} days",
    label_visibility="collapsed",
) or 30

stats = analyses.usage_stats(period)

# One series per chart -> one hue; stepped for the active theme
try:
    dark = st.context.theme.type == "dark"
except Exception:
    dark = False
SERIES = "#3987e5" if dark else "#2a78d6"


def fill_days(pairs: dict, days: int) -> pd.DataFrame:
    """Continuous daily axis: days with no activity show as 0, not as a gap."""
    end = utcnow().date()   # activity timestamps are UTC
    idx = [end - timedelta(days=i) for i in range(days - 1, -1, -1)]
    return pd.DataFrame({"day": pd.to_datetime(idx), "value": [pairs.get(str(d), 0) for d in idx]})


def bar_chart(df: pd.DataFrame, title: str, value_title: str):
    n = len(df)
    chart = (
        alt.Chart(df, title=alt.Title(title, anchor="start", fontSize=14, fontWeight=600))
        .mark_bar(
            color=SERIES,
            cornerRadiusTopLeft=4, cornerRadiusTopRight=4,
            # thin marks with a visible gap between neighbours
            width=alt.RelativeBandSize(0.7) if n <= 90 else alt.RelativeBandSize(0.9),
        )
        .encode(
            x=alt.X("yearmonthdate(day):T", title=None, axis=alt.Axis(grid=False, format="%b %d", labelOverlap=True)),
            y=alt.Y("value:Q", title=None,
                    # integer ticks; an all-zero period still gets a 0..1 axis
                    scale=alt.Scale(domain=[0, max(1, int(df["value"].max()))], nice=True),
                    axis=alt.Axis(tickMinStep=1, format="d", gridOpacity=0.35, domain=False)),
            tooltip=[alt.Tooltip("day:T", title="Date", format="%a %b %d, %Y"),
                     alt.Tooltip("value:Q", title=value_title, format=",")],
        )
        .properties(height=220)
    )
    st.altair_chart(chart, width="stretch")


# ============================================================
# HEADLINE NUMBERS
# ============================================================
per_day = {d: n for d, n, _, _ in stats["per_day"]}
green = sum(g for _, _, g, _ in stats["per_day"])
ripe = sum(r for _, _, _, r in stats["per_day"])

with st.container(border=True):
    a, b, c, d = st.columns(4)
    a.metric("Analyses", f"{sum(per_day.values()):,}", help=f"Images analysed in the last {period} days")
    b.metric("Active users", stats["active_users"], help="Accounts that analysed at least one image")
    c.metric("Berries counted", f"{green + ripe:,}",
             help=f"{green:,} immature + {ripe:,} mature, at confidence {analyses.DEFAULT_CONF:.2f}")
    d.metric("Avg. analysis time", f"{stats['avg_seconds']:.1f} s")
    st.caption(f"All time: {stats['all_time_analyses']:,} analyses · {stats['accounts']} accounts · "
               f"model backend: {model_backend()} · version {APP_VERSION}")

# ============================================================
# TRENDS
# ============================================================
bar_chart(fill_days(per_day, period), "Analyses per day", "Analyses")

logins = {}
failed = {}
for day, action, n in stats["logins"]:
    if action == "login":
        logins[day] = logins.get(day, 0) + n
    else:
        failed[day] = failed.get(day, 0) + n

left, right = st.columns(2)
with left:
    bar_chart(fill_days(logins, period), "Successful sign-ins per day", "Sign-ins")
with right:
    bar_chart(fill_days(failed, period), "Failed or blocked sign-ins per day", "Failed sign-ins")
    if sum(failed.values()) > 10 * max(1, sum(logins.values())):
        st.warning("Unusually many failed sign-ins - check the activity log.")

# ============================================================
# TOP USERS (table view)
# ============================================================
st.subheader("Most active users")
if stats["top_users"]:
    st.dataframe(
        pd.DataFrame([{"User": e, "Analyses": n, "Berries counted": b, "Last analysis": fmt_dt(last)}
                      for e, n, b, last in stats["top_users"]]),
        hide_index=True, width="stretch",
    )
else:
    st.caption("No analyses in this period.")
