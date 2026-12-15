"""Click through the main controls of each page."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

PAGES = Path(__file__).resolve().parents[1] / "app" / "pages"


def click(at, label):
    next(b for b in at.button if b.label.startswith(label)).click().run()


def run(name):
    at = AppTest.from_file(str(PAGES / name), default_timeout=60)
    at.run()
    return at


def test_cost_explorer_groupings_and_live_api():
    at = run("2_Cost_Explorer.py")
    for option in ["Department", "Region", "Resource"]:
        at.selectbox[0].set_value(option).run()
        assert not at.exception
    at.radio[1].set_value("Daily").run()
    assert not at.exception
    at.radio[0].set_value("Floci Cost Explorer API (live)").run()
    assert not at.exception


def test_budget_save_to_floci():
    at = run("3_Budget_Management.py")
    click(at, "Save these budgets")
    assert not at.exception
    assert any("Saved" in s.value for s in at.success)


def test_optimizer_presets():
    at = run("5_Optimization_Engine.py")
    for preset in ["Low risk only", "Low and medium risk", "Pick my own"]:
        at.radio[0].set_value(preset).run()
        assert not at.exception


def test_estimator_builder():
    at = run("6_Cost_Estimator.py")
    click(at, "Build line items")
    assert not at.exception
    assert at.session_state["items"]
    at.radio[0].set_value("1-yr Reserved (no upfront)").run()
    assert not at.exception


def test_reports_pdf():
    at = run("7_Reports.py")
    click(at, "Build PDF")
    assert not at.exception
    assert any("Report ready" in s.value for s in at.success)


def test_estimator_what_if_tab():
    at = run("6_Cost_Estimator.py")
    for shape in ["Office app (weekday 9 to 5)", "Flat (same load all day)"]:
        at.selectbox(key="wi_shape").set_value(shape).run()
        assert not at.exception
    at.select_slider(key="wi_mult").set_value(2.0).run()
    assert not at.exception
