"""FastAPI read-only API: every endpoint, filters, empty data, no secrets, fetch guard, SPA fallback."""
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from costgov import api, db
from costgov import config as cc
from costgov.collector import collect
from fakes import TODAY, FakeCE, live_cfg, make_client

ROOT = Path(__file__).resolve().parent.parent
GET_ENDPOINTS = ["meta", "overview", "accounts", "services", "regions", "resources", "governance/tags",
                 "governance/categories", "governance/budgets", "alerts", "health", "settings"]
SECRET_PW, SECRET_USER = "S3cr3t-Smtp-Pw!", "smtp-login@example.invalid"


def _reset_state():
    api.STATE.cache.clear()
    api.STATE.demo_ready.clear()
    api.STATE.fetch = {"running": False, "progress": [], "result": None, "error": None, "started_at": None,
                       "finished_at": None}


def _setup(monkeypatch, tmp_path, cfg: dict) -> TestClient:
    monkeypatch.setattr(cc, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(cc, "DATA_DIR", tmp_path / "data")
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    _reset_state()
    return TestClient(api.create_app())


@pytest.fixture()
def demo_client(monkeypatch, tmp_path):
    return _setup(monkeypatch, tmp_path, {"mode": "demo", "email": {"password": SECRET_PW, "username": SECRET_USER}})


@pytest.fixture()
def live_client(monkeypatch, tmp_path):
    return _setup(monkeypatch, tmp_path, {"mode": "live", "aws": {"profile": "costgov"},
                                          "email": {"password": SECRET_PW, "username": SECRET_USER}})


# ------------------------------------------------------------------ demo: every endpoint
@pytest.mark.parametrize("ep", GET_ENDPOINTS)
def test_every_endpoint_ok_in_demo(demo_client, ep):
    r = demo_client.get(f"/api/{ep}")
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), dict)


def test_meta_and_overview(demo_client):
    m = demo_client.get("/api/meta").json()
    assert m["mode"] == "demo" and m["is_demo"] and m["has_data"] and m["currency"] == "USD"
    assert m["metric"] == "UnblendedCost" and len(m["accounts"]) == 8 and "24 hours" in m["refresh_note"]
    o = demo_client.get("/api/overview").json()
    k = o["kpis"]
    assert k["mtd"] > 0 and k["forecast"] > 0 and k["open_alerts"] > 0 and k["budget_used_pct"] > 0
    assert len(o["trend"]) == 30 and o["trend"][-1]["partial"] is True          # today's UTC day is partial
    assert not any(t["partial"] for t in o["trend"][:-1])
    assert any(t["anomaly"] for t in o["trend"])                                 # demo injects an org anomaly
    assert len(o["top_services"]) == 10 and {e["environment"] for e in o["by_environment"]} == {"Production", "Non-Production"}
    assert o["recent_alerts"]


def test_filters_change_results(demo_client):
    all_ = demo_client.get("/api/overview").json()["kpis"]["range_total"]
    prod = demo_client.get("/api/overview?environment=Production").json()["kpis"]["range_total"]
    nonp = demo_client.get("/api/overview?environment=Non-Production").json()["kpis"]["range_total"]
    assert prod + nonp == pytest.approx(all_) and 0 < prod < all_
    one = demo_client.get("/api/accounts?account=111111111101").json()["rows"]
    assert [r["account_id"] for r in one] == ["111111111101"] and len(one[0]["sparkline"]) == 30
    two = demo_client.get("/api/accounts?account=111111111101,111111111102").json()["rows"]
    assert len(two) == 2
    frm, to = (TODAY - pd.Timedelta(days=6)), TODAY
    w = demo_client.get(f"/api/services?from={frm:%Y-%m-%d}&to={to:%Y-%m-%d}").json()
    # the demo is generated relative to the real UTC date; only check the window arithmetic
    assert w["window"]["days"] == 7 and len(w["stacked"]["rows"]) == 7
    assert len(w["stacked"]["keys"]) <= 8                                        # ≤ 8 series incl. "Other"


