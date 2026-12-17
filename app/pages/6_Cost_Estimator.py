"""Modules 3 (light) and 4: workload builder and cost estimator."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402

from finops import config, estimator, ui  # noqa: E402

ui.page_setup("Cost Estimator", "Module 4: estimate a new workload before building it "
                                "(with a simple version of module 3, the builder)")

catalog, src = ui.catalog()
prices = ui.prices()
ui.source(src)

if "items" not in st.session_state:
    st.session_state["items"] = []

tab_build, tab_add, tab_saved, tab_whatif = st.tabs(
    ["Quick builder", "Add one line", "Saved scenarios", "What-if: growth and scaling"])

with tab_build:
    st.caption("Answer a few questions about a web application and the builder turns them into "
               "priced line items.")
    regions = sorted(catalog.loc[catalog["service_code"] == "AmazonEC2", "region_code"].unique())
    c1, c2, c3 = st.columns(3)
    region = c1.selectbox("Region", ["us-east-1", "ca-central-1"])
    ec2_types = sorted(catalog.loc[(catalog["service_code"] == "AmazonEC2") &
                                   (catalog["unit"] == "Hrs") &
                                   (catalog["region_code"] == region), "resource_key"])
    web_count = c1.number_input("Web servers", 0, 50, 2)
    web_type = c1.selectbox("Server type", ec2_types,
                            index=ec2_types.index("t3.medium") if "t3.medium" in ec2_types else 0)
    web_hours = c1.slider("Hours per month each server runs", 0, 730, 730)
    db_types = [""] + sorted(catalog.loc[(catalog["service_code"] == "AmazonRDS") &
                                         (catalog["unit"] == "Hrs"), "resource_key"])
    db_type = c2.selectbox("Database (RDS MySQL)", db_types, index=db_types.index("db.t3.medium"))
    db_storage = c2.number_input("Database storage (GB)", 0, 10000, 100)
    use_alb = c2.checkbox("Load balancer", True)
    s3_gb = c3.number_input("S3 storage (GB)", 0, 100000, 500)
    s3_classes = sorted(catalog.loc[(catalog["service_code"] == "AmazonS3") &
                                    (catalog["region_code"] == "us-east-1"), "resource_key"])
    s3_class = c3.selectbox("S3 class", s3_classes, index=s3_classes.index("Standard"))
    lam_m = c3.number_input("Lambda requests (millions per month)", 0.0, 1000.0, 5.0)
    lam_ms = c3.number_input("Lambda average duration (ms)", 1, 900000, 200)
    lam_mb = c3.selectbox("Lambda memory (MB)", [128, 256, 512, 1024, 2048], index=2)
    logs_gb = c2.number_input("CloudWatch logs (GB per month)", 0, 10000, 20)
    if st.button("Build line items", type="primary"):
        st.session_state["items"] = estimator.build_web_app(
            region, web_count, web_type, web_hours, db_type, db_storage, s3_gb, s3_class,
            lam_m, lam_ms, lam_mb, use_alb, logs_gb)

with tab_add:
    c1, c2, c3 = st.columns(3)
    svc = c1.selectbox("Service", sorted(catalog["service_code"].unique()),
                       format_func=lambda s: config.SERVICE_NAMES.get(s, s))
    reg = c2.selectbox("Region ", sorted(catalog.loc[catalog["service_code"] == svc,
                                                     "region_code"].unique()))
    opts = catalog[(catalog["service_code"] == svc) & (catalog["region_code"] == reg)]
    key = c3.selectbox("Resource", opts["resource_key"])
    unit = opts.loc[opts["resource_key"] == key, "unit"].iloc[0]
    q1, q2, q3 = st.columns(3)
    name = q1.text_input("Label", value=f"{key}")
    qty = q2.number_input("Quantity", 1, 1000, 1)
    usage = q3.number_input(estimator.USAGE_LABELS.get(unit, unit),
                            value=730.0 if unit == "Hrs" else 100.0, min_value=0.0)
    if st.button("Add line"):
        st.session_state["items"].append(dict(name=name, service_code=svc, region=reg,
                                              resource_key=key, quantity=qty, usage=usage,
                                              unit=unit))

with tab_saved:
    saved = estimator.load_scenarios()
    c1, c2 = st.columns(2)
    new_name = c1.text_input("Save current lines as")
    if c1.button("Save scenario") and new_name and st.session_state["items"]:
        estimator.save_scenario(new_name, st.session_state["items"])
        st.success(f"Saved {new_name}")
        saved = estimator.load_scenarios()
    if saved:
        pick = c2.selectbox("Load a saved scenario", list(saved))
        if c2.button("Load"):
            st.session_state["items"] = saved[pick]
            st.rerun()
        if c2.button("Delete"):
            estimator.delete_scenario(pick)
            st.rerun()
        compare = st.multiselect("Compare saved scenarios", list(saved))
        if compare:
            rows = [{"scenario": n,
                     **estimator.compare_pricing_models(saved[n], prices)} for n in compare]
            st.dataframe(pd.DataFrame(rows), hide_index=True, column_config={
                c: st.column_config.NumberColumn(format="$%.2f")
                for c in ["On-Demand", "1-yr Reserved (no upfront)", "savings"]})


with tab_whatif:
    st.caption("Simulated planning scenarios. The demand shapes and growth rates are assumptions, "
               "the server prices are real list prices from the catalog. The defaults match the "
               "online store's web fleet: 7 m5.xlarge servers running all month.")
    ui.source(config.SOURCE_SIMULATED)

    st.markdown("#### Fixed servers vs auto scaling")
    w1, w2, w3 = st.columns(3)
    wi_region = w1.selectbox("Region ", ["us-east-1", "ca-central-1"], key="wi_region")
    wi_types = sorted(catalog.loc[(catalog["service_code"] == "AmazonEC2") &
                                  (catalog["unit"] == "Hrs") &
                                  (catalog["region_code"] == wi_region), "resource_key"])
    wi_type = w1.selectbox("Server type ", wi_types, key="wi_type",
                           index=wi_types.index("m5.xlarge") if "m5.xlarge" in wi_types else 0)
    shape = w2.selectbox("Traffic pattern", list(estimator.DEMAND_SHAPES), key="wi_shape")
    peak = w2.number_input("Servers needed at the busiest hour", 1, 100, 7, key="wi_peak")
    min_n = w3.number_input("Minimum servers (auto scaling floor)", 1, 100, 2, key="wi_min")
    mult = w3.select_slider("Workload", options=[1.0, 1.25, 1.5, 1.8, 2.0, 3.0], value=1.0,
                            format_func=lambda x: f"{x:.2f}x", key="wi_mult")
    price = prices[("AmazonEC2", wi_region, wi_type)][0]
    res = estimator.fixed_vs_autoscaling(price, shape, peak, min_n, mult)
    m1, m2, m3 = st.columns(3)
    m1.metric(f"Fixed fleet ({res['fixed_instances']} servers, always on)",
              ui.money(res["fixed_cost"], 2))
    m2.metric(f"Auto scaled (average {res['auto_avg_instances']:.1f} servers)",
              ui.money(res["auto_cost"], 2))
    m3.metric("Saved by auto scaling each month", ui.money(res["savings"], 2),
              f"{res['savings'] / res['fixed_cost'] * 100:.0f}%" if res["fixed_cost"] else None,
              delta_color="off")
    week = pd.DataFrame({"hour": range(168), "auto scaled": res["hourly"][:168],
                         "fixed": [res["fixed_instances"]] * 168})
    st.plotly_chart(px.line(week, x="hour", y=["fixed", "auto scaled"], line_shape="hv",
                            title="Servers running during the first week (simulated demand)",
                            color_discrete_map={"fixed": "#d62728", "auto scaled": "#2ca02c"},
                            labels={"value": "servers", "hour": "hour of the week",
                                    "variable": ""}), width="stretch")

    st.markdown("#### Three workload scenarios")
    sc = estimator.workload_scenarios(price, shape, peak, min_n)
    st.dataframe(sc, hide_index=True, width="stretch", column_config={
        c: st.column_config.NumberColumn(format="$%.2f")
        for c in ["fixed_cost", "auto_scaled_cost", "savings"]})

    st.markdown("#### Workload growth over the next 12 months")
    g1, g2 = st.columns(2)
    start = g1.number_input("Current monthly bill (USD)", 0.0, 1e6,
                            round(ui.baseline_total(), 2), key="wi_start")
    growth = g2.slider("Monthly growth (%)", 0.0, 15.0, 3.0, 0.5, key="wi_growth")
    proj = estimator.growth_projection(start, growth)
    proj["budget"] = config.ORG_MONTHLY_BUDGET
    st.plotly_chart(px.line(proj, x="month", y=["monthly_cost", "budget"], markers=True,
                            title=f"Bill if usage grows {growth:.1f}% a month",
                            color_discrete_map={"monthly_cost": "#1f77b4", "budget": "#d62728"},
                            labels={"value": "USD per month", "month": "months from now",
                                    "variable": ""}), width="stretch")
    st.caption(f"In 12 months the bill would be {ui.md_money(proj['monthly_cost'].iloc[-1], 2)} a "
               f"month, or {ui.md_money(proj['monthly_cost'].sum(), 2)} over the year. "
               "Growth is compounded monthly. Default start is the November 2026 simulated bill.")

items = st.session_state["items"]
st.divider()
if not items:
    st.info("Build or add some line items to see the estimate.")
    st.stop()

model = st.radio("Pricing model for servers and databases",
                 ["On-Demand", "1-yr Reserved (no upfront)"], horizontal=True)
est = estimator.estimate(items, prices, model)
edited = st.data_editor(
    est[["name", "service", "region", "resource_key", "quantity", "usage", "unit",
         "unit_price", "price_basis", "monthly_cost", "annual_cost"]],
    hide_index=True, width="stretch", num_rows="dynamic",
    disabled=["service", "region", "resource_key", "unit", "unit_price", "price_basis",
              "monthly_cost", "annual_cost"],
    column_config={"unit_price": st.column_config.NumberColumn(format="$%.6f"),
                   "monthly_cost": st.column_config.NumberColumn(format="$%.2f"),
                   "annual_cost": st.column_config.NumberColumn(format="$%.2f")})
if len(edited) != len(items) or not edited[["quantity", "usage", "name"]].equals(
        est[["quantity", "usage", "name"]]):
    keep = edited.index.tolist()
    st.session_state["items"] = [
        {**items[i], "quantity": edited.loc[i, "quantity"], "usage": edited.loc[i, "usage"],
         "name": edited.loc[i, "name"]} for i in keep if i < len(items)]
    st.rerun()

total = est["monthly_cost"].sum()
cmp = estimator.compare_pricing_models(items, prices)
k1, k2, k3 = st.columns(3)
k1.metric("Monthly estimate", ui.money(total, 2))
k2.metric("Yearly estimate", ui.money(total * 12, 2))
k3.metric("Saved with 1-yr reserved", ui.money(cmp["savings"], 2), f"{cmp['savings_pct']:.1f}%",
          delta_color="off")

a, b = st.columns(2)
a.plotly_chart(px.pie(est, names="service", values="monthly_cost", hole=0.45,
                      title="Where the money goes"), width="stretch")
regions_cmp = estimator.compare_regions(items, prices, ["us-east-1", "ca-central-1"])
b.plotly_chart(px.bar(regions_cmp, x="region", y="monthly_cost", text_auto="$.2f",
                      title="Same workload in another region",
                      labels={"monthly_cost": "USD per month", "region": ""}), width="stretch")
if regions_cmp["lines_without_price"].any():
    st.caption("Some lines have no captured price in one of the regions and count as \\$0 there. "
               "See the Pricing Explorer for which prices were captured.")

st.caption("Assumptions: 730 hours in a month, list prices in USD, no free tier, no data "
           "transfer, no tax. Reserved pricing only changes EC2 and RDS hourly lines.")
st.download_button("Download estimate (CSV)", est.to_csv(index=False).encode(),
                   "estimate.csv", "text/csv")
if st.button("Clear all lines"):
    st.session_state["items"] = []
    st.rerun()
