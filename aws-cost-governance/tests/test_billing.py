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


def test_load_dataset_live_with_names_and_budgets():
    ds = b.load_dataset(TODAY, FakeCE(unit="USD"), names={"222": "Rytail Analytics"},
                        budgets_reader=lambda: [{"name": "Production", "limit": 150.0, "actual": 10.0,
                                                 "forecast": 20.0, "unit": "USD", "period": "MONTHLY"}])
    assert not ds.demo and ds.currency == "USD"
    assert ds.monthly["amount"].sum() == pytest.approx(2100)
    assert "Rytail Analytics" in set(ds.monthly["account"]) and "Rytail-Prod" in set(ds.daily["account"])
    assert ds.budgets[0]["name"] == "Production"


def test_budget_reader_error_becomes_note():
    def boom():
        raise b.BillingError("Budgets could not be read: the IAM user needs budgets:ViewBudget.")
    ds = b.load_dataset(TODAY, FakeCE(), budgets_reader=boom)
    assert ds.budgets is None and "budgets:ViewBudget" in ds.budget_note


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
    assert ds.demo and ds.currency == "USD"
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


@pytest.mark.parametrize("name,acct_id,ids,expected", [
    ("Rytail Production", "1", [], "Production"), ("rytail-prod", "1", [], "Production"),
    ("Rytail-PRD", "1", [], "Production"), ("Rytail-Dev", "1", [], "Non-Production"),
    ("Productivity-Tools", "1", [], "Non-Production"),  # whole words only
    ("Rytail Non-Production", "1", [], "Non-Production"), ("rytail-nonprod", "1", [], "Non-Production"),
    ("Rytail Security", "1", [], "Non-Production"), ("RYTAIL SOLUTIONS PRIVATE LIMITED", "1", [], "Non-Production"),
    ("Anything", "123", ["123"], "Production"), ("Rytail Production", "9", ["123"], "Non-Production"),
])
def test_environment_of(name, acct_id, ids, expected):
    assert b.environment_of(name, acct_id, ids) == expected


class FakeBudgets:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def describe_budgets(self, **kw):
        self.calls.append(kw)
        if self.error:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": self.error, "Message": "x"}}, "DescribeBudgets")
        if "NextToken" not in kw:
            return {"Budgets": [
                {"BudgetName": "Production", "BudgetType": "COST", "TimeUnit": "MONTHLY",
                 "BudgetLimit": {"Amount": "150", "Unit": "USD"},
                 "CalculatedSpend": {"ActualSpend": {"Amount": "160.5", "Unit": "USD"},
                                     "ForecastedSpend": {"Amount": "300", "Unit": "USD"}}},
                {"BudgetName": "RI coverage", "BudgetType": "RI_COVERAGE"}], "NextToken": "n"}
        return {"Budgets": [{"BudgetName": "Non-Production", "BudgetType": "COST", "TimeUnit": "MONTHLY",
                             "BudgetLimit": {"Amount": "150", "Unit": "USD"},
                             "CalculatedSpend": {"ActualSpend": {"Amount": "40", "Unit": "USD"}}}]}


def test_fetch_budgets_pages_and_keeps_cost_budgets():
    fb = FakeBudgets()
    rows = b.fetch_budgets(fb, "123456789012")
    assert [r["name"] for r in rows] == ["Non-Production", "Production"]
    assert fb.calls[0]["AccountId"] == "123456789012" and fb.calls[1]["NextToken"] == "n"
    prod = rows[1]
    assert prod["limit"] == 150 and prod["actual"] == 160.5 and prod["forecast"] == 300
    assert rows[0]["forecast"] is None


def test_fetch_budgets_denied():
    with pytest.raises(b.BillingError, match="budgets:ViewBudget"):
        b.fetch_budgets(FakeBudgets("AccessDeniedException"), "1")


@pytest.mark.parametrize("actual,forecast,level", [(160, None, "critical"), (130, 140, "warning"),
                                                    (50, 200, "warning"), (50, 100, "ok")])
def test_budget_status(actual, forecast, level):
    assert b.budget_status({"limit": 150, "actual": actual, "forecast": forecast})[0] == level


