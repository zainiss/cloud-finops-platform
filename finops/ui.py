"""Small helpers shared by the Streamlit pages."""
import streamlit as st

from finops import aws_clients, config, cost_data, optimizer, pricing, utilization

COMPANY = "Northwind Retail"
BASELINE_MONTH = "2026-11"


def page_setup(title, module=None):
    st.set_page_config(page_title=f"{title} | Cloud FinOps", page_icon="💰", layout="wide")
    st.title(title)
    if module:
        st.caption(module)
    sidebar_status()


def sidebar_status():
    with st.sidebar:
        st.markdown("### Floci emulator")
        health = aws_clients.floci_health()
        if health and health.get("status") == "UP":
            st.success(f"Connected to {config.FLOCI_ENDPOINT}")
        else:
            st.error(f"Not reachable at {config.FLOCI_ENDPOINT}. Pages fall back to local files.")
        st.markdown("### Data sources")
        st.markdown(
            ":green-badge[Floci API] live response from the emulator  \n"
            ":orange-badge[Simulated] generated demo data, labelled on every chart  \n"
        )
        st.caption(f"Demo company: {COMPANY} (fictional). Scenario date: 2026-12-15.")
        if st.button("Reload data"):
            st.cache_data.clear()
            st.rerun()


def source(label):
    """Show where the numbers on screen come from."""
    if label.startswith("Floci") and "simulated" not in label.lower():
        st.markdown(f":green-badge[Source: {label}]")
    elif label.startswith("Floci"):
        st.markdown(f":blue-badge[Source: {label}]")
    else:
        st.markdown(f":orange-badge[Source: {label}]")


def money(x, decimals=0):
    return f"${x:,.{decimals}f}"


def md_money(x, decimals=0):
    # for st.caption / st.markdown: two $ signs in one line render as math
    return money(x, decimals).replace("$", r"\$")


@st.cache_data(ttl=300, show_spinner="Reading prices from the Floci Pricing API...")
def catalog():
    return pricing.load_catalog()


def prices():
    df, _ = catalog()
    return pricing.price_lookup(df)


@st.cache_data(show_spinner="Loading billing data...")
def billing():
    return cost_data.load_billing()


@st.cache_data(ttl=300, show_spinner="Reading CloudWatch metrics from Floci...")
def utilization_data():
    return utilization.load_utilization()


@st.cache_data(ttl=300)
def utilization_summary():
    df, _ = utilization_data()
    return utilization.summarize(df)


@st.cache_data(ttl=300)
def recommendations():
    recs = optimizer.build_recommendations(billing(), utilization_summary(), prices(),
                                           BASELINE_MONTH)
    return optimizer.to_frame(recs)


def baseline_total():
    b = billing()
    return float(b.loc[b["month"] == BASELINE_MONTH, "cost"].sum())
