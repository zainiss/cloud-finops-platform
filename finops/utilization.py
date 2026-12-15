"""Module 10 helpers: resource utilization and rightsizing.

Hourly CPU, memory and network numbers are SIMULATED (Floci does not run
real workloads). scripts/seed_floci.py writes them into Floci CloudWatch
with PutMetricData and this module reads them back with GetMetricData,
so the app uses the real CloudWatch API. If Floci is not running the CSV
is used instead.
"""
import datetime as dt

import numpy as np
import pandas as pd

from finops import aws_clients, config

UTIL_CSV = config.DATA_DIR / "utilization_hourly.csv"
CUSTOM_NAMESPACE = "FinOps/Simulated"
START = dt.datetime(2026, 12, 1)
END = dt.datetime(2026, 12, 15)

# Size ladders used to pick a one-step smaller or larger instance
LADDERS = [
    ["t3.micro", "t3.small", "t3.medium", "t3.large", "t3.xlarge"],
    ["m5.large", "m5.xlarge", "m5.2xlarge"],
    ["c5.large", "c5.xlarge"],
    ["r5.large"],
    ["db.t3.micro", "db.t3.small", "db.t3.medium", "db.t3.large"],
    ["db.m5.large"],
    ["db.r5.large"],
]

# Thresholds (documented in docs/assumptions.md)
IDLE_AVG_CPU = 5
IDLE_MAX_CPU = 10
IDLE_AVG_NET_MB = 5
LOW_CPU_HOUR = 5          # an hour below this CPU counts as "doing nothing"
SCHEDULE_LOW_SHARE = 50   # % of hours idle before we suggest a schedule
OVER_P95_CPU = 40
OVER_MAX_MEM = 60
UNDER_P95_CPU = 85
UNDER_AVG_MEM = 85
BURSTY_AVG_CPU = 20
BURSTY_P95_CPU = 70


def load_csv():
    return pd.read_csv(UTIL_CSV, parse_dates=["timestamp"], keep_default_na=False)


def cpu_metric(row):
    if row["service_code"] == "AmazonRDS":
        return "AWS/RDS", "DBInstanceIdentifier"
    return "AWS/EC2", "InstanceId"


def load_from_cloudwatch(resources):
    """GetMetricData for CPU, memory and network of every resource.

    `resources` is a DataFrame with resource_id and service_code.
    Returns the same long format as the CSV.
    """
    cw = aws_clients.client("cloudwatch")
    queries, meta = [], {}
    for i, r in enumerate(resources.to_dict("records")):
        ns, dim = cpu_metric(r)
        for metric, (namespace, name, dim_name) in {
            "cpu_pct": (ns, "CPUUtilization", dim),
            "mem_pct": (CUSTOM_NAMESPACE, "mem_used_percent", "ResourceId"),
            "network_out_mb": (CUSTOM_NAMESPACE, "network_out_mb", "ResourceId"),
        }.items():
            qid = f"q{i}_{metric.split('_')[0]}"
            meta[qid] = (r["resource_id"], metric)
            queries.append({
                "Id": qid,
                "MetricStat": {
                    "Metric": {"Namespace": namespace, "MetricName": name,
                               "Dimensions": [{"Name": dim_name, "Value": r["resource_id"]}]},
                    "Period": 3600,
                    "Stat": "Average",
                },
            })
    values = {}
    for chunk_start in range(0, len(queries), 400):
        token = None
        while True:
            kwargs = {"MetricDataQueries": queries[chunk_start:chunk_start + 400],
                      "StartTime": START, "EndTime": END, "MaxDatapoints": 100000}
            if token:
                kwargs["NextToken"] = token
            resp = cw.get_metric_data(**kwargs)
            for res in resp["MetricDataResults"]:
                rid, metric = meta[res["Id"]]
                for ts, v in zip(res["Timestamps"], res["Values"]):
                    key = (rid, ts.replace(tzinfo=None))
                    values.setdefault(key, {})[metric] = v
            token = resp.get("NextToken")
            if not token:
                break
    if not values:
        return pd.DataFrame()
    df = pd.DataFrame([
        {"resource_id": rid, "timestamp": ts, **m} for (rid, ts), m in values.items()
    ])
    info = resources.drop_duplicates("resource_id")
    return df.merge(info, on="resource_id", how="left").sort_values(["resource_id", "timestamp"])


