"""Rytail billing dashboard: data layer (costgov/billing.py) and Streamlit app (billing_app.py).

No real AWS: Cost Explorer is a fake.
"""
from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from costgov import billing as b

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "billing_app.py")
TODAY = date(2026, 12, 14)


class FakeCE:
    """Two pages; returns account names via DimensionValueAttributes; records calls."""

    def __init__(self, unit="INR", error_code=None):
        self.calls = []
        self.unit = unit
        self.error_code = error_code

    def get_cost_and_usage(self, **kw):
        self.calls.append(kw)
        if self.error_code:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": self.error_code, "Message": "secret AKIAXXXX detail"}}, "GetCostAndUsage")
        start = date.fromisoformat(kw["TimePeriod"]["Start"])
        gran = kw["Granularity"]
        periods = ["2026-11-01", "2026-12-01"] if gran == "MONTHLY" else [str(start), "2026-12-14"]

        def grp(acct, svc, amt):
            return {"Keys": [acct, svc], "Metrics": {"UnblendedCost": {"Amount": str(amt), "Unit": self.unit}}}

        if "NextPageToken" not in kw:
            return {
                "ResultsByTime": [{"TimePeriod": {"Start": periods[0]}, "Groups": [
                    grp("111", "Amazon EC2", 1000), grp("111", "Tax", 180), grp("222", "Amazon S3", 500)]}],
                "DimensionValueAttributes": [{"Value": "111", "Attributes": {"description": "Rytail-Prod"}}],
                "NextPageToken": "p2",
            }
        return {
            "ResultsByTime": [{"TimePeriod": {"Start": periods[1]}, "Groups": [
                grp("111", "Amazon EC2", 400), grp("222", "Tax", 20)]}],
            "DimensionValueAttributes": [{"Value": "222", "Attributes": {"description": "Rytail-Data"}}],
        }


# ----------------------------------------------------------------------------- formatting
@pytest.mark.parametrize("amount,expected", [
    (833670.62, "₹8,33,670.62"), (705109.26, "₹7,05,109.26"), (-146278.58, "-₹1,46,278.58"),
    (100, "₹100.00"), (1000, "₹1,000.00"), (12345678.9, "₹1,23,45,678.90"), (0, "₹0.00"),
])
def test_inr_indian_grouping(amount, expected):
    assert b.format_money(amount, "INR") == expected


def test_other_currencies_and_missing():
    assert b.format_money(1234.5, "USD") == "$1,234.50"
    assert b.format_money(5, "CHF") == "5.00 CHF"
    assert b.format_money(None) == "–"


def test_compact_labels():
    assert b.format_compact(215000, "INR") == "2.1L"
    assert b.format_compact(22100, "INR") == "22.1k"
    assert b.format_compact(3.4e7, "INR") == "3.4Cr"
    assert b.format_compact(1.2e6, "USD") == "1.2M"
    assert b.format_compact(950, "INR") == "950"
    assert b.format_compact(400000, "INR") == "4L"


# ----------------------------------------------------------------------------- fetching
def test_fetch_costs_pages_groups_names_and_excludes_credits():
    ce = FakeCE()
    df = b.fetch_costs(ce, date(2026, 11, 1), date(2026, 12, 15), "MONTHLY")
    assert len(ce.calls) == 2 and ce.calls[1]["NextPageToken"] == "p2"
    call = ce.calls[0]
    assert [g["Key"] for g in call["GroupBy"]] == ["LINKED_ACCOUNT", "SERVICE"]
    assert call["Filter"] == {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}
    assert call["Metrics"] == ["UnblendedCost"] and call["TimePeriod"]["End"] == "2026-12-15"
    assert list(df.columns) == b.COLUMNS
    assert df["amount"].sum() == pytest.approx(2100)
    assert set(df["account"]) == {"Rytail-Prod", "Rytail-Data"}  # names gathered across pages
    assert set(df["currency"]) == {"INR"}


@pytest.mark.parametrize("code,needle", [
    ("AccessDeniedException", "ce:GetCostAndUsage"),
    ("UnrecognizedClientException", "access key"),
    ("DataUnavailableException", "no data yet"),
    ("ThrottlingException", "AWS error ThrottlingException"),
])
def test_fetch_errors_are_readable_and_never_echo_aws_message(code, needle):
    with pytest.raises(b.BillingError) as e:
        b.fetch_costs(FakeCE(error_code=code), date(2026, 11, 1), date(2026, 12, 15), "DAILY")
    assert needle in str(e.value)
    assert "AKIA" not in str(e.value)


