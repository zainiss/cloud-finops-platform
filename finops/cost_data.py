"""Module 2 helpers: cost and usage data.

Two sources:
  * the Floci Cost Explorer API (GetCostAndUsage). Floci only bills the
    resources that exist inside the emulator for the time they have existed,
    so the numbers are real API responses but very small.
  * data/billing_daily.csv, the SIMULATED six month billing history built by
    scripts/generate_datasets.py. All trend, anomaly and budget analysis
    uses this file and the UI labels it as simulated.
"""
import datetime as dt

import numpy as np
import pandas as pd

from finops import aws_clients, config

BILLING_CSV = config.DATA_DIR / "billing_daily.csv"
AS_OF = pd.Timestamp("2026-12-15")  # scenario "today"; data runs to the day before

GROUP_BY_OPTIONS = {
    "Service": "service",
    "Department": "department",
    "Project": "project",
    "Environment": "environment",
    "Region": "region",
    "Cost center": "cost_center",
    "Owner": "owner",
    "Usage type": "usage_type",
    "Resource": "resource_name",
}


def load_billing():
    df = pd.read_csv(BILLING_CSV, parse_dates=["date"], keep_default_na=False)
    df["month"] = df["date"].dt.strftime("%Y-%m")
    for tag in config.TAG_KEYS:
        df[tag] = df[tag].replace("", "(untagged)")
    return df


def filter_billing(df, start=None, end=None, **filters):
    out = df
    if start is not None:
        out = out[out["date"] >= pd.Timestamp(start)]
    if end is not None:
        out = out[out["date"] <= pd.Timestamp(end)]
    for col, values in filters.items():
        if values:
            out = out[out[col].isin(values)]
    return out


def cost_by(df, group_col, granularity="Monthly"):
    """Pivot: rows = period, columns = group values."""
    period = "month" if granularity == "Monthly" else "date"
    return (
        df.groupby([period, group_col])["cost"].sum().reset_index()
        .rename(columns={period: "period"})
    )


def monthly_totals(df):
    return df.groupby("month")["cost"].sum()


def month_over_month(df, group_col):
    """Last two full months side by side with the change."""
    full_months = sorted(m for m in df["month"].unique() if m < AS_OF.strftime("%Y-%m"))
    if len(full_months) < 2:
        return pd.DataFrame()
    prev, last = full_months[-2], full_months[-1]
    pivot = df[df["month"].isin([prev, last])].pivot_table(
        index=group_col, columns="month", values="cost", aggfunc="sum", fill_value=0
    )
    pivot["change_usd"] = pivot[last] - pivot[prev]
    pivot["change_pct"] = np.where(pivot[prev] > 0, pivot["change_usd"] / pivot[prev] * 100, np.nan)
    return pivot.sort_values(last, ascending=False)


def tag_coverage(df):
    """Share of cost that is missing each tag."""
    total = df["cost"].sum()
    rows = []
    for tag in config.TAG_KEYS:
        missing = df.loc[df[tag] == "(untagged)", "cost"].sum()
        rows.append({"tag": tag, "untagged_cost": missing,
                     "untagged_pct": missing / total * 100 if total else 0})
    return pd.DataFrame(rows)


def detect_anomalies(df, group_col="service", window=14, z_threshold=3.0, min_extra=10.0):
    """Flag days where a group's cost is far above its recent normal.

    For each group we compare a day's cost with the mean and standard
    deviation of the previous `window` days. A day is an anomaly when the
    z-score is above the threshold AND the extra spend is at least
    `min_extra` dollars, so tiny services do not raise noise.
    """
    daily = df.groupby(["date", group_col])["cost"].sum().unstack(fill_value=0).sort_index()
    rolling_mean = daily.shift(1).rolling(window, min_periods=7).mean()
    rolling_std = daily.shift(1).rolling(window, min_periods=7).std()
    z = (daily - rolling_mean) / rolling_std.replace(0, np.nan)
    extra = daily - rolling_mean
    hits = (z > z_threshold) & (extra > min_extra)
    rows = []
    for date, group in zip(*np.where(hits.values)):
        d, g = daily.index[date], daily.columns[group]
        rows.append({
            "date": d.date(), group_col: g,
            "cost": daily.iloc[date, group], "expected": rolling_mean.iloc[date, group],
            "extra_cost": extra.iloc[date, group], "z_score": z.iloc[date, group],
        })
    return pd.DataFrame(rows)


