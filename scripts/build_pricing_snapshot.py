"""Build a Floci pricing snapshot from data/aws_price_catalog.csv.

Floci's Pricing API reads its price data from a folder of JSON files.
The bundled snapshot only has a handful of SKUs, so this script writes a
bigger one from the real AWS list prices saved in the catalog CSV.
Floci is then started with FLOCI_SERVICES_PRICING_SNAPSHOT_PATH pointing
at the output folder (see docker-compose.yml).

Usage:
    python scripts/build_pricing_snapshot.py
"""
import csv
import json
import shutil
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "data" / "aws_price_catalog.csv"
OUT = ROOT / "floci" / "pricing-snapshots"

VERSION = "20261215000000"
EFFECTIVE = "2026-12-01T00:00:00Z"

LOCATIONS = {
    "us-east-1": "US East (N. Virginia)",
    "us-west-2": "US West (Oregon)",
    "ca-central-1": "Canada (Central)",
}

# Which product attribute holds the "resource_key" for each service.
KEY_ATTRIBUTE = {
    "AmazonEC2": "instanceType",
    "AmazonRDS": "instanceType",
    "AmazonS3": "storageClass",
    "AWSLambda": "group",
    "AmazonDynamoDB": "group",
    "AWSELB": "group",
    "AmazonAthena": "group",
    "AmazonCloudWatch": "group",
    "AWSBackup": "group",
}

RI_TERM_CODE = "4NA7Y494T4"  # AWS term code for 1yr standard No Upfront


def product_attributes(row):
    svc = row["service_code"]
    attrs = {
        "servicecode": svc,
        "location": LOCATIONS[row["region_code"]],
        "locationType": "AWS Region",
        "regionCode": row["region_code"],
        "usagetype": row["usage_type"],
        "productFamily": row["product_family"],
    }
    key_attr = KEY_ATTRIBUTE[svc]
    if svc in ("AmazonEC2", "AmazonRDS") and row["product_family"] not in (
        "Compute Instance",
        "Database Instance",
    ):
        key_attr = "volumeApiName" if "Snapshot" not in row["product_family"] else "group"
    attrs[key_attr] = row["resource_key"]
    if row["vcpu"]:
        attrs["vcpu"] = row["vcpu"]
        attrs["memory"] = row["memory"]
    if svc == "AmazonEC2" and row["product_family"] == "Compute Instance":
        attrs.update(
            operatingSystem="Linux",
            tenancy="Shared",
            preInstalledSw="NA",
            capacitystatus="Used",
        )
    if svc == "AmazonRDS" and row["product_family"] == "Database Instance":
        attrs.update(databaseEngine="MySQL", deploymentOption="Single-AZ")
    return attrs


def price_dimension(sku, term_code, unit, price, description):
    rate = f"{sku}.{term_code}.6YS6EN2CT7"
    return {
        rate: {
            "unit": unit,
            "endRange": "Inf",
            "description": description,
            "appliesTo": [],
            "rateCode": rate,
            "beginRange": "0",
            "pricePerUnit": {"USD": f"{float(price):.10f}"},
        }
    }


def product_offer(row):
    sku = row["sku"]
    terms = {
        "OnDemand": {
            f"{sku}.JRTCKXETXF": {
                "priceDimensions": price_dimension(
                    sku, "JRTCKXETXF", row["unit"], row["price_usd"], row["description"]
                ),
                "sku": sku,
                "effectiveDate": EFFECTIVE,
                "offerTermCode": "JRTCKXETXF",
                "termAttributes": {},
            }
        }
    }
    if row["ri_1yr_no_upfront_usd"]:
        terms["Reserved"] = {
            f"{sku}.{RI_TERM_CODE}": {
                "priceDimensions": price_dimension(
                    sku,
                    RI_TERM_CODE,
                    row["unit"],
                    row["ri_1yr_no_upfront_usd"],
                    "1 year standard reserved, no upfront",
                ),
                "sku": sku,
                "effectiveDate": EFFECTIVE,
                "offerTermCode": RI_TERM_CODE,
                "termAttributes": {
                    "LeaseContractLength": "1yr",
                    "OfferingClass": "standard",
                    "PurchaseOption": "No Upfront",
                },
            }
        }
    return {
        "product": {
            "productFamily": row["product_family"],
            "attributes": product_attributes(row),
            "sku": sku,
        },
        "publicationDate": EFFECTIVE,
        "serviceCode": row["service_code"],
        "terms": terms,
        "version": VERSION,
    }


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def main():
    with CATALOG.open() as f:
        rows = list(csv.DictReader(f))

    if OUT.exists():
        shutil.rmtree(OUT)

    by_service_region = defaultdict(list)
    for row in rows:
        by_service_region[(row["service_code"], row["region_code"])].append(product_offer(row))

    services = sorted({r["service_code"] for r in rows})
    service_entries = []
    for svc in services:
        offers = [o for (s, _), lst in by_service_region.items() if s == svc for o in lst]
        attr_values = defaultdict(set)
        for o in offers:
            for k, v in o["product"]["attributes"].items():
                attr_values[k].add(v)
            attr_values["productFamily"].add(o["product"]["productFamily"])
        service_entries.append({"ServiceCode": svc, "AttributeNames": sorted(attr_values)})
        for attr, values in attr_values.items():
            write_json(
                OUT / "attribute-values" / svc / f"{attr}.json",
                [{"Value": v} for v in sorted(values)],
            )
        regions = sorted({r for (s, r) in by_service_region if s == svc})
        write_json(
            OUT / "price-lists" / f"{svc}.json",
            [
                {
                    "PriceListArn": f"arn:aws:pricing:::price-list/aws/{svc}/USD/{VERSION}/{region}",
                    "EffectiveDate": EFFECTIVE,
                    "RegionCode": region,
                    "CurrencyCode": "USD",
                    "FileFormats": ["json", "csv"],
                }
                for region in regions
            ],
        )
        for region in regions:
            write_json(OUT / "products" / svc / f"{region}.json", by_service_region[(svc, region)])

    write_json(OUT / "services.json", service_entries)
    print(f"Wrote {len(rows)} SKUs for {len(services)} services to {OUT}")


if __name__ == "__main__":
    main()
