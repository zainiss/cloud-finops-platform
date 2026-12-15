"""Module 1 helpers: read prices from the Floci Pricing API.

Floci serves the pricing snapshot built from data/aws_price_catalog.csv
(real AWS list prices captured on 2026-12-15). If Floci is not running,
the same CSV is read directly so the app still works, and the UI says so.
"""
import json

import pandas as pd

from finops import aws_clients, config

CATALOG_CSV = config.DATA_DIR / "aws_price_catalog.csv"
CACHE_CSV = config.DATA_DIR / "pricing_cache.csv"

COLUMNS = [
    "service_code", "region_code", "sku", "product_family", "usage_type",
    "resource_key", "vcpu", "memory", "unit", "price_usd",
    "ri_1yr_no_upfront_usd", "description",
]

# Attribute that identifies the resource type inside each product
KEY_ATTRIBUTES = ["instanceType", "storageClass", "volumeApiName", "group"]


def list_services():
    """DescribeServices -> list of service codes and their attribute names."""
    resp = aws_clients.client("pricing").describe_services()
    return {s["ServiceCode"]: s.get("AttributeNames", []) for s in resp["Services"]}


def attribute_values(service_code, attribute):
    resp = aws_clients.client("pricing").get_attribute_values(
        ServiceCode=service_code, AttributeName=attribute
    )
    return [v["Value"] for v in resp["AttributeValues"]]


def get_products_raw(service_code, filters=None):
    """GetProducts with optional TERM_MATCH filters. Returns parsed JSON dicts."""
    pricing = aws_clients.client("pricing")
    kwargs = {"ServiceCode": service_code}
    if filters:
        kwargs["Filters"] = [
            {"Type": "TERM_MATCH", "Field": k, "Value": v} for k, v in filters.items()
        ]
    products = []
    paginator = pricing.get_paginator("get_products")
    for page in paginator.paginate(**kwargs):
        products.extend(json.loads(p) for p in page["PriceList"])
    return products


def _first_price(term_block):
    """Pull the first USD price and unit out of an OnDemand/Reserved block."""
    for term in term_block.values():
        for dim in term["priceDimensions"].values():
            return float(dim["pricePerUnit"]["USD"]), dim["unit"], dim.get("description", "")
    return None, None, ""


def parse_product(product):
    attrs = product["product"]["attributes"]
    od_price, unit, desc = _first_price(product["terms"].get("OnDemand", {}))
    ri_price, _, _ = _first_price(product["terms"].get("Reserved", {}))
    key = next((attrs[a] for a in KEY_ATTRIBUTES if a in attrs), "")
    return {
        "service_code": product["serviceCode"],
        "region_code": attrs.get("regionCode", ""),
        "sku": product["product"]["sku"],
        "product_family": product["product"].get("productFamily", ""),
        "usage_type": attrs.get("usagetype", ""),
        "resource_key": key,
        "vcpu": attrs.get("vcpu", ""),
        "memory": attrs.get("memory", ""),
        "unit": unit,
        "price_usd": od_price,
        "ri_1yr_no_upfront_usd": ri_price,
        "description": desc,
    }


def fetch_catalog_from_floci():
    """Read every product for every service from Floci and save a cache CSV."""
    rows = []
    for service in list_services():
        # Floci only returns us-east-1 when no region filter is given,
        # so ask for each region separately.
        for region in attribute_values(service, "regionCode"):
            rows.extend(parse_product(p)
                        for p in get_products_raw(service, {"regionCode": region}))
    df = pd.DataFrame(rows, columns=COLUMNS)
    df.to_csv(CACHE_CSV, index=False)
    return df


def load_catalog():
    """Return (price DataFrame, source label). Tries Floci first."""
    if aws_clients.floci_is_up():
        try:
            return fetch_catalog_from_floci(), config.SOURCE_FLOCI
        except Exception:
            pass
    df = pd.read_csv(CATALOG_CSV)
    return df, config.SOURCE_FALLBACK


def load_catalog_offline():
    """Prices straight from the CSV (used by the data generator and tests)."""
    return pd.read_csv(CATALOG_CSV)


def price_lookup(catalog):
    """Dict of (service_code, region, resource_key) -> (on-demand, reserved, unit)."""
    lookup = {}
    for r in catalog.itertuples():
        ri = r.ri_1yr_no_upfront_usd
        lookup[(r.service_code, r.region_code, r.resource_key)] = (
            float(r.price_usd),
            float(ri) if pd.notna(ri) and ri != "" else None,
            r.unit,
        )
    return lookup


def monthly_cost(price, unit, quantity=1.0, hours=config.HOURS_PER_MONTH):
    """Monthly cost for one line. Hourly units are multiplied by hours."""
    if unit in ("Hrs",):
        return price * quantity * hours
    return price * quantity
