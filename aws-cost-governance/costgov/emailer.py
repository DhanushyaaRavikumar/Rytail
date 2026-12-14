"""HTML e-mail builders (6-hour alerts, 12-hour management report) and SMTP delivery."""
from __future__ import annotations

import html
import os
import smtplib
import ssl
from email.message import EmailMessage

import pandas as pd

from . import money
from .reports import LATENCY_NOTE

NAVY, INK, MUTED, LINE = "#0f2a4a", "#1f2937", "#6b7280", "#e5e7eb"
SEV_COLOR = {"critical": "#b91c1c", "warning": "#b45309", "OK": "#15803d", "Warning": "#b45309",
             "Over budget": "#b91c1c", "Forecast over budget": "#b45309"}


def usd(v, d=2):
    return money.fmt(v, d)


def pct(v, signed=True):
    if v is None or pd.isna(v):
        return "–"
    return f"{v:+.1f}%" if signed else f"{v:.1f}%"


def _e(x) -> str:
    return html.escape(str(x))


def _table(df: pd.DataFrame, columns: list[tuple[str, str, str]], max_rows: int = 20) -> str:
    """columns: (df column, header, kind) with kind in text|usd|pct|spct|sev"""
    if df is None or df.empty:
        return f'<p style="color:{MUTED};font-size:13px">Nothing to report.</p>'
    th = "".join(f'<th style="text-align:{"left" if k in ("text", "sev") else "right"};padding:6px 8px;'
                 f'background:#f3f4f6;border-bottom:1px solid {LINE};font-size:12px;color:{MUTED}">{_e(h)}</th>'
                 for _, h, k in columns)
    body = []
    for _, row in df.head(max_rows).iterrows():
        tds = []
        for col, _, kind in columns:
            v = row.get(col)
            if kind == "usd":
                txt, al, style = usd(v), "right", ""
            elif kind == "pct":
                txt, al, style = pct(v, False), "right", ""
            elif kind == "spct":
                txt, al, style = pct(v), "right", ""
            elif kind == "sev":
                txt, al = _e(v), "left"
                style = f"color:{SEV_COLOR.get(str(v), INK)};font-weight:600;"
            else:
                txt, al, style = _e("" if v is None or (isinstance(v, float) and pd.isna(v)) else v), "left", ""
            tds.append(f'<td style="text-align:{al};padding:6px 8px;border-bottom:1px solid {LINE};'
                       f'font-size:13px;{style}">{txt}</td>')
        body.append("<tr>" + "".join(tds) + "</tr>")
    more = (f'<p style="color:{MUTED};font-size:12px">Showing {min(max_rows, len(df))} of {len(df)} rows. '
            f'Open the dashboard for the full list.</p>') if len(df) > max_rows else ""
    return (f'<table cellspacing="0" cellpadding="0" style="width:100%;border-collapse:collapse">'
            f'<tr>{th}</tr>{"".join(body)}</table>{more}')


def _kpi_strip(items: list[tuple[str, str, str | None]]) -> str:
    cells = ""
    for label, value, sub in items:
        sub_html = f'<div style="font-size:12px;color:{MUTED}">{_e(sub)}</div>' if sub else ""
        cells += (f'<td style="padding:12px 14px;border:1px solid {LINE};border-radius:6px;vertical-align:top">'
                  f'<div style="font-size:11px;color:{MUTED};text-transform:uppercase;letter-spacing:.04em">{_e(label)}</div>'
                  f'<div style="font-size:20px;font-weight:700;color:{INK}">{_e(value)}</div>{sub_html}</td>')
    return f'<table cellspacing="6" style="width:100%"><tr>{cells}</tr></table>'