def test_daily_summary_reports_yesterday_by_environment():
    ds = b.load_dataset(TODAY, None)
    s = b.daily_summary(ds)
    assert s.day == date(2026, 12, 13) and s.demo and s.currency == "USD"
    day = ds.daily[ds.daily["period"] == "2026-12-13"]["amount"].sum()
    assert s.total == pytest.approx(day)
    assert sum(s.by_environment.values()) == pytest.approx(day)
    mtd = ds.daily[(ds.daily["period"] >= "2026-12-01") & (ds.daily["period"] <= "2026-12-13")]["amount"].sum()
    assert s.mtd == pytest.approx(mtd) and sum(s.mtd_by_environment.values()) == pytest.approx(mtd)
    assert s.previous is not None and len(s.top_services) == 5
    assert all(n != b.TAX_SERVICE for n, _ in s.top_services)


def test_teams_card_shape():
    ds = b.load_dataset(TODAY, None)
    payload = b.teams_card(b.daily_summary(ds), 150, "https://x.streamlit.app")
    card = payload["attachments"][0]["content"]
    assert payload["type"] == "message" and card["type"] == "AdaptiveCard"
    text = str(card)
    assert "Sunday 13 December 2026" in text and "DEMO DATA" in text
    assert "Production this month" in text and "Non-Production this month" in text and "of $150.00" in text
    assert "Today so far (14 Dec, incomplete)" in text
    assert not any(e in text for e in ("🟢", "🟠", "🔴"))
    assert card["actions"][0]["url"] == "https://x.streamlit.app"


def test_post_to_teams_requires_https():
    with pytest.raises(b.BillingError, match="https"):
        b.post_to_teams("http://example.com/hook", {})


def test_post_to_teams_sends_json(monkeypatch):
    sent = {}

    class Resp:
        status = 202
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout):
        sent["url"], sent["body"], sent["ct"] = req.full_url, req.data, req.get_header("Content-type")
        return Resp()

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    b.post_to_teams("https://example.webhook.office.com/x", {"a": 1})
    assert sent["url"].startswith("https://") and sent["body"] == b'{"a": 1}' and sent["ct"] == "application/json"


