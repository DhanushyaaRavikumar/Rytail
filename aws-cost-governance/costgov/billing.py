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

import random
import re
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
TAX_RATE = 0.18


def demo_daily(today: date, days: int = 420, seed: int = 7) -> pd.DataFrame:
    """Synthetic USD daily costs (clearly labelled demo in the UI)."""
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
                amt = round(5 * w * sw * growth * weekday * spike * rng.uniform(0.85, 1.15), 2)
                subtotal += amt
                rows.append((d, acct, name, svc, amt, "USD"))
            rows.append((d, acct, name, TAX_SERVICE, round(subtotal * TAX_RATE, 2), "USD"))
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
    budgets: list[dict] | None = None   # AWS Budgets (None = could not be read)
    budget_note: str = ""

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


def load_dataset(today: date, ce: Any | None, months: int = 12, days: int = 90,
                 names: dict[str, str] | None = None, budgets_reader: Callable[[], list[dict]] | None = None) -> Dataset:
    """Live data when a Cost Explorer client is given, otherwise demo data.
    `names` (account id -> project name) overrides the names AWS returns.
    `budgets_reader` returns AWS Budgets rows; a BillingError from it becomes a note, not a failure."""
    if ce is None:
        daily_all = demo_daily(today)
        mstart, _ = monthly_window(today, months)
        monthly = to_monthly(daily_all[daily_all["period"] >= pd.Timestamp(mstart)])
        dstart, _ = daily_window(today, days)
        daily = daily_all[daily_all["period"] >= pd.Timestamp(dstart)].reset_index(drop=True)
        return Dataset(monthly, daily, True, "USD", today, budgets=demo_budgets(daily, today))
    monthly = fetch_costs(ce, *monthly_window(today, months), "MONTHLY")
    daily = fetch_costs(ce, *daily_window(today, days), "DAILY")
    for df in (monthly, daily):
        apply_names(df, names or {})
    currencies = set(monthly["currency"]) | set(daily["currency"])
    currency = currencies.pop() if len(currencies) == 1 else ("USD" if not currencies else "MIXED")
    budgets, note = None, ""
    if budgets_reader is not None:
        try:
            budgets = budgets_reader()
        except BillingError as exc:
            note = str(exc)
    return Dataset(monthly, daily, False, currency, today, budgets=budgets, budget_note=note)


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


def format_money(amount: float | None, currency: str = "USD", decimals: int = 2) -> str:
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


def format_compact(amount: float, currency: str = "USD") -> str:
    """Short labels for charts: 2.1L / 3.4Cr for INR, 12.5k / 1.2M otherwise."""
    a = abs(amount)
    if currency == "INR":
        steps = ((1e7, "Cr"), (1e5, "L"), (1e3, "k"))
    else:
        steps = ((1e9, "B"), (1e6, "M"), (1e3, "k"))
    for size, suffix in steps:
        if a >= size:
            return f"{amount / size:.1f}".rstrip("0").rstrip(".") + suffix
    if a < 10:
        return (f"{amount:.2f}".rstrip("0").rstrip(".") or "0") if a else "0"
    return f"{amount:.0f}"


# ----------------------------------------------------------------------------- export
def options(values: Iterable[Any], key: Callable[[Any], Any] | None = None) -> list:
    return sorted({v for v in values if v is not None and v == v}, key=key)


# ----------------------------------------------------------------------------- environments
PROD_WORDS = ("prod", "production", "prd")


def environment_of(account: str, account_id: str = "", production_ids: Iterable[str] = ()) -> str:
    """'Production' if the account id is listed in production_ids, or (when no list is given)
    the account name contains a whole word prod / production / prd. Otherwise 'Non-Production'."""
    ids = {str(i).strip() for i in production_ids if str(i).strip()}
    if ids:
        return "Production" if str(account_id) in ids else "Non-Production"
    name = str(account).lower()
    if re.search(r"non[\s_-]*(prod|production|prd)\b", name):      # "Non-Production", "nonprod", "non_prd"
        return "Non-Production"
    words = {w for w in "".join(c if c.isalnum() else " " for c in name).split()}
    return "Production" if words & set(PROD_WORDS) else "Non-Production"


