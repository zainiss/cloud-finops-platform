"""Module 1: Pricing Explorer (Floci Pricing API)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import streamlit as st  # noqa: E402

from finops import aws_clients, config, pricing, ui  # noqa: E402

ui.page_setup("Pricing Explorer", "Module 1: browse AWS prices through the Floci Pricing API")

catalog, src = ui.catalog()
ui.source(src)
st.caption("Prices are AWS public list prices in USD, captured from the AWS Price List API on "
           "2026-12-15 and loaded into Floci's pricing snapshot. Linux, shared tenancy, "
           "MySQL Single-AZ for RDS. Taxes, free tier and data transfer are not included.")

services = sorted(catalog["service_code"].unique())
c1, c2, c3 = st.columns(3)
svc = c1.selectbox("Service (DescribeServices)", services,
                   index=services.index("AmazonEC2"),
                   format_func=lambda s: f"{config.SERVICE_NAMES.get(s, s)} ({s})")
regions = sorted(catalog.loc[catalog["service_code"] == svc, "region_code"].unique())
region = c2.selectbox("Region", ["All"] + regions,
                      format_func=lambda r: r if r == "All" else f"{r} - {config.REGION_NAMES[r]}")
families = sorted(catalog.loc[catalog["service_code"] == svc, "product_family"].unique())
family = c3.selectbox("Product family", ["All"] + families)

view = catalog[catalog["service_code"] == svc]
if region != "All":
    view = view[view["region_code"] == region]
if family != "All":
    view = view[view["product_family"] == family]

view = view.copy()
view["monthly_on_demand"] = view.apply(
    lambda r: pricing.monthly_cost(r["price_usd"], r["unit"]) if r["unit"] == "Hrs" else None,
    axis=1)
view["ri_discount_pct"] = (1 - view["ri_1yr_no_upfront_usd"] / view["price_usd"]) * 100

st.subheader(f"{len(view)} price{'s' if len(view) != 1 else ''} found (GetProducts)")
st.dataframe(
    view[["resource_key", "region_code", "product_family", "vcpu", "memory", "unit",
          "price_usd", "ri_1yr_no_upfront_usd", "ri_discount_pct", "monthly_on_demand",
          "usage_type", "sku"]],
    hide_index=True, width="stretch",
    column_config={
        "resource_key": "Type",
        "region_code": "Region",
        "price_usd": st.column_config.NumberColumn("On-demand price", format="$%.6f"),
        "ri_1yr_no_upfront_usd": st.column_config.NumberColumn("1-yr RI price", format="$%.6f"),
        "ri_discount_pct": st.column_config.NumberColumn("RI discount", format="%.0f%%"),
        "monthly_on_demand": st.column_config.NumberColumn("Per month (730 h)", format="$%.2f"),
    },
)

hourly = view[view["unit"] == "Hrs"]
if not hourly.empty and hourly["vcpu"].notna().any():
    st.subheader("Compare instance types")
    h = hourly.dropna(subset=["vcpu"]).copy()
    h["vcpu"] = h["vcpu"].astype(float)
    h["memory_gib"] = h["memory"].str.extract(r"([\d.]+)")[0].astype(float)
    h["price_per_vcpu_hour"] = h["price_usd"] / h["vcpu"]
    h["label"] = h["resource_key"] + " (" + h["region_code"] + ")"
    a, b = st.columns(2)
    long = h.melt(id_vars="label", value_vars=["price_usd", "ri_1yr_no_upfront_usd"],
                  var_name="pricing", value_name="usd_per_hour")
    long["pricing"] = long["pricing"].map({"price_usd": "On-demand",
                                           "ri_1yr_no_upfront_usd": "1-yr reserved"})
    a.plotly_chart(px.bar(long.sort_values("usd_per_hour"), x="label", y="usd_per_hour",
                          color="pricing", barmode="group", title="Hourly price",
                          labels={"label": "", "usd_per_hour": "USD per hour"}),
                   width="stretch")
    b.plotly_chart(px.scatter(h, x="vcpu", y="memory_gib", size="price_usd", color="label",
                              title="Size vs price (bubble = hourly price)",
                              labels={"vcpu": "vCPU", "memory_gib": "Memory (GiB)"}),
                   width="stretch")

if svc == "AmazonS3":
    st.subheader("Storage class price per GB-month")
    s3 = view.sort_values("price_usd", ascending=False)
    st.plotly_chart(px.bar(s3, x="resource_key", y="price_usd", color="region_code",
                           labels={"resource_key": "", "price_usd": "USD per GB-month"}),
                    width="stretch")
    st.caption("Colder classes are cheaper to store but charge for retrieval and have a "
               "minimum storage time (30 to 180 days).")

with st.expander("Region comparison for the same resource"):
    keys = sorted(catalog.loc[catalog["service_code"] == svc, "resource_key"].unique())
    key = st.selectbox("Resource", keys)
    comp = catalog[(catalog["service_code"] == svc) & (catalog["resource_key"] == key)]
    if len(comp) < 2:
        st.info("Only one region has a captured price for this resource.")
    else:
        cheapest = comp["price_usd"].min()
        comp = comp.assign(vs_cheapest_pct=(comp["price_usd"] / cheapest - 1) * 100)
        st.dataframe(comp[["region_code", "price_usd", "unit", "vs_cheapest_pct"]],
                     hide_index=True,
                     column_config={"vs_cheapest_pct": st.column_config.NumberColumn(
                         "More than cheapest", format="%.1f%%")})

with st.expander("Raw Floci API response"):
    if aws_clients.floci_is_up():
        attrs = pricing.list_services().get(svc, [])
        st.write("**DescribeServices attribute names:**", ", ".join(attrs))
        attr = st.selectbox("GetAttributeValues for", attrs,
                            index=attrs.index("regionCode") if "regionCode" in attrs else 0)
        st.write(pricing.attribute_values(svc, attr))
        lists = aws_clients.client("pricing").list_price_lists(
            ServiceCode=svc, CurrencyCode="USD", EffectiveDate=pd.Timestamp("2026-12-15"),
            RegionCode=regions[0]).get("PriceLists", [])
        if lists:
            st.write("**ListPriceLists:**", lists[0].get("PriceListArn", lists[0]))
        raw = pricing.get_products_raw(svc, {"regionCode": regions[0]})
        if raw:
            st.write(f"**GetProducts** (first of {len(raw)} for {regions[0]}):")
            st.code(json.dumps(raw[0], indent=2), language="json")
    else:
        st.warning("Floci is not running, so there is no live response to show.")

st.download_button("Download this price list (CSV)",
                   view.to_csv(index=False).encode(), f"prices_{svc}.csv", "text/csv")
