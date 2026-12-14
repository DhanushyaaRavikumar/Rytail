"""Data layer for the Rytail billing dashboard (billing_app.py).

Self-contained so it can run on Streamlit Community Cloud, where there is no
persistent disk: costs are read live from Cost Explorer (cached by the app)
instead of from the local SQLite history.

* "Project" = AWS account (LINKED_ACCOUNT).
* "Overall cost" includes the Tax service; "Net cost" excludes it.
* Credits and refunds are excluded so the figures show real spend.
* Read-only: only ce:GetCostAndUsage is called (billed $0.01 per page).
"""
from __future__ import annotations

import io
import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable, Iterable

import pandas as pd

TAX_SERVICE = "Tax"
METRIC = "UnblendedCost"
COLUMNS = ["period", "account_id", "account", "service", "amount", "currency"]
BASE_FILTER = {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}


class BillingError(RuntimeError):
    """A readable error for the UI (never contains credentials)."""


# ----------------------------------------------------------------------------- dates
def month_start(d: date) -> date:
    return d.replace(day=1)


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def monthly_window(today: date, months: int = 12) -> tuple[date, date]:
    """Start of the month `months-1` months ago through tomorrow (CE end is exclusive)."""
    return add_months(month_start(today), -(months - 1)), today + timedelta(days=1)


def daily_window(today: date, days: int = 90) -> tuple[date, date]:
    return today - timedelta(days=days - 1), today + timedelta(days=1)