def add_environment(df: pd.DataFrame, production_ids: Iterable[str] = ()) -> pd.DataFrame:
    ids = list(production_ids)
    out = df.copy()
    out["environment"] = [environment_of(a, i, ids) for a, i in zip(out["account"], out["account_id"])]
    return out


# ----------------------------------------------------------------------------- AWS Budgets
def fetch_budgets(budgets_client: Any, account_id: str) -> list[dict]:
    """COST budgets with limit, actual and forecast (budgets:ViewBudget, free API)."""
    rows: list[dict] = []
    token = None
    try:
        while True:
            kw: dict[str, Any] = {"AccountId": account_id, "MaxResults": 100}
            if token:
                kw["NextToken"] = token
            resp = budgets_client.describe_budgets(**kw)
            for bud in resp.get("Budgets", []):
                if bud.get("BudgetType") != "COST":
                    continue
                spend = bud.get("CalculatedSpend") or {}
                limit = float((bud.get("BudgetLimit") or {}).get("Amount") or 0)
                actual = float((spend.get("ActualSpend") or {}).get("Amount") or 0)
                fc = spend.get("ForecastedSpend")
                rows.append({
                    "name": bud.get("BudgetName", ""), "limit": limit, "actual": actual,
                    "forecast": float(fc["Amount"]) if fc else None,
                    "unit": (bud.get("BudgetLimit") or {}).get("Unit", "USD"),
                    "period": bud.get("TimeUnit", "MONTHLY"),
                })
            token = resp.get("NextToken")
            if not token:
                break
    except Exception as exc:
        code = exc.response.get("Error", {}).get("Code", "") if hasattr(exc, "response") else ""
        if code in ("AccessDeniedException", "AccessDenied"):
            raise BillingError("Budgets could not be read: the IAM user needs budgets:ViewBudget.") from None
        raise BillingError(_readable(exc).replace("Cost Explorer", "AWS Budgets")) from None
    return sorted(rows, key=lambda r: r["name"].lower())


def budget_status(row: dict) -> tuple[str, str]:
    """(level, text) - level is ok / warning / critical."""
    limit, actual, fc = row["limit"], row["actual"], row.get("forecast")
    if limit <= 0:
        return "ok", "No limit"
    pct = actual / limit * 100
    if pct >= 100:
        return "critical", f"Over budget ({pct:.0f}%)"
    if pct >= 80:
        return "warning", f"{pct:.0f}% used"
    if fc is not None and fc > limit:
        return "warning", f"Forecast over ({fc / limit * 100:.0f}%)"
    return "ok", f"{pct:.0f}% used"


def demo_budgets(daily: pd.DataFrame, today: date, limit: float = 150.0) -> list[dict]:
    mtd = daily[daily["period"] >= pd.Timestamp(month_start(today))]
    env = add_environment(mtd).groupby("environment")["amount"].sum()
    days_in_month = (add_months(month_start(today), 1) - month_start(today)).days
    out = []
    for name in ("Production", "Non-Production"):
        actual = float(env.get(name, 0.0))
        out.append({"name": name, "limit": limit, "actual": round(actual, 2),
                    "forecast": round(actual / today.day * days_in_month, 2), "unit": "USD", "period": "MONTHLY"})
    return out


# ----------------------------------------------------------------------------- daily summary (Teams)
@dataclass
class DailySummary:
    day: date                     # the reported (latest complete UTC) day
    total: float
    previous: float | None        # the day before
    mtd: float
    by_environment: dict[str, float]      # that day
    mtd_by_environment: dict[str, float]
    top_services: list[tuple[str, float]]
    currency: str
    demo: bool
    today_so_far: float | None = None     # partial: Cost Explorer is still filling in today