def test_daily_teams_script_dry_run_and_missing_webhook(capsys, monkeypatch):
    import json
    import daily_teams_report as script
    assert script.main(["--demo", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["attachments"][0]["content"]["type"] == "AdaptiveCard"
    monkeypatch.delenv("TEAMS_WEBHOOK_URL", raising=False)
    assert script.main(["--demo"]) == 2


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
    assert "$" in text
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


def _auth_app(tmp_path, aws=False) -> tuple[AppTest, "au.AuthStore"]:
    from costgov import auth as au
    url = f"sqlite:///{(tmp_path / 'users.db').as_posix()}"
    store = au.AuthStore(url)
    if store.user_count() == 0:
        store.create_user("admin", "admin@example.com", is_admin=True, password="Purple-river-123")
        store.create_user("viewer", "viewer@example.com", password="Green-mango-456")
    at = AppTest.from_file(APP)
    at.secrets["app_url"] = "https://rytail.example"
    at.secrets["auth"] = {"admin_username": "admin", "admin_email": "admin@example.com", "database_url": url}
    at.secrets["smtp"] = {"host": "smtp.example.com", "username": "u", "password": "SMTP-SECRET-PW",
                          "from_email": "billing@example.com"}
    if aws:
        at.secrets["aws"] = {"access_key_id": "AKIATESTKEY123", "secret_access_key": "SECRETVALUE456"}
    return at, store


def _sign_in(at: AppTest, user: str, pw: str) -> AppTest:
    at.text_input(key="login_user").input(user)
    at.text_input(key="login_pw").input(pw)
    next(bt for bt in at.button if bt.label == "Sign in").click()
    return _run(at)


def test_login_page_blocks_costs_and_signs_in(tmp_path):
    at, _ = _auth_app(tmp_path)
    at = _run(at)
    text = _text(at)
    assert "Sign in" in text and "Overall cost" not in text
    at = _sign_in(at, "viewer", "wrong-password-1")
    assert at.error and "Wrong username or password" in at.error[0].value
    at = _sign_in(at, "VIEWER@example.com", "Green-mango-456")       # e-mail works, case-insensitive
    text = _text(at)
    assert "Overall cost" in text and "Signed in as" in text and "viewer" in text
    assert "Green-mango-456" not in text and "SMTP-SECRET-PW" not in text
    assert not any(bt.key == "nav_users" for bt in at.button)          # viewers have no Users page
    at.button(key="sign_out").click()
    at = _run(at)
    assert "Overall cost" not in _text(at)


def test_lockout_after_five_failures(tmp_path):
    at, _ = _auth_app(tmp_path)
    at = _run(at)
    for _ in range(5):
        at = _sign_in(at, "viewer", "nope-nope-1")
    at = _sign_in(at, "viewer", "Green-mango-456")
    assert at.error and "Too many attempts" in at.error[0].value


def test_forgot_password_emails_link_and_reset_works(tmp_path, monkeypatch):
    from costgov import auth as au
    sent = []
    monkeypatch.setattr(au, "send_email", lambda cfg, to, subject, text, html: sent.append((to, subject, text)))
    at, store = _auth_app(tmp_path)
    at = _run(at)
    at.button(key="to_forgot").click()
    at = _run(at)
    at.text_input(key="forgot_login").input("viewer")
    next(bt for bt in at.button if bt.label == "Send reset link").click()
    at = _run(at)
    assert at.success and "If an account matches" in at.success[0].value
    assert len(sent) == 1 and sent[0][0] == "viewer@example.com" and "reset" in sent[0][1].lower()
    token = sent[0][2].split("?reset=")[1].split()[0]
    # unknown accounts get the same answer and no e-mail
    at.text_input(key="forgot_login").input("nobody")
    next(bt for bt in at.button if bt.label == "Send reset link").click()
    at = _run(at)
    assert at.success and len(sent) == 1
    # open the link
    at2, _ = _auth_app(tmp_path)
    at2.query_params["reset"] = token
    at2 = _run(at2)
    assert "Choose a new password" in _text(at2)
    at2.text_input(key="reset_p1").input("Brand-new-pass-9")
    at2.text_input(key="reset_p2").input("Brand-new-pass-9")
    next(bt for bt in at2.button if bt.label == "Save password").click()
    at2 = _run(at2)
    assert at2.success and "password is set" in at2.success[0].value
    assert store.authenticate("viewer", "Brand-new-pass-9").username == "viewer"
    assert store.check_token(token) is None          # single use


def test_admin_users_page_invites_by_email(tmp_path, monkeypatch):
    from costgov import auth as au
    sent = []
    monkeypatch.setattr(au, "send_email", lambda cfg, to, subject, text, html: sent.append((to, subject)))
    at, store = _auth_app(tmp_path)
    at = _sign_in(_run(at), "admin", "Purple-river-123")
    at.button(key="nav_users").click()
    at = _run(at)
    assert "Add a user" in _text(at)
    at.text_input[0].input("newbie")
    at.text_input[1].input("newbie@example.com")
    next(bt for bt in at.button if bt.label == "Send invitation").click()
    at = _run(at)
    assert at.success and sent == [("newbie@example.com", "Rytail Billing: set your password")]
    assert store.get_user("newbie") is not None and not store.get_user("newbie").has_password


def test_aws_without_auth_is_refused():
    at = AppTest.from_file(APP)
    at.secrets["aws"] = {"access_key_id": "AKIATESTKEY123", "secret_access_key": "SECRETVALUE456"}
    at = _run(at)
    assert at.error and "[auth]" in at.error[0].value and "Overall cost" not in _text(at)


def test_app_live_mode_uses_secrets_and_never_shows_keys(monkeypatch, tmp_path):
    clients = []

    class Sts:
        def get_caller_identity(self):
            return {"Account": "123456789012"}

    def fake_client(service, *keys):
        clients.append((service, keys))
        if service == "organizations":
            class Denied:
                def get_paginator(self, _):
                    raise RuntimeError("denied")
            return Denied()
        return {"ce": lambda: FakeCE(unit="USD"), "sts": Sts, "budgets": FakeBudgets}[service]()

    monkeypatch.setattr(b, "make_client", fake_client)
    at, _ = _auth_app(tmp_path, aws=True)
    at = _sign_in(_run(at), "admin", "Purple-river-123")
    text = _text(at)
    assert "LIVE" in text and "Demo data" not in text
    assert {c[0] for c in clients} == {"ce", "organizations", "sts", "budgets"}
    assert clients[0][1][:2] == ("AKIATESTKEY123", "SECRETVALUE456")
    assert "AKIATESTKEY123" not in text and "SECRETVALUE456" not in text
    assert "Production" in text and "of $150.00" in text                 # budget cards
    assert at.error and "Production" in at.error[0].value               # over-budget alert banner


def test_app_live_error_is_readable(monkeypatch, tmp_path):
    monkeypatch.setattr(b, "make_client", lambda service, *k: FakeCE(error_code="AccessDeniedException"))
    at, _ = _auth_app(tmp_path, aws=True)
    at = _sign_in(_run(at), "admin", "Purple-river-123")
    assert at.error and "ce:GetCostAndUsage" in at.error[0].value


# ----------------------------------------------------------------------------- no-e-mail setup (no SMTP)
def _no_email_app(tmp_path) -> AppTest:
    url = f"sqlite:///{(tmp_path / 'noemail.db').as_posix()}"
    at = AppTest.from_file(APP)
    at.secrets["auth"] = {"admin_username": "dhanushya", "admin_email": "boss@example.com",
                          "admin_password": "Purple-river-123", "database_url": url}
    return at


def test_no_email_admin_signs_in_with_secret_password(tmp_path):
    at = _run(_no_email_app(tmp_path))
    assert "temporary password your administrator gave you" in _text(at)
    at = _sign_in(at, "dhanushya", "Purple-river-123")
    assert "Overall cost" in _text(at) and "Purple-river-123" not in _text(at)


def test_no_email_forgot_password_says_ask_admin(tmp_path):
    at = _run(_no_email_app(tmp_path))
    at.button(key="to_forgot").click()
    at = _run(at)
    assert at.info and "Ask your administrator" in at.info[0].value
    assert not any(bt.label == "Send reset link" for bt in at.button)


def test_no_email_admin_creates_user_and_resets_password(tmp_path):
    from costgov import auth as au
    at = _sign_in(_run(_no_email_app(tmp_path)), "dhanushya", "Purple-river-123")
    at.button(key="nav_users").click()
    at = _run(at)
    at.text_input[0].input("sivaram")
    at.text_input[1].input("sivaram@example.com")
    at.text_input[2].input("Temp-pass-4567")
    next(bt for bt in at.button if bt.label == "Create user").click()
    at = _run(at)
    assert at.success and "Created sivaram" in at.success[0].value
    store = au.AuthStore(f"sqlite:///{(tmp_path / 'noemail.db').as_posix()}")
    assert store.authenticate("sivaram", "Temp-pass-4567").username == "sivaram"
    at.selectbox(key="reset_target").select("sivaram")
    pw_inputs = [ti for ti in at.text_input if ti.label == "New temporary password"]
    pw_inputs[0].input("Other-temp-8910")
    next(bt for bt in at.button if bt.label == "Set password").click()
    at = _run(at)
    assert any("New temporary password set" in s.value for s in at.success)
    assert store.authenticate("sivaram", "Other-temp-8910").username == "sivaram"


def test_ensure_admin_password_does_not_overwrite_a_changed_password(tmp_path):
    from costgov import auth as au
    s = au.AuthStore(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    assert s.ensure_admin("boss", "boss@example.com", "First-pass-123")
    s.change_password("boss", "First-pass-123", "Changed-pass-456")
    assert s.ensure_admin("boss", "boss@example.com", "First-pass-123") is False
    assert s.authenticate("boss", "Changed-pass-456").username == "boss"


def test_admin_without_email_signs_in_with_username_only(tmp_path):
    url = f"sqlite:///{(tmp_path / 'noemail2.db').as_posix()}"
    at = AppTest.from_file(APP)
    at.secrets["auth"] = {"admin_username": "Admin", "admin_password": "Purple-river-123", "database_url": url}
    at = _sign_in(_run(at), "Admin", "Purple-river-123")
    assert "Overall cost" in _text(at) and "Signed in as <b>admin</b>" in _text(at)
    at.button(key="nav_users").click()
    at = _run(at)
    at.text_input[0].input("sivaram")
    at.text_input[2].input("Temp-pass-4567")          # e-mail left empty
    next(bt for bt in at.button if bt.label == "Create user").click()
    at = _run(at)
    assert at.success and "Created sivaram" in at.success[0].value


def test_users_listed_in_secrets_are_created_every_start(tmp_path):
    url = f"sqlite:///{(tmp_path / 'secretusers.db').as_posix()}"
    at = AppTest.from_file(APP)
    at.secrets["auth"] = {"admin_username": "Admin", "admin_password": "Purple-river-123", "database_url": url,
                          "users": {"sivaram": "Green-mango-456", "bad name!": "Green-mango-789"}}
    at = _run(at)
    assert at.warning and "bad name!" in at.warning[0].value and "Green-mango-789" not in at.warning[0].value
    at = _sign_in(at, "sivaram", "Green-mango-456")
    assert "Overall cost" in _text(at)
    assert not any(bt.key == "nav_users" for bt in at.button)       # listed users are viewers