def load_utilization():
    """Return (DataFrame, source label). CloudWatch first, CSV as fallback."""
    csv = load_csv()
    info_cols = ["resource_id", "resource_name", "service_code", "instance_type",
                 "region", "department", "environment"]
    if aws_clients.floci_is_up():
        try:
            cw = load_from_cloudwatch(csv[info_cols].drop_duplicates("resource_id"))
            if not cw.empty and cw["cpu_pct"].notna().any():
                return cw, "Floci CloudWatch (GetMetricData) - simulated metric values"
        except Exception:
            pass
    return csv, "Local CSV - simulated metric values"


def summarize(util):
    """One row per resource with the stats used for rightsizing."""
    def stats(g):
        cpu = g["cpu_pct"].dropna()
        return pd.Series({
            "hours": len(cpu),
            "avg_cpu": cpu.mean(),
            "p95_cpu": np.percentile(cpu, 95) if len(cpu) else np.nan,
            "max_cpu": cpu.max(),
            "avg_mem": g["mem_pct"].mean(),
            "max_mem": g["mem_pct"].max(),
            "avg_net_mb": g["network_out_mb"].mean(),
            "low_cpu_hours_pct": (cpu < LOW_CPU_HOUR).mean() * 100 if len(cpu) else np.nan,
        })

    info = util.drop_duplicates("resource_id").set_index("resource_id")[
        ["resource_name", "service_code", "instance_type", "region", "department", "environment"]
    ]
    s = util.groupby("resource_id")[["cpu_pct", "mem_pct", "network_out_mb"]].apply(stats)
    out = info.join(s)
    out[["status", "reason"]] = out.apply(lambda r: pd.Series(classify(r)), axis=1)
    out["suggested_type"] = out.apply(suggest_type, axis=1)
    return out.reset_index()


def classify(r):
    """Return (status, reason). Uses CPU, memory, network and time pattern together."""
    if r.avg_cpu < IDLE_AVG_CPU and r.max_cpu < IDLE_MAX_CPU and r.avg_net_mb < IDLE_AVG_NET_MB:
        return "Idle", (f"CPU never above {r.max_cpu:.0f}%, almost no network traffic "
                        f"({r.avg_net_mb:.1f} MB/h). Check with the owner before stopping.")
    if r.avg_mem > UNDER_AVG_MEM or (r.p95_cpu > UNDER_P95_CPU and r.avg_cpu > 60):
        return "Under-provisioned", (f"Memory averages {r.avg_mem:.0f}% (p95 CPU {r.p95_cpu:.0f}%). "
                                     "Risk of slowdowns, consider one size up.")
    if r.avg_cpu < BURSTY_AVG_CPU and r.p95_cpu > BURSTY_P95_CPU:
        return "Bursty", (f"Average CPU is only {r.avg_cpu:.0f}% but p95 is {r.p95_cpu:.0f}%. "
                          "Short heavy jobs need this size, keep it.")
    if r.low_cpu_hours_pct >= SCHEDULE_LOW_SHARE:
        return "Off-hours idle", (f"Below {LOW_CPU_HOUR}% CPU for {r.low_cpu_hours_pct:.0f}% of hours "
                                  "(nights and weekends). Run it on a schedule.")
    if r.p95_cpu < OVER_P95_CPU and r.max_mem < OVER_MAX_MEM:
        return "Over-provisioned", (f"p95 CPU {r.p95_cpu:.0f}% and memory never above "
                                    f"{r.max_mem:.0f}%. One size smaller should still fit.")
    if r.p95_cpu < OVER_P95_CPU:
        return "Right-sized", (f"CPU is low (p95 {r.p95_cpu:.0f}%) but memory reaches "
                               f"{r.max_mem:.0f}%, so CPU alone is not a reason to shrink it.")
    return "Right-sized", f"p95 CPU {r.p95_cpu:.0f}%, memory {r.avg_mem:.0f}% on average."


def _step(instance_type, step):
    for ladder in LADDERS:
        if instance_type in ladder:
            i = ladder.index(instance_type) + step
            if 0 <= i < len(ladder):
                return ladder[i]
    return None


def suggest_type(r):
    if r.status == "Over-provisioned":
        return _step(r.instance_type, -1) or ""
    if r.status == "Under-provisioned":
        return _step(r.instance_type, +1) or ""
    return ""
