"""KPIs, period comparisons, anomaly detection, budgets and recommendations.

Everything is computed from stored data only - nothing is estimated beyond clearly
labelled run-rate forecasts.
"""
from __future__ import annotations

import calendar
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .classify import UNCATEGORIZED, UNTAGGED
from .config import ENV_NONPROD, ENV_PROD, ENVIRONMENTS, NO_RESOURCE_ID


def today_utc() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(timezone.utc).date())


def latest_complete_date(svc: pd.DataFrame, cfg: dict, today=None):
    """Most recent day that is complete (before today, UTC) - or the latest day if partial days are allowed."""
    if svc.empty:
        return None
    today = pd.Timestamp(today) if today is not None else today_utc()
    dates = svc["date"].drop_duplicates()
    if cfg["thresholds"].get("ignore_today_partial", True):
        dates = dates[dates < today]
    return None if dates.empty else dates.max()


def daily_total(df: pd.DataFrame) -> pd.Series:
    if df.empty:
        return pd.Series(dtype=float)
    s = df.groupby("date")["cost"].sum().sort_index()
    return s.reindex(pd.date_range(s.index.min(), s.index.max(), freq="D"), fill_value=0.0)


# --------------------------------------------------------------------- KPIs
def kpis(svc: pd.DataFrame, cfg: dict, today=None) -> dict:
    today = pd.Timestamp(today) if today is not None else today_utc()
    out = dict(mtd=0.0, last_day=None, last_day_cost=None, prev_day_cost=None, day_change_pct=None, avg7=None,
               forecast=None, prev_month_same_period=None, mom_pct=None, days_in_month=None)
    if svc.empty:
        return out
    month_start = today.replace(day=1)
    dim = calendar.monthrange(today.year, today.month)[1]
    out["days_in_month"] = dim
    out["mtd"] = float(svc.loc[svc["date"] >= month_start, "cost"].sum())
    ld = latest_complete_date(svc, cfg, today)
    tot = daily_total(svc)
    if ld is not None and ld in tot.index:
        out["last_day"] = ld
        out["last_day_cost"] = float(tot[ld])
        prev = ld - pd.Timedelta(days=1)
        if prev in tot.index:
            out["prev_day_cost"] = float(tot[prev])
            if tot[prev] > 0:
                out["day_change_pct"] = (tot[ld] - tot[prev]) / tot[prev] * 100
        out["avg7"] = float(tot.loc[ld - pd.Timedelta(days=6): ld].mean())
        # run-rate forecast from complete days of the current month
        cm = tot.loc[month_start: ld] if ld >= month_start else pd.Series(dtype=float)
        if len(cm) > 0:
            out["forecast"] = float(cm.sum() + cm.mean() * (dim - len(cm)))
            pm_start = (month_start - pd.Timedelta(days=1)).replace(day=1)
            pm_end = pm_start + pd.Timedelta(days=len(cm) - 1)
            pm = tot.loc[pm_start: pm_end]
            if len(pm) == len(cm) and pm.sum() > 0:
                out["prev_month_same_period"] = float(pm.sum())
                out["mom_pct"] = (cm.sum() - pm.sum()) / pm.sum() * 100
    return out


def spend_by(df: pd.DataFrame, col: str, start=None, end=None) -> pd.DataFrame:
    d = df
    if start is not None:
        d = d[d["date"] >= pd.Timestamp(start)]
    if end is not None:
        d = d[d["date"] <= pd.Timestamp(end)]
    g = d.groupby(col, as_index=False)["cost"].sum().sort_values("cost", ascending=False)
    total = g["cost"].sum()
    g["share_pct"] = (g["cost"] / total * 100) if total else 0.0
    return g.reset_index(drop=True)


