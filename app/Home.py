"""Cloud FinOps Platform - home page.

Run with:  streamlit run app/Home.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402

from finops import config, cost_data, optimizer, ui  # noqa: E402

ui.page_setup("Intelligent Cloud FinOps Platform",
              "Cost management and optimization for a multi-department AWS account, "
              "built on the Floci local AWS emulator")

bill = ui.billing()
recs = ui.recommendations()
month = ui.BASELINE_MONTH
base = ui.baseline_total()
prev = float(bill.loc[bill["month"] == "2026-10", "cost"].sum())
mtd = cost_data.month_end_forecast(bill)
plan = recs[recs["rec_id"].isin(optimizer.preset(recs, optimizer.PRESETS[0]))]

ui.source(config.SOURCE_SIMULATED + " (billing built from real AWS prices)")

c1, c2, c3, c4 = st.columns(4)
c1.metric(f"Spend in {month}", ui.money(base), f"{(base - prev) / prev * 100:+.1f}% vs Oct",
          delta_color="inverse")
c2.metric("Monthly budget", ui.money(config.ORG_MONTHLY_BUDGET),
          f"{(base - config.ORG_MONTHLY_BUDGET) / config.ORG_MONTHLY_BUDGET * 100:+.1f}% used over",
          delta_color="inverse")
c3.metric("December forecast", ui.money(mtd["forecast"].sum()),
          f"{ui.money(mtd['mtd'].sum())} spent so far", delta_color="off")
c4.metric("Recommended plan saves", ui.money(plan["savings"].sum()),
          f"{plan['savings'].sum() / base * 100:.1f}% of {month}", delta_color="normal")

left, right = st.columns([3, 2])
with left:
    monthly = bill.groupby(["month", "department"])["cost"].sum().reset_index()
    fig = px.bar(monthly, x="month", y="cost", color="department",
                 title="Monthly cost by department (simulated)",
                 labels={"cost": "USD", "month": ""})
    fig.add_hline(y=config.ORG_MONTHLY_BUDGET, line_dash="dash", line_color="red",
                  annotation_text="$5,000 budget")
    st.plotly_chart(fig, width="stretch")
    st.caption("December is month to date (1 to 14 December).")
with right:
    st.subheader("What this app does")
    st.markdown(
        """
| Page | Module in the brief |
|---|---|
| Pricing Explorer | 1. Pricing Explorer |
| Cost Explorer | 2. Cost Explorer |
| Budget Management | 9. Budget Management |
| Resource Utilization | 10. Utilization and Rightsizing |
| Optimization Engine | 7. Optimization Engine |
| Cost Estimator | 4. Cost Estimator (with a light version of 3. Builder) |
| Reports | CSV and PDF report |
"""
    )
    st.subheader("Where the data comes from")
    st.markdown(
        "- **Prices**: Floci Pricing API, loaded with real AWS list prices captured on 2026-12-15.\n"
        "- **Resources, budgets, metrics**: created in Floci by `scripts/seed_floci.py`.\n"
        "- **Six months of billing and the metric values**: simulated, because Floci only "
        "bills resources for the minutes they have existed in the emulator.\n"
    )

st.subheader("Demo scenario")
st.markdown(
    f"{ui.COMPANY} has a **${config.ORG_MONTHLY_BUDGET:,.0f} monthly budget** and wants to cut "
    f"cloud spend by **at least {config.SAVINGS_TARGET_PCT:.0f}%**. In {month} it spent "
    f"**{ui.md_money(base)}**. Walk through the pages from top to bottom in the sidebar to see "
    "where the money goes, which budgets are in trouble, which servers are oversized and what "
    "the optimized bill would be."
)
