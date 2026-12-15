"""Write the PDF report and CSV files to reports/ without opening the app.

Usage:
    python scripts/build_report.py            # recommended plan
    python scripts/build_report.py --low      # low risk only
    python scripts/build_report.py --medium   # low and medium risk
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from finops import config, cost_data, optimizer, pricing, reports, utilization  # noqa: E402

MONTH = "2026-11"


def main():
    name = optimizer.PRESETS[0]
    if "--low" in sys.argv:
        name = "Low risk only"
    elif "--medium" in sys.argv:
        name = "Low and medium risk"
    bill = cost_data.load_billing()
    util, _ = utilization.load_utilization()
    summary = utilization.summarize(util)
    catalog, _ = pricing.load_catalog()
    recs = optimizer.to_frame(optimizer.build_recommendations(
        bill, summary, pricing.price_lookup(catalog), MONTH))
    selected = optimizer.preset(recs, name)
    ctx = reports.build_context(bill, recs, summary, selected, "Northwind Retail", MONTH,
                                plan_name=name)

    out = config.REPORTS_DIR
    out.mkdir(exist_ok=True)
    (out / "cloud_cost_report.pdf").write_bytes(reports.build_pdf(ctx))
    for fname, df in ctx["csv_files"].values():
        df.to_csv(out / fname, index=False)
    sc = ctx["scenario"]
    print(f"Wrote reports to {out} ({name})")
    print(f"Baseline ${sc['baseline']:,.2f} -> optimized ${sc['optimized']:,.2f} "
          f"({sc['savings_pct']:.1f}% saved, {sc['count']} recommendations)")


if __name__ == "__main__":
    main()
