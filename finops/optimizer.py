"""Module 7: optimization engine.

Builds a list of recommendations from three inputs:
  * last month's simulated bill per resource (the baseline)
  * the utilization summary from finops.utilization
  * real AWS list prices (on-demand and 1-year reserved)

Every recommendation is HYPOTHETICAL. It estimates what the bill would
have been if the change had been in place for the whole month, and it
says what must be checked before acting. Savings are never applied to a
resource by looking at CPU alone.
"""
from dataclasses import asdict, dataclass, field

import pandas as pd

from finops import config, utilization

WEEKDAYS_PER_MONTH = 21.7


@dataclass
class Recommendation:
    rec_id: str
    category: str
    title: str
    resource_id: str
    resource_name: str
    department: str
    service: str
    current_monthly: float
    optimized_monthly: float
    risk: str
    effort: str
    action: str
    evidence: str
    caveat: str
    assumptions: list = field(default_factory=list)

    @property
    def savings(self):
        return self.current_monthly - self.optimized_monthly


def _price(prices, svc, region, key):
    return prices[(svc, region, key)]


def baseline_by_resource(billing, month):
    """Cost and quantity per resource for the baseline month."""
    m = billing[billing["month"] == month]
    agg = m.groupby("resource_id").agg(
        cost=("cost", "sum"), quantity=("usage_quantity", "sum"),
        resource_name=("resource_name", "first"), department=("department", "first"),
        service=("service", "first"), service_code=("service_code", "first"),
        region=("region", "first"), usage_type=("usage_type", "first"),
    )
    return agg


