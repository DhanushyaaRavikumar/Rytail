from unittest import mock

import pandas as pd
import pytest

from costgov import analytics as an
from costgov import db, emailer, monitor
from costgov.classify import classify_account
from costgov.config import DEFAULT_CONFIG, ENV_PROD, NO_RESOURCE_ID, load_config
from costgov.reports import build_report, report_to_excel
import copy


def test_classification_rules(cfg):
    c = copy.deepcopy(DEFAULT_CONFIG)
    assert classify_account("1", "acme-prod-core", c) == (ENV_PROD, "name-rule")
    assert classify_account("1", "Product Analytics", c)[0] == "Non-Production"      # 'product' != 'prod' token
    assert classify_account("1", "acme-dev", c) == ("Non-Production", "default")
    c["classification"]["account_overrides"] = {"1": ENV_PROD}
    assert classify_account("1", "acme-dev", c) == (ENV_PROD, "override")


def test_demo_data_shape(frames):
    assert set(frames["accounts"]["environment"]) == {"Production", "Non-Production"}
    res = frames["res"]
    assert (res["date"].max() - res["date"].min()).days <= 13        # resource data never exceeds 14 days
    assert NO_RESOURCE_ID in set(res["resource_id"])


def test_kpis_and_latest_complete_day(frames, cfg):
    svc = frames["svc"]
    k = an.kpis(svc, cfg)
    assert k["last_day"] == an.today_utc() - pd.Timedelta(days=1)    # today's partial day is ignored
    assert k["mtd"] > k["last_day_cost"] > 0 and k["forecast"] > 0


def test_anomalies_found_and_baseline_is_correct(frames, cfg):
    a = an.detect_anomalies(frames["svc"], frames["res"], cfg)
    assert {"Organization", "Service", "Resource"} <= set(a["level"])
    top = a[(a["level"] == "Service") & (a["service"] == "Amazon Redshift")].iloc[0]
    assert top["severity"] == "critical" and top["account"] == "acme-prod-data"
    assert top["change"] == pytest.approx(top["current"] - top["baseline"])
    assert (a["date"] == an.latest_complete_date(frames["svc"], cfg)).all()


def test_no_anomalies_on_flat_data(cfg):
    days = pd.date_range("2026-11-01", periods=30)
    svc = pd.DataFrame({"date": days, "account_id": "1", "account": "a", "environment": "Production",
                        "service": "S3", "cost": 100.0})
    res = svc.iloc[0:0].assign(resource_id=[])
    assert an.detect_anomalies(svc, res, cfg, today=days[-1] + pd.Timedelta(days=2)).empty


def test_insufficient_history_does_not_alert(cfg):
    days = pd.date_range("2026-12-08", periods=4)
    svc = pd.DataFrame({"date": days, "account_id": "1", "account": "a", "environment": "Production",
                        "service": "S3", "cost": [10, 10, 10, 900.0]})
    res = svc.iloc[0:0].assign(resource_id=[])
    assert an.detect_anomalies(svc, res, cfg, today=pd.Timestamp("2026-12-13")).empty


def test_budget_status(frames, cfg):
    assert an.budget_status(frames["svc"], cfg).empty                 # no AWS budgets, no local targets -> nothing
    cfg2 = copy.deepcopy(cfg)
    cfg2["budgets"]["organization_monthly"] = 1000
    cfg2["budgets"]["environment_monthly"] = {"Production": 500, "Non-Production": 0}
    b = an.budget_status(frames["svc"], cfg2)
    assert list(b["scope"]) == ["Organization", "Environment"]        # zero value -> no row
    assert set(b["source"]) == {an.SOURCE_LOCAL} == {"local target"}
    assert b.iloc[0]["status"] == "Over budget"
    with_aws = an.budget_status(frames["svc"], cfg2, aws_budgets=frames["aws_budgets"])
    assert set(with_aws["source"]) == {an.SOURCE_AWS, an.SOURCE_LOCAL}  # AWS rows plus explicitly set local targets