def forecast_monthly(df, months_ahead=3, history_days=90):
    """Simple linear trend on the last `history_days` of daily cost.

    Returns a DataFrame of future months with a forecast and a low/high
    band (plus/minus the spread of the residuals). This is a straight line,
    so it is only a rough guide.
    """
    daily = df.groupby("date")["cost"].sum()
    hist = daily[daily.index > daily.index.max() - pd.Timedelta(days=history_days)]
    x = (hist.index - hist.index.min()).days.values
    slope, intercept = np.polyfit(x, hist.values, 1)
    resid_std = np.std(hist.values - (slope * x + intercept))

    last_day = daily.index.max()
    future = pd.date_range(last_day + pd.Timedelta(days=1),
                           (last_day + pd.offsets.MonthEnd(months_ahead)), freq="D")
    fx = (future - hist.index.min()).days.values
    pred = pd.Series(slope * fx + intercept, index=future)

    rows = []
    for month, vals in pred.groupby(pred.index.strftime("%Y-%m")):
        actual = daily[daily.index.strftime("%Y-%m") == month].sum()
        n = len(vals)
        rows.append({
            "month": month,
            "actual_so_far": actual,
            "forecast": actual + vals.sum(),
            "low": actual + vals.sum() - 1.96 * resid_std * np.sqrt(n),
            "high": actual + vals.sum() + 1.96 * resid_std * np.sqrt(n),
        })
    return pd.DataFrame(rows), slope


def month_end_forecast(df, month=None):
    """Month-to-date spend plus run rate of the last 7 days, per department."""
    month = month or AS_OF.strftime("%Y-%m")
    cur = df[df["month"] == month]
    if cur.empty:
        return pd.DataFrame()
    last_day = cur["date"].max()
    days_in_month = last_day.days_in_month
    remaining = days_in_month - last_day.day
    recent = cur[cur["date"] > last_day - pd.Timedelta(days=7)]
    mtd = cur.groupby("department")["cost"].sum()
    run_rate = recent.groupby("department")["cost"].sum() / 7
    out = pd.DataFrame({"mtd": mtd, "daily_run_rate": run_rate}).fillna(0)
    out["forecast"] = out["mtd"] + out["daily_run_rate"] * remaining
    out.attrs["days_elapsed"] = last_day.day
    out.attrs["days_in_month"] = days_in_month
    return out


# --------------------------------------------------------------- Floci CE API
def floci_cost_and_usage(start, end, granularity="DAILY", group_by="SERVICE"):
    """Call Floci's GetCostAndUsage and flatten the response."""
    ce = aws_clients.client("ce")
    kwargs = {
        "TimePeriod": {"Start": str(start), "End": str(end)},
        "Granularity": granularity,
        "Metrics": ["UnblendedCost", "UsageQuantity"],
    }
    if group_by:
        kwargs["GroupBy"] = [{"Type": "DIMENSION", "Key": group_by}]
    resp = ce.get_cost_and_usage(**kwargs)
    rows = []
    for period in resp["ResultsByTime"]:
        for g in period.get("Groups", []):
            rows.append({
                "start": period["TimePeriod"]["Start"],
                "group": g["Keys"][0],
                "cost_usd": float(g["Metrics"]["UnblendedCost"]["Amount"]),
                "usage": float(g["Metrics"]["UsageQuantity"]["Amount"]),
            })
        if not period.get("Groups"):
            rows.append({
                "start": period["TimePeriod"]["Start"], "group": "Total",
                "cost_usd": float(period["Total"]["UnblendedCost"]["Amount"]),
                "usage": float(period["Total"].get("UsageQuantity", {}).get("Amount", 0)),
            })
    return pd.DataFrame(rows), resp


def floci_ce_window(days=7):
    end = dt.date.today() + dt.timedelta(days=1)
    return end - dt.timedelta(days=days), end


def floci_tag_check():
    """Read every tagged resource from Floci (Tagging API) and report missing tags.

    Also asks Cost Explorer which tag keys it knows about (GetTags).
    """
    import datetime as _dt

    from finops import config as _config
    pages = aws_clients.client("resourcegroupstaggingapi").get_paginator("get_resources")
    rows = []
    for page in pages.paginate(ResourcesPerPage=50):
        for res in page["ResourceTagMappingList"]:
            tags = {t["Key"]: t["Value"] for t in res.get("Tags", [])}
            rows.append({"resource": tags.get("Name", res["ResourceARN"].split(":")[-1]),
                         "arn": res["ResourceARN"],
                         **{k: tags.get(k, "") for k in _config.TAG_KEYS}})
    df = pd.DataFrame(rows)
    if not df.empty:
        df["missing_tags"] = df[_config.TAG_KEYS].eq("").apply(
            lambda r: ", ".join(k for k, v in r.items() if v), axis=1)
    today = _dt.date.today()
    ce_tags = aws_clients.client("ce").get_tags(
        TimePeriod={"Start": str(today - _dt.timedelta(days=30)),
                    "End": str(today + _dt.timedelta(days=1))}).get("Tags", [])
    return df, ce_tags
