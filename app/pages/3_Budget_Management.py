"""Module 9: Budget Management."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from finops import aws_clients, budgets, config, cost_data, ui  # noqa: E402

ui.page_setup("Budget Management", "Module 9: budgets, alerts at 50/80/100% and month-end forecast")

bill = ui.billing()

st.subheader("Budgets")
st.caption("Values from the brief. Change them here and save them to Floci with the button below.")
cols = st.columns(6)
org_budget = cols[0].number_input("Organization", value=config.ORG_MONTHLY_BUDGET, step=100.0)
dept_budgets = {}
for col, (dept, amount) in zip(cols[1:], config.DEPARTMENT_BUDGETS.items()):
    dept_budgets[dept] = col.number_input(dept, value=amount, step=50.0)
if sum(dept_budgets.values()) > org_budget:
    st.caption(f"Department budgets add up to {ui.md_money(sum(dept_budgets.values()))}, more "
               f"than the {ui.md_money(org_budget)} organization budget, so the organization "
               "budget is the real limit.")

months = sorted(bill["month"].unique())
full_months = [m for m in months if m < "2026-12"]
month = st.selectbox("Month to check", full_months, index=len(full_months) - 1)

ui.source(config.SOURCE_SIMULATED + " (spend)")
table = budgets.budget_table(bill, month, dept_budgets, org_budget)


def color_status(val):
    return f"color: {budgets.STATUS_COLORS.get(val, '#555')}; font-weight: 600"


st.dataframe(
    table.style.map(color_status, subset=["status"]).format({
        "budget": "${:,.0f}", "actual": "${:,.2f}", "remaining": "${:,.2f}",
        "pct_used": "{:.1f}%"}, na_rep=""),
    hide_index=True, width="stretch")

fig = go.Figure()
plot = table[table["budget"] > 0]
fig.add_bar(y=plot["budget_name"], x=plot["budget"], name="Budget", orientation="h",
            marker_color="#d9d9d9")
fig.add_bar(y=plot["budget_name"], x=plot["actual"], name="Actual", orientation="h",
            marker_color=[budgets.STATUS_COLORS[s] for s in plot["status"]])
fig.update_layout(barmode="overlay", title=f"Actual vs budget, {month}", xaxis_title="USD",
                  height=360)
st.plotly_chart(fig, width="stretch")

st.subheader("December so far and month-end forecast")
st.caption("Spend from 1 to 14 December plus the average daily cost of the last 7 days for "
           "the remaining 17 days.")
fc = budgets.forecast_table(cost_data.month_end_forecast(bill, "2026-12"), dept_budgets,
                            org_budget)
st.dataframe(
    fc.style.map(color_status, subset=["forecast_status"]).format({
        "budget": "${:,.0f}", "mtd": "${:,.2f}", "forecast": "${:,.2f}",
        "forecast_pct": "{:.1f}%"}),
    hide_index=True, width="stretch")

st.subheader("Alerts")
for level, msg in budgets.alerts(table, fc):
    {"critical": st.error, "warning": st.warning, "info": st.info}[level](msg)

st.subheader("Budgets stored in Floci")
ui.source(config.SOURCE_FLOCI)
if not aws_clients.floci_is_up():
    st.warning("Floci is not running.")
else:
    if st.button("Save these budgets to Floci (CreateBudget)", type="primary"):
        names = budgets.save_budgets_to_floci(dept_budgets, org_budget)
        st.success(f"Saved {len(names)} budgets with alerts at 50%, 80% and 100% of actual "
                   "spend and 100% of forecast.")
    floci = budgets.describe_floci_budgets()
    st.dataframe(floci, hide_index=True, width="stretch")
    st.caption("Floci calculates ActualSpend from the resources inside the emulator only, so "
               "it shows about $0. The table above compares the budgets with the simulated bill.")
    if not floci.empty:
        name = st.selectbox("Notifications for", floci["BudgetName"])
        st.json(budgets.floci_notifications(name))
