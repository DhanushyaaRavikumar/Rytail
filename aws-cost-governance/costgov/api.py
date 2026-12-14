"""Read-only JSON API over the stored cost data + the built React dashboard (web/dist).

    python -m costgov.api            # http://localhost:8501, bound to 127.0.0.1 only

* Every GET endpoint reads SQLite / analytics only. ONLY `POST /api/fetch` may call AWS (it reuses
  collector.collect, one fetch at a time) and only in live mode.
* Live mode reads data/costgov.db only and never imports costgov.demo; demo mode reads data/demo.db.
* No endpoint returns credentials, the AWS profile's keys or the SMTP password / username.
"""
from __future__ import annotations

import json
import math
import os
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import analytics as an
from . import config as cfgmod
from . import db
from .classify import UNCATEGORIZED, UNTAGGED
from .config import ENV_NONPROD, ENV_PROD, NO_RESOURCE_ID, db_path, load_config, validate_config
from .monitor import effective_config

WEB_DIST = cfgmod.APP_DIR / "web" / "dist"
HOST, PORT = "127.0.0.1", 8501
RESOURCE_WINDOW_DAYS = 14
REFRESH_NOTE = ("AWS refreshes Cost Explorer data about every 24 hours (sometimes later). Fetching more often does "
                "not produce newer numbers. Today's UTC day is always partial.")
SLICES_NOTE = ("Slices of the same total – do not add them together. Tag, region, resource and Cost Category views "
               "each split the same service cost a different way.")
CONSOLE_STEPS = [
    "Open AWS Billing and Cost Management → Cost Explorer in the management account.",
    "Set the same date range (UTC days) shown here, granularity Daily.",
    "Report parameters → Advanced options → Show costs as: the same metric shown here.",
    "Filters → Charge type → exclude Credit and Refund (unless credits/refunds are included in config).",
    "Compare the daily totals; small differences on the last 1–2 days are AWS restatements – fetch again later.",
]
EMPTY_HINTS = {
    "tags": "No tag data yet. Activate your tag keys in AWS Billing → Cost allocation tags (management account), "
            "add them to governance.tag_keys in config.json, then fetch. Activation takes up to 24 hours.",
    "categories": "No Cost Categories are defined yet. Create one in AWS Billing → Cost Categories (optional), e.g. "
                  "'Business Unit' with rules by account or tag.",
    "budgets": "No AWS cost budgets found. Create them in AWS Billing → Budgets (management account): one organisation "
               "budget and one per linked account (filter: Linked account).",
    "resources": "No resource-level data. Enable it in AWS Billing and Cost Management → Cost Management preferences → "
                 "'Resource-level data at daily granularity' for the services you need (takes up to 48 hours).",
}
SECRET_KEYS = {"password", "username", "aws_access_key_id", "aws_secret_access_key", "aws_session_token"}


