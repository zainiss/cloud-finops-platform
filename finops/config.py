"""Shared settings. Everything can be overridden with environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
REPORTS_DIR = ROOT / "reports"

# 127.0.0.1 instead of localhost: on Windows, localhost tries IPv6 first and can be slow
FLOCI_ENDPOINT = os.getenv("FLOCI_ENDPOINT", "http://127.0.0.1:4566")
AWS_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "test")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "test")

HOURS_PER_MONTH = 730  # AWS uses 730 hours for monthly estimates

# Demo scenario from the term project brief
ORG_MONTHLY_BUDGET = 5000.0
SAVINGS_TARGET_PCT = 15.0
DEPARTMENT_BUDGETS = {
    "Development": 1000.0,
    "E-commerce": 3000.0,
    "Analytics": 1500.0,
    "Customer Services": 800.0,
    "IT Operations": 700.0,
}
ALERT_THRESHOLDS = [50, 80, 100]

REGION_NAMES = {
    "us-east-1": "US East (N. Virginia)",
    "us-west-2": "US West (Oregon)",
    "ca-central-1": "Canada (Central)",
}

SERVICE_NAMES = {
    "AmazonEC2": "Amazon EC2",
    "AmazonRDS": "Amazon RDS",
    "AmazonS3": "Amazon S3",
    "AWSLambda": "AWS Lambda",
    "AmazonDynamoDB": "Amazon DynamoDB",
    "AWSELB": "Elastic Load Balancing",
    "AmazonAthena": "Amazon Athena",
    "AmazonCloudWatch": "Amazon CloudWatch",
    "AWSBackup": "AWS Backup",
}

TAG_KEYS = ["department", "project", "environment", "owner", "cost_center"]

# Labels used everywhere in the UI so the data source is always visible
SOURCE_FLOCI = "Floci API response"
SOURCE_SIMULATED = "Simulated dataset"
SOURCE_FALLBACK = "Local price file (Floci not reachable)"