def daily_summary(ds: Dataset, production_ids: Iterable[str] = (), report_day: date | None = None) -> DailySummary:
    """Summary of the latest COMPLETE UTC day (yesterday): today's Cost Explorer data is still partial."""
    day = report_day or (ds.today - timedelta(days=1))
    d = add_environment(ds.daily, production_ids)
    on_day = d[d["period"] == pd.Timestamp(day)]
    prev = d[d["period"] == pd.Timestamp(day - timedelta(days=1))]
    mtd = d[(d["period"] >= pd.Timestamp(month_start(day))) & (d["period"] <= pd.Timestamp(day))]
    envs = ("Production", "Non-Production")
    top = by_dimension(on_day[on_day["service"] != TAX_SERVICE], "service").head(5)
    return DailySummary(
        day=day, total=float(on_day["amount"].sum()),
        previous=float(prev["amount"].sum()) if not prev.empty else None,
        mtd=float(mtd["amount"].sum()),
        by_environment={e: float(on_day.loc[on_day["environment"] == e, "amount"].sum()) for e in envs},
        mtd_by_environment={e: float(mtd.loc[mtd["environment"] == e, "amount"].sum()) for e in envs},
        top_services=[(r.service, float(r.amount)) for r in top.itertuples()],
        currency=ds.currency, demo=ds.demo,
        today_so_far=float(d.loc[d["period"] == pd.Timestamp(ds.today), "amount"].sum()) if day < ds.today else None,
    )


def teams_card(s: DailySummary, budget_limit: float = 150.0, app_url: str = "") -> dict:
    """Microsoft Teams message (Adaptive Card) for a Workflows / incoming-webhook URL."""
    m = lambda v: format_money(v, s.currency)  # noqa: E731
    change = ""
    if s.previous:
        pct = (s.total - s.previous) / s.previous * 100
        change = f"{'▲' if pct >= 0 else '▼'} {abs(pct):.1f}% vs {s.day - timedelta(days=1):%d %b} ({m(s.previous)})"
    facts = [{"title": "Production", "value": m(s.by_environment["Production"])},
             {"title": "Non-Production", "value": m(s.by_environment["Non-Production"])},
             {"title": "Month to date", "value": m(s.mtd)}]
    budget_lines = []
    for env in ("Production", "Non-Production"):
        v = s.mtd_by_environment[env]
        pct = v / budget_limit * 100 if budget_limit else 0
        flag = " - over budget" if pct >= 100 else (" - nearing limit" if pct >= 80 else "")
        budget_lines.append({"title": f"{env} this month", "value": f"{m(v)} of {m(budget_limit)} ({pct:.0f}%){flag}"})
    body: list[dict] = [
        {"type": "TextBlock", "text": "Rytail AWS daily cost" + (" (DEMO DATA)" if s.demo else ""),
         "weight": "Bolder", "size": "Medium"},
        {"type": "TextBlock", "text": f"{s.day:%A %d %B %Y} (UTC, full day)", "isSubtle": True, "spacing": "None"},
        {"type": "TextBlock", "text": m(s.total), "size": "ExtraLarge", "weight": "Bolder", "spacing": "Small"},
    ]
    if change:
        body.append({"type": "TextBlock", "text": change, "isSubtle": True, "spacing": "None"})
    if s.today_so_far is not None:
        body.append({"type": "TextBlock", "spacing": "Small", "wrap": True,
                     "text": f"Today so far ({s.day + timedelta(days=1):%d %b}, incomplete): {m(s.today_so_far)}"})
    body += [{"type": "FactSet", "facts": facts}, {"type": "FactSet", "facts": budget_lines, "separator": True}]
    if s.top_services:
        body.append({"type": "TextBlock", "text": "Top services", "weight": "Bolder", "separator": True})
        body.append({"type": "FactSet", "facts": [{"title": n, "value": m(v)} for n, v in s.top_services]})
    body.append({"type": "TextBlock", "wrap": True, "isSubtle": True, "size": "Small",
                 "text": "Source: AWS Cost Explorer (UnblendedCost, credits/refunds excluded). Today's costs are "
                         "still incomplete, so this reports yesterday."})
    card: dict = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
                  "version": "1.4", "body": body}
    if app_url:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Open dashboard", "url": app_url}]
    return {"type": "message", "attachments": [
        {"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card}]}


def post_to_teams(webhook_url: str, payload: dict, timeout: int = 20) -> None:
    import json
    import urllib.request

    if not webhook_url.startswith("https://"):
        raise BillingError("The Teams webhook URL must start with https://")
    req = urllib.request.Request(webhook_url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (https enforced above)
            if resp.status >= 300:
                raise BillingError(f"Teams rejected the message (HTTP {resp.status}).")
    except BillingError:
        raise
    except Exception as exc:
        code = getattr(exc, "code", None)
        raise BillingError(f"Could not post to Teams ({'HTTP ' + str(code) if code else type(exc).__name__}).") from None