def test_bad_filters_are_400(demo_client):
    assert demo_client.get("/api/overview?environment=Staging").status_code == 400
    assert demo_client.get("/api/overview?from=2026-13-01").status_code == 400
    r = demo_client.get("/api/overview?from=2026-12-10&to=2026-12-01")
    assert r.status_code == 400 and "before" in r.json()["error"]
    assert demo_client.get("/api/accounts/000000000000").status_code == 404
    assert demo_client.get("/api/nope").status_code == 404


def test_account_detail(demo_client):
    d = demo_client.get("/api/accounts/111111111101").json()
    assert d["name"] == "acme-prod-core" and d["environment"] == "Production" and d["services"] and d["trend"]


def test_resources_limited_to_14_days_and_reconcile(demo_client):
    r = demo_client.get("/api/resources?from=2020-01-01").json()
    assert r["clamped"] is True
    days = (pd.Timestamp(r["window"]["to"]) - pd.Timestamp(r["window"]["from"])).days + 1
    assert days <= 14
    assert any(x["no_resource_id"] for x in r["rows"])                           # "(no resource ID)" row included
    for s in r["service_reconciliation"]:
        assert abs(s["difference"]) < 1.0                                        # slices reconcile to the service total
    assert "do not add them together" in r["slices_note"]


def test_governance_endpoints(demo_client):
    t = demo_client.get("/api/governance/tags").json()
    assert {c["tag_key"] for c in t["coverage"]} >= {"env", "team"} and t["untagged"]
    c = demo_client.get("/api/governance/categories").json()
    assert c["categories"] == ["Business Unit"] and any(x["value"] == "(uncategorized)" for x in c["split"])
    b = demo_client.get("/api/governance/budgets").json()
    assert b["rows"] and {r["level"] for r in b["rows"]} <= {"ok", "warning", "critical"}
    assert all(r["source"] == "AWS Budgets" for r in b["rows"])


def test_health_and_alerts(demo_client):
    h = demo_client.get("/api/health").json()
    assert h["metric"] == "UnblendedCost" and h["resource_history"]["days_stored"] > 0
    assert h["reconciliation"]["available"] is False and "Demo mode" in h["reconciliation"]["note"]
    assert len(h["reconciliation"]["console_steps"]) >= 4
    a = demo_client.get("/api/alerts").json()
    assert a["current"] and a["history"]


