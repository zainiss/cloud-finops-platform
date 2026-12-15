"""Modules 3 (light) and 4: build a workload and estimate what it costs.

A workload is a list of line items. Each line item points at one price
in the catalog (service, region, resource key) and says how much of it
is used per month. All prices come from the Floci Pricing API (real AWS
list prices), so estimates are list-price estimates before tax, free
tier and data transfer.
"""
import json

import pandas as pd

from finops import config

SCENARIO_FILE = config.DATA_DIR / "saved_scenarios.json"

# What a user types for each kind of line item
USAGE_LABELS = {
    "Hrs": "Hours per month (730 = always on)",
    "GB-Mo": "GB stored per month",
    "Requests": "Requests per month",
    "Lambda-GB-Second": "GB-seconds per month",
    "ReadRequestUnits": "Read request units per month",
    "WriteRequestUnits": "Write request units per month",
    "LCU-Hrs": "Load balancer capacity unit hours",
    "Terabytes": "TB scanned per month",
    "Metrics": "Custom metrics",
    "GB": "GB ingested per month",
}


def line_cost(item, prices, pricing_model="On-Demand"):
    """Monthly cost of one line item. Returns (cost, unit price used, note)."""
    key = (item["service_code"], item["region"], item["resource_key"])
    if key not in prices:
        return None, None, "No price in catalog for this region"
    od, ri, unit = prices[key]
    price = od
    note = "on-demand"
    if pricing_model == "1-yr Reserved (no upfront)" and ri:
        price, note = ri, "1-yr reserved"
    qty = float(item["quantity"]) * float(item["usage"])
    return qty * price, price, note


