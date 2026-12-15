"""Unit tests for the calculation code."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from finops import budgets, config, cost_data, estimator, optimizer, pricing, utilization  # noqa: E402

PRICES = pricing.price_lookup(pricing.load_catalog_offline())


def test_monthly_cost_hourly_uses_730_hours():
    assert pricing.monthly_cost(0.1, "Hrs") == 73.0
    assert pricing.monthly_cost(0.023, "GB-Mo", 100) == 2.3


def test_budget_status_thresholds():
    assert budgets.status_for(10) == "On track"
    assert budgets.status_for(50) == "Watch"
    assert budgets.status_for(80) == "Warning"
    assert budgets.status_for(100) == "Budget reached"
    assert budgets.status_for(117) == "Exceeded"


def test_estimate_t3_medium_month():
    items = [dict(name="web", service_code="AmazonEC2", region="us-east-1",
                  resource_key="t3.medium", quantity=2, usage=730, unit="Hrs")]
    est = estimator.estimate(items, PRICES)
    assert round(est["monthly_cost"].sum(), 2) == round(2 * 730 * 0.0416, 2)
    cmp = estimator.compare_pricing_models(items, PRICES)
    assert cmp["1-yr Reserved (no upfront)"] < cmp["On-Demand"]


def test_low_cpu_with_high_memory_is_not_downsized():
    row = pd.Series(dict(avg_cpu=18, p95_cpu=27, max_cpu=34, avg_mem=76, max_mem=86,
                         avg_net_mb=200, low_cpu_hours_pct=0))
    status, _ = utilization.classify(row)
    assert status == "Right-sized"


def test_idle_needs_low_network_too():
    busy_net = pd.Series(dict(avg_cpu=2, p95_cpu=3, max_cpu=4, avg_mem=10, max_mem=11,
                              avg_net_mb=300, low_cpu_hours_pct=100))
    assert utilization.classify(busy_net)[0] != "Idle"


def test_anomaly_detector_finds_planned_spike():
    bill = cost_data.load_billing()
    anom = cost_data.detect_anomalies(bill, "service")
    assert ((anom["service"] == "Amazon Athena") &
            (anom["date"].astype(str) == "2026-10-14")).any()


def test_low_risk_recommendations_meet_target():
    bill = cost_data.load_billing()
    summary = utilization.summarize(utilization.load_csv())
    recs = optimizer.to_frame(optimizer.build_recommendations(bill, summary, PRICES))
    assert len(recs) >= 5
    base = bill.loc[bill["month"] == "2026-11", "cost"].sum()
    sc = optimizer.scenario(recs, base, recs.loc[recs["risk"] == "Low", "rec_id"])
    assert sc["savings_pct"] >= config.SAVINGS_TARGET_PCT
    assert sc["optimized"] <= config.ORG_MONTHLY_BUDGET


def test_auto_scaling_never_costs_more_than_fixed():
    for shape in estimator.DEMAND_SHAPES:
        r = estimator.fixed_vs_autoscaling(0.0416, shape, 6, 2)
        assert r["auto_cost"] <= r["fixed_cost"] + 1e-9
        assert max(r["hourly"]) == 6
    flat = estimator.fixed_vs_autoscaling(0.0416, "Flat (same load all day)", 6, 2)
    assert flat["savings"] == 0


def test_growth_projection_compounds():
    proj = estimator.growth_projection(1000, 10, months=2)
    assert round(proj["monthly_cost"].iloc[-1], 2) == 1210.00


def test_recommended_plan_meets_target_and_budget():
    bill = cost_data.load_billing()
    summary = utilization.summarize(utilization.load_csv())
    prices = pricing.price_lookup(pricing.load_catalog_offline())
    recs = optimizer.to_frame(optimizer.build_recommendations(bill, summary, prices, "2026-11"))
    base = bill.loc[bill["month"] == "2026-11", "cost"].sum()
    sc = optimizer.scenario(recs, base, optimizer.preset(recs, optimizer.PRESETS[0]))
    assert sc["savings_pct"] >= config.SAVINGS_TARGET_PCT
    assert sc["optimized"] <= config.ORG_MONTHLY_BUDGET
