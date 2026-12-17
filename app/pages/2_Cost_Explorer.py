"""Module 2: Cost Explorer."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from finops import aws_clients, config, cost_data, ui  # noqa: E402

ui.page_setup("Cost Explorer", "Module 2: where the money goes, trends, anomalies and forecast")

source = st.radio("Data source", ["Simulated billing history (6 months)",
                                  "Floci Cost Explorer API (live)"], horizontal=True)

# ----------------------------------------------------------------- Floci live
if source.startswith("Floci"):
    ui.source(config.SOURCE_FLOCI)
    st.info("Floci's GetCostAndUsage prices the resources that exist inside the emulator for "
            "the time they have been running. The seeded instances were only created today, so "
            "the amounts are tiny. This view proves the API call works; the analysis below uses "
            "the simulated history.")
    if not aws_clients.floci_is_up():
        st.error("Floci is not running.")
        st.stop()
    c1, c2 = st.columns(2)
    days = c1.slider("Days to look back", 1, 30, 7)
    group = c2.selectbox("Group by (DIMENSION)", ["SERVICE", "REGION", "USAGE_TYPE",
                                                  "INSTANCE_TYPE"])
    start, end = cost_data.floci_ce_window(days)
    try:
        df, raw = cost_data.floci_cost_and_usage(start, end, "DAILY", group)
    except Exception as e:  # show the error instead of crashing
        st.error(f"Floci returned an error: {e}")
        st.stop()
    nonzero = df[df["cost_usd"] > 0]
    st.metric("Total cost returned", f"${df['cost_usd'].sum():.6f}")
    st.dataframe(nonzero if not nonzero.empty else df, hide_index=True, width="stretch",
                 column_config={"cost_usd": st.column_config.NumberColumn(format="$%.8f")})
    with st.expander("Raw response"):
        st.json(raw["ResultsByTime"][-1] if raw["ResultsByTime"] else raw)

    st.subheader("Cost allocation tags on the resources in Floci")
    st.caption("Resource Groups Tagging API (GetResources) and Cost Explorer GetTags.")
    try:
        tag_df, ce_tags = cost_data.floci_tag_check()
    except Exception as e:  # noqa: BLE001
        st.error(f"Floci returned an error: {e}")
        st.stop()
    if tag_df.empty:
        st.warning("No tagged resources in Floci yet. Run scripts/seed_floci.py first.")
    else:
        missing = tag_df[tag_df["missing_tags"] != ""]
        t1, t2, t3 = st.columns(3)
        t1.metric("Resources found", len(tag_df))
        t2.metric("Missing at least one tag", len(missing))
        t3.metric("Tag keys Cost Explorer knows", len(ce_tags))
        st.dataframe(missing if not missing.empty else tag_df, hide_index=True,
                     width="stretch")
    st.stop()

# ---------------------------------------------------------------- simulated
bill = ui.billing()
ui.source(config.SOURCE_SIMULATED)

with st.sidebar:
    st.markdown("### Filters")
    min_d, max_d = bill["date"].min().date(), bill["date"].max().date()
    dates = st.date_input("Date range", (pd.Timestamp("2026-06-01").date(), max_d),
                          min_value=min_d, max_value=max_d)
    depts = st.multiselect("Department", sorted(bill["department"].unique()))
    services = st.multiselect("Service", sorted(bill["service"].unique()))
    regions = st.multiselect("Region", sorted(bill["region"].unique()))
    envs = st.multiselect("Environment", sorted(bill["environment"].unique()))

start, end = (dates if isinstance(dates, tuple) and len(dates) == 2 else (min_d, max_d))
df = cost_data.filter_billing(bill, start, end, department=depts, service=services,
                              region=regions, environment=envs)
if df.empty:
    st.warning("No cost matches these filters.")
    st.stop()

c1, c2 = st.columns(2)
group_label = c1.selectbox("Group by", list(cost_data.GROUP_BY_OPTIONS), index=0)
gran = c2.radio("Granularity", ["Monthly", "Daily"], horizontal=True)
group_col = cost_data.GROUP_BY_OPTIONS[group_label]

total = df["cost"].sum()
full = df[df["month"] < "2026-12"]
months = full["month"].nunique()
k1, k2, k3, k4 = st.columns(4)
k1.metric("Total in range", ui.money(total))
k2.metric("Average full month", ui.money(full.groupby("month")["cost"].sum().mean()) if months else "n/a")
top = df.groupby(group_col)["cost"].sum().sort_values(ascending=False)
k3.metric(f"Top {group_label.lower()}", str(top.index[0]), ui.money(top.iloc[0]), delta_color="off")
k4.metric("Untagged spend", ui.money(df.loc[df["department"] == "(untagged)", "cost"].sum()))

data = cost_data.cost_by(df, group_col, gran)
if group_col == "resource_name":
    keep = top.head(12).index
    data[group_col] = data[group_col].where(data[group_col].isin(keep), "Other")
    data = data.groupby(["period", group_col], as_index=False)["cost"].sum()
chart = px.bar if gran == "Monthly" else px.area
fig = chart(data, x="period", y="cost", color=group_col,
            title=f"Cost by {group_label.lower()} ({gran.lower()})",
            labels={"cost": "USD", "period": ""})
st.plotly_chart(fig, width="stretch")
if gran == "Monthly":
    st.caption("2026-12 covers 1 to 14 December only.")

a, b = st.columns(2)
with a:
    st.subheader(f"Share by {group_label.lower()}")
    st.plotly_chart(px.pie(top.reset_index(), names=group_col, values="cost", hole=0.45),
                    width="stretch")
with b:
    st.subheader("Last two full months")
    mom = cost_data.month_over_month(df, group_col)
    if not mom.empty:
        st.dataframe(mom, width="stretch", column_config={
            c: st.column_config.NumberColumn(format="$%.2f") for c in mom.columns[:3]
        } | {"change_pct": st.column_config.NumberColumn("change %", format="%.1f%%")})

st.subheader("Cost anomalies")
st.caption("A day is flagged when its cost is more than 3 standard deviations above the "
           "previous 14 days and at least $10 higher than normal.")
anom = cost_data.detect_anomalies(df, "service")
if anom.empty:
    st.success("No anomalies in this range.")
else:
    st.dataframe(anom, hide_index=True, width="stretch", column_config={
        "cost": st.column_config.NumberColumn(format="$%.2f"),
        "expected": st.column_config.NumberColumn(format="$%.2f"),
        "extra_cost": st.column_config.NumberColumn(format="$%.2f"),
        "z_score": st.column_config.NumberColumn(format="%.1f"),
    })
    svc = st.selectbox("Show daily cost for", anom["service"].unique())
    daily = df[df["service"] == svc].groupby("date")["cost"].sum().reset_index()
    fig = px.line(daily, x="date", y="cost", title=f"{svc} daily cost", labels={"cost": "USD"})
    for d in anom.loc[anom["service"] == svc, "date"]:
        fig.add_vline(x=pd.Timestamp(d), line_dash="dot", line_color="red")
    st.plotly_chart(fig, width="stretch")

st.subheader("Forecast")
fc, slope = cost_data.forecast_monthly(df, months_ahead=3)
hist = df.groupby("month")["cost"].sum().reset_index()
hist = hist[hist["month"] < fc["month"].min()]
fig = go.Figure()
fig.add_bar(x=hist["month"], y=hist["cost"], name="Actual")
fig.add_bar(x=fc["month"], y=fc["forecast"], name="Forecast", marker_color="#9ab6d9",
            error_y=dict(type="data", symmetric=False, array=fc["high"] - fc["forecast"],
                         arrayminus=fc["forecast"] - fc["low"]))
fig.update_layout(title="Monthly cost with 3 month forecast", yaxis_title="USD")
st.plotly_chart(fig, width="stretch")
st.caption(f"Straight-line trend on the last 90 days of daily cost (about "
           f"{ui.md_money(slope * 30)} more per month). December includes the 14 days already "
           "spent. The bars show a rough 95% range.")

st.subheader("Tag coverage")
st.dataframe(cost_data.tag_coverage(df), hide_index=True, column_config={
    "untagged_cost": st.column_config.NumberColumn(format="$%.2f"),
    "untagged_pct": st.column_config.NumberColumn(format="%.1f%%")})

st.download_button("Download filtered cost data (CSV)", df.drop(columns=["month"]).to_csv(
    index=False).encode(), "cost_explorer_export.csv", "text/csv")