def _wrap(title: str, subtitle: str, body: str, demo: bool, dashboard_url: str) -> str:
    banner = ('<div style="background:#fef3c7;border:1px solid #f59e0b;padding:8px 12px;margin:0 0 12px;font-size:13px">'
              '<b>DEMO DATA</b> – this e-mail was generated from synthetic sample data, not from AWS.</div>') if demo else ""
    return f"""<html><body style="margin:0;background:#f9fafb;font-family:Segoe UI,Arial,sans-serif;color:{INK}">
<div style="max-width:860px;margin:0 auto;background:#fff">
<div style="background:{NAVY};color:#fff;padding:18px 24px"><div style="font-size:20px;font-weight:700">{_e(title)}</div>
<div style="font-size:13px;opacity:.85">{_e(subtitle)}</div></div>
<div style="padding:18px 24px">{banner}{body}
<div style="margin-top:18px;padding:10px 12px;background:#f3f4f6;border-left:4px solid {NAVY};font-size:12px;color:{MUTED}">
<b>Data latency:</b> {_e(LATENCY_NOTE)}</div>
<p style="font-size:12px;color:{MUTED}">Open the dashboard: <a href="{_e(dashboard_url)}">{_e(dashboard_url)}</a></p></div></div></body></html>"""


def _metric(report: dict) -> str:
    """Sets the formatting currency from the report and returns the metric/currency label."""
    cur = money.set_currency(report.get("currency") or "USD")
    return f"{report.get('metric', 'UnblendedCost')} · Currency: {cur}"


def _h(text: str) -> str:
    return f'<h3 style="margin:22px 0 8px;font-size:15px;color:{NAVY}">{_e(text)}</h3>'


# ------------------------------------------------------------------ 6-hour alert
def build_alert_email(report: dict, new_alerts: pd.DataFrame, cfg: dict, demo: bool = False) -> tuple[str, str, str]:
    metric_label = _metric(report)  # sets the currency used by usd() below
    k, ld = report["kpis"], report["latest_complete_day"]
    prefix = cfg["email"].get("subject_prefix", "[AWS Cost Governance]")
    crit = int((new_alerts["severity"] == "critical").sum()) if not new_alerts.empty else 0
    subject = (f"{'[DEMO DATA] ' if demo else ''}{prefix} 6-hour check: "
               f"{len(new_alerts)} new alert(s){f', {crit} critical' if crit else ''}")
    ld_txt = "n/a" if ld is None else f"{ld:%d %b %Y}"
    body = _kpi_strip([
        ("Latest complete day", usd(k["last_day_cost"], 0), ld_txt),
        ("vs previous day", pct(k["day_change_pct"]), usd(k["prev_day_cost"], 0)),
        ("7-day average", usd(k["avg7"], 0), "per day"),
        ("Month-to-date", usd(k["mtd"], 0), "includes partial today"),
    ])
    body += _h(f"New alerts ({len(new_alerts)})")
    mx = int(cfg["thresholds"].get("max_alerts_per_email", 25))
    body += _table(new_alerts.rename(columns={"level": "Level"}), [
        ("severity", "Severity", "sev"), ("level", "Level", "text"), ("account", "Account", "text"),
        ("service", "Service", "text"), ("resource", "Resource", "text"), ("current", "Day cost", "usd"),
        ("baseline", "Baseline/day", "usd"), ("change", "Increase", "usd"), ("change_pct", "Change", "spct")], mx)
    body += _h("Service-level variations (latest complete day vs prior 7-day average)")
    body += _table(report["service_variations"], [("service", "Service", "text"), ("current", "Day cost", "usd"),
                   ("baseline", "7-day avg", "usd"), ("change", "Change", "usd"), ("change_pct", "Change %", "spct")], 10)
    body += _h("Account-level variations")
    body += _table(report["account_variations"], [("account", "Account", "text"), ("current", "Day cost", "usd"),
                   ("baseline", "7-day avg", "usd"), ("change", "Change", "usd"), ("change_pct", "Change %", "spct")], 10)
    body += _h("Resource-level increases (last 14 days of resource data only)")
    body += _table(report["resource_increases"], [("resource_id", "Resource", "text"), ("service", "Service", "text"),
                   ("account", "Account", "text"), ("current", "Day cost", "usd"), ("baseline", "7-day avg", "usd"),
                   ("change", "Change", "usd")], 10)
    html_ = _wrap("AWS cost alert – 6-hour check", f"Latest complete day: {ld_txt} (UTC) · Cost metric: {_metric(report)}", body, demo,
                  cfg["email"].get("dashboard_url", ""))
    text = (f"{subject}\nLatest complete day {ld_txt}: {usd(k['last_day_cost'])}\n\n" +
            "\n".join(f"- [{r.severity}] {r.message}" for r in new_alerts.itertuples()) +
            f"\n\nCost metric: {metric_label}\nData latency: {LATENCY_NOTE}")
    return subject, html_, text


