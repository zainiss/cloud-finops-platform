"""Load the demo company into Floci.

Creates, inside the local Floci emulator only:
  * tagged EC2 instances for every compute resource in the inventory
  * tagged S3 buckets
  * a DynamoDB table for the support system
  * AWS Budgets (organization + 5 departments) with 50/80/100% alerts
  * 14 days of hourly CloudWatch metrics (CPU, memory, network) taken from
    data/utilization_hourly.csv (simulated values)

Run it after Floci is up and after scripts/generate_datasets.py.
It is safe to run more than once.

Usage:
    python scripts/seed_floci.py
"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from finops import aws_clients, budgets, config, utilization  # noqa: E402


def tags_for(res):
    tags = [{"Key": "Name", "Value": res["name"]}, {"Key": "ResourceId", "Value": res["resource_id"]}]
    for key in config.TAG_KEYS:
        if res.get(key):
            tags.append({"Key": key, "Value": res[key]})
    return tags


def seed_ec2(inventory):
    compute = inventory[(inventory["service_code"] == "AmazonEC2") & (inventory["unit"] == "Hrs")]
    created = 0
    for region, group in compute.groupby("region"):
        ec2 = aws_clients.client("ec2", region)
        existing = set()
        for page in ec2.get_paginator("describe_instances").paginate(
            Filters=[{"Name": "tag-key", "Values": ["ResourceId"]}]
        ):
            for r in page["Reservations"]:
                for i in r["Instances"]:
                    if i["State"]["Name"] != "terminated":
                        existing |= {t["Value"] for t in i.get("Tags", []) if t["Key"] == "ResourceId"}
        image_id = ec2.describe_images()["Images"][0]["ImageId"]
        for res in group.to_dict("records"):
            if res["resource_id"] in existing:
                continue
            ec2.run_instances(
                ImageId=image_id, InstanceType=res["resource_key"], MinCount=1, MaxCount=1,
                TagSpecifications=[{"ResourceType": "instance", "Tags": tags_for(res)}],
            )
            created += 1
    print(f"EC2: created {created} instances ({len(compute)} in inventory)")


def seed_s3(inventory):
    s3 = aws_clients.client("s3")
    buckets = inventory[inventory["service_code"] == "AmazonS3"].copy()
    buckets["bucket"] = buckets["name"].str.extract(r"^([a-z0-9-]+)")[0]
    made = 0
    for bucket, group in buckets.groupby("bucket"):
        res = group.iloc[0].to_dict()
        try:
            if res["region"] == "us-east-1":
                s3.create_bucket(Bucket=bucket)
            else:
                s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={
                    "LocationConstraint": res["region"]})
            made += 1
        except s3.exceptions.BucketAlreadyOwnedByYou:
            pass
        tag_set = [t for t in tags_for(res) if t["Key"] not in ("ResourceId", "Name")]
        s3.put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": tag_set})
    print(f"S3: created {made} buckets")


def seed_dynamodb():
    ddb = aws_clients.client("dynamodb", "ca-central-1")
    if "support-tickets" in ddb.list_tables()["TableNames"]:
        print("DynamoDB: table already there")
        return
    ddb.create_table(
        TableName="support-tickets",
        AttributeDefinitions=[{"AttributeName": "ticket_id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "ticket_id", "KeyType": "HASH"}],
        BillingMode="PAY_PER_REQUEST",
        Tags=[{"Key": "department", "Value": "Customer Services"},
              {"Key": "project", "Value": "SupportDesk"}],
    )
    print("DynamoDB: created support-tickets")


def seed_budgets():
    names = budgets.save_budgets_to_floci(config.DEPARTMENT_BUDGETS, config.ORG_MONTHLY_BUDGET)
    print(f"Budgets: wrote {len(names)} budgets")


def seed_metrics():
    util = utilization.load_csv()
    cw = aws_clients.client("cloudwatch")
    batch, sent = [], 0

    def flush(namespace):
        nonlocal batch, sent
        if batch:
            cw.put_metric_data(Namespace=namespace, MetricData=batch)
            sent += len(batch)
            batch = []

    for res_id, g in util.groupby("resource_id"):
        svc = g["service_code"].iloc[0]
        ns, dim = utilization.cpu_metric({"service_code": svc})
        for metric, namespace, name, dim_name in [
            ("cpu_pct", ns, "CPUUtilization", dim),
            ("mem_pct", utilization.CUSTOM_NAMESPACE, "mem_used_percent", "ResourceId"),
            ("network_out_mb", utilization.CUSTOM_NAMESPACE, "network_out_mb", "ResourceId"),
        ]:
            for ts, value in zip(g["timestamp"], g[metric]):
                batch.append({
                    "MetricName": name,
                    "Dimensions": [{"Name": dim_name, "Value": res_id}],
                    "Timestamp": ts.to_pydatetime(),
                    "Value": float(value),
                    "Unit": "Percent" if metric != "network_out_mb" else "Megabytes",
                })
                if len(batch) == 500:
                    flush(namespace)
            flush(namespace)
    print(f"CloudWatch: sent {sent:,} data points")


def main():
    if not aws_clients.floci_is_up():
        sys.exit(f"Floci is not reachable at {config.FLOCI_ENDPOINT}. Start it first.")
    inventory = pd.read_csv(config.DATA_DIR / "resource_inventory.csv", keep_default_na=False)
    seed_ec2(inventory)
    seed_s3(inventory)
    seed_dynamodb()
    seed_budgets()
    seed_metrics()
    print("Done.")


if __name__ == "__main__":
    main()
