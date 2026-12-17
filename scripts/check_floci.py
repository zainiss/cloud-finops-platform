"""Check which AWS operations the installed Floci version supports.

The brief asks us to verify this before building each module. This script
calls every operation the platform uses (plus a few it would like to use)
and prints a table. Results are also saved to docs/floci_check_results.csv.

Usage:
    python scripts/check_floci.py
"""
import datetime as dt
import sys
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from finops import aws_clients, config  # noqa: E402

TODAY = dt.date(2026, 12, 15)
WINDOW = {"Start": "2026-12-01", "End": "2026-12-15"}


def checks():
    pricing = aws_clients.client("pricing")
    ce = aws_clients.client("ce")
    budgets = aws_clients.client("budgets")
    cw = aws_clients.client("cloudwatch")
    tagging = aws_clients.client("resourcegroupstaggingapi")
    return [
        ("Pricing", "DescribeServices", 1, lambda: pricing.describe_services()),
        ("Pricing", "GetAttributeValues", 1,
         lambda: pricing.get_attribute_values(ServiceCode="AmazonEC2", AttributeName="regionCode")),
        ("Pricing", "GetProducts", 1,
         lambda: pricing.get_products(ServiceCode="AmazonEC2", MaxResults=5)),
        ("Pricing", "ListPriceLists", 1,
         lambda: pricing.list_price_lists(ServiceCode="AmazonEC2", CurrencyCode="USD",
                                          EffectiveDate=dt.datetime(2026, 12, 15),
                                          RegionCode="us-east-1")),
        ("Cost Explorer", "GetCostAndUsage", 2,
         lambda: ce.get_cost_and_usage(TimePeriod=WINDOW, Granularity="DAILY",
                                       Metrics=["UnblendedCost"],
                                       GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])),
        ("Cost Explorer", "GetDimensionValues", 2,
         lambda: ce.get_dimension_values(TimePeriod=WINDOW, Dimension="SERVICE")),
        ("Cost Explorer", "GetTags", 2, lambda: ce.get_tags(TimePeriod=WINDOW)),
        ("Cost Explorer", "GetCostForecast", 2,
         lambda: ce.get_cost_forecast(TimePeriod={"Start": "2026-12-16", "End": "2027-01-01"},
                                      Metric="UNBLENDED_COST", Granularity="MONTHLY")),
        ("Cost Explorer", "GetRightsizingRecommendation", 10,
         lambda: ce.get_rightsizing_recommendation(Service="AmazonEC2")),
        ("Cost Explorer", "GetAnomalies", 2,
         lambda: ce.get_anomalies(DateInterval={"StartDate": "2026-12-01"})),
        ("Budgets", "DescribeBudgets", 9,
         lambda: budgets.describe_budgets(AccountId="000000000000")),
        ("Budgets", "DescribeNotificationsForBudget", 9,
         lambda: budgets.describe_notifications_for_budget(AccountId="000000000000",
                                                           BudgetName="finops-org-monthly")),
        ("CloudWatch", "ListMetrics", 10, lambda: cw.list_metrics(Namespace="AWS/EC2")),
        ("CloudWatch", "GetMetricData", 10,
         lambda: cw.get_metric_data(
             StartTime=dt.datetime(2026, 12, 1), EndTime=dt.datetime(2026, 12, 15),
             MetricDataQueries=[{"Id": "q", "MetricStat": {"Metric": {
                 "Namespace": "AWS/EC2", "MetricName": "CPUUtilization"},
                 "Period": 3600, "Stat": "Average"}}])),
        ("Tagging", "GetResources", 2, lambda: tagging.get_resources(ResourcesPerPage=50)),
        ("EC2", "DescribeInstances", 10, lambda: aws_clients.client("ec2").describe_instances()),
        ("S3", "ListBuckets", 7, lambda: aws_clients.client("s3").list_buckets()),
        ("AWS Backup", "ListBackupVaults", 7, lambda: aws_clients.client("backup").list_backup_vaults()),
        ("CUR", "DescribeReportDefinitions", 2,
         lambda: aws_clients.client("cur").describe_report_definitions()),
    ]


def summarize(resp):
    for key in ("PriceList", "Services", "AttributeValues", "PriceLists", "ResultsByTime",
                "DimensionValues", "Tags", "Budgets", "Notifications", "Metrics",
                "MetricDataResults", "ResourceTagMappingList", "Reservations", "Buckets",
                "BackupVaultList", "ReportDefinitions", "RightsizingRecommendations",
                "Anomalies"):
        if key in resp:
            return f"{len(resp[key])} {key}"
    if "Total" in resp:
        return f"forecast {resp['Total']}"
    return "ok"


def main():
    try:
        version = requests.get(f"{config.FLOCI_ENDPOINT}/_floci/health", timeout=5).json()
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"Floci is not reachable at {config.FLOCI_ENDPOINT}: {exc}")
    print(f"Floci at {config.FLOCI_ENDPOINT}: {version.get('version', version)}")
    rows = []
    for service, op, module, call in checks():
        try:
            result, detail = "Works", summarize(call())
        except Exception as exc:  # noqa: BLE001
            resp = getattr(exc, "response", None) or {}
            code = resp.get("Error", {}).get("Code", type(exc).__name__)
            result, detail = "Not supported" if "Unknown" in code or "NotImpl" in code \
                else "Error", code
        rows.append({"service": service, "operation": op, "module": module,
                     "result": result, "detail": detail})
        print(f"{service:14} {op:32} {result:14} {detail}")
    out = config.ROOT / "docs" / "floci_check_results.csv"
    out.parent.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(out, index=False)
    print(f"\nSaved {out}")


if __name__ == "__main__":
    main()
