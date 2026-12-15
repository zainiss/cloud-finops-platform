"""Module 9 helpers: budgets, alerts and month-end forecasts."""
import pandas as pd

from finops import aws_clients, config

ACCOUNT_ID = "000000000000"  # Floci's default account
ALERT_EMAIL = "finops-team@example.com"  # placeholder subscriber for the demo


def status_for(pct):
    """Brief thresholds: 50% watch, 80% warning, 100% reached, over 100% exceeded."""
    if pct > 100:
        return "Exceeded"
    if pct >= 100:
        return "Budget reached"
    if pct >= 80:
        return "Warning"
    if pct >= 50:
        return "Watch"
    return "On track"


STATUS_COLORS = {
    "On track": "#2e7d32",
    "Watch": "#f9a825",
    "Warning": "#ef6c00",
    "Budget reached": "#c62828",
    "Exceeded": "#b71c1c",
}


def budget_table(billing, month, dept_budgets, org_budget):
    """Actual spend vs budget for one month, per department plus organization."""
    spend = billing[billing["month"] == month].groupby("department")["cost"].sum()
    rows = []
    for dept, budget in dept_budgets.items():
        actual = float(spend.get(dept, 0.0))
        rows.append({"budget_name": dept, "budget": budget, "actual": actual})
    untagged = float(spend.get("(untagged)", 0.0))
    if untagged:
        rows.append({"budget_name": "(untagged - no department budget)", "budget": 0.0,
                     "actual": untagged})
    rows.append({"budget_name": "Organization total", "budget": org_budget,
                 "actual": float(spend.sum())})
    df = pd.DataFrame(rows)
    df["remaining"] = df["budget"] - df["actual"]
    df["pct_used"] = (df["actual"] / df["budget"].where(df["budget"] > 0) * 100)
    df["status"] = df["pct_used"].apply(lambda p: status_for(p) if pd.notna(p) else "No budget")
    df["thresholds_crossed"] = df["pct_used"].apply(
        lambda p: ", ".join(f"{t}%" for t in config.ALERT_THRESHOLDS if pd.notna(p) and p >= t)
    )
    return df


def forecast_table(month_end, dept_budgets, org_budget):
    """Combine the month-end forecast with budgets."""
    rows = []
    for dept, budget in dept_budgets.items():
        f = month_end.loc[dept] if dept in month_end.index else None
        rows.append({
            "budget_name": dept, "budget": budget,
            "mtd": f["mtd"] if f is not None else 0.0,
            "forecast": f["forecast"] if f is not None else 0.0,
        })
    rows.append({"budget_name": "Organization total", "budget": org_budget,
                 "mtd": month_end["mtd"].sum(), "forecast": month_end["forecast"].sum()})
    df = pd.DataFrame(rows)
    df["forecast_pct"] = df["forecast"] / df["budget"] * 100
    df["forecast_status"] = df["forecast_pct"].apply(status_for)
    return df


def alerts(budget_df, forecast_df=None):
    """Plain-language alert messages for anything at or above 50%."""
    msgs = []
    for r in budget_df.itertuples():
        if pd.isna(r.pct_used) or r.pct_used < 50:
            continue
        level = "critical" if r.pct_used >= 100 else "warning" if r.pct_used >= 80 else "info"
        msgs.append((level, f"{r.budget_name}: ${r.actual:,.0f} spent of ${r.budget:,.0f} "
                            f"({r.pct_used:.0f}%). Status: {r.status}."))
    if forecast_df is not None:
        for r in forecast_df.itertuples():
            if r.forecast_pct >= 100:
                msgs.append(("critical", f"{r.budget_name} is forecast to end the month at "
                                         f"${r.forecast:,.0f}, {r.forecast_pct:.0f}% of its "
                                         f"${r.budget:,.0f} budget."))
    return msgs


# ------------------------------------------------------------- Floci Budgets
def _budget_payload(name, amount, department=None):
    budget = {
        "BudgetName": name,
        "BudgetLimit": {"Amount": f"{amount:.2f}", "Unit": "USD"},
        "TimeUnit": "MONTHLY",
        "BudgetType": "COST",
    }
    if department:
        budget["CostFilters"] = {"TagKeyValue": [f"user:department${department}"]}
    return budget


def _notifications():
    subs = [{"SubscriptionType": "EMAIL", "Address": ALERT_EMAIL}]
    out = [
        {"Notification": {"NotificationType": "ACTUAL", "ComparisonOperator": "GREATER_THAN",
                          "Threshold": float(t), "ThresholdType": "PERCENTAGE"},
         "Subscribers": subs}
        for t in config.ALERT_THRESHOLDS
    ]
    out.append({"Notification": {"NotificationType": "FORECASTED",
                                 "ComparisonOperator": "GREATER_THAN", "Threshold": 100.0,
                                 "ThresholdType": "PERCENTAGE"},
                "Subscribers": subs})
    return out


def budget_name_for(dept=None):
    return "finops-org-monthly" if dept is None else f"finops-{dept.lower().replace(' ', '-')}"


def save_budgets_to_floci(dept_budgets, org_budget):
    """Create (or replace) the budgets in Floci. Returns the names written."""
    client = aws_clients.client("budgets")
    existing = {b["BudgetName"] for b in
                client.describe_budgets(AccountId=ACCOUNT_ID).get("Budgets", [])}
    items = [(budget_name_for(None), org_budget, None)] + [
        (budget_name_for(d), amt, d) for d, amt in dept_budgets.items()
    ]
    written = []
    for name, amount, dept in items:
        if name in existing:
            client.delete_budget(AccountId=ACCOUNT_ID, BudgetName=name)
        client.create_budget(
            AccountId=ACCOUNT_ID,
            Budget=_budget_payload(name, amount, dept),
            NotificationsWithSubscribers=_notifications(),
        )
        written.append(name)
    return written


def describe_floci_budgets():
    client = aws_clients.client("budgets")
    rows = []
    for b in client.describe_budgets(AccountId=ACCOUNT_ID).get("Budgets", []):
        spend = b.get("CalculatedSpend", {})
        rows.append({
            "BudgetName": b["BudgetName"],
            "Limit (USD)": float(b["BudgetLimit"]["Amount"]),
            "ActualSpend (USD)": float(spend.get("ActualSpend", {}).get("Amount", 0)),
            "ForecastedSpend (USD)": float(spend.get("ForecastedSpend", {}).get("Amount", 0))
            if spend.get("ForecastedSpend") else None,
            "TimeUnit": b["TimeUnit"],
        })
    return pd.DataFrame(rows)


def floci_notifications(budget_name):
    client = aws_clients.client("budgets")
    resp = client.describe_notifications_for_budget(AccountId=ACCOUNT_ID, BudgetName=budget_name)
    return [n for n in resp.get("Notifications", [])]