def test_load_dataset_live_with_name_override_and_usd_conversion():
    ds = b.load_dataset(TODAY, FakeCE(unit="USD"), inr_rate=80.0, names={"222": "Rytail Analytics"})
    assert not ds.demo and ds.currency == "INR"
    assert ds.monthly["amount"].sum() == pytest.approx(2100 * 80)
    assert "Rytail Analytics" in set(ds.monthly["account"]) and "Rytail-Prod" in set(ds.daily["account"])


def test_load_dataset_usd_without_rate_stays_usd():
    assert b.load_dataset(TODAY, FakeCE(unit="USD")).currency == "USD"


def test_account_names_from_org_is_optional():
    class Org:
        def get_paginator(self, _):
            class P:
                def paginate(self):
                    return [{"Accounts": [{"Id": "1", "Name": "Rytail-Prod"}]}]
            return P()

    class Denied:
        def get_paginator(self, _):
            raise RuntimeError("AccessDenied")

    assert b.account_names_from_org(Org()) == {"1": "Rytail-Prod"}
    assert b.account_names_from_org(Denied()) == {}


# ----------------------------------------------------------------------------- dataset maths
def test_windows():
    assert b.monthly_window(TODAY, 12) == (date(2026, 1, 1), date(2026, 12, 15))
    assert b.daily_window(TODAY, 90) == (date(2026, 9, 16), date(2026, 12, 15))
    assert b.add_months(date(2026, 1, 1), -1) == date(2025, 12, 1)


def test_demo_dataset_shape():
    ds = b.load_dataset(TODAY, None)
    assert ds.demo and ds.currency == "INR"
    months = ds.monthly["period"].dt.to_period("M").unique()
    assert len(months) == 12 and months.max() == pd.Period("2026-12", "M")
    assert ds.monthly["account"].nunique() == 6
    assert b.TAX_SERVICE in set(ds.monthly["service"])
    assert ds.daily["period"].min().date() == date(2026, 9, 16) and ds.daily["period"].max().date() == TODAY
    # monthly and daily agree for a month fully inside the daily window
    nov_m = ds.monthly[ds.monthly["period"] == "2026-11-01"]["amount"].sum()
    nov_d = ds.daily[ds.daily["period"].dt.month == 11]["amount"].sum()
    assert nov_m == pytest.approx(nov_d)


def test_split_tax():
    df = pd.DataFrame({"service": ["EC2", "Tax", "S3"], "amount": [100.0, 18.0, 50.0]})
    assert b.split_tax(df) == (168.0, 150.0, 18.0)


def _monthly(values: dict[str, float]) -> pd.DataFrame:
    return pd.DataFrame({"period": pd.to_datetime(list(values)), "account": "a", "service": "EC2",
                         "amount": list(values.values())})


def test_mom_growth_skips_partial_current_month():
    g = b.mom_growth(_monthly({"2026-10-01": 100, "2026-11-01": 150, "2026-12-01": 10}), TODAY)
    assert g.change == pytest.approx(50) and g.pct == pytest.approx(50)
    assert g.label == "Oct → Nov" and "Dec is month-to-date" in g.note


def test_mom_growth_needs_two_complete_months():
    g = b.mom_growth(_monthly({"2026-11-01": 150, "2026-12-01": 10}), TODAY)
    assert g.change is None


def test_filters_and_scoped_date_range_uses_daily():
    ds = b.load_dataset(TODAY, None)
    acct = "Rytail-Dev"
    f = b.Filters(account=acct, service="AWS Lambda", year=2026, month=11)
    out = b.apply_filters(ds.monthly, f, use_dates=False)
    assert set(out["account"]) == {acct} and set(out["service"]) == {"AWS Lambda"}
    assert set(out["period"].dt.month) == {11}
    rng = b.Filters(date_range=(date(2026, 12, 1), date(2026, 12, 7)))
    s = b.scoped(ds, rng)
    assert s["period"].min().date() == date(2026, 12, 1) and s["period"].max().date() == date(2026, 12, 7)
    assert s["period"].nunique() == 7


def test_by_dimension_sorted():
    df = pd.DataFrame({"account": ["a", "b", "a"], "amount": [1.0, 5.0, 2.0]})
    out = b.by_dimension(df, "account")
    assert list(out["account"]) == ["b", "a"] and list(out["amount"]) == [5.0, 3.0]


