"""Part A: live mode shows only real data, no duplicate counting, reconciliation with AWS, safe config."""
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import run_monitor
from costgov import config as cc
from costgov import db
from costgov.collector import collect, recon_status
from fakes import TODAY, FakeCE, live_cfg, make_client

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ A1: live mode = real data only
LIVE_PROBE = textwrap.dedent(r"""
    import json, os, sys
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    with open(os.environ["COSTGOV_CONFIG"], "w", encoding="utf-8") as f:
        json.dump({"mode": "live", "aws": {"profile": "nonexistent-test-profile"}}, f)
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=120).run()
    assert not at.exception, [e.value for e in at.exception]
    titles = [t.value for t in at.title]
    badge = [m.value for m in at.sidebar.markdown if "mode-badge" in m.value]
    from costgov import monitor
    rc = monitor.run_report(skip_fetch=True)          # empty live DB: nothing to report, no demo fallback
    print(json.dumps({"titles": titles, "badge": badge, "rc": rc,
                      "demo_imported": "costgov.demo" in sys.modules,
                      "demo_db": os.path.exists(os.path.join(os.environ["COSTGOV_DATA_DIR"], "demo.db")),
                      "metrics": [m.label for m in at.metric]}))
""")


def test_live_empty_db_shows_empty_state_and_never_imports_demo(tmp_path):
    env = {**os.environ, "COSTGOV_DATA_DIR": str(tmp_path / "data"), "COSTGOV_LOG_DIR": str(tmp_path / "logs"),
           "COSTGOV_CONFIG": str(tmp_path / "config.json"), "AWS_CONFIG_FILE": os.devnull,
           "AWS_SHARED_CREDENTIALS_FILE": os.devnull}
    code = f"ROOT = {str(ROOT)!r}\n" + LIVE_PROBE
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-3000:]
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert "No data yet: run backfill" in r["titles"]
    assert any("LIVE" in b and "mode-badge live" in b for b in r["badge"])
    assert r["demo_imported"] is False and r["demo_db"] is False     # demo.py never imported, demo.db never made
    assert r["metrics"] == []                                        # no KPI numbers at all
    assert r["rc"] == 1


def test_config_example_has_no_placeholder_budgets():
    ex = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    b = ex["budgets"]
    assert b["organization_monthly"] == 0 and b["environment_monthly"] == {} and b["account_monthly"] == {}
    assert cc.DEFAULT_CONFIG["budgets"]["organization_monthly"] == 0
    assert cc.DEFAULT_CONFIG["budgets"]["environment_monthly"] == {}


# ------------------------------------------------------------------ A2: no duplicate counting
KEYS = {
    "cost_service_daily": ["usage_date", "account_id", "service", "metric"],
    "cost_region_daily": ["usage_date", "region", "service", "metric"],
    "cost_resource_daily": ["usage_date", "account_id", "service", "resource_id", "metric"],
    "cost_tag_daily": ["usage_date", "tag_key", "tag_value", "account_id", "metric"],
    "cost_category_daily": ["usage_date", "category", "value", "account_id", "metric"],
}


def test_unique_keys_include_metric(tmp_path):
    conn = db.connect(tmp_path / "k.db")
    for table, key in KEYS.items():
        assert db.primary_key(conn, table) == key, table


