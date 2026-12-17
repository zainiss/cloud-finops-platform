# Cloud FinOps Platform

INFO49971 Cloud Economics term project. Streamlit dashboard for a fictional company
(Northwind Retail) running against Floci, a local AWS emulator.

Modules: 1 Pricing Explorer, 2 Cost Explorer, 4 Cost Estimator (with a basic version of
3 Infrastructure Builder), 7 Optimization Engine, 9 Budget Management, 10 Resource
Utilization and Rightsizing. Also a Home page and a Reports page (CSV and PDF).

Prices are real AWS list prices loaded into Floci. Billing history and utilization data
are simulated and labelled that way in the app.

## Setup

Needs Docker and Python 3.10+.

```
python -m venv .venv
.venv\Scripts\activate          (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

Start Floci (floci/floci:2.7.0 on port 4566, with the price data in floci/pricing-snapshots):

```
docker compose up -d
curl http://localhost:4566/_floci/health
```

Load the demo company into Floci (EC2 instances, S3 buckets, DynamoDB table, budgets,
CloudWatch metrics). Run again if Floci restarts.

```
python scripts/seed_floci.py
```

Run the app:

```
streamlit run app/Home.py
```

Credentials are the Floci defaults (test / test, us-east-1).

## Other scripts

- `scripts/check_floci.py` - checks which AWS operations Floci supports
- `scripts/generate_datasets.py` - rebuilds the simulated data in data/
- `scripts/build_pricing_snapshot.py` - rebuilds the Floci price snapshot from data/aws_price_catalog.csv
- `scripts/build_report.py` - writes the PDF and CSVs to reports/

## Data

- `data/aws_price_catalog.csv` - 49 AWS list prices, 9 services, 3 regions
- `data/resource_inventory.csv` - 60 resources with tags
- `data/billing_daily.csv` - simulated daily cost, Jun to Dec 2026
- `data/utilization_hourly.csv` - simulated hourly CPU, memory, network for 30 servers

## Tests

```
python -m pytest
```