def build_recommendations(billing, util_summary, prices, month="2026-11"):
    base = baseline_by_resource(billing, month)
    util = util_summary.set_index("resource_id")
    recs = []
    n = 0

    def add(**kw):
        nonlocal n
        n += 1
        recs.append(Recommendation(rec_id=f"R{n:02d}", **kw))

    def row(rid):
        return base.loc[rid]

    # 1. Idle instances -------------------------------------------------------
    for rid, u in util[util["status"] == "Idle"].iterrows():
        b = row(rid)
        add(category="Idle resources", title=f"Stop and remove idle instance {b.resource_name}",
            resource_id=rid, resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=0.0,
            risk="Low", effort="Low",
            action="Find the owner (it has no tags), take an AMI backup, stop it for 2 weeks, then terminate.",
            evidence=f"Avg CPU {u.avg_cpu:.1f}%, max {u.max_cpu:.1f}%, network {u.avg_net_mb:.1f} MB/h, memory {u.avg_mem:.0f}%, no owner tag.",
            caveat="Low CPU alone is not proof. Network, memory and missing ownership all point the same way, but the owner still has to confirm.",
            assumptions=["AMI snapshot storage is small and not counted."])

    # 2. Unattached volumes ---------------------------------------------------
    orphan = base[(base.index.str.startswith("vol-")) & (base["department"] == "(untagged)")]
    for rid, b in orphan.iterrows():
        add(category="Idle resources", title="Delete unattached EBS volumes",
            resource_id=rid, resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=0.0,
            risk="Low", effort="Low",
            action="Confirm nothing needs the data, snapshot anything worth keeping, then delete the volumes.",
            evidence=f"{b.quantity:,.0f} GB-month of gp3 not attached to any instance since the July migration.",
            caveat="If a snapshot is kept it costs $0.05 per GB-month, which lowers the saving.",
            assumptions=["gp3 at $0.08 per GB-month (us-east-1)."])

    # 3. Schedules for off-hours idle -----------------------------------------
    for rid, u in util[util["status"] == "Off-hours idle"].iterrows():
        b = row(rid)
        is_dev = b.department == "Development"
        hours_per_day = 12 if is_dev else 13
        hours = hours_per_day * WEEKDAYS_PER_MONTH
        fraction = hours / config.HOURS_PER_MONTH
        window = "7 AM to 7 PM" if is_dev else "7 AM to 8 PM"
        add(category="Scheduling", title=f"Run {b.resource_name} on weekdays {window} only",
            resource_id=rid, resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=b.cost * fraction,
            risk="Low" if is_dev else "Medium", effort="Low",
            action="Use AWS Instance Scheduler or an EventBridge rule to stop it at night and on weekends.",
            evidence=f"CPU under 5% for {u.low_cpu_hours_pct:.0f}% of hours; busy only on weekday daytime.",
            caveat="Check for night jobs or people in other time zones first." if not is_dev
            else "Developers lose access after hours unless they start it on demand.",
            assumptions=[f"{hours:.0f} running hours instead of 730 per month.",
                         "Attached EBS still bills while stopped (not counted here)."])

    # 4. Rightsizing ----------------------------------------------------------
    for rid, u in util[util["status"].isin(["Over-provisioned", "Under-provisioned"])].iterrows():
        b = row(rid)
        new_type = u.suggested_type
        if not new_type:
            continue
        old_price = _price(prices, b.service_code, b.region, u.instance_type)[0]
        new_price = _price(prices, b.service_code, b.region, new_type)[0]
        optimized = b.cost * new_price / old_price
        up = u.status == "Under-provisioned"
        add(category="Rightsizing" if not up else "Performance fix",
            title=f"{'Upsize' if up else 'Downsize'} {b.resource_name} from {u.instance_type} to {new_type}",
            resource_id=rid, resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=optimized,
            risk="Medium" if (up or b.department != "Development") else "Low", effort="Low",
            action="Change the instance type in a maintenance window and watch CPU and memory for a week."
            if not up else "Move to the larger size to stop memory pressure. This adds cost on purpose.",
            evidence=u.reason,
            caveat="Halving the size roughly doubles CPU use; p95 must stay under about 80% afterwards."
            if not up else "Not a saving. Included so the optimized total is honest.",
            assumptions=[f"{u.instance_type} ${old_price}/h vs {new_type} ${new_price}/h on-demand."])

    # 5. Reserved instances for steady right-sized production -------------------
    steady = util[(util["status"] == "Right-sized") & (util["environment"] == "Production")]
    for rid, u in steady.iterrows():
        b = row(rid)
        od, ri, _ = _price(prices, b.service_code, b.region, u.instance_type)
        if not ri:
            continue
        add(category="Commitment discounts",
            title=f"Buy a 1-year reserved instance for {b.resource_name}",
            resource_id=rid, resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=b.cost * ri / od,
            risk="Medium", effort="Low",
            action="Buy a 1-year standard RI, no upfront, for this instance type and region.",
            evidence=f"Runs 24/7 in production with steady load (avg CPU {u.avg_cpu:.0f}%, p95 {u.p95_cpu:.0f}%).",
            caveat="You pay for the full year even if the server is removed or resized.",
            assumptions=[f"On-demand ${od}/h vs reserved ${ri}/h ({(1 - ri / od) * 100:.0f}% off)."])

    # 6. S3 lifecycle tiering -------------------------------------------------
    s3_moves = {
        "s3-dev-artifacts-old": ("Glacier Flexible Retrieval", "Builds older than 90 days are almost never used."),
        "s3-shop-logs": ("Glacier Flexible Retrieval", "Logs are kept for audit and read only if there is an incident."),
        "s3-ana-reports": ("Glacier Instant Retrieval", "Reports are opened a few times a quarter but need to open fast."),
        "s3-ana-raw-old": ("Glacier Flexible Retrieval", "Raw files over a year old are kept for compliance only."),
    }
    for rid, (target, why) in s3_moves.items():
        if rid not in base.index:
            continue
        b = row(rid)
        std_price = _price(prices, "AmazonS3", b.region, "Standard")[0]
        new_price = _price(prices, "AmazonS3", b.region, target)[0]
        add(category="Storage tiering", title=f"Move {b.resource_name} to S3 {target}",
            resource_id=rid, resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost,
            optimized_monthly=b.cost * new_price / std_price,
            risk="Low", effort="Low",
            action=f"Add an S3 lifecycle rule that moves these objects to {target}.",
            evidence=f"{b.quantity:,.0f} GB-month in S3 Standard. {why}",
            caveat="Retrieval fees and a 90-day minimum storage time apply. Transition requests cost a little once.",
            assumptions=[f"Standard ${std_price}/GB-month vs {target} ${new_price}/GB-month."])

    # 7. Log volume -----------------------------------------------------------
    if "cw-cs-logs" in base.index:
        b = row("cw-cs-logs")
        add(category="Logging and monitoring",
            title="Turn support-api logging from DEBUG to INFO",
            resource_id="cw-cs-logs", resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=b.cost * 0.3,
            risk="Low", effort="Low",
            action="Change the Lambda log level to INFO and set a 30-day retention on the log group.",
            evidence=f"{b.quantity:,.0f} GB of logs ingested last month with DEBUG logging still on.",
            caveat="Less detail when debugging. DEBUG can be switched on again for a short time.",
            assumptions=["INFO level writes about 30% of the DEBUG volume (estimate)."])

    # 8. Athena query cost ----------------------------------------------------
    if "athena-ana" in base.index:
        b = row("athena-ana")
        add(category="Query optimization",
            title="Partition the data lake and store it as Parquet for Athena",
            resource_id="athena-ana", resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=b.cost * 0.4,
            risk="Low", effort="Medium",
            action="Convert the main tables to Parquet partitioned by date and update dashboard queries to filter by date.",
            evidence=f"{b.quantity:,.1f} TB scanned last month at $5 per TB, mostly full-table scans.",
            caveat="Needs data engineering time. The 60% cut is an estimate; real results depend on the queries.",
            assumptions=["Columnar format plus partitions cut data scanned by about 60%."])

    # 9. Backup retention -----------------------------------------------------
    if "bkp-ebs-snapshots" in base.index:
        b = row("bkp-ebs-snapshots")
        base_gb, daily_gb = 1500, 50
        new_gb = base_gb + daily_gb * 35
        old_gb = base_gb + daily_gb * 90
        add(category="Backup and retention",
            title="Keep daily EBS snapshots for 35 days instead of 90",
            resource_id="bkp-ebs-snapshots", resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost, optimized_monthly=b.cost * new_gb / old_gb,
            risk="Medium", effort="Low",
            action="Change the retention in the backup plan, and keep monthly snapshots for 12 months if policy needs it.",
            evidence=f"About {old_gb:,} GB of snapshots kept for 90 days.",
            caveat="Check the company's retention policy and recovery needs before shortening it.",
            assumptions=[f"{base_gb} GB full copy plus about {daily_gb} GB of changes per day."])
    if "bkp-ddb-warm" in base.index:
        b = row("bkp-ddb-warm")
        warm, cold = _price(prices, "AWSBackup", "us-east-1", "dynamodb-warm-backup")[0], \
            _price(prices, "AWSBackup", "us-east-1", "dynamodb-cold-backup")[0]
        share_cold = 0.75
        add(category="Backup and retention",
            title="Move DynamoDB backups older than 30 days to cold storage",
            resource_id="bkp-ddb-warm", resource_name=b.resource_name, department=b.department,
            service=b.service, current_monthly=b.cost,
            optimized_monthly=b.cost * ((1 - share_cold) + share_cold * cold / warm),
            risk="Low", effort="Low",
            action="Add a move-to-cold-storage rule after 30 days in the AWS Backup plan.",
            evidence=f"{b.quantity:,.0f} GB-month all kept in warm storage.",
            caveat="Cold storage has a 90-day minimum and restores take longer.",
            assumptions=[f"About {share_cold:.0%} of backups are older than 30 days; warm ${warm} vs cold ${cold} per GB-month."])

    # 10. Tagging (governance, no direct saving) ------------------------------
    untagged = base[base["department"] == "(untagged)"]
    missing_cc = billing[(billing["month"] == month) & (billing["cost_center"] == "(untagged)")]
    if len(untagged) or len(missing_cc):
        names = sorted(set(untagged["resource_name"]) | set(missing_cc["resource_name"]))
        add(category="Governance", title="Tag every resource with department, owner and cost center",
            resource_id="(several)", resource_name=", ".join(names), department="(several)",
            service="All", current_monthly=0.0, optimized_monthly=0.0, risk="Low", effort="Low",
            action="Add the missing tags and turn on a tag policy so new resources cannot skip them.",
            evidence=f"${missing_cc['cost'].sum():,.0f} last month had no cost center tag.",
            caveat="No direct saving, but untagged spend cannot be charged back or budgeted.",
            assumptions=[])

    return recs