# --------------------------------------------------------------------------- helpers
def _jsonable(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.strftime("%Y-%m-%d") if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else round(f, 6)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    if v is pd.NaT:
        return None
    return v


def records(df: pd.DataFrame | None) -> list[dict]:
    if df is None or df.empty:
        return []
    return [{k: _jsonable(v) for k, v in r.items()} for r in df.to_dict("records")]


def _status_level(status: str) -> str:
    return {"Over budget": "critical", "Warning": "warning", "Forecast over budget": "warning"}.get(status, "ok")


class _State:
    lock = threading.Lock()                 # one fetch at a time
    fetch: dict = {"running": False, "progress": [], "result": None, "error": None, "started_at": None,
                   "finished_at": None}
    cache: dict = {}
    demo_ready: set = set()


STATE = _State()


def load_cfg() -> dict:
    raw = load_config()
    problems = validate_config(raw)
    if problems:
        raise HTTPException(500, detail="Invalid config.json: " + " ".join(problems))
    return raw


def open_conn(raw: dict):
    path = db_path(raw)
    conn = db.connect(path)
    if raw["mode"] == "demo" and str(path) not in STATE.demo_ready:
        from . import demo        # lazily: live mode never imports costgov.demo
        demo.ensure_demo(conn)
        if conn.execute("SELECT 1 FROM alerts LIMIT 1").fetchone() is None:
            # demo.db only: record the synthetic anomalies as alerts so the Alerts page can be explored
            from .monitor import store_alerts
            from .reports import build_report
            cfg = effective_config(raw)
            rep = build_report(db.load_frames(conn, cfg), cfg)
            store_alerts(conn, rep["anomalies"], rep["budgets"], cfg, governance=rep.get("governance"))
        STATE.demo_ready.add(str(path))
    return conn


def _mtime(path: Path) -> float:
    return max((os.path.getmtime(p) for p in (str(path), f"{path}-wal") if os.path.exists(p)), default=0.0)


def frames_for(raw: dict, conn) -> dict:
    cfg = effective_config(raw)
    path = db_path(raw)
    key = (str(path), _mtime(path), json.dumps({"c": cfg["classification"], "g": cfg["governance"]}, sort_keys=True))
    hit = STATE.cache.get("frames")
    if hit and hit[0] == key:
        return hit[1]
    fr = db.load_frames(conn, cfg)
    STATE.cache["frames"] = (key, fr)
    return fr


class Ctx:
    """Request context: config, frames and the filter window (from, to, account, environment)."""

    def __init__(self, frm: str | None, to: str | None, account: str | None, environment: str | None):
        self.raw = load_cfg()
        self.cfg = effective_config(self.raw)
        self.conn = open_conn(self.raw)
        self.frames = frames_for(self.raw, self.conn)
        self.today = an.today_utc()
        svc = self.frames["svc"]
        self.has_data = not svc.empty
        self.accounts = [a.strip() for a in (account or "").split(",") if a.strip()]
        if environment and environment not in (ENV_PROD, ENV_NONPROD):
            raise HTTPException(400, detail="environment must be 'Production' or 'Non-Production'.")
        self.environment = environment or None
        max_d = svc["date"].max() if self.has_data else self.today
        min_d = svc["date"].min() if self.has_data else self.today
        try:
            self.end = pd.Timestamp(to) if to else max_d
            self.start = pd.Timestamp(frm) if frm else max(min_d, self.end - pd.Timedelta(days=29))
        except ValueError as exc:
            raise HTTPException(400, detail=f"Invalid date: {exc}. Use YYYY-MM-DD.") from exc
        if self.start > self.end:
            raise HTTPException(400, detail="'from' must be on or before 'to'.")
        self.days = (self.end - self.start).days + 1
        self.prev_start, self.prev_end = self.start - pd.Timedelta(days=self.days), self.start - pd.Timedelta(days=1)

    def close(self):
        self.conn.close()

    def scope(self, df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty or "account_id" not in df:
            return df
        if self.environment:
            df = df[df["environment"] == self.environment]
        if self.accounts:
            df = df[df["account_id"].isin(self.accounts)]
        return df

    def window(self, df: pd.DataFrame, start=None, end=None) -> pd.DataFrame:
        if df is None or df.empty:
            return df
        s, e = (start if start is not None else self.start), (end if end is not None else self.end)
        return df[(df["date"] >= s) & (df["date"] <= e)]

    def meta_window(self) -> dict:
        return {"from": _jsonable(self.start), "to": _jsonable(self.end), "days": self.days,
                "account": self.accounts, "environment": self.environment,
                "today_utc": _jsonable(self.today), "includes_partial_today": bool(self.end >= self.today)}


def ctx_dep(frm, to, account, environment) -> Ctx:
    return Ctx(frm, to, account, environment)


def _change_pct(cur: float, prev: float) -> float | None:
    return None if not prev else (cur - prev) / prev * 100


def _series(df: pd.DataFrame, start, end) -> list[float]:
    idx = pd.date_range(start, end, freq="D")
    if df is None or df.empty:
        return [0.0] * len(idx)
    s = df.groupby("date")["cost"].sum().reindex(idx, fill_value=0.0)
    return [round(float(x), 2) for x in s]


def _daily(df: pd.DataFrame, start, end, today) -> list[dict]:
    idx = pd.date_range(start, end, freq="D")
    s = (df.groupby("date")["cost"].sum() if df is not None and not df.empty else pd.Series(dtype=float))
    s = s.reindex(idx, fill_value=0.0)
    return [{"date": d.strftime("%Y-%m-%d"), "cost": round(float(v), 4), "partial": bool(d >= today)} for d, v in s.items()]


def _stacked(df: pd.DataFrame, col: str, start, end, today, top: int = 7) -> dict:
    """Daily series for the top `top` values of `col`; the rest grouped as 'Other' (≤ 8 series)."""
    idx = pd.date_range(start, end, freq="D")
    if df is None or df.empty:
        return {"keys": [], "rows": [{"date": d.strftime("%Y-%m-%d"), "partial": bool(d >= today)} for d in idx]}
    order = df.groupby(col)["cost"].sum().sort_values(ascending=False)
    keep = list(order.index[:top])
    d = df.assign(_k=np.where(df[col].isin(keep), df[col], "Other"))
    p = d.groupby(["date", "_k"])["cost"].sum().unstack("_k", fill_value=0.0).reindex(idx, fill_value=0.0)
    keys = keep + (["Other"] if "Other" in p.columns else [])
    rows = []
    for day, r in p.iterrows():
        row = {"date": day.strftime("%Y-%m-%d"), "partial": bool(day >= today)}
        row.update({k: round(float(r.get(k, 0.0)), 4) for k in keys})
        rows.append(row)
    return {"keys": keys, "rows": rows}


def _org_anomaly_days(svc: pd.DataFrame, cfg: dict, start, end, today) -> dict[str, str]:
    """Organisation-level anomaly days in the window (same rule as the alerts), {date: severity}."""
    if svc.empty:
        return {}
    t = cfg["thresholds"]
    p = an.daily_total(svc).to_frame("total")
    out = {}
    for day in pd.date_range(start, min(end, today - pd.Timedelta(days=1)), freq="D"):
        r = an._scan(p, day, int(t["baseline_days"]), int(t["min_history_days"]), float(t["org_daily_pct_increase"]),
                     float(t["org_daily_min_abs_usd"]), None, float(t["critical_multiplier"]))
        if not r.empty:
            out[day.strftime("%Y-%m-%d")] = r.iloc[0]["severity"]
    return out


def _alerts_df(conn, limit: int = 500) -> pd.DataFrame:
    return pd.read_sql("SELECT id, created_at, severity, kind, scope, message, emailed FROM alerts "
                       "ORDER BY id DESC LIMIT ?", conn, params=(limit,))


def _open_alerts(conn, today) -> int:
    since = (today - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    return int(conn.execute("SELECT COUNT(*) FROM alerts WHERE created_at >= ?", (since,)).fetchone()[0])


def safe_settings(raw: dict) -> dict:
    """Non-secret configuration only (the SMTP password / username and any key material are removed)."""
    def strip(d):
        if isinstance(d, dict):
            return {k: strip(v) for k, v in d.items() if k.lower() not in SECRET_KEYS}
        return d
    out = strip(json.loads(json.dumps(raw)))
    e = raw.get("email", {})
    out.setdefault("email", {})
    out["email"]["password_set"] = bool(e.get("password") or os.environ.get("COSTGOV_SMTP_PASSWORD"))
    out["email"]["recipients_6h"] = len(e.get("recipients_6h") or [])
    out["email"]["recipients_12h"] = len(e.get("recipients_12h") or [])
    return out


# --------------------------------------------------------------------------- app
def create_app() -> FastAPI:
    app = FastAPI(title="AWS Cost Governance API", version="2.0", docs_url="/api/docs", openapi_url="/api/openapi.json",
                  redoc_url=None)
    # DNS-rebinding protection: only answer requests addressed to this machine
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    def with_ctx(fn):
        def run(frm, to, account, environment):
            c = ctx_dep(frm, to, account, environment)
            try:
                return fn(c)
            finally:
                c.close()
        return run

    F = dict(frm=Query(None, alias="from"), to=Query(None), account=Query(None), environment=Query(None))

    @app.get("/api/meta")
    def meta(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
             environment: str | None = F["environment"]):
        def go(c: Ctx):
            fr = c.frames
            m = fr["meta"]
            fresh = db.data_freshness(c.conn)
            svc = fr["svc"]
            accts = fr["accounts"]
            return {
                "mode": c.raw["mode"], "is_demo": c.raw["mode"] == "demo", "has_data": c.has_data,
                "metric": m.get("metric") or c.raw["aws"]["metric"], "configured_metric": c.raw["aws"]["metric"],
                "currency": m.get("currency") or "USD", "currencies": m.get("currencies", []),
                "metric_mismatch": bool(m.get("metric") and m["metric"] != c.raw["aws"]["metric"]),
                "today_utc": _jsonable(c.today), "latest_usage_date": fresh["latest_usage_date"],
                "latest_is_partial": fresh["latest_usage_date"] == c.today.strftime("%Y-%m-%d"),
                "last_fetch": fresh["last_fetch"], "last_collect_ok": fresh["last_collect_ok"],
                "last_data_change": fresh["last_data_change"],
                "min_date": _jsonable(svc["date"].min()) if c.has_data else None,
                "max_date": _jsonable(svc["date"].max()) if c.has_data else None,
                "accounts": records(accts.rename(columns={"account": "name"})),
                "environments": [ENV_PROD, ENV_NONPROD], "refresh_note": REFRESH_NOTE,
                "include_credits_refunds": bool(c.raw["aws"].get("include_credits_refunds")),
                "fetch_running": STATE.fetch["running"], "window": c.meta_window(),
            }
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/overview")
    def overview(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                 environment: str | None = F["environment"]):
        def go(c: Ctx):
            svc_all = c.scope(c.frames["svc"])
            svc = c.window(svc_all)
            k = an.kpis(svc_all, c.cfg)
            budgets = an.budget_status(c.frames["svc"], c.cfg, aws_budgets=c.frames["aws_budgets"])
            org = budgets[budgets["scope"] == "Organization"] if not budgets.empty else budgets
            anoms = _org_anomaly_days(svc_all, c.cfg, c.start, c.end, c.today)
            trend = _daily(svc, c.start, c.end, c.today)
            for r in trend:
                r["anomaly"] = anoms.get(r["date"])
            top = an.spend_by(svc, "service").head(10) if not svc.empty else pd.DataFrame(columns=["service", "cost", "share_pct"])
            by_acct = an.spend_by(svc, "account").head(15) if not svc.empty else pd.DataFrame()
            env = an.spend_by(svc, "environment") if not svc.empty else pd.DataFrame()
            prev_total = float(c.window(svc_all, c.prev_start, c.prev_end)["cost"].sum()) if not svc_all.empty else 0.0
            total = float(svc["cost"].sum()) if not svc.empty else 0.0
            return {
                "window": c.meta_window(), "has_data": c.has_data,
                "kpis": {"mtd": k["mtd"] if c.has_data else None, "forecast": k["forecast"], "mom_pct": k["mom_pct"],
                         "last_day": _jsonable(k["last_day"]), "last_day_cost": k["last_day_cost"],
                         "day_change_pct": k["day_change_pct"],
                         "budget_used_pct": None if org.empty else float(org.iloc[0]["utilization_pct"]),
                         "budget_source": None if org.empty else org.iloc[0]["source"],
                         "budget_status": None if org.empty else _status_level(org.iloc[0]["status"]),
                         "open_alerts": _open_alerts(c.conn, c.today), "range_total": total,
                         "range_change_pct": _change_pct(total, prev_total)},
                "trend": trend, "top_services": records(top), "by_account": records(by_acct),
                "by_environment": records(env), "recent_alerts": records(_alerts_df(c.conn, 8)),
            }
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/accounts")
    def accounts(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                 environment: str | None = F["environment"]):
        def go(c: Ctx):
            svc_all = c.scope(c.frames["svc"])
            accts = c.scope(c.frames["accounts"])
            budgets = an.budget_status(c.frames["svc"], c.cfg, aws_budgets=c.frames["aws_budgets"])
            mstart = c.today.replace(day=1)
            rows = []
            for a in (accts.to_dict("records") if accts is not None and not accts.empty else []):
                d = svc_all[svc_all["account_id"] == a["account_id"]]
                cur = float(c.window(d)["cost"].sum())
                prev = float(c.window(d, c.prev_start, c.prev_end)["cost"].sum())
                b = budgets[(budgets["scope"] == "Account") & (budgets["account_id"] == a["account_id"])] \
                    if not budgets.empty else budgets
                rows.append({"account_id": a["account_id"], "name": a["account"], "environment": a["environment"],
                             "rule": a["rule"], "cost": cur, "mtd": float(d[d["date"] >= mstart]["cost"].sum()),
                             "change_pct": _change_pct(cur, prev), "sparkline": _series(c.window(d), c.start, c.end),
                             "budget": None if b.empty else {
                                 "used_pct": float(b.iloc[0]["utilization_pct"]), "status": b.iloc[0]["status"],
                                 "level": _status_level(b.iloc[0]["status"]), "source": b.iloc[0]["source"],
                                 "limit": float(b.iloc[0]["budget"])}})
            rows.sort(key=lambda r: r["cost"], reverse=True)
            return {"window": c.meta_window(), "rows": _jsonable(rows)}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/accounts/{account_id}")
    def account_detail(account_id: str, frm: str | None = F["frm"], to: str | None = F["to"]):
        def go(c: Ctx):
            accts = c.frames["accounts"]
            row = accts[accts["account_id"] == account_id]
            if row.empty:
                raise HTTPException(404, detail=f"Account {account_id} has no stored cost data.")
            svc = c.frames["svc"]
            d = svc[svc["account_id"] == account_id]
            dw = c.window(d)
            res = c.frames["res"]
            r = res[(res["account_id"] == account_id) & (res["date"] >= c.today - pd.Timedelta(days=RESOURCE_WINDOW_DAYS - 1))]
            top_res = (r.groupby(["service", "resource_id"], as_index=False)["cost"].sum()
                       .sort_values("cost", ascending=False).head(20)) if not r.empty else pd.DataFrame()
            budgets = an.budget_status(svc, c.cfg, aws_budgets=c.frames["aws_budgets"])
            b = budgets[budgets["account_id"] == account_id] if not budgets.empty else budgets
            cur = float(dw["cost"].sum())
            prev = float(c.window(d, c.prev_start, c.prev_end)["cost"].sum())
            info = row.iloc[0]
            return {"window": c.meta_window(), "account_id": account_id, "name": info["account"],
                    "environment": info["environment"], "rule": info["rule"], "cost": cur,
                    "change_pct": _change_pct(cur, prev), "trend": _daily(dw, c.start, c.end, c.today),
                    "services": records(an.spend_by(dw, "service") if not dw.empty else None),
                    "stacked": _stacked(dw, "service", c.start, c.end, c.today),
                    "top_resources": records(top_res), "budgets": records(b)}
        return with_ctx(go)(frm, to, None, None)

    @app.get("/api/services")
    def services(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                 environment: str | None = F["environment"]):
        def go(c: Ctx):
            svc_all = c.scope(c.frames["svc"])
            svc = c.window(svc_all)
            prev = c.window(svc_all, c.prev_start, c.prev_end)
            rows = []
            if svc is not None and not svc.empty:
                g = an.spend_by(svc, "service")
                pv = prev.groupby("service")["cost"].sum() if prev is not None and not prev.empty else pd.Series(dtype=float)
                for r in g.to_dict("records"):
                    p = float(pv.get(r["service"], 0.0))
                    rows.append({"service": r["service"], "cost": r["cost"], "share_pct": r["share_pct"],
                                 "previous": p, "change_pct": _change_pct(r["cost"], p),
                                 "sparkline": _series(svc[svc["service"] == r["service"]], c.start, c.end)})
            return {"window": c.meta_window(), "stacked": _stacked(svc, "service", c.start, c.end, c.today),
                    "rows": _jsonable(rows)}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/regions")
    def regions(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                environment: str | None = F["environment"]):
        def go(c: Ctx):
            reg = c.window(c.frames["reg"])
            rows = records(an.spend_by(reg, "region")) if reg is not None and not reg.empty else []
            return {"window": c.meta_window(), "rows": rows,
                    "stacked": _stacked(reg, "region", c.start, c.end, c.today),
                    "filters_applied": False, "slices_note": SLICES_NOTE,
                    "note": "Cost Explorer region data is stored per region and service for all accounts, so the "
                            "account and environment filters do not apply to this view."}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/resources")
    def resources(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                  environment: str | None = F["environment"]):
        def go(c: Ctx):
            # resource-level data exists for the last 14 days only: clamp the window
            floor = c.today - pd.Timedelta(days=RESOURCE_WINDOW_DAYS - 1)
            start, end = max(c.start, floor), c.end
            res = c.scope(c.frames["res"])
            res = c.window(res, start, end) if res is not None else res
            svc = c.window(c.scope(c.frames["svc"]), start, end)
            rows, recon = [], []
            if res is not None and not res.empty:
                g = res.groupby(["account_id", "account", "environment", "service", "resource_id"], as_index=False)["cost"].sum()
                g = g.sort_values("cost", ascending=False)
                g["no_resource_id"] = g["resource_id"] == NO_RESOURCE_ID
                rows = records(g)
                rs = res.groupby("service")["cost"].sum()
                ss = svc.groupby("service")["cost"].sum() if svc is not None and not svc.empty else pd.Series(dtype=float)
                for s_name, r_total in rs.sort_values(ascending=False).items():
                    s_total = float(ss.get(s_name, 0.0))
                    nrid = float(res[(res["service"] == s_name) & (res["resource_id"] == NO_RESOURCE_ID)]["cost"].sum())
                    recon.append({"service": s_name, "service_total": s_total, "resource_total": float(r_total),
                                  "no_resource_id": nrid, "difference": float(r_total) - s_total})
            nrd = db.get_meta_json(c.conn, "no_resource_data", {}) or {}
            return {"window": {**c.meta_window(), "from": _jsonable(start), "to": _jsonable(end)},
                    "limit_note": "AWS Cost Explorer keeps resource-level data for the last 14 days only, and only for "
                                  "services enabled in Cost Management preferences. Older days shown elsewhere come "
                                  "from what this app stored earlier.",
                    "clamped": bool(c.start < floor), "rows": rows, "service_reconciliation": _jsonable(recon),
                    "no_resource_data": nrd.get("services", []), "empty_hint": EMPTY_HINTS["resources"],
                    "slices_note": SLICES_NOTE}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/governance/tags")
    def gov_tags(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                 environment: str | None = F["environment"]):
        def go(c: Ctx):
            tags = c.window(c.scope(c.frames["tags"]))
            cov = an.tag_coverage(tags)
            by_acct = an.tag_coverage(tags, by_account=True)
            gov = c.cfg.get("governance", {})
            return {"window": c.meta_window(), "coverage": records(cov), "coverage_by_account": records(by_acct),
                    "untagged": records(an.top_untagged(tags, 20)), "tag_keys": records(c.frames["tag_keys"]),
                    "tracked_keys": list(dict.fromkeys(list(gov.get("tag_keys", [])) + [gov.get("environment_tag_key", "env")])),
                    "min_coverage_pct": float(gov.get("tag_coverage_min_pct", 80)), "untagged_label": UNTAGGED,
                    "empty_hint": EMPTY_HINTS["tags"], "slices_note": SLICES_NOTE}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/governance/categories")
    def gov_categories(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                       environment: str | None = F["environment"]):
        def go(c: Ctx):
            cats = c.window(c.scope(c.frames["cats"]))
            names = sorted(c.frames["cats"]["category"].unique()) if not c.frames["cats"].empty else []
            return {"window": c.meta_window(), "categories": names, "split": records(an.category_split(cats)),
                    "uncategorized_label": UNCATEGORIZED, "empty_hint": EMPTY_HINTS["categories"],
                    "slices_note": SLICES_NOTE}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/governance/budgets")
    def gov_budgets(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                    environment: str | None = F["environment"]):
        def go(c: Ctx):
            b = an.budget_status(c.frames["svc"], c.cfg, aws_budgets=c.frames["aws_budgets"])
            rows = records(b)
            for r in rows:
                r["level"] = _status_level(r["status"])
            snap = c.frames["aws_budgets"]
            return {"rows": rows, "warnings": an.budget_warnings(b, snap) if c.has_data else [],
                    "warn_pct": c.cfg["budgets"]["warn_pct"], "critical_pct": c.cfg["budgets"]["critical_pct"],
                    "snapshot_date": None if snap is None or snap.empty else snap["snapshot_date"].iloc[0],
                    "empty_hint": EMPTY_HINTS["budgets"],
                    "note": "Budgets always cover all accounts; the account / environment filters do not apply."}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/alerts")
    def alerts(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
               environment: str | None = F["environment"]):
        def go(c: Ctx):
            svc_all = c.scope(c.frames["svc"])
            res_all = c.scope(c.frames["res"])
            current = an.detect_anomalies(svc_all, res_all, c.cfg) if c.has_data else pd.DataFrame()
            if not current.empty:
                current = current.drop(columns=["key"])
            return {"window": c.meta_window(), "history": records(_alerts_df(c.conn)), "current": records(current)}
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/health")
    def health(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
               environment: str | None = F["environment"]):
        def go(c: Ctx):
            fresh = db.data_freshness(c.conn)
            m = c.frames["meta"]
            metric = m.get("metric") or c.raw["aws"]["metric"]
            recon_rows = db.load_reconciliation(c.conn, metric)
            last = db.get_meta_json(c.conn, "reconciliation_last")
            hist = an.resource_history(c.frames["res"])
            runs = pd.read_sql("SELECT id, started_at, finished_at, kind, status, message, api_calls, rows_service, "
                               "rows_resource, data_changed FROM runs ORDER BY id DESC LIMIT 50", c.conn)
            nrd = db.get_meta_json(c.conn, "no_resource_data", {}) or {}
            return {
                "mode": c.raw["mode"], "metric": metric, "currency": m.get("currency") or "USD",
                "currencies": m.get("currencies", []), "last_fetch": fresh["last_fetch"],
                "last_collect_ok": fresh["last_collect_ok"], "last_data_change": fresh["last_data_change"],
                "latest_usage_date": fresh["latest_usage_date"], "today_utc": _jsonable(c.today),
                "refresh_note": REFRESH_NOTE,
                "reconciliation": {
                    "summary": last, "days": records(recon_rows.head(120)),
                    "filters": {"metric": metric, "granularity": "DAILY", "group_by": "none",
                                "record_type": (last or {}).get("record_type_filter") or (
                                    "none (credits and refunds included)" if c.raw["aws"].get("include_credits_refunds")
                                    else "RECORD_TYPE not in (Credit, Refund)")},
                    "tolerance": {"abs": 0.01, "pct": 0.5}, "console_steps": CONSOLE_STEPS,
                    "available": last is not None,
                    "note": None if last is not None else (
                        "Demo mode: reconciliation runs only after a live fetch." if c.raw["mode"] == "demo"
                        else "No reconciliation yet: it runs after every live collect/backfill."),
                },
                "no_resource_data": nrd.get("services", []), "no_resource_data_at": nrd.get("at"),
                "resource_history": {"oldest": _jsonable(hist["oldest"]), "newest": _jsonable(hist["newest"]),
                                     "days_stored": hist["days_stored"], "gaps": _jsonable(hist["gaps"])},
                "runs": records(runs),
            }
        return with_ctx(go)(frm, to, account, environment)

    @app.get("/api/settings")
    def settings():
        return {"config": safe_settings(load_cfg()), "config_path": "config.json",
                "note": "Read-only. Secrets (SMTP password/username, AWS keys) are never returned. Edit config.json or "
                        "use run_monitor.py set-mode live|demo."}

    @app.get("/api/export.xlsx")
    def export_xlsx(frm: str | None = F["frm"], to: str | None = F["to"], account: str | None = F["account"],
                    environment: str | None = F["environment"]):
        def go(c: Ctx):
            if not c.has_data:
                raise HTTPException(404, detail="No data yet: run backfill first.")
            from .reports import build_report, report_to_excel
            content = report_to_excel(build_report(c.frames, c.cfg))
            name = f"aws-cost-report-{datetime.now(timezone.utc):%Y%m%d-%H%M}{'-DEMO' if c.raw['mode'] == 'demo' else ''}.xlsx"
            return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
        return with_ctx(go)(frm, to, account, environment)

    # ------------------------------------------------------------- the ONLY endpoint that calls AWS
    @app.post("/api/fetch", status_code=202)
    def fetch(request: Request):
        # custom header => browsers must pre-flight cross-site requests, which this API never allows (CSRF guard)
        if request.headers.get("x-costgov-request") != "1":
            raise HTTPException(403, detail="Missing X-Costgov-Request header.")
        raw = load_cfg()
        if raw["mode"] != "live":
            raise HTTPException(400, detail="Demo mode: nothing to fetch. Run 'run_monitor.py set-mode live' first.")
        if not STATE.lock.acquire(blocking=False):
            raise HTTPException(409, detail="A fetch is already running.")
        STATE.fetch = {"running": True, "progress": [], "result": None, "error": None,
                       "started_at": db.utcnow_iso(), "finished_at": None}

        def worker():
            from .aws_client import AwsError
            from .collector import collect
            from .config import ConfigError
            conn = db.connect(db_path(raw))
            try:
                s = collect(raw, conn, progress=lambda msg: STATE.fetch["progress"].append(str(msg)), run_kind="manual")
                STATE.fetch["result"] = _jsonable({k: s.get(k) for k in (
                    "ok", "api_calls", "service_rows", "resource_rows", "data_changed", "warnings", "reconciliation",
                    "window", "metric", "currency")})
            except (AwsError, ConfigError) as exc:
                STATE.fetch["error"] = str(exc)
            except Exception as exc:  # noqa: BLE001 - reported to the UI, never swallowed silently
                STATE.fetch["error"] = f"Unexpected error: {exc!r}"
            finally:
                conn.close()
                STATE.fetch["running"] = False
                STATE.fetch["finished_at"] = db.utcnow_iso()
                STATE.cache.clear()
                STATE.lock.release()

        threading.Thread(target=worker, daemon=True, name="costgov-fetch").start()
        return {"started": True, "status_url": "/api/fetch/status"}

    @app.get("/api/fetch/status")
    def fetch_status():
        f = STATE.fetch
        return {**f, "progress": f["progress"][-50:], "steps_done": len(f["progress"])}

    @app.exception_handler(HTTPException)
    async def http_error(_request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST"])
    def api_404(rest: str):
        raise HTTPException(404, detail=f"Unknown API endpoint /api/{rest}")

    # ------------------------------------------------------------- SPA (web/dist)
    if (WEB_DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        target = (WEB_DIST / path).resolve()
        if path and target.is_file() and WEB_DIST.resolve() in target.parents:
            return FileResponse(target)
        index = WEB_DIST / "index.html"
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return HTMLResponse("<h1>Dashboard not built</h1><p>Run <code>run_dashboard.bat</code> (it builds web/ with "
                            "npm) or <code>cd web; npm ci; npm run build</code>. The JSON API is at /api/meta.</p>",
                            status_code=503)

    return app


app = create_app()


def main():
    import uvicorn
    port = int(os.environ.get("COSTGOV_PORT", PORT))      # host is always 127.0.0.1
    print(f"AWS Cost Governance dashboard: http://localhost:{port}  (bound to {HOST} only; Ctrl+C to stop)")
    uvicorn.run(app, host=HOST, port=port, log_level="warning")


if __name__ == "__main__":
    main()
