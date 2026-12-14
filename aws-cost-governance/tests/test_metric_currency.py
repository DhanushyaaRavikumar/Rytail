"""Step 1: configurable Cost Explorer metric, metric stored per row, currency from the API "Unit"."""
import io
import sqlite3

import pandas as pd
import plotly.graph_objects as go
import pytest

from costgov import db, emailer, money
from costgov.collector import collect
from costgov.config import VALID_METRICS, ConfigError, validate_config
from costgov.reports import build_report, report_to_excel
from fakes import TODAY, FakeCE, ce_calls, live_cfg, make_client


@pytest.fixture(autouse=True)
def _reset_currency():
    money.set_currency("USD")
    yield
    money.set_currency("USD")


@pytest.mark.parametrize("metric", VALID_METRICS)
def test_each_metric_is_requested_and_stored(tmp_path, metric):
    conn = db.connect(tmp_path / "live.db")
    fake = FakeCE()
    s = collect(live_cfg(metric=metric), conn, client=make_client(fake, metric=metric), today=TODAY)
    assert s["metric"] == metric
    for op in ("get_cost_and_usage", "get_cost_and_usage_with_resources"):
        calls = ce_calls(fake, op)
        assert calls and all(c["Metrics"] == [metric] for c in calls)
    for t in db.COST_TABLES:
        assert {r[0] for r in conn.execute(f"SELECT DISTINCT metric FROM {t}")} == {metric}
    # amounts were read from the requested metric (not silently 0)
    assert conn.execute("SELECT SUM(cost) FROM cost_service_daily").fetchone()[0] > 0
    assert db.data_meta(conn)["metric"] == metric


def test_invalid_metric_is_rejected_before_any_aws_call(tmp_path):
    cfg = live_cfg(metric="BlendedCostX")
    problems = validate_config(cfg)
    assert problems and "aws.metric" in problems[0] and "UnblendedCost" in problems[0]
    fake = FakeCE()
    with pytest.raises(ConfigError, match="not supported"):
        collect(cfg, db.connect(tmp_path / "x.db"), client=make_client(fake), today=TODAY)
    assert fake.calls == []
    with pytest.raises(ConfigError):
        make_client(metric="Nope")


def test_currency_unit_is_stored_and_shown(tmp_path, cfg):
    conn = db.connect(tmp_path / "eur.db")
    c = live_cfg()
    collect(c, conn, client=make_client(FakeCE(unit="EUR")), today=TODAY)
    assert {r[0] for r in conn.execute("SELECT DISTINCT currency FROM cost_service_daily")} == {"EUR"}
    assert {r[0] for r in conn.execute("SELECT DISTINCT currency FROM cost_resource_daily")} == {"EUR"}
    frames = db.load_frames(conn, c)
    assert frames["meta"]["currency"] == "EUR"
    r = build_report(frames, c, today=pd.Timestamp(TODAY))
    assert r["currency"] == "EUR" and r["metric"] == "UnblendedCost"
    _, html12, text12 = emailer.build_report_email(r, c)
    assert "€" in html12 and "$" not in html12.split("Data latency")[0].replace("$%", "")
    assert "Cost metric" in html12 and "UnblendedCost" in html12 and "EUR" in text12
    summary = pd.read_excel(io.BytesIO(report_to_excel(r)), sheet_name="Summary")
    vals = dict(zip(summary["Item"], summary["Value"]))
    assert vals["Currency"] == "EUR" and vals["Cost metric"] == "UnblendedCost"


def test_missing_unit_defaults_to_usd(tmp_path):
    conn = db.connect(tmp_path / "nounit.db")
    collect(live_cfg(), conn, client=make_client(FakeCE(unit=None)), today=TODAY)
    assert {r[0] for r in conn.execute("SELECT DISTINCT currency FROM cost_service_daily")} == {"USD"}


def test_money_formatting_and_chart_localisation():
    assert money.fmt(1234.5) == "$1,234.50" and money.fmt(-3) == "-$3.00" and money.fmt(None) == "–"
    assert money.fmt(10, 0, "INR") == "₹10" and money.fmt(1, 2, "XYZ") == "XYZ 1.00"
    from costgov.ui import localize_currency
    money.set_currency("GBP")
    fig = go.Figure(go.Bar(x=[1], y=[2], hovertemplate="%{y}: $%{x:,.2f}<extra></extra>"))
    assert "£%{x" in localize_currency(fig).data[0].hovertemplate


def test_metric_change_forces_clean_backfill(tmp_path):
    conn = db.connect(tmp_path / "switch.db")
    collect(live_cfg(), conn, client=make_client(FakeCE()), today=TODAY)
    collect(live_cfg(), conn, client=make_client(FakeCE()), today=TODAY)   # normal 3-day refresh
    s = collect(live_cfg(metric="AmortizedCost"), conn, client=make_client(FakeCE(), metric="AmortizedCost"), today=TODAY)
    assert s["metric_switched"] is True
    assert s["window"][0] == "2026-12-05"                       # full back-fill (backfill_days=10), not 3 days
    assert db.stored_metrics(conn) == {"AmortizedCost"}          # never mixed
    assert any("metric changed" in w.lower() for w in s["warnings"])
    archived = conn.execute("SELECT COUNT(*), MIN(metric), MAX(metric) FROM cost_resource_daily_archive").fetchone()
    assert archived[0] > 0 and archived[1] == archived[2] == "UnblendedCost"   # irreplaceable rows kept aside


OLD_SCHEMA = """
CREATE TABLE accounts(account_id TEXT PRIMARY KEY, name TEXT, email TEXT, status TEXT, source TEXT, updated_at TEXT);
CREATE TABLE cost_service_daily(usage_date TEXT NOT NULL, account_id TEXT NOT NULL, service TEXT NOT NULL,
    cost REAL NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(usage_date, account_id, service));
CREATE TABLE cost_region_daily(usage_date TEXT NOT NULL, region TEXT NOT NULL, service TEXT NOT NULL,
    cost REAL NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(usage_date, region, service));
CREATE TABLE cost_resource_daily(usage_date TEXT NOT NULL, account_id TEXT NOT NULL, service TEXT NOT NULL,
    resource_id TEXT NOT NULL, cost REAL NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY(usage_date, account_id, service, resource_id));
"""


def test_sqlite_migration_keeps_existing_data(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.executescript(OLD_SCHEMA)
    raw.execute("INSERT INTO cost_service_daily VALUES('2026-12-01','111111111101','Amazon S3',12.5,'t')")
    raw.execute("INSERT INTO cost_region_daily VALUES('2026-12-01','us-east-1','Amazon S3',12.5,'t')")
    raw.execute("INSERT INTO cost_resource_daily VALUES('2026-12-01','111111111101','Amazon S3','bucket-a',3.0,'t')")
    raw.commit()
    raw.close()

    conn = db.connect(path)                       # migrates in place
    for t in db.COST_TABLES:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}
        assert {"metric", "currency"} <= cols
    row = conn.execute("SELECT cost, metric, currency FROM cost_service_daily").fetchone()
    assert tuple(row) == (12.5, "UnblendedCost", "USD")
    assert conn.execute("SELECT COUNT(*) FROM cost_resource_daily").fetchone()[0] == 1
    assert db.migrate(conn) == []                 # idempotent
    conn.close()
    conn = db.connect(path)                       # re-opening is safe too
    assert conn.execute("SELECT COUNT(*) FROM cost_region_daily").fetchone()[0] == 1