def top_changes(df: pd.DataFrame, keys: list[str], day, compare_days: int = 1, avg_window: int | None = None,
                top: int = 10, min_abs: float = 0.0) -> pd.DataFrame:
    """Change of `day` versus the previous day (default) or versus the average of `avg_window` prior days."""
    if df.empty or day is None:
        return pd.DataFrame(columns=keys + ["current", "baseline", "change", "change_pct"])
    day = pd.Timestamp(day)
    cur = df[df["date"] == day].groupby(keys)["cost"].sum().rename("current")
    if avg_window:
        base_df = df[(df["date"] < day) & (df["date"] >= day - pd.Timedelta(days=avg_window))]
        n = max(base_df["date"].nunique(), 1)
        base = (base_df.groupby(keys)["cost"].sum() / n).rename("baseline")
    else:
        base = df[df["date"] == day - pd.Timedelta(days=compare_days)].groupby(keys)["cost"].sum().rename("baseline")
    m = pd.concat([cur, base], axis=1).fillna(0.0).reset_index()
    m["change"] = m["current"] - m["baseline"]
    m["change_pct"] = np.where(m["baseline"] > 0, m["change"] / m["baseline"].where(m["baseline"] > 0) * 100, np.nan)
    m = m[m["change"].abs() >= min_abs].sort_values("change", ascending=False)
    return m.head(top).reset_index(drop=True) if top else m.reset_index(drop=True)


# ----------------------------------------------------------------- anomalies
ANOMALY_COLS = ["level", "date", "account_id", "account", "environment", "service", "resource", "current",
                "baseline", "change", "change_pct", "z", "severity", "message", "key"]