def test_excel_report_sheets_and_demo_label():
    ds = b.load_dataset(TODAY, None)
    wb = openpyxl.load_workbook(io.BytesIO(b.excel_report(ds, b.Filters(year=2026))))
    assert wb.sheetnames == ["Summary", "Monthly", "By project", "By service", "Daily detail"]
    summary = {r[0]: r[1] for r in wb["Summary"].iter_rows(min_row=2, values_only=True)}
    assert "DEMO DATA" in summary["Report"]
    assert summary["Overall cost (incl. tax)"] == pytest.approx(
        summary["Net cost (before tax)"] + summary["Tax"], abs=0.02)


# ----------------------------------------------------------------------------- Streamlit app
@pytest.fixture(autouse=True)
def _clear_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def _run(at: AppTest) -> AppTest:
    at.run(timeout=60)
    assert not at.exception, [e.value for e in at.exception]
    return at


def _text(at: AppTest) -> str:
    return " ".join(m.value for m in at.markdown) + " " + " ".join(c.value for c in at.caption)


def test_app_demo_dashboard_renders():
    at = _run(AppTest.from_file(APP))
    text = _text(at)
    assert "Rytail Billing" in text and "DEMO" in text and "Demo data, not real costs" in text
    for label in ("Overall cost", "Net cost", "MoM growth", "Incl. Tax", "Before Tax"):
        assert label in text
    assert "₹" in text
    assert [s.label for s in at.selectbox] == ["Project", "Service", "Month", "Year", "Date"]
    assert at.selectbox(key="f_project").options[0] == "All Projects"


@pytest.mark.parametrize("key", ["monthly", "daily", "services", "dashboard"])
def test_app_every_page_renders(key):
    at = _run(AppTest.from_file(APP))
    at.button(key=f"nav_{key}").click()
    at = _run(at)
    assert at.session_state["page"] == key


def test_app_filters_apply():
    at = _run(AppTest.from_file(APP))
    at.selectbox(key="f_project").select("Rytail-Sandbox")
    at.selectbox(key="f_date").select("Last 7 days")
    at = _run(at)
    assert "across 1 active project" in _text(at)


def test_app_custom_date_range():
    at = _run(AppTest.from_file(APP))
    at.selectbox(key="f_date").select("Custom range…")
    at = _run(at)
    assert at.date_input(key="f_range") is not None


def test_app_password_gate():
    at = AppTest.from_file(APP)
    at.secrets["app_password"] = "s3cret-pass"
    at = _run(at)
    assert "Overall cost" not in _text(at)
    at.text_input[0].input("wrong")
    at.button[0].click()
    at = _run(at)
    assert at.error and "Wrong password" in at.error[0].value
    at.text_input[0].input("s3cret-pass")
    at.button[0].click()
    at = _run(at)
    assert "Overall cost" in _text(at)
    assert "s3cret-pass" not in _text(at)


def test_app_live_mode_uses_secrets_and_never_shows_keys(monkeypatch):
    clients = []

    def fake_client(service, *keys):
        clients.append((service, keys))
        if service == "organizations":
            class Denied:
                def get_paginator(self, _):
                    raise RuntimeError("denied")
            return Denied()
        return FakeCE()

    monkeypatch.setattr(b, "make_client", fake_client)
    at = AppTest.from_file(APP)
    at.secrets["aws"] = {"access_key_id": "AKIATESTKEY123", "secret_access_key": "SECRETVALUE456"}
    at = _run(at)
    text = _text(at)
    assert "LIVE" in text and "Demo data" not in text
    assert {c[0] for c in clients} == {"ce", "organizations"}
    assert clients[0][1][:2] == ("AKIATESTKEY123", "SECRETVALUE456")
    assert "AKIATESTKEY123" not in text and "SECRETVALUE456" not in text


def test_app_live_error_is_readable(monkeypatch):
    monkeypatch.setattr(b, "make_client", lambda service, *k: FakeCE(error_code="AccessDeniedException"))
    at = AppTest.from_file(APP)
    at.secrets["aws"] = {"access_key_id": "AKIATESTKEY123", "secret_access_key": "SECRETVALUE456"}
    at.secrets["project_names"] = {"111": "Rytail-Prod"}
    at = _run(at)
    assert at.error and "ce:GetCostAndUsage" in at.error[0].value
