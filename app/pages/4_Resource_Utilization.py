"""Module 10: Resource Utilization and Rightsizing."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402

from finops import ui, utilization  # noqa: E402

ui.page_setup("Resource Utilization and Rightsizing",
              "Module 10: CPU, memory and network for every server, 1 to 14 December 2026")

util, src = ui.utilization_data()
ui.source(src)
summary = ui.utilization_summary()
prices = ui.prices()

st.caption(
    "Status uses CPU, memory, network and the time pattern together. A server is never "
    "called unnecessary because of low CPU alone."
)

counts = summary["status"].value_counts()
cols = st.columns(len(counts))
for col, (status, n) in zip(cols, counts.items()):
    col.metric(status, int(n))

c1, c2 = st.columns(2)
dept = c1.multiselect("Department", sorted(summary["department"].unique()))
status = c2.multiselect("Status", sorted(summary["status"].unique()))
view = summary
if dept:
    view = view[view["department"].isin(dept)]
if status:
    view = view[view["status"].isin(status)]


def monthly(row, itype):
    key = (row["service_code"], row["region"], itype)
    return prices[key][0] * 730 if itype and key in prices else None


view = view.copy()
view["current_monthly"] = view.apply(lambda r: monthly(r, r["instance_type"]), axis=1)
view["suggested_monthly"] = view.apply(lambda r: monthly(r, r["suggested_type"]), axis=1)
view["monthly_change"] = view["suggested_monthly"] - view["current_monthly"]

st.dataframe(
    view[["resource_name", "instance_type", "department", "environment", "avg_cpu", "p95_cpu",
          "max_cpu", "avg_mem", "max_mem", "avg_net_mb", "low_cpu_hours_pct", "status",
          "suggested_type", "current_monthly", "monthly_change", "reason"]],
    hide_index=True, width="stretch",
    column_config={
        "avg_cpu": st.column_config.ProgressColumn("Avg CPU", format="%.0f%%", min_value=0, max_value=100),
        "p95_cpu": st.column_config.NumberColumn("p95 CPU", format="%.0f%%"),
        "max_cpu": st.column_config.NumberColumn("Max CPU", format="%.0f%%"),
        "avg_mem": st.column_config.ProgressColumn("Avg memory", format="%.0f%%", min_value=0, max_value=100),
        "max_mem": st.column_config.NumberColumn("Max memory", format="%.0f%%"),
        "avg_net_mb": st.column_config.NumberColumn("Network MB/h", format="%.1f"),
        "low_cpu_hours_pct": st.column_config.NumberColumn("Hours under 5% CPU", format="%.0f%%"),
        "current_monthly": st.column_config.NumberColumn("Monthly cost", format="$%.2f"),
        "monthly_change": st.column_config.NumberColumn("Change if resized", format="$%.2f"),
    })

st.plotly_chart(px.scatter(
    summary, x="p95_cpu", y="max_mem", color="status", hover_name="resource_name",
    size=summary["avg_net_mb"].clip(lower=5) ** 0.5,
    labels={"p95_cpu": "p95 CPU %", "max_mem": "Max memory %"},
    title="Every server: CPU vs memory (bubble size = network traffic)"),
    width="stretch")

st.subheader("Look at one server")
name = st.selectbox("Server", summary["resource_name"].sort_values())
rid = summary.loc[summary["resource_name"] == name, "resource_id"].iloc[0]
one = util[util["resource_id"] == rid].sort_values("timestamp")
row = summary[summary["resource_id"] == rid].iloc[0]
st.markdown(f"**{row['status']}**: {row['reason']}")
fig = px.line(one, x="timestamp", y=["cpu_pct", "mem_pct"],
              labels={"value": "%", "timestamp": "", "variable": ""},
              color_discrete_map={"cpu_pct": "#1f77b4", "mem_pct": "#ff7f0e"},
              title=f"{name} ({row['instance_type']}) hourly CPU and memory")
fig.add_hline(y=utilization.OVER_P95_CPU, line_dash="dot", annotation_text="downsize limit (p95 40%)",
              annotation_position="bottom left")
st.plotly_chart(fig, width="stretch")

with st.expander("Rules used"):
    st.markdown(f"""
- **Idle**: average CPU under {utilization.IDLE_AVG_CPU}%, max CPU under {utilization.IDLE_MAX_CPU}% and network under {utilization.IDLE_AVG_NET_MB} MB per hour.
- **Under-provisioned**: average memory over {utilization.UNDER_AVG_MEM}%, or p95 CPU over {utilization.UNDER_P95_CPU}% with average over 60%.
- **Bursty**: average CPU under {utilization.BURSTY_AVG_CPU}% but p95 over {utilization.BURSTY_P95_CPU}%. Keep the size.
- **Off-hours idle**: under {utilization.LOW_CPU_HOUR}% CPU for at least {utilization.SCHEDULE_LOW_SHARE}% of hours. Suggest a schedule.
- **Over-provisioned**: p95 CPU under {utilization.OVER_P95_CPU}% and memory never over {utilization.OVER_MAX_MEM}%. Suggest one size smaller.
- Everything else is **right-sized**.
""")
