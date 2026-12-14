"""Headless UI tests: every page renders and its main controls work (Streamlit AppTest)."""
import os
import shutil
import tempfile

import pytest
from streamlit.testing.v1 import AppTest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ["Executive Overview", "Production Cost", "Non-Production Cost", "Account-Level Analysis", "Service-Level Analysis",
         "Resource-Level Analysis", "Cost Trends", "Cost Anomalies", "Budget & Governance", "Governance", "Email Notifications",
         "Reports & Exports"]


def point_config_at(monkeypatch, d):
    """Isolate config.json and the data folder in a temp dir (no module reload: that would
    replace exception classes other modules already imported)."""
    from pathlib import Path
    import costgov.config
    import costgov.monitor
    monkeypatch.setattr(costgov.config, "CONFIG_PATH", Path(d) / "config.json")
    monkeypatch.setattr(costgov.config, "DATA_DIR", Path(d) / "data")
    monkeypatch.setattr(costgov.monitor, "DATA_DIR", Path(d) / "data")


@pytest.fixture()
def app(monkeypatch):
    d = tempfile.mkdtemp(prefix="costgov_ui_")
    point_config_at(monkeypatch, d)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=120).run()
    yield at
    shutil.rmtree(d, ignore_errors=True)


def go(at, page):
    at.sidebar.radio(key="nav").set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders(app, page):
    assert not app.exception
    go(app, page)


def test_demo_banner_visible_and_mode(app):
    assert any("Demo data, not real costs" in m.value for m in app.markdown)
    assert any("mode-badge demo" in m.value and "DEMO" in m.value for m in app.sidebar.markdown)


def test_drilldown_to_resource_level(app):
    go(app, "Executive Overview")
    sel = {s.label: s for s in app.selectbox}
    app.selectbox(key="exec_env").set_value("Production").run()
    app.selectbox(key="exec_acct_Production").set_value("acme-prod-data").run()
    key = [s.key for s in app.selectbox if s.key and s.key.startswith("exec_svc_")][0]
    app.selectbox(key=key).set_value("Amazon Redshift").run()
    assert not app.exception, [e.value for e in app.exception]
    text = " ".join(m.value for m in app.markdown)
    assert "Service: <b>Amazon Redshift</b>" in text
    assert any(df is not None for df in app.dataframe)     # resource table rendered


@pytest.mark.parametrize("gran", ["Daily", "Weekly", "Monthly"])
@pytest.mark.parametrize("by", ["Total", "Environment", "Account", "Service", "Region"])
def test_trend_controls(app, gran, by):
    go(app, "Cost Trends")
    app.radio(key="tr_gran").set_value(gran).run()
    app.selectbox(key="tr_by").set_value(by).run()
    assert not app.exception, [e.value for e in app.exception]


def test_anomaly_window_and_filters(app):
    go(app, "Cost Anomalies")
    app.radio(key="an_mode").set_value("Last 7 complete days").run()
    assert not app.exception
    app.sidebar.multiselect(key="f_env").set_value(["Production"]).run()
    assert not app.exception


@pytest.mark.parametrize("preset", ["Last 7 days", "Month to date", "All stored data"])
def test_date_presets(app, preset):
    app.sidebar.selectbox(key="preset").set_value(preset).run()
    assert not app.exception, [e.value for e in app.exception]
    go(app, "Resource-Level Analysis")


def test_resource_page_shows_stored_history(app):
    go(app, "Resource-Level Analysis")
    text = " ".join(m.value for m in app.markdown)
    assert "Stored resource history" in text and "CUR 2.0" in text


def test_governance_page_tabs_render(app):
    go(app, "Governance")
    text = " ".join(m.value for m in app.markdown)
    assert "Lowest tag coverage" in text and "AWS cost budgets" in text
    app.selectbox(key="gov_tag_key").set_value("cost-center").run()
    assert not app.exception, [e.value for e in app.exception]


def test_header_shows_metric_and_currency(app):
    assert any("Cost metric: <b>UnblendedCost</b>" in m.value and "Currency: <b>USD</b>" in m.value for m in app.markdown)


def test_search_filters_table(app):
    go(app, "Service-Level Analysis")
    app.text_input(key="svc_top_tbl_q").set_value("redshift").run()
    assert not app.exception
