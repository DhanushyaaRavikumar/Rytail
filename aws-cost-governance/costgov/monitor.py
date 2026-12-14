"""Scheduled jobs (run by Windows Task Scheduler through run_monitor.py).

  alerts  - every 6 hours : fetch -> compare -> detect unusual increases -> record alerts -> e-mail NEW alerts
  report  - every 12 hours: fetch (if data is stale) -> consolidated management report e-mail

A fetch does not guarantee new data: AWS refreshes Cost Explorer on its own schedule.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler

import pandas as pd

from . import analytics as an
from . import db, emailer, money
from .aws_client import AwsError
from .collector import collect
from .config import DATA_DIR, LOG_DIR, db_path, load_config, validate_config
from .reports import build_report, df_to_excel, report_to_excel

log = logging.getLogger("costgov.monitor")
LOCK_STALE_SECONDS = 30 * 60


def setup_logging():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_DIR / "monitor.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        root.addHandler(console)


class _Lock:
    """Prevents two scheduled runs from overlapping."""

    def __init__(self, name):
        self.path = DATA_DIR / f"{name}.lock"

    def __enter__(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and time.time() - self.path.stat().st_mtime < LOCK_STALE_SECONDS:
            raise RuntimeError("Another monitoring run is still in progress (lock file present).")
        self.path.write_text(str(os.getpid()))
        return self

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def effective_config(cfg: dict) -> dict:
    """Config used for analysis. Kept as a hook; demo data needs no overrides any more (its synthetic 'env'
    tag classifies accounts), so live mode never touches costgov.demo."""
    return cfg


def _ensure_demo(conn):
    from . import demo   # imported lazily: live mode never imports or calls costgov.demo
    demo.ensure_demo(conn)


def _email_ready(cfg, recipients_key):
    e = cfg["email"]
    if not e.get("enabled"):
        return False, "E-mail notifications are disabled in config."
    if not e.get("smtp_host") or not e.get(recipients_key):
        return False, "SMTP host or recipients are not configured."
    return True, ""


def _fetch_if_needed(cfg, conn, max_age_minutes: int | None):
    """Collect from AWS unless data was fetched very recently."""
    if cfg.get("mode") == "demo":
        return {"ok": True, "skipped": "demo mode"}
    last = db.get_meta(conn, "last_collect_ok")
    if max_age_minutes and last:
        age = datetime.now(timezone.utc) - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if age < timedelta(minutes=max_age_minutes):
            log.info("Skipping fetch: data was fetched %.0f minutes ago", age.total_seconds() / 60)
            return {"ok": True, "skipped": f"fetched {age.total_seconds() / 60:.0f} min ago"}
    return collect(cfg, conn, run_kind="collect")


def _notify_failure(cfg, conn, error: str, demo_mode: bool):
    """Tell recipients when monitoring itself fails (at most once per 12 hours)."""
    ok, _ = _email_ready(cfg, "recipients_6h")
    if not ok:
        return
    last = db.last_email(conn, "failure")
    if last and datetime.now(timezone.utc) - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc) < timedelta(hours=12):
        return
    subject = f"{cfg['email']['subject_prefix']} MONITORING FAILED – no fresh AWS cost data"
    body = (f"<html><body><h3>AWS cost monitoring could not fetch data</h3><p><code>{emailer._e(error)}</code></p>"
            f"<p>Check AWS credentials / IAM permissions and the log file logs\\monitor.log. "
            f"Existing historical data is unaffected.</p></body></html>")
    try:
        emailer.send_email(cfg, subject, body, f"Monitoring failed: {error}", cfg["email"]["recipients_6h"])
        db.log_email(conn, "failure", cfg["email"]["recipients_6h"], subject, "sent")
    except Exception as exc:  # never let the notifier crash the job
        db.log_email(conn, "failure", cfg["email"]["recipients_6h"], subject, "failed", str(exc))


def _budget_period(time_unit: str, t: pd.Timestamp) -> str:
    """Dedupe period for budget alerts: one alert per budget, status and budget period."""
    return {"DAILY": t.strftime("%Y-%m-%d"), "QUARTERLY": f"{t.year}-Q{(t.month - 1) // 3 + 1}",
            "ANNUALLY": str(t.year)}.get((time_unit or "MONTHLY").upper(), t.strftime("%Y-%m"))


def store_alerts(conn, anomalies: pd.DataFrame, budgets: pd.DataFrame, cfg: dict, today=None,
                 governance: dict | None = None) -> pd.DataFrame:
    """Persist alerts, returning ONLY the new ones (same alert is never re-sent).

    Alert kinds: cost anomalies (organisation / service / resource), budget >= warn / critical %
    (AWS Budgets or local target), and tag coverage below governance.tag_coverage_min_pct.
    """
    new_rows = []
    for r in anomalies.to_dict("records"):
        aid = db.insert_alert(conn, r["key"], r["severity"], f"anomaly-{r['level'].lower()}",
                              r["resource"] or r["service"] or "organization", r["message"],
                              {k: r[k] for k in ("account", "environment", "service", "resource", "current",
                                                 "baseline", "change")})
        if aid:
            new_rows.append({**r, "alert_id": aid})
    t = pd.Timestamp(today) if today is not None else an.today_utc()
    for r in budgets.to_dict("records"):
        if r["status"] in ("Warning", "Over budget"):
            sev = "critical" if r["status"] == "Over budget" else "warning"
            source = r.get("source", "local target")
            unit = (r.get("time_unit") or "MONTHLY").lower()
            msg = (f"Budget {r['status'].lower()}: {r['scope']} '{r['name']}' is at {r['utilization_pct']:.0f}% of its "
                   f"{money.fmt(r['budget'], 0)} {unit} budget (actual {money.fmt(r['mtd'])}; source: {source}).")
            key = f"budget|{source}|{r['scope']}|{r['name']}|{r['status']}|{_budget_period(r.get('time_unit'), t)}"
            aid = db.insert_alert(conn, key, sev, "budget", r["name"], msg, {"source": source})
            if aid:
                new_rows.append({"alert_id": aid, "level": "Budget", "severity": sev, "account": r["name"],
                                 "environment": "", "service": r["scope"], "resource": "", "current": r["mtd"],
                                 "baseline": r["budget"], "change": r["mtd"] - r["budget"],
                                 "change_pct": r["utilization_pct"], "message": msg})
    if governance:
        min_cov = governance.get("min_coverage_pct", 80)
        for r in governance["tag_coverage"].to_dict("records"):
            if pd.isna(r["coverage_pct"]) or r["coverage_pct"] >= min_cov:
                continue
            sev = "critical" if r["coverage_pct"] < min_cov / 2 else "warning"
            msg = (f"Tag coverage for '{r['tag_key']}' is {r['coverage_pct']:.0f}% (target ≥ {min_cov:.0f}%) over the "
                   f"last 7 complete days; {money.fmt(r['untagged'])} of {money.fmt(r['total'])} was untagged.")
            aid = db.insert_alert(conn, f"tagcov|{r['tag_key']}|{t:%Y-%m}", sev, "tag-coverage", r["tag_key"], msg,
                                  {"coverage_pct": r["coverage_pct"]})
            if aid:
                new_rows.append({"alert_id": aid, "level": "Governance", "severity": sev, "account": "All accounts",
                                 "environment": "", "service": f"tag: {r['tag_key']}", "resource": "",
                                 "current": r["untagged"], "baseline": r["total"], "change": r["untagged"],
                                 "change_pct": r["coverage_pct"], "message": msg})
    return pd.DataFrame(new_rows)


def run_alerts(cfg: dict | None = None, allow_demo: bool = False, skip_fetch: bool = False) -> int:
    """6-hour job. Exit code: 0 ok, 1 failed, 2 not runnable (e.g. demo mode)."""
    cfg = cfg or load_config()
    problems = validate_config(cfg)
    if problems:
        log.error("Invalid configuration: %s", " ".join(problems))
        return 2
    if cfg["mode"] == "demo" and not allow_demo:
        log.error("Scheduled monitoring only runs in LIVE mode (config.json: \"mode\": \"live\"). Demo data is never e-mailed on a schedule.")
        return 2
    cfg = effective_config(cfg)
    with _Lock("alerts"):
        conn = db.connect(db_path(cfg))
        if cfg["mode"] == "demo":
            _ensure_demo(conn)
        try:
            if not skip_fetch:
                res = _fetch_if_needed(cfg, conn, None)
                log.info("Fetch result: %s", {k: v for k, v in res.items() if k != "warnings"})
        except AwsError as exc:
            log.error("AWS fetch failed: %s", exc)
            _notify_failure(cfg, conn, str(exc), cfg["mode"] == "demo")
            return 1
        frames = db.load_frames(conn, cfg)
        if frames["svc"].empty:
            log.error("No cost data stored yet; nothing to analyse.")
            return 1
        run_id = db.start_run(conn, "alerts")
        report = build_report(frames, cfg)
        new = store_alerts(conn, report["anomalies"], report["budgets"], cfg, governance=report.get("governance"))
        log.info("Detected %d anomalies, %d new alerts", len(report["anomalies"]), len(new))
        ok, why = _email_ready(cfg, "recipients_6h")
        status = "ok"
        if not ok:
            log.warning("E-mail skipped: %s", why)
        elif new.empty and cfg["email"].get("send_6h_only_if_new_alerts", True):
            log.info("No new alerts - no e-mail sent (setting: send only if new alerts).")
        else:
            subject, html_, text = emailer.build_alert_email(report, new, cfg, demo=cfg["mode"] == "demo")
            try:
                emailer.send_email(cfg, subject, html_, text, cfg["email"]["recipients_6h"])
                db.log_email(conn, "alerts-6h", cfg["email"]["recipients_6h"], subject, "sent")
                db.mark_alerts_emailed(conn, [int(i) for i in new["alert_id"]] if not new.empty else [])
                log.info("Alert e-mail sent to %s", cfg["email"]["recipients_6h"])
            except Exception as exc:
                status = "email-failed"
                db.log_email(conn, "alerts-6h", cfg["email"]["recipients_6h"], subject, "failed", str(exc))
                log.error("E-mail failed: %s", exc)
        db.finish_run(conn, run_id, status, f"{len(new)} new alerts")
        return 0 if status == "ok" else 1


def run_report(cfg: dict | None = None, allow_demo: bool = False, skip_fetch: bool = False,
               max_age_minutes: int = 90) -> int:
    """12-hour consolidated management report."""
    cfg = cfg or load_config()
    problems = validate_config(cfg)
    if problems:
        log.error("Invalid configuration: %s", " ".join(problems))
        return 2
    if cfg["mode"] == "demo" and not allow_demo:
        log.error("Scheduled reporting only runs in LIVE mode (config.json: \"mode\": \"live\").")
        return 2
    cfg = effective_config(cfg)
    with _Lock("report"):
        conn = db.connect(db_path(cfg))
        if cfg["mode"] == "demo":
            _ensure_demo(conn)
        try:
            if not skip_fetch:
                res = _fetch_if_needed(cfg, conn, max_age_minutes)
                log.info("Fetch result: %s", {k: v for k, v in res.items() if k != "warnings"})
        except AwsError as exc:
            log.error("AWS fetch failed: %s", exc)
            _notify_failure(cfg, conn, str(exc), cfg["mode"] == "demo")
            return 1
        frames = db.load_frames(conn, cfg)
        if frames["svc"].empty:
            log.error("No cost data stored yet.")
            return 1
        run_id = db.start_run(conn, "report")
        report = build_report(frames, cfg)
        ok, why = _email_ready(cfg, "recipients_12h")
        if not ok:
            log.warning("E-mail skipped: %s", why)
            db.finish_run(conn, run_id, "ok", f"report built, e-mail skipped: {why}")
            return 0
        subject, html_, text = emailer.build_report_email(report, cfg, demo=cfg["mode"] == "demo")
        attachments = []
        if cfg["email"].get("attach_excel_12h", True):
            attachments.append((f"aws-cost-report-{datetime.now(timezone.utc):%Y%m%d-%H%M}.xlsx", report_to_excel(report),
                                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
        try:
            emailer.send_email(cfg, subject, html_, text, cfg["email"]["recipients_12h"], attachments)
            db.log_email(conn, "report-12h", cfg["email"]["recipients_12h"], subject, "sent")
            db.finish_run(conn, run_id, "ok", "report e-mailed")
            log.info("12-hour report sent to %s", cfg["email"]["recipients_12h"])
            return 0
        except Exception as exc:
            db.log_email(conn, "report-12h", cfg["email"]["recipients_12h"], subject, "failed", str(exc))
            db.finish_run(conn, run_id, "email-failed", str(exc))
            log.error("E-mail failed: %s", exc)
            return 1