def test_report_and_excel(frames, cfg):
    r = build_report(frames, cfg)
    assert len(r["top_services"]) == 10 and len(r["top_resources"]) <= 20
    assert not (r["top_resources"]["resource_id"] == NO_RESOURCE_ID).any()
    import io
    sheets = pd.read_excel(io.BytesIO(report_to_excel(r)), sheet_name=None)
    assert {"Summary", "Environment", "Accounts", "Top services", "Top resources", "Budgets", "Anomalies"} <= set(sheets)


def test_email_contents(frames, cfg):
    r = build_report(frames, cfg)
    s6, h6, t6 = emailer.build_alert_email(r, r["anomalies"], cfg, demo=True)
    s12, h12, _ = emailer.build_report_email(r, cfg, demo=True)
    assert "DEMO DATA" in s6 and "DEMO DATA" in h12
    for needle in ("Data latency", "Service-level variations", "Resource-level increases", "New alerts"):
        assert needle in h6
    for needle in ("Overall AWS spending", "Production vs Non-Production", "Account-wise", "Top 10 expensive services",
                   "Top 20 expensive resources", "Budget utilisation", "Cost anomalies", "Recommendations", "Data latency"):
        assert needle.lower() in h12.lower()


def test_smtp_send_uses_starttls_and_attachment(cfg):
    cfg = copy.deepcopy(cfg)
    cfg["email"].update({"smtp_host": "smtp.example.com", "username": "u", "from_addr": "f@x.com"})
    with mock.patch("smtplib.SMTP") as smtp:
        inst = smtp.return_value  # smtplib returns itself from __enter__
        emailer.send_email(cfg, "subj", "<b>x</b>", "x", ["a@x.com", " b@x.com "], [("r.xlsx", b"123", "application/vnd.ms-excel")])
        inst.starttls.assert_called_once()
        inst.login.assert_called_once()
        msg = inst.send_message.call_args[0][0]
        assert msg["To"] == "a@x.com, b@x.com" and any(p.get_filename() == "r.xlsx" for p in msg.iter_attachments())
    with pytest.raises(ValueError):
        emailer.send_email(cfg, "s", "h", "t", [])


def _monitor_cfg(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["mode"] = "demo"
    cfg["email"].update({"enabled": True, "smtp_host": "smtp.example.com", "recipients_6h": ["a@x.com"], "recipients_12h": ["b@x.com"],
                         "username": "", "from_addr": "f@x.com"})
    monkeypatch.setattr(monitor, "DATA_DIR", tmp_path)
    monkeypatch.setattr("costgov.monitor.db_path", lambda c: tmp_path / "m.db")
    return cfg


def test_scheduled_jobs_refuse_demo_mode(cfg):
    c = load_config()
    c["mode"] = "demo"
    assert monitor.run_alerts(c) == 2 and monitor.run_report(c) == 2


def test_6h_alerts_dedupe_and_12h_report(tmp_path, monkeypatch):
    cfg = _monitor_cfg(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(emailer, "send_email", lambda c, s, h, t, r, a=None: sent.append((s, r, a)))
    assert monitor.run_alerts(cfg, allow_demo=True) == 0
    assert len(sent) == 1 and "6-hour check" in sent[0][0] and sent[0][1] == ["a@x.com"]
    # second run: same anomalies already alerted => NO repeat e-mail
    assert monitor.run_alerts(cfg, allow_demo=True) == 0
    assert len(sent) == 1
    assert monitor.run_report(cfg, allow_demo=True) == 0
    assert len(sent) == 2 and "12-hour" in sent[1][0] and sent[1][2][0][0].endswith(".xlsx")
    conn = db.connect(tmp_path / "m.db")
    assert conn.execute("SELECT COUNT(*) FROM email_log WHERE status='sent'").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE emailed=1").fetchone()[0] > 0


def test_email_failure_is_logged_not_fatal(tmp_path, monkeypatch):
    cfg = _monitor_cfg(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise OSError("smtp down")
    monkeypatch.setattr(emailer, "send_email", boom)
    assert monitor.run_alerts(cfg, allow_demo=True) == 1
    conn = db.connect(tmp_path / "m.db")
    assert conn.execute("SELECT status FROM email_log").fetchone()[0] == "failed"
