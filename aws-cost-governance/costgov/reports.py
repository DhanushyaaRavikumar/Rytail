"""Builds the data behind the 6-hour alert e-mail, the 12-hour management report and Excel exports."""
from __future__ import annotations

import io

import pandas as pd

from . import analytics as an
from . import money
from .config import ENV_NONPROD, ENV_PROD, ENVIRONMENTS

LATENCY_NOTE = (
    "AWS Cost Explorer data is refreshed by AWS on its own schedule (at least once every 24 hours). "
    "Checking every 6 hours does not mean new billing data arrives every 6 hours. Today's figures are partial and "
    "the most recent 1-2 days are restated as AWS finalises usage, so alerts are based on the latest COMPLETE day "
    "(UTC). Resource-level data only covers the last 14 days."
)


def build_report(frames: dict, cfg: dict, today=None) -> dict:
    svc, res = frames["svc"], frames["res"]
    meta = frames.get("meta") or {}
    metric = meta.get("metric") or cfg.get("aws", {}).get("metric", "UnblendedCost")
    currency = money.set_currency(meta.get("currency") or "USD")
    k = an.kpis(svc, cfg, today)
    ld = an.latest_complete_date(svc, cfg, today)
    today_ = pd.Timestamp(today) if today is not None else an.today_utc()
    month_start = today_.replace(day=1)
    mtd = svc[svc["date"] >= month_start]

    env = an.spend_by(mtd, "environment")
    env = env.set_index("environment").reindex(list(ENVIRONMENTS)).fillna(0.0).reset_index()
    total = env["cost"].sum()
    env["share_pct"] = env["cost"] / total * 100 if total else 0.0
    last_env = svc[svc["date"] == ld].groupby("environment")["cost"].sum() if ld is not None else pd.Series(dtype=float)
    env["last_day"] = env["environment"].map(last_env).fillna(0.0)

    acct = an.spend_by(mtd, "account")
    if not acct.empty:
        ids = svc.drop_duplicates("account").set_index("account")[["account_id", "environment"]]
        acct = acct.join(ids, on="account")
        last_acct = svc[svc["date"] == ld].groupby("account")["cost"].sum() if ld is not None else pd.Series(dtype=float)
        acct["last_day"] = acct["account"].map(last_acct).fillna(0.0)

    top_services = an.spend_by(mtd, "service").head(10)

    top_resources = pd.DataFrame()
    res_window = None
    if not res.empty:
        res_window = (res["date"].min(), res["date"].max())
        r = res[res["resource_id"] != "(no resource ID)"]
        top_resources = (r.groupby(["resource_id", "service", "account", "environment"], as_index=False)["cost"]
                         .sum().sort_values("cost", ascending=False).head(20).reset_index(drop=True))

    anomalies = an.detect_anomalies(svc, res, cfg, today=today)
    budgets = an.budget_status(svc, cfg, today, frames.get("aws_budgets"))
    governance = an.governance_summary(frames, cfg, today, budgets)
    recs = an.recommendations(svc, res, anomalies, budgets, cfg, today)
    for r in governance["tag_coverage"].itertuples():
        if r.coverage_pct < governance["min_coverage_pct"]:
            recs.append({"title": f"Tag '{r.tag_key}' covers only {r.coverage_pct:.0f}% of spend",
                         "detail": f"{money.fmt(r.untagged)} in the last 7 complete days carried no '{r.tag_key}' tag. "
                                   "Enforce it with tag policies / IaC defaults and tag existing resources."})

    return {
        "generated_at": pd.Timestamp.now(tz="UTC"), "metric": metric, "currency": currency,
        "latest_complete_day": ld, "kpis": k, "environment": env, "accounts": acct,
        "top_services": top_services, "top_resources": top_resources, "resource_window": res_window,
        "budgets": budgets, "anomalies": anomalies, "recommendations": recs, "governance": governance,
        "service_variations": an.top_changes(svc, ["service"], ld, avg_window=7, top=10, min_abs=1.0),
        "account_variations": an.top_changes(svc, ["account"], ld, avg_window=7, top=10, min_abs=1.0),
        "resource_increases": an.top_changes(res[res["resource_id"] != "(no resource ID)"], ["resource_id", "service", "account"],
                                             ld, avg_window=7, top=10, min_abs=1.0) if not res.empty else pd.DataFrame(),
    }