# ----------------------------------------------------------------- 12-hour report
def build_report_email(report: dict, cfg: dict, demo: bool = False) -> tuple[str, str, str]:
    metric_label = _metric(report)  # sets the currency used by usd() below
    k, ld = report["kpis"], report["latest_complete_day"]
    prefix = cfg["email"].get("subject_prefix", "[AWS Cost Governance]")
    ld_txt = "n/a" if ld is None else f"{ld:%d %b %Y}"
    subject = f"{'[DEMO DATA] ' if demo else ''}{prefix} 12-hour management report – MTD {usd(k['mtd'], 0)}"
    env = report["environment"]
    body = _h("1. Overall AWS spending")
    body += _kpi_strip([
        ("Month-to-date", usd(k["mtd"], 0), "includes partial today"),
        ("Run-rate forecast", usd(k["forecast"], 0), "complete-day average × days in month"),
        ("Latest complete day", usd(k["last_day_cost"], 0), ld_txt),
        ("Month vs last month", pct(k["mom_pct"]), "same elapsed days"),
    ])
    body += _h("2. Production vs Non-Production (month-to-date)")
    body += _table(env, [("environment", "Environment", "text"), ("cost", "Month-to-date", "usd"),
                         ("share_pct", "Share", "pct"), ("last_day", f"Latest day ({ld_txt})", "usd")])
    body += _h("3. Account-wise spending (month-to-date)")
    body += _table(report["accounts"], [("account", "Account", "text"), ("environment", "Environment", "text"),
                   ("cost", "Month-to-date", "usd"), ("share_pct", "Share", "pct"), ("last_day", "Latest day", "usd")], 30)
    body += _h("4. Top 10 expensive services (month-to-date)")
    body += _table(report["top_services"], [("service", "Service", "text"), ("cost", "Month-to-date", "usd"),
                                            ("share_pct", "Share", "pct")], 10)
    rw = report["resource_window"]
    win = "" if not rw else f" – {rw[0]:%d %b} to {rw[1]:%d %b} (AWS keeps only 14 days of resource detail)"
    body += _h(f"5. Top 20 expensive resources{win}")
    body += _table(report["top_resources"], [("resource_id", "Resource", "text"), ("service", "Service", "text"),
                   ("account", "Account", "text"), ("environment", "Env", "text"), ("cost", "Cost in window", "usd")], 20)
    body += _h("6. Budget utilisation")
    body += _table(report["budgets"], BUDGET_COLUMNS, 20)
    body += _h("7. Cost anomalies")
    body += _table(report["anomalies"], [("severity", "Severity", "sev"), ("level", "Level", "text"),
                   ("account", "Account", "text"), ("service", "Service", "text"), ("resource", "Resource", "text"),
                   ("change", "Increase/day", "usd"), ("change_pct", "Change", "spct")], 15)
    body += _h("8. Recommendations (heuristic prompts to investigate – not verified savings)")
    recs = report["recommendations"]
    body += ("<ul style='padding-left:18px;font-size:13px'>" + "".join(
        f"<li style='margin-bottom:6px'><b>{_e(r['title'])}</b><br>{_e(r['detail'])}</li>" for r in recs) + "</ul>"
             ) if recs else f'<p style="color:{MUTED};font-size:13px">No recommendations triggered.</p>'
    body += governance_block(report.get("governance"))
    html_ = _wrap("AWS cost – 12-hour management report", f"Latest complete day: {ld_txt} (UTC) · Cost metric: {_metric(report)}", body, demo,
                  cfg["email"].get("dashboard_url", ""))
    text = (f"{subject}\nMTD {usd(k['mtd'])} | forecast {usd(k['forecast'])} | last complete day {usd(k['last_day_cost'])}\n"
            f"See the HTML version / attached workbook for the full report.\n\nCost metric: {metric_label}\nData latency: {LATENCY_NOTE}")
    return subject, html_, text


