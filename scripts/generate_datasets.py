"""Generate the simulated datasets used by the app.

Floci's Cost Explorer only bills the resources that exist inside the
emulator, for the minutes they have existed, so it never has months of
history. To show realistic cost analysis this script builds a SIMULATED
billing history for a fictional company ("Northwind Retail") from:

  * data/resource_inventory.csv  (what the company runs)
  * data/aws_price_catalog.csv   (real AWS list prices)

Outputs (all clearly simulated, fixed random seed so they are repeatable):
  data/billing_daily.csv      one row per resource per day, 2026-06-01 to 2026-12-14
  data/utilization_hourly.csv hourly CPU / memory / network for 2026-12-01 to 2026-12-14

Usage:
    python scripts/generate_datasets.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from finops import config, pricing  # noqa: E402

SEED = 42
START = pd.Timestamp("2026-06-01")
END = pd.Timestamp("2026-12-14")  # "today" in the scenario is 2026-12-15
UTIL_START = pd.Timestamp("2026-12-01")

HOURLY_UNITS = {"Hrs"}
STORAGE_UNITS = {"GB-Mo"}

# Planned anomalies so the anomaly detector has something real to find
ANOMALIES = [
    # (resource_id, first day, last day, multiplier, reason)
    ("athena-ana", "2026-10-14", "2026-10-16", 4.0, "Dashboard query scanned the full data lake"),
    ("cw-cs-logs", "2026-12-08", "2026-12-09", 5.0, "Retry storm wrote extra logs"),
    ("lambda-cs-req", "2026-12-08", "2026-12-09", 3.0, "Retry storm"),
    ("lambda-cs-gbs", "2026-12-08", "2026-12-09", 3.0, "Retry storm"),
]


def months_since_start(day):
    return (day.year - START.year) * 12 + day.month - START.month


def day_weights(days, profile):
    weekday = days.day_of_week < 5
    if profile == "weekday":
        return np.where(weekday, 1.25, 0.45)
    if profile == "diurnal_web":
        return np.where(weekday, 0.95, 1.12)
    return np.ones(len(days))


def billing_for_resource(res, prices, rng):
    key = (res.service_code, res.region, res.resource_key)
    od_price, _, unit = prices[key]
    start = max(pd.Timestamp(res.start_date), START)
    days = pd.date_range(start, END, freq="D")
    rows = []
    for month_start, month_days in pd.Series(days, index=days).groupby(days.to_period("M")):
        md = pd.DatetimeIndex(month_days.values)
        growth = (1 + float(res.monthly_growth or 0)) ** months_since_start(md[0])
        days_in_month = md[0].days_in_month
        if unit in HOURLY_UNITS:
            qty = np.full(len(md), float(res.quantity) * 24.0)
        elif unit in STORAGE_UNITS or res.usage_profile == "storage":
            qty = np.full(len(md), float(res.quantity) * growth / days_in_month)
        else:
            # usage based: monthly total spread over the days with a weekly pattern
            full_month = pd.date_range(md[0].replace(day=1), periods=days_in_month, freq="D")
            w_full = day_weights(full_month, res.usage_profile)
            w = day_weights(md, res.usage_profile)
            noise = rng.normal(1.0, 0.05, len(md))
            qty = float(res.quantity) * growth * w / w_full.sum() * noise
        for d, q in zip(md, qty):
            rows.append((d, q))

    df = pd.DataFrame(rows, columns=["date", "usage_quantity"])
    for rid, first, last, mult, _ in ANOMALIES:
        if rid == res.resource_id:
            mask = df["date"].between(first, last)
            df.loc[mask, "usage_quantity"] *= mult

    df["unit"] = unit
    df["unit_price"] = od_price
    df["cost"] = (df["usage_quantity"] * od_price).round(6)
    return df


def service_label(res):
    if res.service_code == "AmazonEC2" and res.unit != "Hrs":
        return "EC2 - Other"  # AWS Cost Explorer shows EBS this way
    return config.SERVICE_NAMES[res.service_code]


def build_billing(inventory, prices, rng):
    frames = []
    for res in inventory.itertuples():
        df = billing_for_resource(res, prices, rng)
        df["service"] = service_label(res)
        df["service_code"] = res.service_code
        df["region"] = res.region
        df["resource_id"] = res.resource_id
        df["resource_name"] = res.name
        df["usage_type"] = res.resource_key
        df["pricing_model"] = "OnDemand"
        for tag in config.TAG_KEYS:
            df[tag] = getattr(res, tag)
        frames.append(df)
    billing = pd.concat(frames, ignore_index=True)
    billing[config.TAG_KEYS] = billing[config.TAG_KEYS].fillna("")
    cols = ["date", "service", "service_code", "region", "resource_id", "resource_name",
            "usage_type", "usage_quantity", "unit", "unit_price", "cost", "pricing_model",
            *config.TAG_KEYS]
    return billing[cols].sort_values(["date", "service", "resource_id"])


# ---------------------------------------------------------------- utilization
def utilization_profile(name, hours, rng):
    """Return (cpu %, memory %, network MB) arrays for one instance."""
    n = len(hours)
    hour = hours.hour
    weekday = hours.day_of_week < 5
    noise = rng.normal(0, 1, n)

    if name == "business_hours":
        busy = weekday & (hour >= 9) & (hour < 18)
        cpu = np.where(busy, 24 + 7 * noise, 2 + 0.6 * np.abs(noise))
        mem = np.where(busy, 38 + 6 * noise, 22 + 2 * noise)
        net = np.where(busy, 120 + 30 * noise, 3 + abs(noise))
    elif name == "business_hours_heavy":
        busy = weekday & (hour >= 8) & (hour < 19)
        cpu = np.where(busy, 58 + 10 * noise, 3 + abs(noise))
        mem = np.where(busy, 72 + 6 * noise, 30 + 3 * noise)
        net = np.where(busy, 600 + 120 * noise, 5 + abs(noise))
    elif name == "low_steady":
        cpu = 8 + 3 * noise
        mem = 24 + 3 * noise
        net = 60 + 15 * noise
    elif name == "nightly_batch":
        batch = (hour >= 1) & (hour < 4)
        cpu = np.where(batch, 30 + 4 * noise, 7 + 2 * noise)
        mem = np.where(batch, 40 + 4 * noise, 20 + 2 * noise)
        net = np.where(batch, 900 + 100 * noise, 20 + 5 * noise)
    elif name == "bursty":
        burst = rng.random(n) < 0.12
        cpu = np.where(burst, 85 + 6 * noise, 4 + abs(noise))
        mem = np.where(burst, 60 + 8 * noise, 15 + 2 * noise)
        net = np.where(burst, 400 + 80 * noise, 10 + 3 * noise)
    elif name == "idle":
        cpu = 1.4 + 0.4 * np.abs(noise)
        mem = 9 + 0.5 * noise
        net = 0.2 + 0.05 * np.abs(noise)
    elif name == "diurnal_web":
        wave = np.sin((hour - 14) / 24 * 2 * np.pi)  # peak around 8 PM
        cpu = 36 + 16 * wave + 4 * noise
        mem = 55 + 5 * wave + 3 * noise
        net = 1500 + 700 * wave + 100 * noise
    elif name == "steady_high_mem":
        cpu = 52 + 9 * noise
        mem = 88 + 3 * noise
        net = 300 + 40 * noise
    elif name == "db_replica":
        cpu = 18 + 5 * noise
        mem = 76 + 3 * noise
        net = 200 + 30 * noise
    else:  # steady
        cpu = 38 + 6 * noise
        mem = 52 + 4 * noise
        net = 250 + 40 * noise
    return np.clip(cpu, 0.1, 100), np.clip(mem, 1, 100), np.clip(net, 0, None)


# Instances whose utilization pattern differs from their billing profile name
UTIL_OVERRIDES = {
    "i-ana-etl-01": "nightly_batch",
    "i-ops-monitor-01": "steady_high_mem",
    "i-ops-monitor-02": "steady_high_mem",
    "db-shop-replica": "db_replica",
}


def build_utilization(inventory, rng):
    hours = pd.date_range(UTIL_START, END + pd.Timedelta(hours=23), freq="h")
    compute = inventory[inventory["unit"] == "Hrs"]
    compute = compute[compute["service_code"].isin(["AmazonEC2", "AmazonRDS"])]
    frames = []
    for res in compute.itertuples():
        profile = UTIL_OVERRIDES.get(res.resource_id, res.usage_profile)
        cpu, mem, net = utilization_profile(profile, hours, rng)
        frames.append(pd.DataFrame({
            "timestamp": hours,
            "resource_id": res.resource_id,
            "resource_name": res.name,
            "service_code": res.service_code,
            "instance_type": res.resource_key,
            "region": res.region,
            "department": res.department if isinstance(res.department, str) else "",
            "environment": res.environment if isinstance(res.environment, str) else "",
            "cpu_pct": cpu.round(2),
            "mem_pct": mem.round(2),
            "network_out_mb": net.round(2),
        }))
    return pd.concat(frames, ignore_index=True)


def main():
    rng = np.random.default_rng(SEED)
    inventory = pd.read_csv(config.DATA_DIR / "resource_inventory.csv")
    prices = pricing.price_lookup(pricing.load_catalog_offline())

    billing = build_billing(inventory, prices, rng)
    billing["date"] = billing["date"].dt.strftime("%Y-%m-%d")
    billing.to_csv(config.DATA_DIR / "billing_daily.csv", index=False)

    util = build_utilization(inventory, rng)
    util.to_csv(config.DATA_DIR / "utilization_hourly.csv", index=False)

    billing["month"] = billing["date"].str[:7]
    print(f"billing rows: {len(billing):,}  utilization rows: {len(util):,}")
    print(billing.pivot_table(index="department", columns="month", values="cost",
                              aggfunc="sum").round(0))
    print(billing.groupby("month")["cost"].sum().round(0))


if __name__ == "__main__":
    main()