def report_to_excel(report: dict) -> bytes:
    """Management report as a multi-sheet Excel workbook."""
    k = report["kpis"]
    cur = report.get("currency", "USD")
    summary = pd.DataFrame([
        ("Generated (UTC)", str(report["generated_at"])[:19]),
        ("Cost metric", report.get("metric", "UnblendedCost")),
        ("Currency", cur),
        ("Latest complete day (UTC)", "" if report["latest_complete_day"] is None else f"{report['latest_complete_day']:%Y-%m-%d}"),
        (f"Month-to-date spend ({cur}, includes partial today)", round(k["mtd"], 2)),
        (f"Run-rate forecast for month ({cur})", None if k["forecast"] is None else round(k["forecast"], 2)),
        (f"Last complete day ({cur})", None if k["last_day_cost"] is None else round(k["last_day_cost"], 2)),
        (f"7-day average ({cur})", None if k["avg7"] is None else round(k["avg7"], 2)),
        ("Data note", LATENCY_NOTE),
    ], columns=["Item", "Value"])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        summary.to_excel(xw, sheet_name="Summary", index=False)
        for name, key in [("Environment", "environment"), ("Accounts", "accounts"), ("Top services", "top_services"),
                          ("Top resources", "top_resources"), ("Budgets", "budgets"), ("Anomalies", "anomalies"),
                          ("Service variations", "service_variations"), ("Resource increases", "resource_increases")]:
            df = report[key]
            if isinstance(df, pd.DataFrame) and not df.empty:
                out = df.copy()
                for c in out.columns:
                    if pd.api.types.is_datetime64_any_dtype(out[c]):
                        out[c] = out[c].dt.strftime("%Y-%m-%d")
                out.to_excel(xw, sheet_name=name[:31], index=False)
        recs = pd.DataFrame(report["recommendations"])
        if not recs.empty:
            recs.to_excel(xw, sheet_name="Recommendations", index=False)
        if report.get("governance"):
            write_governance_sheet(xw, report["governance"])
        for ws in xw.book.worksheets:
            for col in ws.columns:
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col[:200])
                ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 80)
    return buf.getvalue()


def _excel_ready(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.strftime("%Y-%m-%d")
    return out


def write_governance_sheet(xw, gs: dict, sheet: str = "Governance"):
    """One 'Governance' sheet with stacked sections: tag coverage, untagged spend, Cost Categories, budgets."""
    win = gs.get("window")
    win_txt = "" if not win else f" ({win[0]:%Y-%m-%d} to {win[1]:%Y-%m-%d}, last 7 complete days)"
    sections = [
        (f"Tag coverage by tag key{win_txt} – target ≥ {gs.get('min_coverage_pct', 80):.0f}%", gs["tag_coverage"]),
        (f"Tag coverage by account{win_txt}", gs["tag_coverage_by_account"]),
        (f"Top untagged spend{win_txt}", gs["untagged"]),
        (f"Cost Category split{win_txt}", gs["categories"]),
        ("Budget vs actual vs forecast (source column: AWS Budgets or local target)", gs["budgets"]),
    ]
    row = 0
    for line in gs.get("budget_warnings", []):
        pd.DataFrame([[f"WARNING: {line}"]]).to_excel(xw, sheet_name=sheet, startrow=row, index=False, header=False)
        row += 1
    row += 1 if row else 0
    for title, df in sections:
        pd.DataFrame([[title]]).to_excel(xw, sheet_name=sheet, startrow=row, index=False, header=False)
        row += 1
        if df is None or df.empty:
            msg = ("No Cost Categories are defined yet." if "Category" in title else "No data.")
            pd.DataFrame([[msg]]).to_excel(xw, sheet_name=sheet, startrow=row, index=False, header=False)
            row += 3
            continue
        _excel_ready(df).to_excel(xw, sheet_name=sheet, startrow=row, index=False)
        row += len(df) + 3


def df_to_excel(sheets: dict[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df in sheets.items():
            out = df.copy()
            for c in out.columns:
                if pd.api.types.is_datetime64_any_dtype(out[c]):
                    out[c] = out[c].dt.strftime("%Y-%m-%d")
            out.to_excel(xw, sheet_name=name[:31], index=False)
    return buf.getvalue()