BUDGET_COLUMNS = [("scope", "Scope", "text"), ("name", "Budget", "text"), ("source", "Source", "text"),
                  ("time_unit", "Period", "text"), ("budget", "Budget", "usd"), ("mtd", "Actual", "usd"),
                  ("forecast", "Forecast", "usd"), ("utilization_pct", "Used", "pct"),
                  ("forecast_pct", "Forecast %", "pct"), ("status", "Status", "sev")]


def governance_block(gs: dict | None) -> str:
    """'9. Governance' section of the 12-hour report."""
    if not gs:
        return ""
    win = gs.get("window")
    win_txt = "" if not win else f" ({win[0]:%d %b} – {win[1]:%d %b}, last 7 complete days)"
    out = _h(f"9. Governance{win_txt}")
    for w in gs.get("budget_warnings", []):
        out += (f'<div style="background:#fff7ed;border:1px solid #fdba74;padding:6px 10px;margin:4px 0;'
                f'font-size:12px">{_e(w)}</div>')
    out += f'<p style="font-size:13px;margin:10px 0 4px"><b>Tag coverage</b> (target ≥ {gs["min_coverage_pct"]:.0f}%)</p>'
    out += _table(gs["tag_coverage"], [("tag_key", "Tag key", "text"), ("total", "Total cost", "usd"),
                                       ("tagged", "Tagged", "usd"), ("untagged", "Untagged", "usd"),
                                       ("coverage_pct", "Coverage", "pct")], 20)
    out += '<p style="font-size:13px;margin:10px 0 4px"><b>Top untagged spend</b></p>'
    out += _table(gs["untagged"], [("tag_key", "Tag key", "text"), ("account", "Account", "text"),
                                   ("environment", "Env", "text"), ("untagged_cost", "Untagged cost", "usd")], 10)
    out += '<p style="font-size:13px;margin:10px 0 4px"><b>Cost Category split</b></p>'
    if not gs.get("category_names"):
        out += f'<p style="color:{MUTED};font-size:13px">No Cost Categories are defined yet.</p>'
    else:
        out += _table(gs["categories"], [("category", "Cost Category", "text"), ("value", "Value", "text"),
                                         ("cost", "Cost", "usd"), ("share_pct", "Share", "pct")], 25)
    out += '<p style="font-size:13px;margin:10px 0 4px"><b>Budget vs actual vs forecast</b></p>'
    out += _table(gs["budgets"], BUDGET_COLUMNS, 25)
    return out


# ------------------------------------------------------------------- delivery
def smtp_password(cfg: dict) -> str:
    return os.environ.get("COSTGOV_SMTP_PASSWORD") or cfg["email"].get("password", "")


def send_email(cfg: dict, subject: str, html_body: str, text_body: str, recipients: list[str],
               attachments: list[tuple[str, bytes, str]] | None = None) -> None:
    e = cfg["email"]
    if not e.get("smtp_host"):
        raise ValueError("SMTP host is not configured.")
    recipients = [r.strip() for r in recipients if r and r.strip()]
    if not recipients:
        raise ValueError("No recipients configured.")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = e.get("from_addr") or e.get("username")
    msg["To"] = ", ".join(recipients)
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    for name, data, mime in attachments or []:
        main, sub = mime.split("/", 1)
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    ctx = ssl.create_default_context()
    sec = e.get("security", "starttls")
    host, port = e["smtp_host"], int(e.get("smtp_port", 587))
    if sec == "ssl":
        smtp = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30)
    else:
        smtp = smtplib.SMTP(host, port, timeout=30)
    with smtp:
        smtp.ehlo()
        if sec == "starttls":
            smtp.starttls(context=ctx)
            smtp.ehlo()
        if e.get("username"):
            smtp.login(e["username"], smtp_password(cfg))
        smtp.send_message(msg)