def _pivot(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    p = df.groupby(["date"] + keys)["cost"].sum().unstack(keys, fill_value=0.0)
    return p.reindex(pd.date_range(p.index.min(), p.index.max(), freq="D"), fill_value=0.0)


def _scan(p: pd.DataFrame, day, baseline_days: int, min_hist: int, pct_thr: float, min_abs: float,
          z_thr: float | None, crit_mult: float) -> pd.DataFrame:
    """Vectorised anomaly scan of one target day against the preceding baseline window."""
    day = pd.Timestamp(day)
    if day not in p.index:
        return pd.DataFrame()
    base = p.loc[day - pd.Timedelta(days=baseline_days): day - pd.Timedelta(days=1)]
    if len(base) < min_hist:
        return pd.DataFrame()
    cur = p.loc[day]
    mean, std = base.mean(), base.std(ddof=0)
    change = cur - mean
    with np.errstate(divide="ignore", invalid="ignore"):
        pct = np.where(mean > 0, change / mean * 100, np.inf)
        z = np.where(std > 0, change / std, np.inf)
    mask = (change >= min_abs) & (pct >= pct_thr)
    if z_thr is not None:
        mask &= (z >= z_thr)
    idx = np.where(mask.values if hasattr(mask, "values") else mask)[0]
    rows = []
    for i in idx:
        key = p.columns[i]
        key = key if isinstance(key, tuple) else (key,)
        pc = None if not np.isfinite(pct[i]) else float(pct[i])
        zz = None if not np.isfinite(z[i]) else float(z[i])
        sev = "critical" if (change.iloc[i] >= crit_mult * min_abs and (pc is None or pc >= 100)) else "warning"
        rows.append({"key_tuple": key, "current": float(cur.iloc[i]), "baseline": float(mean.iloc[i]),
                     "change": float(change.iloc[i]), "change_pct": pc, "z": zz, "severity": sev,
                     "n_base": len(base)})
    return pd.DataFrame(rows)


def detect_anomalies(svc: pd.DataFrame, res: pd.DataFrame, cfg: dict, days=None, today=None) -> pd.DataFrame:
    """Detect unusual increases at organisation, account/service and resource level.

    `days`: iterable of target days. Default = the latest complete day only.
    """
    t = cfg["thresholds"]
    ld = latest_complete_date(svc, cfg, today)
    if ld is None:
        return pd.DataFrame(columns=ANOMALY_COLS)
    targets = [pd.Timestamp(d) for d in (days if days is not None else [ld])]
    names = svc.drop_duplicates("account_id").set_index("account_id")[["account", "environment"]].to_dict("index")
    if not res.empty:
        for a, v in res.drop_duplicates("account_id").set_index("account_id")[["account", "environment"]].to_dict("index").items():
            names.setdefault(a, v)
    out = []
    bd, mh, cm = int(t["baseline_days"]), int(t["min_history_days"]), float(t["critical_multiplier"])

    org_p = daily_total(svc).to_frame("total")
    org_p.columns = ["total"]
    p_svc = _pivot(svc, ["account_id", "service"]) if not svc.empty else None
    # resource anomalies need fewer history days (only <=14 days exist)
    res_use = res[res["resource_id"] != NO_RESOURCE_ID] if not res.empty else res
    p_res = _pivot(res_use, ["account_id", "service", "resource_id"]) if not res_use.empty else None

    for day in targets:
        o = _scan(org_p, day, bd, mh, float(t["org_daily_pct_increase"]), float(t["org_daily_min_abs_usd"]), None, cm)
        for r in o.to_dict("records"):
            out.append(dict(level="Organization", date=day, account_id="", account="All accounts", environment="All",
                            service="All services", resource="", **{k: r[k] for k in
                            ("current", "baseline", "change", "change_pct", "z", "severity")}, n_base=r["n_base"]))
        if p_svc is not None:
            s = _scan(p_svc, day, bd, mh, float(t["service_pct_increase"]), float(t["service_min_abs_usd"]),
                      float(t["z_score"]), cm)
            for r in s.to_dict("records"):
                acct, service = r["key_tuple"]
                nm = names.get(acct, {"account": acct, "environment": ENV_NONPROD})
                out.append(dict(level="Service", date=day, account_id=acct, account=nm["account"],
                                environment=nm["environment"], service=service, resource="",
                                **{k: r[k] for k in ("current", "baseline", "change", "change_pct", "z", "severity")},
                                n_base=r["n_base"]))
        if p_res is not None:
            rr = _scan(p_res, day, min(bd, 13), min(5, mh), float(t["resource_pct_increase"]),
                       float(t["resource_min_abs_usd"]), None, cm)
            for r in rr.to_dict("records"):
                acct, service, rid = r["key_tuple"]
                nm = names.get(acct, {"account": acct, "environment": ENV_NONPROD})
                out.append(dict(level="Resource", date=day, account_id=acct, account=nm["account"],
                                environment=nm["environment"], service=service, resource=rid,
                                **{k: r[k] for k in ("current", "baseline", "change", "change_pct", "z", "severity")},
                                n_base=r["n_base"]))
    if not out:
        return pd.DataFrame(columns=ANOMALY_COLS)
    df = pd.DataFrame(out)
    df["message"] = df.apply(_anomaly_message, axis=1)
    df["key"] = df.apply(lambda r: f"{r['level']}|{r['account_id']}|{r['service']}|{r['resource']}|{r['date']:%Y-%m-%d}", axis=1)
    df["_sev"] = df["severity"].map({"critical": 0, "warning": 1})
    df = df.sort_values(["_sev", "change"], ascending=[True, False]).drop(columns="_sev")
    return df[ANOMALY_COLS].reset_index(drop=True)


def _anomaly_message(r) -> str:
    pct = "new cost" if r["change_pct"] is None or pd.isna(r["change_pct"]) else f"+{r['change_pct']:.0f}%"
    what = {"Organization": "Total AWS spend",
            "Service": f"{r['service']} in {r['account']}",
            "Resource": f"{r['resource']} ({r['service']}, {r['account']})"}[r["level"]]
    return (f"{what}: ${r['current']:,.2f} on {r['date']:%d %b %Y}, up ${r['change']:,.2f} ({pct}) "
            f"vs ${r['baseline']:,.2f} baseline daily average")


# -------------------------------------------------------------------- budgets
BUDGET_COLS = ["scope", "name", "budget", "mtd", "utilization_pct", "forecast", "forecast_pct", "status", "source",
               "time_unit", "account_id"]
SOURCE_AWS, SOURCE_LOCAL = "AWS Budgets", "local target"


def _status(util, fc_util, b) -> str:
    status = "Over budget" if util >= b["critical_pct"] else ("Warning" if util >= b["warn_pct"] else "OK")
    if status == "OK" and fc_util is not None and not pd.isna(fc_util) and fc_util >= b["critical_pct"]:
        status = "Forecast over budget"
    return status


def aws_budget_rows(aws_budgets: pd.DataFrame | None, cfg: dict, names: dict | None = None) -> pd.DataFrame:
    """AWS Budgets (COST type) as budget-status rows: budget vs actual vs forecast, AWS is the source of truth."""
    if aws_budgets is None or aws_budgets.empty:
        return pd.DataFrame(columns=BUDGET_COLS)
    b = cfg["budgets"]
    names = names or {}
    rows = []
    for r in aws_budgets.to_dict("records"):
        if (r.get("budget_type") or "COST") != "COST" or not r.get("limit_amount"):
            continue
        limit = float(r["limit_amount"])
        actual = float(r["actual"] or 0.0)
        fc = None if r.get("forecast") is None or pd.isna(r.get("forecast")) else float(r["forecast"])
        util = actual / limit * 100
        fc_util = None if fc is None else fc / limit * 100
        acct = r.get("account_id") or ""
        label = r["budget_name"] + (f" ({names.get(acct, acct)})" if r.get("scope") == "Account" and acct else "")
        rows.append({"scope": r.get("scope") or "Organization", "name": label, "budget": limit, "mtd": actual,
                     "utilization_pct": util, "forecast": fc, "forecast_pct": fc_util,
                     "status": _status(util, fc_util, b), "source": SOURCE_AWS,
                     "time_unit": r.get("time_unit") or "MONTHLY", "account_id": acct})
    return pd.DataFrame(rows, columns=BUDGET_COLS)


def budget_warnings(budgets: pd.DataFrame, aws_budgets: pd.DataFrame | None = None) -> list[str]:
    """Plain-language warnings about the quality of the budget setup."""
    out = []
    if budgets is None or budgets.empty:
        return ["No AWS cost budgets found. Create them in AWS Billing → Budgets (management account): one "
                "organisation budget and one per linked account. No local targets are set either."]
    if (budgets["source"] == SOURCE_LOCAL).all():
        out.append("No AWS cost budgets found – only LOCAL TARGETS you set in config.json are shown (they are not "
                   "AWS budgets). Create real budgets in AWS Budgets (management account) as the source of truth.")
    else:
        if not (budgets["scope"] == "Account").any():
            out.append("AWS Budgets only contains organisation-level (or filtered) budgets – there are NO per-account "
                       "budgets, so no individual account can be held to a budget. Add one budget per account "
                       "(filter: Linked account) in AWS Budgets.")
        if aws_budgets is not None and not aws_budgets.empty and (aws_budgets["budget_type"] != "COST").any():
            out.append("Non-cost budgets (usage / RI / Savings Plans) exist in AWS Budgets; they are listed but not "
                       "compared with Cost Explorer spend.")
    return out


def budget_status(svc: pd.DataFrame, cfg: dict, today=None, aws_budgets: pd.DataFrame | None = None) -> pd.DataFrame:
    """Budget utilisation. AWS Budgets is the source of truth. A config.json budget is added ONLY when you set
    a non-zero value, and is always labelled "local target" (never presented as an AWS budget)."""
    aws_rows = pd.DataFrame(columns=BUDGET_COLS)
    if cfg.get("governance", {}).get("use_aws_budgets", True):
        names = svc.drop_duplicates("account_id").set_index("account_id")["account"].to_dict() if not svc.empty else {}
        aws_rows = aws_budget_rows(aws_budgets, cfg, names)
    local = _local_targets(svc, cfg, today)
    if local.empty:
        return aws_rows
    if aws_rows.empty:
        return local
    return pd.concat([aws_rows, local], ignore_index=True)[BUDGET_COLS]


def _local_targets(svc: pd.DataFrame, cfg: dict, today=None) -> pd.DataFrame:
    b = cfg["budgets"]
    rows = []

    def add(scope, name, budget, df):
        if not budget or budget <= 0:
            return
        today_ = pd.Timestamp(today) if today is not None else today_utc()
        mtd = float(df.loc[df["date"] >= today_.replace(day=1), "cost"].sum())
        tot = daily_total(df)
        ld = latest_complete_date(svc, cfg, today)
        fc = None
        if ld is not None and len(tot):
            cm = tot.loc[today_.replace(day=1): ld]
            if len(cm):
                dim = calendar.monthrange(today_.year, today_.month)[1]
                fc = float(cm.sum() + cm.mean() * (dim - len(cm)))
        util = mtd / budget * 100
        fc_util = None if fc is None else fc / budget * 100
        rows.append({"scope": scope, "name": name, "budget": float(budget), "mtd": mtd, "utilization_pct": util,
                     "forecast": fc, "forecast_pct": fc_util, "status": _status(util, fc_util, b),
                     "source": SOURCE_LOCAL, "time_unit": "MONTHLY", "account_id": acct_id})

    if svc.empty:
        return pd.DataFrame(columns=BUDGET_COLS)
    acct_id = ""
    add("Organization", "All accounts", b.get("organization_monthly"), svc)
    for env in ENVIRONMENTS:
        add("Environment", env, b.get("environment_monthly", {}).get(env), svc[svc["environment"] == env])
    names = svc.drop_duplicates("account_id").set_index("account_id")["account"].to_dict()
    for acct_id, amt in b.get("account_monthly", {}).items():
        add("Account", f"{names.get(acct_id, acct_id)} ({acct_id})", amt, svc[svc["account_id"] == acct_id])
    return pd.DataFrame(rows, columns=BUDGET_COLS)


def resource_history(res: pd.DataFrame) -> dict:
    """Oldest / newest stored resource day and gap days (no resource rows at all - e.g. the PC was off for
    more than 14 days, so AWS no longer had that day at resource level when the next fetch ran)."""
    if res is None or res.empty:
        return {"oldest": None, "newest": None, "days_stored": 0, "gaps": []}
    days = pd.to_datetime(res["date"]).dt.normalize().drop_duplicates().sort_values()
    full = pd.date_range(days.iloc[0], days.iloc[-1], freq="D")
    gaps = [d for d in full if d not in set(days)]
    return {"oldest": days.iloc[0], "newest": days.iloc[-1], "days_stored": len(days), "gaps": gaps}


# ----------------------------------------------------------------- governance
def tag_coverage(tags: pd.DataFrame, by_account: bool = False) -> pd.DataFrame:
    """Tag coverage % = tagged cost / total cost, per tag key (and per account)."""
    keys = ["tag_key"] + (["account_id", "account"] if by_account else [])
    cols = keys + ["total", "tagged", "untagged", "coverage_pct"]
    if tags is None or tags.empty:
        return pd.DataFrame(columns=cols)
    t = tags.assign(tagged=np.where(tags["tag_value"] == UNTAGGED, 0.0, tags["cost"]))
    g = t.groupby(keys, as_index=False).agg(total=("cost", "sum"), tagged=("tagged", "sum"))
    g["untagged"] = g["total"] - g["tagged"]
    g["coverage_pct"] = np.where(g["total"] > 0, g["tagged"] / g["total"].where(g["total"] > 0) * 100, np.nan)
    return g[cols].sort_values(keys[:1] + ["coverage_pct"]).reset_index(drop=True)


def top_untagged(tags: pd.DataFrame, n: int = 20) -> pd.DataFrame:
    """Largest untagged spend per (tag key, account)."""
    cols = ["tag_key", "account_id", "account", "environment", "untagged_cost"]
    if tags is None or tags.empty:
        return pd.DataFrame(columns=cols)
    u = tags[tags["tag_value"] == UNTAGGED]
    if u.empty:
        return pd.DataFrame(columns=cols)
    g = u.groupby(["tag_key", "account_id", "account", "environment"], as_index=False)["cost"].sum()
    g = g.rename(columns={"cost": "untagged_cost"})
    return g[g["untagged_cost"] > 0].sort_values("untagged_cost", ascending=False).head(n).reset_index(drop=True)


def category_split(cats: pd.DataFrame) -> pd.DataFrame:
    """Cost per Cost Category value with its share of that category ('(uncategorized)' kept separate)."""
    cols = ["category", "value", "cost", "share_pct"]
    if cats is None or cats.empty:
        return pd.DataFrame(columns=cols)
    g = cats.groupby(["category", "value"], as_index=False)["cost"].sum()
    tot = g.groupby("category")["cost"].transform("sum")
    g["share_pct"] = np.where(tot != 0, g["cost"] / tot.where(tot != 0) * 100, np.nan)
    g["_u"] = (g["value"] == UNCATEGORIZED).astype(int)       # uncategorized listed last in each category
    return g.sort_values(["category", "_u", "cost"], ascending=[True, True, False])[cols].reset_index(drop=True)


def governance_window(df: pd.DataFrame, svc: pd.DataFrame, cfg: dict, days: int = 7, today=None) -> pd.DataFrame:
    """Rows of `df` in the last `days` COMPLETE days (ending on the latest complete day)."""
    ld = latest_complete_date(svc, cfg, today)
    if df is None or df.empty or ld is None:
        return df.iloc[0:0] if df is not None else pd.DataFrame()
    return df[(df["date"] <= ld) & (df["date"] > ld - pd.Timedelta(days=days))]


def governance_summary(frames: dict, cfg: dict, today=None, budgets: pd.DataFrame | None = None) -> dict:
    """Everything the Governance section, the 12-hour e-mail and the Excel sheet show."""
    svc = frames["svc"]
    tags, cats = frames.get("tags"), frames.get("cats")
    tags7 = governance_window(tags, svc, cfg, 7, today)
    cats7 = governance_window(cats, svc, cfg, 7, today)
    budgets = budgets if budgets is not None else budget_status(svc, cfg, today, frames.get("aws_budgets"))
    ld = latest_complete_date(svc, cfg, today)
    return {
        "window": None if ld is None else (ld - pd.Timedelta(days=6), ld),
        "tag_coverage": tag_coverage(tags7),
        "tag_coverage_by_account": tag_coverage(tags7, by_account=True),
        "untagged": top_untagged(tags7, 20),
        "categories": category_split(cats7),
        "category_names": sorted(cats["category"].unique()) if cats is not None and not cats.empty else [],
        "budgets": budgets,
        "budget_warnings": budget_warnings(budgets, frames.get("aws_budgets")),
        "min_coverage_pct": float(cfg.get("governance", {}).get("tag_coverage_min_pct", 80)),
        "tag_keys": frames.get("tag_keys", pd.DataFrame()),
    }


# ------------------------------------------------------------ recommendations
def recommendations(svc: pd.DataFrame, res: pd.DataFrame, anomalies: pd.DataFrame, budgets: pd.DataFrame,
                    cfg: dict, today=None) -> list[dict]:
    """Rule-based suggestions derived from the stored data. They are prompts to investigate,
    not verified savings - validate in Cost Explorer / Compute Optimizer before acting."""
    recs = []
    if svc.empty:
        return recs
    today_ = pd.Timestamp(today) if today is not None else today_utc()
    mtd = svc[svc["date"] >= today_.replace(day=1)]
    total = mtd["cost"].sum()

    for r in anomalies[anomalies["severity"] == "critical"].head(3).to_dict("records") if not anomalies.empty else []:
        target = r["resource"] or r["service"]
        recs.append({"title": f"Investigate {target} in {r['account']}",
                     "detail": f"Spend rose ${r['change']:,.2f}/day above its baseline. Check recent deployments, "
                               f"scaling events and CloudTrail for changes around {r['date']:%d %b}."})
    if total > 0:
        np_share = mtd.loc[mtd["environment"] == ENV_NONPROD, "cost"].sum() / total * 100
        if np_share >= 30:
            recs.append({"title": f"Non-Production is {np_share:.0f}% of month-to-date spend",
                         "detail": "Consider scheduling dev/test EC2, RDS and EKS nodes to stop outside working hours "
                                   "and cleaning up idle environments."})
        by_svc = mtd.groupby("service")["cost"].sum()
        ec2 = by_svc.get("Amazon Elastic Compute Cloud - Compute", 0.0) / total * 100
        if ec2 >= 25:
            recs.append({"title": f"EC2 compute is {ec2:.0f}% of spend",
                         "detail": "Review rightsizing (AWS Compute Optimizer) and whether Savings Plans or Reserved "
                                   "Instances cover steady-state usage. Coverage is not visible in this dashboard."})
        other = by_svc.get("EC2 - Other", 0.0) / total * 100
        if other >= 8:
            recs.append({"title": f"'EC2 - Other' is {other:.0f}% of spend",
                         "detail": "This bucket usually holds NAT gateway, EBS and data-transfer charges. "
                                   "Look for unattached volumes, old snapshots and cross-AZ/NAT traffic."})
    if not res.empty:
        win = res[res["date"] >= res["date"].max() - pd.Timedelta(days=13)]
        tot_r = win["cost"].sum()
        if tot_r > 0:
            no_id = win.loc[win["resource_id"] == NO_RESOURCE_ID, "cost"].sum() / tot_r * 100
            if no_id >= 25:
                recs.append({"title": f"{no_id:.0f}% of resource-window cost has no resource ID",
                             "detail": "Those charges cannot be attributed to an individual resource. Confirm "
                                       "resource-level data is enabled for all services and use cost-allocation tags."})
    if not budgets.empty:
        for r in budgets[budgets["status"].isin(["Over budget", "Forecast over budget"])].head(3).to_dict("records"):
            fc = f" (forecast {r['forecast_pct']:.0f}% of budget)" if r["forecast_pct"] is not None else ""
            recs.append({"title": f"{r['scope']} '{r['name']}' {r['status'].lower()}",
                         "detail": f"Month-to-date is {r['utilization_pct']:.0f}% of the ${r['budget']:,.0f} budget{fc}. "
                                   "Agree corrective action with the budget owner."})
    unclassified = 0
    if "account_id" in svc:
        pass
    return recs


def governance_checks(frames: dict, cfg: dict, conn_info: dict | None = None, today=None) -> list[dict]:
    """Checklist for the Budget & Governance page."""
    svc, res, accounts = frames["svc"], frames["res"], frames["accounts"]
    checks = []
    n_default = int((accounts["rule"] == "default").sum()) if not accounts.empty else 0
    checks.append({"check": "Accounts classified by an explicit rule", "ok": n_default == 0,
                   "detail": f"{n_default} of {len(accounts)} accounts fall back to the default environment "
                             f"('{cfg['classification']['default_environment']}'). Review them below."})
    budgets = budget_status(svc, cfg, today, frames.get("aws_budgets"))
    from_aws = not budgets.empty and (budgets["source"] == SOURCE_AWS).any()
    checks.append({"check": "Budgets come from AWS Budgets (source of truth)", "ok": bool(from_aws),
                   "detail": "Using AWS Budgets." if from_aws else
                   "No AWS cost budgets found – only local targets from config.json (if any) are shown."})
    checks.append({"check": "Per-account budgets exist", "ok": bool(not budgets.empty and (budgets["scope"] == "Account").any()),
                   "detail": "Each AWS account should have its own budget (AWS Budgets filter: Linked account)."})
    gs_tags = governance_window(frames.get("tags"), svc, cfg, 7, today)
    cov = tag_coverage(gs_tags)
    min_cov = float(cfg.get("governance", {}).get("tag_coverage_min_pct", 80))
    if cov.empty:
        checks.append({"check": "Cost allocation tags tracked", "ok": False,
                       "detail": "No tag cost data stored. Activate tags in Billing → Cost allocation tags and list "
                                 "them in governance.tag_keys."})
    else:
        low = cov[cov["coverage_pct"] < min_cov]
        checks.append({"check": f"Tag coverage ≥ {min_cov:.0f}% for every tracked tag key", "ok": low.empty,
                       "detail": "All tracked tag keys meet the target." if low.empty else
                       "Below target: " + ", ".join(f"{r.tag_key} {r.coverage_pct:.0f}%" for r in low.itertuples())})
    if not res.empty:
        win = res[res["date"] >= res["date"].max() - pd.Timedelta(days=13)]
        tot = win["cost"].sum()
        pct = win.loc[win["resource_id"] == NO_RESOURCE_ID, "cost"].sum() / tot * 100 if tot else 0
        checks.append({"check": "Resource attribution coverage ≥ 75%", "ok": pct <= 25,
                       "detail": f"{pct:.0f}% of resource-window cost has no resource ID."})
    else:
        checks.append({"check": "Resource-level data available", "ok": False,
                       "detail": "No resource rows stored. Enable resource-level data in Cost Management preferences."})
    ld = latest_complete_date(svc, cfg, today)
    if ld is not None:
        age = (today_utc() if today is None else pd.Timestamp(today)) - ld
        checks.append({"check": "Latest complete day is no older than 2 days", "ok": age.days <= 2,
                       "detail": f"Latest complete day is {ld:%d %b %Y} ({age.days} day(s) ago). AWS billing data lags."})
    checks.append({"check": "E-mail notifications enabled", "ok": bool(cfg["email"].get("enabled")),
                   "detail": "Required for the 6-hour alerts and 12-hour reports."})
    return checks
