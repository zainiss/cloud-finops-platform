"""Reports: CSV exports and a PDF cost analysis and optimization report."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from finops import optimizer, reports, ui  # noqa: E402

ui.page_setup("Reports", "Download the numbers behind every page, or a PDF report")

bill = ui.billing()
recs = ui.recommendations()
summary = ui.utilization_summary()
month = ui.BASELINE_MONTH
base = ui.baseline_total()

choice = st.radio("Recommendations to include in the report",
                  optimizer.PRESETS + ["Same as Optimization Engine page"], horizontal=True)
if choice in optimizer.PRESETS:
    selected = optimizer.preset(recs, choice)
else:
    selected = st.session_state.get("selected_recs", [])
    if not selected:
        st.info("Nothing picked on the Optimization Engine page yet, so the report uses the "
                "recommended plan.")
        selected = optimizer.preset(recs, optimizer.PRESETS[0])

sc = optimizer.scenario(recs, base, selected)
st.metric("Optimized bill in the report", ui.money(sc["optimized"], 2),
          f"-{sc['savings_pct']:.1f}% from {ui.money(base, 2)}", delta_color="inverse")

ctx = reports.build_context(bill, recs, summary, selected, ui.COMPANY, month,
                            plan_name=choice)

st.subheader("CSV downloads")
cols = st.columns(3)
for i, (label, (fname, df)) in enumerate(ctx["csv_files"].items()):
    cols[i % 3].download_button(label, reports.to_csv_bytes(df), fname, "text/csv",
                                key=fname, width="stretch")

st.subheader("PDF report")
if st.button("Build PDF report", type="primary"):
    with st.spinner("Building PDF..."):
        pdf = reports.build_pdf(ctx)
    st.download_button("Download PDF report", pdf, "cloud_cost_report.pdf", "application/pdf")
    st.success("Report ready.")