def test_export_xlsx(demo_client):
    r = demo_client.get("/api/export.xlsx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert "DEMO" in r.headers["content-disposition"]


# ------------------------------------------------------------------ live: empty DB, then real (fake-AWS) data
def test_live_empty_db(live_client):
    m = live_client.get("/api/meta").json()
    assert m["mode"] == "live" and m["has_data"] is False and m["accounts"] == []
    for ep in GET_ENDPOINTS:
        r = live_client.get(f"/api/{ep}")
        assert r.status_code == 200, (ep, r.text)
    o = live_client.get("/api/overview").json()
    assert o["kpis"]["mtd"] is None and o["top_services"] == [] and all(t["cost"] == 0 for t in o["trend"])
    assert live_client.get("/api/governance/budgets").json()["rows"] == []        # no invented budgets
    assert live_client.get("/api/export.xlsx").status_code == 404
    assert not (cc.DATA_DIR / "demo.db").exists()


def test_live_with_data_has_reconciliation(live_client):
    conn = db.connect(cc.DATA_DIR / "costgov.db")
    collect(live_cfg(), conn, client=make_client(FakeCE()), today=TODAY)
    conn.close()
    api.STATE.cache.clear()
    h = live_client.get("/api/health").json()
    rec = h["reconciliation"]
    assert rec["available"] and rec["summary"]["status"] == "match" and rec["days"]
    assert rec["filters"]["record_type"] == "RECORD_TYPE not in (Credit, Refund)"
    m = live_client.get(f"/api/meta?to={TODAY:%Y-%m-%d}").json()
    assert m["has_data"] and {a["account_id"] for a in m["accounts"]} == {"111111111101", "222222222202"}


def test_api_live_never_imports_demo(tmp_path):
    code = textwrap.dedent(f"""
        import json, os, sys
        sys.path.insert(0, {str(ROOT)!r})
        with open(os.environ["COSTGOV_CONFIG"], "w") as f:
            json.dump({{"mode": "live"}}, f)
        from fastapi.testclient import TestClient
        from costgov.api import app
        c = TestClient(app)
        codes = [c.get("/api/" + e).status_code for e in {GET_ENDPOINTS!r}]
        print(json.dumps({{"codes": codes, "demo": "costgov.demo" in sys.modules}}))
    """)
    env = {**os.environ, "COSTGOV_DATA_DIR": str(tmp_path / "d"), "COSTGOV_CONFIG": str(tmp_path / "c.json"),
           "COSTGOV_LOG_DIR": str(tmp_path / "l")}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert set(r["codes"]) == {200} and r["demo"] is False


# ------------------------------------------------------------------ secrets
def test_no_secrets_in_any_response(demo_client, monkeypatch):
    monkeypatch.setenv("COSTGOV_SMTP_PASSWORD", "env-secret-value")
    bodies = [demo_client.get(f"/api/{ep}").text for ep in GET_ENDPOINTS]
    bodies.append(demo_client.get("/api/fetch/status").text)
    for body in bodies:
        for s in (SECRET_PW, SECRET_USER, "env-secret-value", "aws_secret_access_key", "SecretAccessKey"):
            assert s not in body
    st = demo_client.get("/api/settings").json()["config"]
    assert "password" not in st["email"] and "username" not in st["email"] and st["email"]["password_set"] is True
    assert isinstance(st["email"]["recipients_6h"], int)


# ------------------------------------------------------------------ fetch: the only AWS path
def test_fetch_requires_header_and_live_mode(demo_client):
    assert demo_client.post("/api/fetch").status_code == 403
    r = demo_client.post("/api/fetch", headers={"X-Costgov-Request": "1"})
    assert r.status_code == 400 and "Demo mode" in r.json()["error"]


def test_fetch_runs_once_at_a_time(live_client, monkeypatch):
    import costgov.collector as col
    calls = []

    def fake_collect(cfg, conn, progress=None, run_kind="collect", **kw):
        calls.append(run_kind)
        progress("step 1")
        time.sleep(0.3)
        return {"ok": True, "api_calls": 3, "service_rows": 1, "resource_rows": 0, "data_changed": True,
                "warnings": [], "reconciliation": {"status": "match"}, "window": ("a", "b"), "metric": "UnblendedCost",
                "currency": "USD"}
    monkeypatch.setattr(col, "collect", fake_collect)
    h = {"X-Costgov-Request": "1"}
    assert live_client.post("/api/fetch", headers=h).status_code == 202
    assert live_client.post("/api/fetch", headers=h).status_code == 409           # one fetch at a time
    for _ in range(50):
        s = live_client.get("/api/fetch/status").json()
        if not s["running"]:
            break
        time.sleep(0.05)
    assert s["running"] is False and s["result"]["ok"] and s["error"] is None and "step 1" in s["progress"]
    assert calls == ["manual"]


def test_fetch_reports_aws_errors(live_client, monkeypatch):
    import costgov.collector as col
    from costgov.aws_client import AwsAuthError

    def boom(*a, **k):
        raise AwsAuthError("AWS profile 'costgov' was not found.")
    monkeypatch.setattr(col, "collect", boom)
    assert live_client.post("/api/fetch", headers={"X-Costgov-Request": "1"}).status_code == 202
    for _ in range(50):
        s = live_client.get("/api/fetch/status").json()
        if not s["running"]:
            break
        time.sleep(0.05)
    assert "was not found" in s["error"]


# ------------------------------------------------------------------ hosting
def test_spa_fallback_and_host_check(demo_client, monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>spa-index</html>", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    monkeypatch.setattr(api, "WEB_DIST", dist)
    assert "spa-index" in demo_client.get("/accounts/111111111101").text           # client-side route
    assert demo_client.get("/favicon.svg").text == "<svg/>"
    assert "spa-index" in demo_client.get("/../../config.json").text               # no path traversal
    assert demo_client.get("/api/unknown").json()["error"].startswith("Unknown API endpoint")
    assert demo_client.get("/api/meta", headers={"host": "evil.example.com"}).status_code == 400
    monkeypatch.setattr(api, "WEB_DIST", tmp_path / "missing")
    r = demo_client.get("/")
    assert r.status_code == 503 and "not built" in r.text


def test_server_binds_localhost_only():
    assert api.HOST == "127.0.0.1" and api.PORT == 8501