def test_old_primary_key_is_rebuilt_without_losing_rows(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.executescript("""
        CREATE TABLE cost_service_daily(usage_date TEXT NOT NULL, account_id TEXT NOT NULL, service TEXT NOT NULL,
            cost REAL NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(usage_date, account_id, service));
        CREATE TABLE cost_resource_daily(usage_date TEXT NOT NULL, account_id TEXT NOT NULL, service TEXT NOT NULL,
            resource_id TEXT NOT NULL, cost REAL NOT NULL, fetched_at TEXT NOT NULL,
            PRIMARY KEY(usage_date, account_id, service, resource_id));
        CREATE INDEX ix_res_date ON cost_resource_daily(usage_date);
        INSERT INTO cost_service_daily VALUES('2026-12-01','1','EC2',10.5,'x'),('2026-12-02','1','EC2',11.0,'x');
        INSERT INTO cost_resource_daily VALUES('2026-12-01','1','EC2','i-1',4.0,'x');
    """)
    raw.commit()
    raw.close()
    conn = db.connect(path)
    assert db.primary_key(conn, "cost_service_daily") == KEYS["cost_service_daily"]
    assert db.primary_key(conn, "cost_resource_daily") == KEYS["cost_resource_daily"]
    assert conn.execute("SELECT SUM(cost), MIN(metric), MIN(currency) FROM cost_service_daily").fetchone()[:] == \
        (21.5, "UnblendedCost", "USD")
    assert conn.execute("SELECT COUNT(*) FROM cost_resource_daily").fetchone()[0] == 1
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='ix_res_date'").fetchone()   # index re-created
    assert db.connect(path).execute("SELECT COUNT(*) FROM cost_service_daily").fetchone()[0] == 2  # idempotent


def _totals(conn):
    return {t: conn.execute(f"SELECT COUNT(*), ROUND(SUM(cost), 6) FROM {t}").fetchone()[:] for t in KEYS}


def test_fetching_twice_gives_identical_totals(tmp_path):
    conn = db.connect(tmp_path / "twice.db")
    cfg = live_cfg()
    cfg["governance"]["tag_keys"] = ["team"]
    fake = dict(tags={"team": [("111111111101", "web", 50.0), ("111111111101", "", 10.0)]},
                categories={"BU": [("111111111101", "Retail", 30.0)]})
    collect(cfg, conn, client=make_client(FakeCE(**fake)), today=TODAY)
    first = _totals(conn)
    collect(cfg, conn, client=make_client(FakeCE(**fake)), today=TODAY)
    collect(cfg, conn, client=make_client(FakeCE(**fake)), today=TODAY, force_backfill=True)
    assert _totals(conn) == first
    assert all(n > 0 for n, _ in first.values())
    dupes = conn.execute("SELECT COUNT(*) FROM (SELECT usage_date, account_id, service, COUNT(*) c "
                         "FROM cost_service_daily GROUP BY 1, 2, 3 HAVING c > 1)").fetchone()[0]
    assert dupes == 0
    assert conn.execute("SELECT COUNT(*) FROM cost_resource_daily WHERE resource_id='(no resource ID)'").fetchone()[0] > 0


# ------------------------------------------------------------------ A3: reconciliation
def test_recon_status_thresholds():
    assert recon_status(1000.0, 1000.0)[2] == "match"
    assert recon_status(1000.0, 1000.009)[2] == "match"         # < $0.01 and < 0.5 %
    assert recon_status(1000.0, 1000.02)[2] == "mismatch"       # > $0.01
    assert recon_status(1.0, 1.009)[2] == "mismatch"            # 0.9 % > 0.5 %
    assert recon_status(0.1, 0.104)[2] == "match"               # below half a cent: float noise, not a mismatch
    diff, pct, _ = recon_status(200.0, 201.0)
    assert diff == pytest.approx(1.0) and pct == pytest.approx(0.5)


def test_reconciliation_pass(tmp_path):
    conn = db.connect(tmp_path / "rp.db")
    fake = FakeCE()
    s = collect(live_cfg(), conn, client=make_client(fake), today=TODAY)
    r = s["reconciliation"]
    assert r["status"] == "match" and r["mismatched_days"] == [] and r["days"] == 10
    assert r["aws_total"] == pytest.approx(r["app_total"]) == pytest.approx(165.75 * 10)
    assert r["record_type_filter"] == "RECORD_TYPE not in (Credit, Refund)"
    assert not any("Reconciliation" in w for w in s["warnings"])
    plain = [kw for name, kw in fake.calls if name == "get_cost_and_usage" and kw and not kw.get("GroupBy")
             and not kw.get("NextPageToken")]
    assert len(plain) == 1                                                      # ONE extra query per window
    assert plain[0]["Metrics"] == ["UnblendedCost"]
    assert plain[0]["Filter"] == {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}
    rows = db.load_reconciliation(conn, "UnblendedCost")
    assert len(rows) == 10 and set(rows["status"]) == {"match"}
    assert rows.set_index("usage_date").loc[TODAY.isoformat(), "partial"] == 1   # today's UTC day is partial
    assert db.get_meta_json(conn, "reconciliation_last")["status"] == "match"


def test_reconciliation_fail_warns(tmp_path):
    conn = db.connect(tmp_path / "rf.db")
    s = collect(live_cfg(include_credits_refunds=True), conn, client=make_client(FakeCE(total_offset=2.5)), today=TODAY)
    r = s["reconciliation"]
    assert r["status"] == "mismatch" and len(r["mismatched_days"]) == 10
    assert r["max_abs_diff"] == pytest.approx(2.5)
    assert r["record_type_filter"].startswith("none")
    assert any(w.startswith("Reconciliation: stored totals differ") for w in s["warnings"])
    assert set(db.load_reconciliation(conn)["status"]) == {"mismatch"}


def test_reconciliation_denied_is_a_warning_not_a_failure(tmp_path):
    class Denied(FakeCE):
        def get_cost_and_usage(self, **kw):
            if not kw.get("GroupBy"):
                from fakes import client_error
                raise client_error("AccessDeniedException", "no")
            return super().get_cost_and_usage(**kw)
    s = collect(live_cfg(), db.connect(tmp_path / "rd.db"), client=make_client(Denied()), today=TODAY)
    assert s["ok"] and s["reconciliation"] is None
    assert any(w.startswith("Reconciliation skipped") for w in s["warnings"])


# ------------------------------------------------------------------ A4: safe config
def test_load_config_tolerates_bom(tmp_path):
    p = tmp_path / "bom.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"mode": "live", "aws": {"metric": "AmortizedCost"}}).encode())
    c = cc.load_config(p)
    assert c["mode"] == "live" and c["aws"]["metric"] == "AmortizedCost"


def test_set_mode_cli_edits_only_mode_without_bom(tmp_path, monkeypatch, capsys):
    p = tmp_path / "config.json"
    original = {"mode": "demo", "aws": {"profile": "costgov"}, "email": {"password": ""}, "custom": "ü"}
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps(original, ensure_ascii=False).encode("utf-8"))   # BOM, like PS 5.1
    monkeypatch.setattr(cc, "CONFIG_PATH", p)
    assert run_monitor.main(["set-mode", "live"]) == 0
    raw = p.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert json.loads(raw.decode("utf-8")) == {**original, "mode": "live"}          # nothing else added or lost
    assert "Mode set to LIVE" in capsys.readouterr().out
    assert run_monitor.main(["set-mode", "demo"]) == 0
    assert json.loads(p.read_text(encoding="utf-8"))["mode"] == "demo"
    assert run_monitor.main(["set-mode", "production"]) == 2
    assert run_monitor.main(["set-mode"]) == 2
    assert json.loads(p.read_text(encoding="utf-8"))["mode"] == "demo"


def test_set_mode_refuses_to_write_an_invalid_config(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"mode": "demo", "aws": {"metric": "Wrong"}}), encoding="utf-8")
    monkeypatch.setattr(cc, "CONFIG_PATH", p)
    assert run_monitor.main(["set-mode", "live"]) == 2
    assert json.loads(p.read_text(encoding="utf-8"))["mode"] == "demo"


def test_no_awscli_in_requirements_or_instructions():
    for f in ("requirements.txt", "requirements-dev.txt"):
        assert "awscli" not in (ROOT / f).read_text(encoding="utf-8").lower()
    for f in [ROOT / "README.md", *ROOT.glob("*.bat"), *(ROOT / "scripts").glob("*")]:
        text = f.read_text(encoding="utf-8", errors="ignore").lower()
        assert "pip install awscli" not in text and "venv\\scripts\\aws" not in text, f.name