def to_frame(recs):
    df = pd.DataFrame([{**asdict(r), "savings": r.savings} for r in recs])
    if df.empty:
        return df
    df["savings_pct_of_line"] = (df["savings"] / df["current_monthly"].where(df["current_monthly"] > 0) * 100)
    df["assumptions"] = df["assumptions"].apply(lambda a: " ".join(a))
    return df.sort_values("savings", ascending=False).reset_index(drop=True)


def scenario(rec_df, baseline_total, selected_ids):
    """Original vs optimized totals for the selected recommendations."""
    chosen = rec_df[rec_df["rec_id"].isin(selected_ids)]
    savings = chosen["savings"].sum()
    optimized = baseline_total - savings
    return {
        "baseline": baseline_total,
        "savings": savings,
        "optimized": optimized,
        "savings_pct": savings / baseline_total * 100 if baseline_total else 0,
        "count": len(chosen),
    }


def by_department(billing, rec_df, selected_ids, month):
    base = billing[billing["month"] == month].groupby("department")["cost"].sum()
    chosen = rec_df[rec_df["rec_id"].isin(selected_ids)]
    sav = chosen.groupby("department")["savings"].sum()
    out = pd.DataFrame({"original": base, "savings": sav}).fillna(0)
    out = out[out.index != "(several)"]
    out["optimized"] = out["original"] - out["savings"]
    out["budget"] = [config.DEPARTMENT_BUDGETS.get(d, 0.0) for d in out.index]
    return out


PRESETS = ["Recommended (low risk plus performance fixes)", "Low risk only", "Low and medium risk"]


def preset(recs, name):
    """Rec ids for a named preset.

    Recommended = every low risk change plus the performance fixes, so no
    server that is short on capacity is left as it is.
    """
    if name == "Low risk only":
        return recs.loc[recs["risk"] == "Low", "rec_id"].tolist()
    if name == "Low and medium risk":
        return recs.loc[recs["risk"].isin(["Low", "Medium"]), "rec_id"].tolist()
    if name.startswith("Recommended"):
        mask = (recs["risk"] == "Low") | (recs["category"] == "Performance fix")
        return recs.loc[mask, "rec_id"].tolist()
    raise ValueError(name)
