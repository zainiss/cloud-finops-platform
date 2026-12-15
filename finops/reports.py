"""Reports page helpers: CSV downloads and a PDF cost report (fpdf2)."""
import io
import tempfile
from datetime import date

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from fpdf import FPDF  # noqa: E402

from finops import config  # noqa: E402


def to_csv_bytes(df):
    return df.to_csv(index=False).encode("utf-8")


def _clean(text):
    """fpdf core fonts only support latin-1."""
    return (str(text).replace("–", "-").replace("—", "-").replace("’", "'")
            .replace("→", "->").encode("latin-1", "replace").decode("latin-1"))


class Report(FPDF):
    title_text = "Cloud Cost Analysis and Optimization Report"

    def header(self):
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(110)
        self.cell(0, 6, _clean(self.title_text), align="L")
        self.cell(0, 6, f"Generated {date.today():%Y-%m-%d}", align="R",
                  new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0)
        self.ln(2)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(110)
        self.cell(0, 6, "Billing history and utilization are simulated. Prices are real AWS list "
                        "prices served by the Floci Pricing API.", align="L")
        self.cell(0, 6, f"Page {self.page_no()}", align="R")
        self.set_text_color(0)

    def h1(self, text):
        self.set_font("Helvetica", "B", 15)
        self.multi_cell(0, 8, _clean(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def h2(self, text):
        self.ln(2)
        self.set_font("Helvetica", "B", 12)
        self.multi_cell(0, 7, _clean(text), new_x="LMARGIN", new_y="NEXT")

    def para(self, text, size=10):
        self.set_font("Helvetica", "", size)
        self.multi_cell(0, 5, _clean(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def table(self, df, col_widths=None, money_cols=(), pct_cols=(), font_size=8):
        self.set_font("Helvetica", "", font_size)
        cols = list(df.columns)
        width = self.w - self.l_margin - self.r_margin
        widths = col_widths or [width / len(cols)] * len(cols)
        with self.table_ctx(widths) as t:
            row = t.row()
            for c in cols:
                row.cell(_clean(c))
            for rec in df.itertuples(index=False):
                row = t.row()
                for c, v in zip(cols, rec):
                    if c in money_cols:
                        v = f"${v:,.2f}"
                    elif c in pct_cols:
                        v = f"{v:.1f}%" if v == v else ""
                    row.cell(_clean(v))
        self.ln(2)

    def table_ctx(self, widths):
        return super().table(col_widths=widths, text_align="LEFT", line_height=4.5,
                             first_row_as_headings=True)

    def chart(self, fig, w=180):
        with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
            fig.savefig(tmp.name, dpi=150, bbox_inches="tight")
            plt.close(fig)
            self.image(tmp.name, w=w)
        self.ln(2)


def _bar(series, title, ylabel="USD"):
    fig, ax = plt.subplots(figsize=(8, 3))
    series.plot(kind="bar", ax=ax, color="#3b6ea5")
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.set_xlabel("")
    plt.xticks(rotation=0)
    return fig


def build_pdf(ctx):
    """ctx is a dict prepared by the Reports page. Returns PDF bytes."""
    pdf = Report(format="Letter")
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()
    pdf.h1("Cloud Cost Analysis and Optimization Report")
    pdf.para(f"Company: {ctx['company']} (fictional)   Baseline month: {ctx['month']}   "
             f"Monthly budget: ${config.ORG_MONTHLY_BUDGET:,.0f}   Savings target: "
             f"{config.SAVINGS_TARGET_PCT:.0f}%")

    s = ctx["scenario"]
    pdf.h2("1. Summary")
    pdf.para(
        f"{ctx['month']} cloud spend was ${s['baseline']:,.2f}, which is "
        f"${s['baseline'] - config.ORG_MONTHLY_BUDGET:,.2f} over the ${config.ORG_MONTHLY_BUDGET:,.0f} "
        f"monthly budget. The {s['count']} recommendations in this plan "
        f"({ctx.get('plan_name', 'selected changes')}) would cut about "
        f"${s['savings']:,.2f} per month ({s['savings_pct']:.1f}%), bringing the estimated bill to "
        f"${s['optimized']:,.2f}. "
        + ("That meets the 15% target and fits the budget." if s['savings_pct'] >= 15
           and s['optimized'] <= config.ORG_MONTHLY_BUDGET else
           "That does not yet meet both the 15% target and the budget.")
    )

    pdf.h2("2. Cost trend")
    pdf.chart(_bar(ctx["monthly_totals"],
                   "Monthly cost (simulated billing data, December is month to date)"))
    pdf.table(ctx["dept_month"], money_cols=[c for c in ctx["dept_month"].columns
                                             if c != "department"])

    pdf.h2(f"3. Cost by service ({ctx['month']})")
    pdf.table(ctx["by_service"], col_widths=[90, 45, 45], money_cols=["cost"], pct_cols=["share"])

    pdf.h2("4. Anomalies found")
    if ctx["anomalies"].empty:
        pdf.para("No unusual daily spikes were found.")
    else:
        pdf.table(ctx["anomalies"], money_cols=["cost", "expected", "extra_cost"])

    pdf.h2(f"5. Budget status ({ctx['month']})")
    pdf.table(ctx["budgets"], col_widths=[60, 28, 28, 28, 36],
              money_cols=["budget", "actual"], pct_cols=["pct_used"])

    pdf.h2("6. Utilization findings")
    pdf.table(ctx["util_counts"], col_widths=[60, 30, 90])

    pdf.add_page()
    pdf.h2("7. Recommendations (selected)")
    pdf.table(ctx["recs"], col_widths=[12, 66, 30, 24, 24, 20],
              money_cols=["current", "optimized", "savings"], font_size=7)

    pdf.h2("8. Original vs optimized by department")
    pdf.table(ctx["dept_compare"], col_widths=[50, 32, 32, 32, 32],
              money_cols=["original", "savings", "optimized", "budget"])

    pdf.h2("9. Assumptions and limits")
    for line in ctx["assumptions"]:
        pdf.para(f"- {line}", size=9)

    buf = io.BytesIO()
    pdf.output(buf)
    return buf.getvalue()


def build_context(bill, recs, summary, selected, company, month, plan_name="Selected changes"):
    """Collect every table the PDF and CSV downloads need."""
    from finops import budgets, cost_data, optimizer

    base = float(bill.loc[bill["month"] == month, "cost"].sum())
    sc = optimizer.scenario(recs, base, selected)
    monthly_dept = bill.pivot_table(index="department", columns="month", values="cost",
                                    aggfunc="sum", fill_value=0).round(2)
    by_service = bill[bill["month"] == month].groupby("service")["cost"].sum().sort_values(
        ascending=False).reset_index()
    by_service["share"] = by_service["cost"] / by_service["cost"].sum() * 100
    budget_tbl = budgets.budget_table(bill, month, config.DEPARTMENT_BUDGETS,
                                      config.ORG_MONTHLY_BUDGET)
    anomalies = cost_data.detect_anomalies(bill, "service")
    dept_cmp = optimizer.by_department(bill, recs, selected, month).round(2)
    dept_cmp = dept_cmp.reset_index().rename(columns={"index": "department"})
    chosen = recs[recs["rec_id"].isin(selected)][
        ["rec_id", "title", "category", "current_monthly", "optimized_monthly", "savings"]
    ].rename(columns={"current_monthly": "current", "optimized_monthly": "optimized"})
    util_counts = summary.groupby("status").agg(
        servers=("resource_id", "count"),
        examples=("resource_name",
                  lambda s: ", ".join(sorted(s)[:4]) + (" ..." if len(s) > 4 else "")),
    ).reset_index()
    return {
        "company": company,
        "month": month,
        "plan_name": plan_name,
        "scenario": sc,
        "monthly_totals": bill.groupby("month")["cost"].sum(),
        "dept_month": monthly_dept[[c for c in monthly_dept.columns if c >= "2026-09"]]
        .reset_index(),
        "by_service": by_service.round(2),
        "anomalies": anomalies.round(2),
        "budgets": budget_tbl[["budget_name", "budget", "actual", "pct_used", "status"]],
        "util_counts": util_counts,
        "recs": chosen.round(2),
        "dept_compare": dept_cmp[["department", "original", "savings", "optimized", "budget"]],
        "assumptions": ASSUMPTIONS,
        "csv_files": {
            "Monthly cost by department": ("monthly_cost_by_department.csv",
                                           monthly_dept.reset_index()),
            f"Cost by service ({month})": ("cost_by_service.csv", by_service),
            f"Budget status ({month})": ("budget_status.csv", budget_tbl),
            "Anomalies": ("anomalies.csv", anomalies),
            "Utilization summary": ("utilization_summary.csv", summary),
            "All recommendations": ("recommendations.csv", recs),
            "Original vs optimized by department": ("optimized_by_department.csv", dept_cmp),
        },
    }


ASSUMPTIONS = [
    "Prices are AWS public list prices (USD) captured from the AWS Price List API on "
    "2026-12-15 and served to the app by the Floci Pricing API.",
    "EC2 prices are Linux, shared tenancy. RDS prices are MySQL Single-AZ. Reserved prices "
    "are 1-year standard, no upfront.",
    "Monthly figures use 730 hours. Taxes, support plans, free tier and data transfer are "
    "not included.",
    "The six-month billing history and the hourly CPU, memory and network values are "
    "simulated for a fictional company. They are built from the resource inventory in "
    "data/resource_inventory.csv and the real prices above.",
    "Savings are estimates for the baseline month. They are not guaranteed and must be "
    "checked against performance, availability and the owners' needs before acting.",
    "Rightsizing uses CPU, memory, network and the daily pattern, never CPU alone.",
]