# ----------------------------------------------------------------------------- AWS
def make_client(service: str, access_key_id: str, secret_access_key: str, session_token: str | None = None):
    """Client from explicit keys (Streamlit secrets). CE and Organizations are global (us-east-1)."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        service,
        region_name="us-east-1",
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        aws_session_token=session_token or None,
        config=Config(retries={"mode": "standard", "total_max_attempts": 4}, connect_timeout=10, read_timeout=60),
    )


def _readable(exc: Exception) -> str:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "") if hasattr(exc, "response") else ""
    if code in ("AccessDeniedException", "AccessDenied", "UnauthorizedOperation"):
        return "AWS refused the request: the IAM user needs the permission ce:GetCostAndUsage."
    if code in ("UnrecognizedClientException", "InvalidClientTokenId", "SignatureDoesNotMatch", "ExpiredTokenException"):
        return "AWS rejected the access key in Streamlit secrets (wrong, rotated or expired key)."
    if code == "DataUnavailableException":
        return "Cost Explorer has no data yet. Enable Cost Explorer in the management account and wait ~24 h."
    if code:
        return f"AWS error {code}."
    return f"Could not reach AWS Cost Explorer ({type(exc).__name__})."


def fetch_costs(ce: Any, start: date, end: date, granularity: str) -> pd.DataFrame:
    """Cost per period × account × service. Pages through NextPageToken."""
    rows: list[dict] = []
    names: dict[str, str] = {}
    token = None
    try:
        while True:
            kw: dict[str, Any] = dict(
                TimePeriod={"Start": start.isoformat(), "End": end.isoformat()},
                Granularity=granularity,
                Metrics=[METRIC],
                GroupBy=[{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}, {"Type": "DIMENSION", "Key": "SERVICE"}],
                Filter=BASE_FILTER,
            )
            if token:
                kw["NextPageToken"] = token
            resp = ce.get_cost_and_usage(**kw)
            for attr in resp.get("DimensionValueAttributes", []) or []:
                desc = (attr.get("Attributes") or {}).get("description")
                if desc:
                    names[attr.get("Value", "")] = desc
            for period in resp.get("ResultsByTime", []):
                p = period["TimePeriod"]["Start"]
                for g in period.get("Groups", []):
                    acct, svc = g["Keys"][0], g["Keys"][1]
                    m = g["Metrics"][METRIC]
                    rows.append({"period": p, "account_id": acct, "service": svc,
                                 "amount": float(m["Amount"]), "currency": m.get("Unit") or "USD"})
            token = resp.get("NextPageToken")
            if not token:
                break
    except Exception as exc:  # botocore ClientError / network errors
        raise BillingError(_readable(exc)) from None
    df = pd.DataFrame(rows, columns=["period", "account_id", "service", "amount", "currency"])
    df["account"] = df["account_id"].map(lambda a: names.get(a, a))
    df["period"] = pd.to_datetime(df["period"])
    return df[COLUMNS]


# ----------------------------------------------------------------------------- demo
DEMO_ACCOUNTS = {
    "111111111111": ("Rytail-Production", 1.00),
    "222222222222": ("Rytail-Data", 0.45),
    "333333333333": ("Rytail-Staging", 0.18),
    "444444444444": ("Rytail-Dev", 0.14),
    "555555555555": ("Rytail-Shared-Services", 0.10),
    "666666666666": ("Rytail-Sandbox", 0.03),
}
DEMO_SERVICES = {
    "Amazon Elastic Compute Cloud - Compute": 0.38, "Amazon Relational Database Service": 0.18,
    "Amazon Simple Storage Service": 0.08, "Amazon Elastic Kubernetes Service": 0.07,
    "Amazon CloudFront": 0.05, "AWS Lambda": 0.03, "Amazon CloudWatch": 0.03,
    "Amazon OpenSearch Service": 0.04, "Amazon ElastiCache": 0.04, "EC2 - Other": 0.04,
}
GST_RATE = 0.18


def demo_daily(today: date, days: int = 420, seed: int = 7) -> pd.DataFrame:
    """Synthetic INR daily costs (clearly labelled demo in the UI)."""
    rng = random.Random(seed)
    start = today - timedelta(days=days - 1)
    rows = []
    for i in range(days):
        d = start + timedelta(days=i)
        growth = 0.75 + 0.5 * i / days
        weekday = 0.85 if d.weekday() >= 5 else 1.0
        spike = 1.6 if (d.month, d.day // 10) in ((8, 1), (11, 2)) else 1.0
        for acct, (name, w) in DEMO_ACCOUNTS.items():
            subtotal = 0.0
            for svc, sw in DEMO_SERVICES.items():
                amt = round(4200 * w * sw * growth * weekday * spike * rng.uniform(0.85, 1.15), 2)
                subtotal += amt
                rows.append((d, acct, name, svc, amt, "INR"))
            rows.append((d, acct, name, TAX_SERVICE, round(subtotal * GST_RATE, 2), "INR"))
    df = pd.DataFrame(rows, columns=COLUMNS)
    df["period"] = pd.to_datetime(df["period"])
    return df


def to_monthly(daily: pd.DataFrame) -> pd.DataFrame:
    if daily.empty:
        return daily.copy()
    m = daily.assign(period=daily["period"].dt.to_period("M").dt.to_timestamp())
    return m.groupby(["period", "account_id", "account", "service", "currency"], as_index=False)["amount"].sum()[COLUMNS]


# ----------------------------------------------------------------------------- dataset
@dataclass
class Dataset:
    monthly: pd.DataFrame
    daily: pd.DataFrame
    demo: bool
    currency: str
    today: date
    loaded_at: str = ""          # UTC time the data was read (set by the app)

    @property
    def daily_min(self) -> date | None:
        return None if self.daily.empty else self.daily["period"].min().date()


def account_names_from_org(org: Any) -> dict[str, str]:
    """Optional: account names via organizations:ListAccounts. Returns {} if not allowed."""
    names: dict[str, str] = {}
    try:
        for page in org.get_paginator("list_accounts").paginate():
            for a in page.get("Accounts", []):
                names[a["Id"]] = a.get("Name") or a["Id"]
    except Exception:
        return {}
    return names


def apply_names(df: pd.DataFrame, names: dict[str, str]) -> pd.DataFrame:
    if names and not df.empty:
        df["account"] = [names.get(i, cur) for i, cur in zip(df["account_id"], df["account"])]
    return df


def load_dataset(today: date, ce: Any | None, months: int = 12, days: int = 90, inr_rate: float | None = None,
                 names: dict[str, str] | None = None) -> Dataset:
    """Live data when a client is given, otherwise demo data. `inr_rate` converts USD → INR.
    `names` (account id → project name) overrides the names AWS returns."""
    if ce is None:
        daily_all = demo_daily(today)
        mstart, _ = monthly_window(today, months)
        monthly = to_monthly(daily_all[daily_all["period"] >= pd.Timestamp(mstart)])
        dstart, _ = daily_window(today, days)
        daily = daily_all[daily_all["period"] >= pd.Timestamp(dstart)].reset_index(drop=True)
        return Dataset(monthly, daily, True, "INR", today)
    monthly = fetch_costs(ce, *monthly_window(today, months), "MONTHLY")
    daily = fetch_costs(ce, *daily_window(today, days), "DAILY")
    for df in (monthly, daily):
        apply_names(df, names or {})
    currencies = set(monthly["currency"]) | set(daily["currency"])
    currency = currencies.pop() if len(currencies) == 1 else ("INR" if not currencies else "MIXED")
    if inr_rate and currency == "USD":
        for df in (monthly, daily):
            df["amount"] = df["amount"] * inr_rate
            df["currency"] = "INR"
        currency = "INR"
    return Dataset(monthly, daily, False, currency, today)


# ----------------------------------------------------------------------------- filters & KPIs
@dataclass
class Filters:
    account: str | None = None          # account display name, None = all
    service: str | None = None          # None = all
    year: int | None = None
    month: int | None = None            # 1-12
    date_range: tuple[date, date] | None = None


def apply_filters(df: pd.DataFrame, f: Filters, *, use_dates: bool) -> pd.DataFrame:
    out = df
    if f.account:
        out = out[out["account"] == f.account]
    if f.service:
        out = out[out["service"] == f.service]
    if f.year:
        out = out[out["period"].dt.year == f.year]
    if f.month:
        out = out[out["period"].dt.month == f.month]
    if use_dates and f.date_range:
        lo, hi = (pd.Timestamp(d) for d in f.date_range)
        out = out[(out["period"] >= lo) & (out["period"] <= hi)]
    return out


def scoped(ds: Dataset, f: Filters) -> pd.DataFrame:
    """Rows for the overview: daily rows when a date range is chosen, else monthly rows."""
    if f.date_range:
        return apply_filters(ds.daily, f, use_dates=True)
    return apply_filters(ds.monthly, f, use_dates=False)


def split_tax(df: pd.DataFrame) -> tuple[float, float, float]:
    """(overall incl. tax, net before tax, tax)."""
    overall = float(df["amount"].sum())
    tax = float(df.loc[df["service"] == TAX_SERVICE, "amount"].sum())
    return overall, overall - tax, tax


def monthly_totals(df: pd.DataFrame) -> pd.Series:
    if df.empty:
        return pd.Series(dtype=float)
    s = df.groupby(df["period"].dt.to_period("M"))["amount"].sum().sort_index()
    return s


@dataclass
class Growth:
    change: float | None
    pct: float | None
    label: str          # e.g. "Oct → Nov"
    note: str           # explains partial-month handling


def mom_growth(df: pd.DataFrame, today: date) -> Growth:
    """Latest COMPLETE month vs the month before (the current month is partial, so it is skipped)."""
    s = monthly_totals(df)
    current = pd.Period(today, "M")
    complete = s[s.index < current]
    note = ""
    if len(s) and s.index.max() == current:
        note = f"{current.strftime('%b')} is month-to-date"
    if len(complete) < 2:
        return Growth(None, None, "needs two complete months", note)
    prev, last = complete.iloc[-2], complete.iloc[-1]
    label = f"{complete.index[-2].strftime('%b')} → {complete.index[-1].strftime('%b')}"
    pct = None if prev == 0 else (last - prev) / prev * 100
    return Growth(float(last - prev), pct, label, note)


def by_dimension(df: pd.DataFrame, col: str) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=[col, "amount"])
    return df.groupby(col, as_index=False)["amount"].sum().sort_values("amount", ascending=False).reset_index(drop=True)


# ----------------------------------------------------------------------------- formatting
SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}


def _indian_group(int_part: str) -> str:
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def format_money(amount: float | None, currency: str = "INR", decimals: int = 2) -> str:
    """₹8,33,670.62 for INR (Indian grouping); $1,234.50 otherwise."""
    if amount is None or pd.isna(amount):
        return "–"
    sign = "-" if amount < 0 else ""
    text = f"{abs(amount):,.{decimals}f}"
    if currency == "INR":
        int_part, _, frac = f"{abs(amount):.{decimals}f}".partition(".")
        text = _indian_group(int_part) + (f".{frac}" if frac else "")
    sym = SYMBOLS.get(currency, "")
    return f"{sign}{sym}{text}" if sym else f"{sign}{text} {currency}"


def format_compact(amount: float, currency: str = "INR") -> str:
    """Short labels for charts: 2.1L / 3.4Cr for INR, 12.5k / 1.2M otherwise."""
    a = abs(amount)
    if currency == "INR":
        steps = ((1e7, "Cr"), (1e5, "L"), (1e3, "k"))
    else:
        steps = ((1e9, "B"), (1e6, "M"), (1e3, "k"))
    for size, suffix in steps:
        if a >= size:
            return f"{amount / size:.1f}".rstrip("0").rstrip(".") + suffix
    return f"{amount:.0f}"


# ----------------------------------------------------------------------------- export
def excel_report(ds: Dataset, f: Filters, title: str = "Rytail AWS Billing") -> bytes:
    df = scoped(ds, f)
    overall, net, tax = split_tax(df)
    growth = mom_growth(apply_filters(ds.monthly, Filters(f.account, f.service), use_dates=False), ds.today)
    summary = pd.DataFrame(
        [
            ("Report", title + (" (DEMO DATA - not real costs)" if ds.demo else "")),
            ("Currency", ds.currency),
            ("Project", f.account or "All projects"), ("Service", f.service or "All services"),
            ("Year", f.year or "All"), ("Month", f.month or "All"),
            ("Dates", f"{f.date_range[0]} to {f.date_range[1]}" if f.date_range else "All"),
            ("Overall cost (incl. tax)", round(overall, 2)), ("Net cost (before tax)", round(net, 2)),
            ("Tax", round(tax, 2)),
            ("MoM growth " + growth.label, None if growth.change is None else round(growth.change, 2)),
        ],
        columns=["Item", "Value"],
    )
    monthly = monthly_totals(df).rename("amount").reset_index()
    monthly["period"] = monthly["period"].astype(str)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        summary.to_excel(xw, sheet_name="Summary", index=False)
        monthly.to_excel(xw, sheet_name="Monthly", index=False)
        by_dimension(df, "account").to_excel(xw, sheet_name="By project", index=False)
        by_dimension(df, "service").to_excel(xw, sheet_name="By service", index=False)
        d = apply_filters(ds.daily, f, use_dates=True).copy()
        d["period"] = d["period"].dt.date
        d.to_excel(xw, sheet_name="Daily detail", index=False)
    return buf.getvalue()


def options(values: Iterable[Any], key: Callable[[Any], Any] | None = None) -> list:
    return sorted({v for v in values if v is not None and v == v}, key=key)
