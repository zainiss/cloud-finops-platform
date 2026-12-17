"""Module 7: Optimization Engine."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from finops import config, optimizer, ui  # noqa: E402

ui.page_setup("Optimization Engine",
              "Module 7: ranked recommendations and the optimized monthly bill")

recs = ui.recommendations()
bill = ui.billing()
base = ui.baseline_total()
month = ui.BASELINE_MONTH

ui.source("Simulated bill and metrics, priced with real AWS list prices from Floci")
st.caption(f"Baseline is the {month} bill ({ui.md_money(base, 2)}). Savings are estimates of what "
           "that month would have cost with the change in place. Nothing is changed in Floci "
           "or AWS from this page.")

c1, c2 = st.columns([2, 1])
preset = c1.radio("Which recommendations to include",
                  optimizer.PRESETS + ["Pick my own"], horizontal=True)
target = c2.number_input("Savings target (%)", value=config.SAVINGS_TARGET_PCT, step=1.0)

if preset == "Pick my own":
    table = recs.assign(include=False)
    edited = st.data_editor(
        table[["include", "rec_id", "category", "title", "department", "current_monthly",
               "optimized_monthly", "savings", "risk", "effort"]],
        hide_index=True, width="stretch", disabled=[c for c in table.columns if c != "include"],
        column_config={c: st.column_config.NumberColumn(format="$%.2f")
                       for c in ["current_monthly", "optimized_monthly", "savings"]})
    selected = edited.loc[edited["include"], "rec_id"].tolist()
else:
    selected = optimizer.preset(recs, preset)

sc = optimizer.scenario(recs, base, selected)
k1, k2, k3, k4 = st.columns(4)
k1.metric(f"Original ({month})", ui.money(sc["baseline"]))
k2.metric("Optimized estimate", ui.money(sc["optimized"]),
          f"-{ui.money(sc['savings'])}", delta_color="inverse")
k3.metric("Savings", f"{sc['savings_pct']:.1f}%",
          "target met" if sc["savings_pct"] >= target else f"{target - sc['savings_pct']:.1f} pts short",
          delta_color="normal" if sc["savings_pct"] >= target else "inverse")
k4.metric("Against $5,000 budget", ui.money(config.ORG_MONTHLY_BUDGET - sc["optimized"]),
          "under budget" if sc["optimized"] <= config.ORG_MONTHLY_BUDGET else "still over",
          delta_color="normal" if sc["optimized"] <= config.ORG_MONTHLY_BUDGET else "inverse")

chosen = recs[recs["rec_id"].isin(selected)]
by_cat = chosen.groupby("category")["savings"].sum().sort_values(ascending=False)
fig = go.Figure(go.Waterfall(
    x=["Original"] + list(by_cat.index) + ["Optimized"],
    measure=["absolute"] + ["relative"] * len(by_cat) + ["total"],
    y=[sc["baseline"]] + list(-by_cat.values) + [0],
    text=[ui.money(sc["baseline"])] + [ui.money(-v) for v in by_cat.values] + [ui.money(sc["optimized"])],
    textposition="outside"))
fig.add_hline(y=config.ORG_MONTHLY_BUDGET, line_dash="dash", line_color="red",
              annotation_text="Budget", annotation_position="top left")
fig.add_hline(y=sc["baseline"] * (1 - target / 100), line_dash="dot", line_color="green",
              annotation_text=f"{target:.0f}% target",
              annotation_position="bottom left")
fig.update_layout(title="From original to optimized monthly cost", yaxis_title="USD",
                  height=460)
st.plotly_chart(fig, width="stretch")

st.subheader("Recommendations by category")
summary = recs.groupby("category").agg(
    count=("rec_id", "count"), savings=("savings", "sum"),
    risk=("risk", lambda r: "/".join(sorted(set(r))))).sort_values("savings", ascending=False)
summary["share_of_bill"] = summary["savings"] / base * 100
st.dataframe(summary, width="stretch", column_config={
    "savings": st.column_config.NumberColumn("Monthly savings", format="$%.2f"),
    "share_of_bill": st.column_config.NumberColumn("% of bill", format="%.1f%%")})

st.subheader("Original vs optimized by department")
dept = optimizer.by_department(bill, recs, selected, month)
fig2 = go.Figure()
fig2.add_bar(x=dept.index, y=dept["original"], name="Original")
fig2.add_bar(x=dept.index, y=dept["optimized"], name="Optimized")
fig2.add_scatter(x=dept.index, y=dept["budget"], mode="markers", name="Budget",
                 marker=dict(symbol="line-ew-open", size=40, color="red", line=dict(width=3)))
fig2.update_layout(barmode="group", yaxis_title="USD")
st.plotly_chart(fig2, width="stretch")

st.subheader("Details")
risk_filter = st.multiselect("Risk", ["Low", "Medium", "High"], default=["Low", "Medium"])
for r in recs[recs["risk"].isin(risk_filter)].itertuples():
    tag = "✅" if r.rec_id in selected else "⬜"
    with st.expander(f"{tag} {r.rec_id} · {r.title} · {ui.md_money(r.savings, 2)}/month · {r.risk} risk"):
        st.markdown(f"**Category:** {r.category}  \n**Department:** {r.department}  \n"
                    f"**Now:** {ui.md_money(r.current_monthly, 2)}/month → **after:** "
                    f"{ui.md_money(r.optimized_monthly, 2)}/month  \n**Effort:** {r.effort}")
        st.markdown(f"**Why:** {r.evidence}")
        st.markdown(f"**What to do:** {r.action}")
        st.markdown(f"**Watch out:** {r.caveat}")
        if r.assumptions:
            st.caption(f"Assumptions: {r.assumptions}")

st.session_state["selected_recs"] = selected
st.download_button("Download recommendations (CSV)", recs.to_csv(index=False).encode(),
                   "recommendations.csv", "text/csv")