def estimate(items, prices, pricing_model="On-Demand"):
    rows = []
    for it in items:
        cost, price, note = line_cost(it, prices, pricing_model)
        rows.append({
            **it,
            "service": config.SERVICE_NAMES.get(it["service_code"], it["service_code"]),
            "unit_price": price,
            "price_basis": note,
            "monthly_cost": cost,
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["annual_cost"] = df["monthly_cost"] * 12
    return df


def compare_pricing_models(items, prices):
    od = estimate(items, prices, "On-Demand")["monthly_cost"].sum()
    ri = estimate(items, prices, "1-yr Reserved (no upfront)")["monthly_cost"].sum()
    return {"On-Demand": od, "1-yr Reserved (no upfront)": ri,
            "savings": od - ri, "savings_pct": (od - ri) / od * 100 if od else 0}


def compare_regions(items, prices, regions):
    """Cost of the same workload in other regions (only where prices exist)."""
    out = []
    for region in regions:
        moved = [{**it, "region": region} for it in items]
        df = estimate(moved, prices)
        missing = df["monthly_cost"].isna().sum()
        out.append({"region": region, "monthly_cost": df["monthly_cost"].sum(),
                    "lines_without_price": int(missing)})
    return pd.DataFrame(out)


# ----------------------------------------------------------- workload builder
def build_web_app(region, web_count, web_type, web_hours, db_type, db_storage_gb,
                  s3_gb, s3_class, lambda_requests_m, lambda_ms, lambda_mb, use_alb, logs_gb):
    """Turn simple answers into line items (module 3, light version)."""
    items = []
    if web_count:
        items.append(dict(name="Web servers", service_code="AmazonEC2", region=region,
                          resource_key=web_type, quantity=web_count, usage=web_hours, unit="Hrs"))
        items.append(dict(name="Web server disks (30 GB each)", service_code="AmazonEC2",
                          region=region, resource_key="gp3", quantity=web_count, usage=30,
                          unit="GB-Mo"))
    if use_alb:
        items.append(dict(name="Load balancer", service_code="AWSELB", region=region,
                          resource_key="alb-hours", quantity=1, usage=730, unit="Hrs"))
        items.append(dict(name="Load balancer capacity (about 2 LCU)", service_code="AWSELB",
                          region=region, resource_key="alb-lcu", quantity=1, usage=1460,
                          unit="LCU-Hrs"))
    if db_type:
        items.append(dict(name="Database", service_code="AmazonRDS", region=region,
                          resource_key=db_type, quantity=1, usage=730, unit="Hrs"))
        items.append(dict(name="Database storage", service_code="AmazonRDS", region=region,
                          resource_key="rds-gp3", quantity=1, usage=db_storage_gb, unit="GB-Mo"))
    if s3_gb:
        items.append(dict(name="Object storage", service_code="AmazonS3", region=region,
                          resource_key=s3_class, quantity=1, usage=s3_gb, unit="GB-Mo"))
    if lambda_requests_m:
        reqs = lambda_requests_m * 1_000_000
        gb_seconds = reqs * (lambda_ms / 1000) * (lambda_mb / 1024)
        items.append(dict(name="Lambda requests", service_code="AWSLambda", region=region,
                          resource_key="requests", quantity=1, usage=reqs, unit="Requests"))
        items.append(dict(name="Lambda compute", service_code="AWSLambda", region=region,
                          resource_key="gb-seconds", quantity=1, usage=gb_seconds,
                          unit="Lambda-GB-Second"))
    if logs_gb:
        items.append(dict(name="CloudWatch log ingestion", service_code="AmazonCloudWatch",
                          region=region, resource_key="log-ingestion", quantity=1, usage=logs_gb,
                          unit="GB"))
    return items


# ------------------------------------------------------------ saved scenarios
def load_scenarios():
    if SCENARIO_FILE.exists():
        return json.loads(SCENARIO_FILE.read_text())
    return {}


def save_scenario(name, items):
    data = load_scenarios()
    data[name] = items
    SCENARIO_FILE.write_text(json.dumps(data, indent=2))


def delete_scenario(name):
    data = load_scenarios()
    data.pop(name, None)
    SCENARIO_FILE.write_text(json.dumps(data, indent=2))


# ------------------------------------------------------------ what-if analysis
# Simulated hourly demand shapes, as a share of the busiest hour (1.0).
# These are made-up shapes for planning, not measurements.
DEMAND_SHAPES = {
    "Online store (busy evenings)": [0.20, 0.15, 0.12, 0.10, 0.10, 0.12, 0.20, 0.30, 0.40, 0.45,
                                     0.50, 0.55, 0.60, 0.55, 0.50, 0.50, 0.55, 0.65, 0.80, 0.95,
                                     1.00, 0.90, 0.60, 0.35],
    "Office app (weekday 9 to 5)": [0.05] * 8 + [0.70, 0.90, 1.00, 1.00, 0.80, 0.95, 1.00, 0.90,
                                                  0.60] + [0.10] * 7,
    "Flat (same load all day)": [1.0] * 24,
}
WEEKEND_FACTOR = {"Online store (busy evenings)": 1.15, "Office app (weekday 9 to 5)": 0.10,
                  "Flat (same load all day)": 1.0}

WORKLOAD_SCENARIOS = {"Normal month": 1.0, "Holiday rush (+80%)": 1.8, "Workload doubles": 2.0}


def growth_projection(start_cost, monthly_growth_pct, months=12):
    """Compound a monthly bill forward. Returns a DataFrame by month number."""
    rows, cost = [], float(start_cost)
    for m in range(1, months + 1):
        cost *= 1 + monthly_growth_pct / 100
        rows.append({"month": m, "monthly_cost": cost})
    return pd.DataFrame(rows)


def hourly_instances(shape, peak_instances, min_instances, multiplier=1.0):
    """Instances needed each hour of a 30-day month (720 hours) under auto scaling.

    peak_instances is how many servers the busiest hour of a normal month
    needs. The week starts on a Monday. Each hour gets enough servers to
    cover demand, never fewer than the minimum.
    """
    import math
    curve = DEMAND_SHAPES[shape]
    weekend = WEEKEND_FACTOR[shape]
    load = []
    for day in range(30):
        factor = weekend if day % 7 >= 5 else 1.0
        load += [c * factor for c in curve]
    top = max(load)  # scale so the busiest hour of the month needs peak_instances
    return [max(min_instances, math.ceil(round(x / top * peak_instances * multiplier, 6)))
            for x in load]


def fixed_vs_autoscaling(price_per_hour, shape, peak_instances, min_instances, multiplier=1.0):
    """Monthly cost of a fixed fleet sized for the peak vs an auto-scaled fleet."""
    needed = hourly_instances(shape, peak_instances, min_instances, multiplier)
    fixed_count = max(needed)
    fixed_hours = fixed_count * config.HOURS_PER_MONTH
    auto_hours = sum(needed) / len(needed) * config.HOURS_PER_MONTH
    return {
        "fixed_instances": fixed_count,
        "fixed_cost": fixed_hours * price_per_hour,
        "auto_avg_instances": sum(needed) / len(needed),
        "auto_cost": auto_hours * price_per_hour,
        "savings": (fixed_hours - auto_hours) * price_per_hour,
        "hourly": needed,
    }


def workload_scenarios(price_per_hour, shape, peak_instances, min_instances):
    rows = []
    for name, mult in WORKLOAD_SCENARIOS.items():
        r = fixed_vs_autoscaling(price_per_hour, shape, peak_instances, min_instances, mult)
        rows.append({"scenario": name, "load": f"{mult:.1f}x",
                     "fixed_servers": r["fixed_instances"], "fixed_cost": r["fixed_cost"],
                     "avg_auto_servers": round(r["auto_avg_instances"], 1),
                     "auto_scaled_cost": r["auto_cost"], "savings": r["savings"]})
    return pd.DataFrame(rows)
