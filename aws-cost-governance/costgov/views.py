"""The eleven dashboard sections."""
from __future__ import annotations

import calendar
import os
import subprocess
from dataclasses import dataclass, field

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from . import analytics as an
from . import db, emailer, monitor
from . import money as moneyfmt
from .classify import UNCATEGORIZED, UNTAGGED
from .config import ENV_NONPROD, ENV_PROD, ENVIRONMENTS, NO_RESOURCE_ID, save_config
from .reports import LATENCY_NOTE, build_report, df_to_excel, report_to_excel
from .ui import (ENV_COLORS, OTHER_GREY, PALETTE, STRETCH, banner, color_map, download_buttons, fmt_pct, fold_top,
                 hbar, kpi, latency_banner, plot, render_html, sev_label, stacked_daily, style, table, usd)


@dataclass
class Ctx:
    cfg: dict            # effective config (demo overrides applied)
    raw_cfg: dict        # config as stored on disk (what gets edited and saved)
    conn: object
    frames: dict
    demo: bool
    start: pd.Timestamp
    end: pd.Timestamp
    svc_scope: pd.DataFrame   # account/environment filtered, ALL dates
    svc: pd.DataFrame         # ... and date-range filtered
    res: pd.DataFrame
    reg: pd.DataFrame
    latest: object
    k: dict
    anoms: pd.DataFrame
    budgets: pd.DataFrame
    sections: dict = field(default_factory=dict)
    tags: pd.DataFrame | None = None   # account/environment filtered, all dates
    cats: pd.DataFrame | None = None


def empty_state(ctx: Ctx, what: str = "cost data") -> bool:
    if ctx.svc.empty:
        st.info(f"No {what} for the current filters / date range.")
        return True
    return False


def head(ctx: Ctx, title: str, caption: str = ""):
    st.title(title)
    if caption:
        st.caption(caption)


# ============================================================ 1. Executive
def executive(ctx: Ctx):
    head(ctx, "Executive Overview", "Organisation-wide AWS spend across all selected accounts")
    latency_banner()
    if empty_state(ctx):
        return
    k, svc, scope = ctx.k, ctx.svc, ctx.svc_scope
    org_b = ctx.budgets[ctx.budgets["scope"] == "Organization"]
    util = None if org_b.empty else org_b.iloc[0]["utilization_pct"]
    mtd_env = scope[scope["date"] >= an.today_utc().replace(day=1)].groupby("environment")["cost"].sum()
    n_crit = int((ctx.anoms["severity"] == "critical").sum()) if not ctx.anoms.empty else 0

    c = st.columns(4)
    with c[0]:
        kpi("Month-to-date spend", usd(k["mtd"]), "includes today's partial day", k["mom_pct"])
    with c[1]:
        fc_b = "" if org_b.empty or pd.isna(org_b.iloc[0]["forecast_pct"]) else f" · {org_b.iloc[0]['forecast_pct']:.0f}% of budget"
        kpi("Run-rate forecast (month)", usd(k["forecast"]), "complete-day average" + fc_b)
    with c[2]:
        ld = "" if k["last_day"] is None else f"{k['last_day']:%d %b} (UTC)"
        kpi("Latest complete day", usd(k["last_day_cost"]), ld, k["day_change_pct"])
    with c[3]:
        if org_b.empty:
            sub = "no organisation budget – create one in AWS Budgets"
        else:
            o = org_b.iloc[0]
            sub = f"of {usd(o['budget'])} {str(o['time_unit']).lower()} budget · {o['source']}"
        kpi("Budget utilisation", fmt_pct(util) if util is not None else "No budget set", sub)
    st.write("")
    c = st.columns(4)
    with c[0]:
        kpi("Production (MTD)", usd(mtd_env.get(ENV_PROD, 0.0)), "")
    with c[1]:
        kpi("Non-Production (MTD)", usd(mtd_env.get(ENV_NONPROD, 0.0)), "")
    with c[2]:
        kpi("7-day average / day", usd(k["avg7"]), "ending latest complete day")
    with c[3]:
        kpi("Open anomalies", str(len(ctx.anoms)), f"{n_crit} critical · latest complete day", None)
    st.write("")

    tab_sum, tab_drill = st.tabs(["Summary", "Drill-down: Environment → Account → Service → Resource"])
    with tab_sum:
        a, b = st.columns([3, 2])
        with a:
            st.subheader("Daily spend by environment")
            stacked_daily(svc, "environment", ENV_COLORS, key="exec_daily")
            if svc["date"].max() >= an.today_utc():
                st.caption("The most recent bar is today's (UTC) partial day and will grow as AWS publishes more usage.")
        with b:
            st.subheader("Production vs Non-Production")
            e = an.spend_by(svc, "environment")
            fig = go.Figure(go.Pie(labels=e["environment"], values=e["cost"], hole=.62, sort=False,
                                   marker=dict(colors=[ENV_COLORS.get(x, OTHER_GREY) for x in e["environment"]],
                                               line=dict(color="white", width=2)),
                                   textposition="outside", texttemplate="%{label}<br>%{percent}", hovertemplate="%{label}: $%{value:,.2f}<extra></extra>"))
            fig.add_annotation(text=f"<b>{usd(e['cost'].sum())}</b><br>selected period", showarrow=False)
            style(fig, 380, legend=False, money_axis=None)
            plot(fig, "exec_donut")
        a, b = st.columns(2)
        with a:
            st.subheader("Top 10 accounts")
            hbar(an.spend_by(svc, "account"), "account", n=10, key="exec_acc")
        with b:
            st.subheader("Top 10 services")
            hbar(an.spend_by(svc, "service"), "service", n=10, key="exec_svc")
        st.subheader("Needs attention")
        if ctx.anoms.empty:
            st.success("No anomalies on the latest complete day under the current thresholds.")
        else:
            t = ctx.anoms.head(8).copy()
            t["severity"] = t["severity"].map(sev_label)
            table(t[["severity", "level", "account", "service", "resource", "current", "baseline", "change", "change_pct"]],
                  "exec_anom", "anomalies", money=["current", "baseline", "change"], spct=["change_pct"],
                  searchable=False, exports=False, rename={"change_pct": "Change %", "current": "Day cost", "baseline": "Baseline/day"})
    with tab_drill:
        drilldown(ctx, "exec")


# =========================================================== drill-down
def drilldown(ctx: Ctx, key: str, fixed_env: str | None = None):
    svc, res = ctx.svc, ctx.res
    if fixed_env:
        svc, res = svc[svc["environment"] == fixed_env], res[res["environment"] == fixed_env]
    if svc.empty:
        st.info("No data for the current filters.")
        return
    c = st.columns([1, 1.3, 1.6, .7])
    if fixed_env:
        env = fixed_env
        c[0].selectbox("Environment", [fixed_env], disabled=True, key=f"{key}_env_fixed")
    else:
        env = c[0].selectbox("Environment", ["All"] + sorted(svc["environment"].unique()), key=f"{key}_env")
    s1 = svc if env == "All" else svc[svc["environment"] == env]
    acct = c[1].selectbox("AWS account", ["All"] + sorted(s1["account"].unique()), key=f"{key}_acct_{env}")
    s2 = s1 if acct == "All" else s1[s1["account"] == acct]
    services = ["All"] + list(s2.groupby("service")["cost"].sum().sort_values(ascending=False).index)
    service = c[2].selectbox("Service", services, key=f"{key}_svc_{env}_{acct}")
    s3 = s2 if service == "All" else s2[s2["service"] == service]
    top_n = int(c[3].number_input("Top N", 5, 100, 20, 5, key=f"{key}_n"))

    crumb = [("Environment", env), ("Account", acct), ("Service", service)]
    st.markdown('<div class="crumb">' + " › ".join(f"{a}: <b>{b}</b>" for a, b in crumb) +
                f" &nbsp;|&nbsp; Selected cost: <b>{usd(s3['cost'].sum(), 2)}</b></div>", unsafe_allow_html=True)

    if env == "All":
        level, col = "Environment", "environment"
    elif acct == "All":
        level, col = "Account", "account"
    elif service == "All":
        level, col = "Service", "service"
    else:
        level, col = "Resource", None

    if level != "Resource":
        left, right = st.columns([1, 1])
        with left:
            st.markdown(f"**Cost by {level.lower()}** – pick the next level above to go deeper")
            g = an.spend_by(s3, col)
            hbar(g, col, n=top_n, key=f"{key}_dd_bar_{level}", color=None)
        with right:
            path = {"Environment": ["environment", "account", "service"], "Account": ["account", "service"],
                    "Service": ["service"]}[level]
            tm = s3.groupby(path, as_index=False)["cost"].sum()
            tm = tm[tm["cost"] > 0]
            if not tm.empty:
                fixed = ENV_COLORS if path[0] == "environment" else None
                cmap = color_map(tm[path[0]].unique(), fixed)
                fig = px.treemap(tm, path=path, values="cost", color=path[0], color_discrete_map=cmap)
                fig.update_traces(hovertemplate="%{label}<br>$%{value:,.2f}<extra></extra>", textinfo="label+value",
                                  texttemplate="%{label}<br>$%{value:,.0f}", root_color="white")
                fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=max(260, 26 * min(top_n, 20) + 60))
                st.markdown("**Where the money sits (click a block to zoom)**")
                plot(fig, f"{key}_tm_{level}")
        g = an.spend_by(s3, col)
        table(g.rename(columns={col: level}), f"{key}_dd_tbl_{level}", f"cost_by_{level.lower()}",
              money=["cost"], pct=["share_pct"], rename={"cost": "Cost (selected period)", "share_pct": "Share"})
        if level == "Service":
            st.markdown("**Daily trend by service**")
            stacked_daily(fold_top(s3, "service", 7), "service", key=f"{key}_dd_trend")
        return

    # ------------------------------- resource level
    r = res[(res["service"] == service)]
    if env != "All":
        r = r[r["environment"] == env]
    r = r[r["account"] == acct]
    st.markdown(f"**Individual resources – {service} in {acct}**")
    st.markdown("**Daily trend of this service in this account**")
    stacked_daily(s3, "service", key=f"{key}_res_trend", kind="bar", height=240)
    if r.empty:
        banner("No resource-level rows are stored for this selection. Possible reasons: (1) the date range is older "
               "than the 14 days AWS keeps at resource level; (2) resource-level data is not enabled in Cost "
               "Management preferences (it takes up to 48 hours after enabling); (3) this service does not expose "
               "resource IDs; (4) the service was below the cost threshold for resource queries.", "warn")
        return
    named = r[r["resource_id"] != NO_RESOURCE_ID]
    no_id = r.loc[r["resource_id"] == NO_RESOURCE_ID, "cost"].sum()
    svc_cost_same_days = s3[s3["date"].isin(r["date"].unique())]["cost"].sum()
    cc = st.columns(4)
    with cc[0]:
        kpi("Resources with cost", f"{named['resource_id'].nunique():,}", f"{r['date'].min():%d %b} – {r['date'].max():%d %b}")
    with cc[1]:
        kpi("Attributed to resources", usd(named["cost"].sum(), 2), "")
    with cc[2]:
        kpi("Without resource ID", usd(no_id, 2), "")
    with cc[3]:
        cov = named["cost"].sum() / svc_cost_same_days * 100 if svc_cost_same_days else None
        kpi("Resource coverage", fmt_pct(cov), "of this service's cost in the same days")
    agg = (named.groupby("resource_id", as_index=False)["cost"].sum().sort_values("cost", ascending=False))
    a, b = st.columns([1, 1])
    with a:
        hbar(agg, "resource_id", n=top_n, key=f"{key}_res_bar")
    with b:
        stacked_daily(fold_top(named, "resource_id", 7), "resource_id", key=f"{key}_res_daily", height=max(260, 26 * min(top_n, 10) + 60))
    table(agg, f"{key}_res_tbl", "resources", money=["cost"], rename={"resource_id": "Resource", "cost": "Cost (stored window)"})


# ======================================================= 2/3 environments
def env_page(ctx: Ctx, env: str):
    head(ctx, f"{env} Cost", f"Spend of all accounts classified as {env} (classification editable under Budget & Governance)")
    latency_banner()
    svc = ctx.svc[ctx.svc["environment"] == env]
    scope = ctx.svc_scope[ctx.svc_scope["environment"] == env]
    if svc.empty:
        st.info(f"No {env} spend for the current filters. Check account classification under Budget & Governance.")
        return
    k = an.kpis(scope, ctx.cfg)
    tot_all = ctx.svc_scope[ctx.svc_scope["date"] >= an.today_utc().replace(day=1)]["cost"].sum()
    b = ctx.budgets[(ctx.budgets["scope"] == "Environment") & (ctx.budgets["name"] == env)]
    c = st.columns(4)
    with c[0]:
        kpi("Month-to-date", usd(k["mtd"]), f"{k['mtd'] / tot_all * 100:.0f}% of organisation" if tot_all else "", k["mom_pct"])
    with c[1]:
        kpi("Run-rate forecast", usd(k["forecast"]), "")
    with c[2]:
        kpi("Latest complete day", usd(k["last_day_cost"]), "" if k["last_day"] is None else f"{k['last_day']:%d %b}", k["day_change_pct"])
    with c[3]:
        kpi("Budget utilisation", fmt_pct(b.iloc[0]["utilization_pct"]) if not b.empty else "No budget",
            f"of {usd(b.iloc[0]['budget'])}" if not b.empty else "")
    st.write("")
    a, bcol = st.columns([3, 2])
    with a:
        st.subheader("Daily spend by account")
        stacked_daily(fold_top(svc, "account", 7), "account", key=f"env_{env}_daily")
    with bcol:
        st.subheader("Top services")
        hbar(an.spend_by(svc, "service"), "service", n=10, key=f"env_{env}_svc")
    st.subheader("Drill-down")
    drilldown(ctx, f"env_{env}", fixed_env=env)


# ============================================================== 4 accounts
def accounts_page(ctx: Ctx):
    head(ctx, "Account-Level Analysis", "Which AWS account is generating the cost")
    if empty_state(ctx):
        return
    svc, scope, ld = ctx.svc, ctx.svc_scope, ctx.latest
    period = an.spend_by(svc, "account")
    mtd = scope[scope["date"] >= an.today_utc().replace(day=1)].groupby("account")["cost"].sum().rename("mtd")
    chg = an.top_changes(scope, ["account"], ld, avg_window=7, top=0)[["account", "current", "baseline", "change_pct"]] \
        if ld is not None else pd.DataFrame(columns=["account", "current", "baseline", "change_pct"])
    t = period.merge(mtd, on="account", how="left").merge(chg, on="account", how="left")
    env = ctx.frames["accounts"].set_index("account")["environment"].to_dict()
    ids = ctx.frames["accounts"].set_index("account")["account_id"].to_dict()
    t.insert(1, "environment", t["account"].map(env))
    t.insert(1, "account_id", t["account"].map(ids))
    t = t.rename(columns={"cost": "period_cost", "current": "latest_day", "baseline": "avg_prior_7d", "change_pct": "vs_7d_avg_pct"})
    a, b = st.columns(2)
    with a:
        st.subheader("Spend by account")
        d = svc.groupby(["account", "environment"], as_index=False)["cost"].sum().sort_values("cost")
        fig = px.bar(d, x="cost", y="account", color="environment", orientation="h", color_discrete_map=ENV_COLORS)
        fig.update_traces(marker_cornerradius=4, hovertemplate="%{y}: $%{x:,.2f}<extra></extra>")
        style(fig, max(300, 34 * len(d) + 60), money_axis="x")
        fig.update_yaxes(title=None); fig.update_xaxes(title=None)
        plot(fig, "acc_bar")
    with b:
        st.subheader("Account × service heatmap (top 12 services)")
        top_s = an.spend_by(svc, "service")["service"].head(12).tolist()
        hm = svc[svc["service"].isin(top_s)].pivot_table(index="account", columns="service", values="cost", aggfunc="sum", fill_value=0)
        fig = px.imshow(hm, aspect="auto", color_continuous_scale="Blues", text_auto=".0f")
        fig.update_layout(coloraxis_showscale=False)
        style(fig, max(300, 34 * len(hm) + 120), legend=False, money_axis=None)
        fig.update_xaxes(tickangle=-40, title=None); fig.update_yaxes(title=None)
        plot(fig, "acc_heat")
    st.subheader("Daily trend per account")
    pick = st.multiselect("Accounts", sorted(svc["account"].unique()), default=an.spend_by(svc, "account")["account"].head(5).tolist(), key="acc_pick")
    if pick:
        stacked_daily(svc[svc["account"].isin(pick)], "account", kind="line", key="acc_trend", height=340)
    st.subheader("Account table")
    table(t, "acc_tbl", "accounts", money=["period_cost", "mtd", "latest_day", "avg_prior_7d"], pct=["share_pct"],
          spct=["vs_7d_avg_pct"], rename={"period_cost": "Cost (selected period)", "mtd": "Month-to-date", "latest_day": "Latest complete day",
                                          "avg_prior_7d": "Prior 7-day avg/day", "vs_7d_avg_pct": "Latest vs 7d avg", "share_pct": "Share"})


# ============================================================== 5 services
def services_page(ctx: Ctx):
    head(ctx, "Service-Level Analysis", "Which AWS service is generating the cost")
    if empty_state(ctx):
        return
    banner(SLICES_NOTE, "info")
    svc = ctx.svc
    t1, t2, t3 = st.tabs(["Top 20 services", "Service explorer", "Regions"])
    with t1:
        g = an.spend_by(svc, "service")
        hbar(g, "service", n=20, key="svc_top20", height=620)
        table(g.head(20), "svc_top_tbl", "top_20_services", money=["cost"], pct=["share_pct"],
              rename={"service": "Service", "cost": "Cost (selected period)", "share_pct": "Share"})
    with t2:
        names = an.spend_by(svc, "service")["service"].tolist()
        s = st.selectbox("Service", names, key="svc_pick")
        d = svc[svc["service"] == s]
        c = st.columns(3)
        with c[0]:
            kpi("Cost in period", usd(d["cost"].sum(), 2), "")
        with c[1]:
            dd = an.top_changes(ctx.svc_scope[ctx.svc_scope["service"] == s], ["service"], ctx.latest, avg_window=7, top=0)
            kpi("Latest complete day", usd(dd["current"].iloc[0], 2) if not dd.empty else "–", "",
                dd["change_pct"].iloc[0] if not dd.empty else None)
        with c[2]:
            kpi("Accounts using it", str(d["account"].nunique()), "")
        a, b = st.columns([3, 2])
        with a:
            st.markdown("**Daily cost by account**")
            stacked_daily(fold_top(d, "account", 7), "account", key="svc_exp_daily")
        with b:
            st.markdown("**By account**")
            hbar(an.spend_by(d, "account"), "account", n=10, key="svc_exp_acc")
        st.markdown("**By region** (region data is not split by account)")
        rg = ctx.reg[ctx.reg["service"] == s]
        if rg.empty:
            st.caption("No region data for this service.")
        else:
            hbar(an.spend_by(rg, "region"), "region", n=10, key="svc_exp_reg", height=260)
    with t3:
        st.caption("Region-wise spending comes from a separate Cost Explorer query (region × service), so it is not split by account or environment.")
        reg = ctx.reg
        if reg.empty:
            st.info("No region data for the selected date range.")
        else:
            a, b = st.columns([2, 3])
            with a:
                hbar(an.spend_by(reg, "region"), "region", n=15, key="reg_bar")
            with b:
                stacked_daily(fold_top(reg, "region", 7), "region", key="reg_daily", kind="line", height=340)
            piv = reg.pivot_table(index="region", columns="service", values="cost", aggfunc="sum", fill_value=0)
            top_cols = piv.sum().sort_values(ascending=False).head(10).index
            out = piv[top_cols].reset_index()
            table(out, "reg_tbl", "region_by_service", money=list(top_cols))


# ============================================================ 6 resources
def resources_page(ctx: Ctx):
    head(ctx, "Resource-Level Analysis", "Which individual resource is generating the cost")
    banner(SLICES_NOTE, "info")
    banner("<b>14-day limit:</b> AWS Cost Explorer only provides resource-level data for the last 14 days. This dashboard "
           "keeps every day it has fetched, so history beyond 14 days builds up from the day you start collecting. "
           "Resource IDs are only available for services that support them and once resource-level data is enabled in "
           "Cost Management preferences. Older resource history needs CUR 2.0 (Data Exports to S3 + Athena), which "
           "this dashboard deliberately does not use.", "info")
    hist = an.resource_history(ctx.frames["res"])
    if hist["oldest"] is not None:
        gap_txt = ("no gap days" if not hist["gaps"] else
                   f"<b>{len(hist['gaps'])} gap day(s)</b> with no resource data (fetches missed them, e.g. the PC was "
                   "off for more than 14 days): " + ", ".join(f"{d:%d %b}" for d in hist["gaps"][:20]) +
                   (" …" if len(hist["gaps"]) > 20 else ""))
        banner(f"Stored resource history: <b>{hist['oldest']:%d %b %Y}</b> → <b>{hist['newest']:%d %b %Y}</b> "
               f"({hist['days_stored']} day(s)); {gap_txt}.", "warn" if hist["gaps"] else "info")
    nrd = db.get_meta_json(ctx.conn, "no_resource_data", {}) or {}
    if nrd.get("services"):
        banner(f"<b>No resource-level data</b> was returned at the last fetch for: {', '.join(nrd['services'])}. "
               "Enable 'Resource-level data at daily granularity' for these services in Billing and Cost Management → "
               "Cost Management preferences (allow up to 48 hours).", "warn")
    res = ctx.res
    if res.empty:
        st.warning("No resource-level data stored for the current filters.")
        if not ctx.demo:
            st.markdown("Enable **Billing and Cost Management → Cost Management preferences → Resource-level data at daily "
                        "granularity**, wait up to 48 hours, then fetch data again.")
        return
    c = st.columns([2, 2, 1])
    svc_opts = ["All services"] + an.spend_by(res, "service")["service"].tolist()
    sel_s = c[0].selectbox("Service", svc_opts, key="res_svc")
    acc_opts = ["All accounts"] + sorted(res["account"].unique())
    sel_a = c[1].selectbox("Account", acc_opts, key="res_acc")
    top_n = int(c[2].number_input("Top N", 5, 100, 20, 5, key="res_n"))
    r = res
    if sel_s != "All services":
        r = r[r["service"] == sel_s]
    if sel_a != "All accounts":
        r = r[r["account"] == sel_a]
    named = r[r["resource_id"] != NO_RESOURCE_ID]
    no_id = r.loc[r["resource_id"] == NO_RESOURCE_ID, "cost"].sum()
    tot = r["cost"].sum()
    k = st.columns(4)
    with k[0]:
        kpi("Resources with cost", f"{named['resource_id'].nunique():,}", f"{r['date'].min():%d %b} – {r['date'].max():%d %b %Y}")
    with k[1]:
        kpi("Attributed to resources", usd(named["cost"].sum()), "")
    with k[2]:
        kpi("No resource ID", usd(no_id), f"{no_id / tot * 100:.0f}% of resource-level cost" if tot else "")
    with k[3]:
        top1 = named.groupby("resource_id")["cost"].sum().sort_values(ascending=False)
        kpi("Most expensive resource", usd(top1.iloc[0]) if len(top1) else "–", (top1.index[0][:38] + "…") if len(top1) else "")
    t1, t2, t3 = st.tabs(["Top 20 resources", "Increases & movers", "Coverage by service"])
    with t1:
        agg = named.groupby(["resource_id", "service", "account", "environment"], as_index=False)["cost"].sum().sort_values("cost", ascending=False)
        ch = an.top_changes(named, ["resource_id", "service", "account"], ctx.latest, avg_window=7, top=0)
        ch = ch[["resource_id", "service", "account", "current", "baseline", "change_pct"]]
        agg = agg.merge(ch, on=["resource_id", "service", "account"], how="left")
        a, b = st.columns([1, 1])
        with a:
            hbar(agg, "resource_id", n=top_n, key="res_top_bar", height=max(300, 26 * top_n + 60))
        with b:
            pick = st.selectbox("Daily trend for resource", agg["resource_id"].head(top_n).tolist(), key="res_trend_pick")
            stacked_daily(named[named["resource_id"] == pick].assign(service=pick), "service", key="res_trend", height=300)
        table(agg.head(max(top_n, 20) if top_n <= 20 else top_n), "res_tbl", "top_resources",
              money=["cost", "current", "baseline"], spct=["change_pct"],
              rename={"resource_id": "Resource", "cost": "Cost (stored window)", "current": "Latest complete day",
                      "baseline": "Prior 7d avg/day", "change_pct": "Latest vs 7d avg"})
    with t2:
        mv = an.top_changes(named, ["resource_id", "service", "account"], ctx.latest, avg_window=7, top=25, min_abs=1.0)
        st.caption("Latest complete day versus the average of the previous 7 days (resource level).")
        table(mv, "res_mv", "resource_movers", money=["current", "baseline", "change"], spct=["change_pct"],
              rename={"current": "Latest day", "baseline": "Prior 7d avg", "change": "Change", "change_pct": "Change %"})
    with t3:
        st.caption("How much of each service's cost can be attributed to individual resources, for the same dates and accounts.")
        win = ctx.svc[(ctx.svc["date"] >= res["date"].min()) & (ctx.svc["date"] <= res["date"].max())]
        if sel_a != "All accounts":
            win = win[win["account"] == sel_a]
        svc_tot = win.groupby("service")["cost"].sum().rename("service_cost")
        res_named = named.groupby("service")["cost"].sum().rename("with_resource_id")
        res_noid = r[r["resource_id"] == NO_RESOURCE_ID].groupby("service")["cost"].sum().rename("no_resource_id")
        cov = pd.concat([svc_tot, res_named, res_noid], axis=1).fillna(0.0).reset_index().rename(columns={"index": "service"})
        cov["coverage_pct"] = cov["with_resource_id"] / cov["service_cost"].where(cov["service_cost"] > 0) * 100
        cov = cov.sort_values("service_cost", ascending=False)
        table(cov, "res_cov", "resource_coverage", money=["service_cost", "with_resource_id", "no_resource_id"],
              pct=["coverage_pct"], rename={"service_cost": "Service cost", "with_resource_id": "With resource ID",
                                            "no_resource_id": "No resource ID", "coverage_pct": "Coverage"})


# ================================================================= 7 trends
def aggregate_period(df: pd.DataFrame, gran: str) -> pd.DataFrame:
    d = df.copy()
    if gran == "Weekly":
        d["period"] = d["date"].dt.to_period("W-SUN").dt.start_time
    elif gran == "Monthly":
        d["period"] = d["date"].dt.to_period("M").dt.start_time
    else:
        d["period"] = d["date"]
    return d


def trends_page(ctx: Ctx):
    head(ctx, "Cost Trends", "Daily, weekly and monthly spend")
    if empty_state(ctx):
        return
    c = st.columns(4)
    gran = c[0].radio("Granularity", ["Daily", "Weekly", "Monthly"], horizontal=True, key="tr_gran")
    by = c[1].selectbox("Break down by", ["Total", "Environment", "Account", "Service", "Region"], key="tr_by")
    kind = c[2].selectbox("Chart", ["Bars", "Lines", "Area"], key="tr_kind")
    n = int(c[3].number_input("Top N", 3, 12, 7, key="tr_n"))
    colmap = {"Environment": "environment", "Account": "account", "Service": "service", "Region": "region"}
    base = ctx.reg if by == "Region" else ctx.svc
    if by == "Region":
        st.caption("Region data is a separate query and is not split by account/environment (date filter still applies).")
    d = aggregate_period(base, gran)
    if by == "Total":
        d = d.assign(series="Total spend")
        grp, fixed = "series", {"Total spend": PALETTE[0]}
    else:
        grp = colmap[by]
        d = fold_top(d, grp, n)
        fixed = ENV_COLORS if grp == "environment" else None
    kind_k = {"Bars": "bar", "Lines": "line", "Area": "area"}[kind]
    stacked_daily(d, grp, fixed, kind=kind_k, key="tr_chart", xcol="period", height=420)
    if gran != "Daily":
        st.caption("The first and last period may be partial (selected range / today's incomplete data).")
    piv = d.pivot_table(index="period", columns=grp, values="cost", aggfunc="sum", fill_value=0.0)
    piv["Total"] = piv.sum(axis=1)
    piv["Change vs previous period %"] = piv["Total"].pct_change() * 100
    out = piv.reset_index().sort_values("period", ascending=False)
    out["period"] = out["period"].dt.strftime("%Y-%m-%d")
    money = [c_ for c_ in out.columns if c_ not in ("period", "Change vs previous period %")]
    table(out, "tr_tbl", f"trend_{gran.lower()}", money=money, spct=["Change vs previous period %"])


# ============================================================= 8 anomalies
def anomalies_page(ctx: Ctx):
    head(ctx, "Cost Anomalies & Variations", "Unusual increases against each item's own recent baseline")
    t = ctx.cfg["thresholds"]
    latency_banner()
    st.caption(f"Rule: increase ≥ {t['service_pct_increase']}% AND ≥ {usd(t['service_min_abs_usd'])}/day over the {t['baseline_days']}-day "
               f"baseline average, and ≥ {t['z_score']}σ (service level). Resource level: ≥ {t['resource_pct_increase']}% and "
               f"≥ {usd(t['resource_min_abs_usd'])}. Organisation: ≥ {t['org_daily_pct_increase']}% and ≥ {usd(t['org_daily_min_abs_usd'])}. "
               "Edit thresholds under Email Notifications.")
    scope = ctx.svc_scope
    if scope.empty:
        st.info("No data.")
        return
    mode = st.radio("Detection window", ["Latest complete day", "Last 7 complete days"], horizontal=True, key="an_mode")
    ld = ctx.latest
    days = None if mode == "Latest complete day" else [ld - pd.Timedelta(days=i) for i in range(7)]
    a = ctx.anoms if days is None else an.detect_anomalies(scope, _res_scope(ctx), ctx.cfg, days=days)
    c = st.columns(4)
    with c[0]:
        kpi("Anomalies", str(len(a)), "in selected window")
    with c[1]:
        kpi("Critical", str(int((a["severity"] == "critical").sum()) if not a.empty else 0), "")
    with c[2]:
        svc_a = a[a["level"] == "Service"] if not a.empty else a
        kpi("Excess spend / day", usd(svc_a["change"].sum() if not svc_a.empty else 0.0), "service-level anomalies")
    with c[3]:
        kpi("Accounts affected", str(a.loc[a["account_id"] != "", "account"].nunique() if not a.empty else 0), "")
    st.write("")
    tot = an.daily_total(scope)
    if ld is not None:
        tot = tot.loc[:ld]   # today's partial day would look like a collapse
    mean = tot.shift(1).rolling(int(t["baseline_days"]), min_periods=int(t["min_history_days"])).mean()
    std = tot.shift(1).rolling(int(t["baseline_days"]), min_periods=int(t["min_history_days"])).std(ddof=0)
    lo_hi = tot.loc[ctx.start:ctx.end].index
    fig = go.Figure()
    up = (mean + 3 * std).loc[lo_hi]
    fig.add_trace(go.Scatter(x=lo_hi, y=up, line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=lo_hi, y=(mean - 3 * std).loc[lo_hi].clip(lower=0), fill="tonexty", line=dict(width=0),
                             fillcolor="rgba(37,125,224,.12)", name="Expected range (±3σ)", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=lo_hi, y=tot.loc[lo_hi], mode="lines", line=dict(color=PALETTE[0], width=2), name="Daily total",
                             hovertemplate="%{x|%d %b %Y}: $%{y:,.2f}<extra></extra>"))
    flagged = tot.loc[[d for d in lo_hi if not a.empty and (a[(a["level"] == "Organization")]["date"] == d).any()]]
    if len(flagged):
        fig.add_trace(go.Scatter(x=flagged.index, y=flagged.values, mode="markers", name="Org-level anomaly",
                                 marker=dict(color="#b91c1c", size=10, line=dict(color="white", width=2))))
    style(fig, 330)
    st.subheader("Organisation daily spend vs expected range")
    plot(fig, "an_org")
    st.subheader("Detected anomalies")
    if a.empty:
        st.success("No anomalies detected for this window under the current thresholds (or not enough history yet: "
                   f"at least {t['min_history_days']} days are required).")
    else:
        show = a.copy()
        show["severity"] = show["severity"].map(sev_label)
        show["date"] = show["date"].dt.strftime("%Y-%m-%d")
        table(show[["severity", "level", "date", "environment", "account", "service", "resource", "current", "baseline", "change", "change_pct", "message"]],
              "an_tbl", "anomalies", money=["current", "baseline", "change"], spct=["change_pct"])
        st.subheader("Inspect an anomaly")
        opt = a.reset_index(drop=True)
        sel = st.selectbox("Anomaly", opt.index, format_func=lambda i: f"{opt.loc[i, 'level']} · {opt.loc[i, 'account']} · {opt.loc[i, 'resource'] or opt.loc[i, 'service']} · {opt.loc[i, 'date']:%d %b}", key="an_pick")
        r = opt.loc[sel]
        if r["level"] == "Organization":
            s = tot
        elif r["level"] == "Service":
            s = an.daily_total(scope[(scope["account_id"] == r["account_id"]) & (scope["service"] == r["service"])])
        else:
            rr = _res_scope(ctx)
            s = an.daily_total(rr[(rr["account_id"] == r["account_id"]) & (rr["service"] == r["service"]) & (rr["resource_id"] == r["resource"])])
        if ld is not None:
            s = s.loc[max(s.index.min(), ld - pd.Timedelta(days=44)):ld]
        f2 = go.Figure(go.Bar(x=s.index, y=s.values, marker_color=[("#b91c1c" if d == r["date"] else PALETTE[0]) for d in s.index],
                              marker_cornerradius=3, hovertemplate="%{x|%d %b %Y}: $%{y:,.2f}<extra></extra>"))
        f2.add_hline(y=r["baseline"], line_dash="dash", line_color=MUTED_GREY, annotation_text=f"baseline {usd(r['baseline'], 2)}")
        style(f2, 300, legend=False)
        st.info(r["message"])
        plot(f2, "an_detail")
    st.subheader("Biggest movers: latest complete day vs previous day")
    a1, a2 = st.columns(2)
    with a1:
        st.markdown("**Services**")
        mv = an.top_changes(scope, ["service"], ld, compare_days=1, top=10, min_abs=1.0)
        table(mv, "mv_svc", "service_movers_dod", money=["current", "baseline", "change"], spct=["change_pct"], searchable=False, exports=False,
              rename={"baseline": "Previous day", "current": "Latest day"})
    with a2:
        st.markdown("**Accounts**")
        mv = an.top_changes(scope, ["account"], ld, compare_days=1, top=10, min_abs=1.0)
        table(mv, "mv_acc", "account_movers_dod", money=["current", "baseline", "change"], spct=["change_pct"], searchable=False, exports=False,
              rename={"baseline": "Previous day", "current": "Latest day"})
    st.subheader("Alert history (recorded by the 6-hour monitor)")
    hist = pd.read_sql("SELECT created_at, severity, kind, scope, message, emailed FROM alerts ORDER BY id DESC LIMIT 500", ctx.conn)
    if hist.empty:
        st.caption("No alerts recorded yet. Alerts are stored when the 6-hour job (or the 'Run alert check now' button) runs.")
    else:
        table(hist, "alert_hist", "alert_history")


MUTED_GREY = "#6b7280"


def _res_scope(ctx: Ctx) -> pd.DataFrame:
    r = ctx.frames["res"]
    ids = set(ctx.svc_scope["account_id"].unique())
    return r[r["account_id"].isin(ids)]


SLICES_NOTE = ("<b>Slices of the same total – do not add them together.</b> Tag, region, resource and Cost Category "
               "views each split the SAME service cost a different way; resource views include the "
               "'(no resource ID)' row so each service total reconciles.")


# ========================================================== 9 budget & gov
def budget_page(ctx: Ctx):
    head(ctx, "Budget & Governance", "Budget vs actual vs forecast – AWS Budgets (management account) is the source "
                                     "of truth; a config.json value appears only if you set it, labelled \"local target\"")
    raw = ctx.raw_cfg
    b = ctx.budgets
    for w in an.budget_warnings(b, ctx.frames.get("aws_budgets")):
        banner(w, "warn")
    if b.empty:
        st.info("No AWS cost budgets found. Create them in AWS Billing → Budgets (management account). Optionally set local targets below.")
    else:
        srcs = set(b["source"])
        if an.SOURCE_AWS in srcs:
            banner("Budget source: <b>AWS Budgets</b> – figures come from CalculatedSpend.ActualSpend / ForecastedSpend; "
                   "AWS refreshes them several times a day.", "info")
        if an.SOURCE_LOCAL in srcs:
            banner("Rows labelled <b>local target</b> are values you set in config.json – they are NOT AWS budgets.", "warn")
        c = st.columns(min(4, len(b)))
        for i, r in enumerate(b.head(4).to_dict("records")):
            with c[i]:
                kpi(f"{r['scope']}: {r['name']}", fmt_pct(r["utilization_pct"]),
                    f"{usd(r['mtd'])} of {usd(r['budget'])} · {r['status']}")
        st.write("")
        tt = b.copy()
        table(tt, "bud_tbl", "budget_status", money=["budget", "mtd", "forecast"], pct=["utilization_pct", "forecast_pct"],
              rename={"utilization_pct": "Used", "forecast_pct": "Forecast % of budget", "mtd": "Actual (period to date)",
                      "time_unit": "Period"}, searchable=False)
        org = b[(b["scope"] == "Organization") & (b["time_unit"] == "MONTHLY")]
        if not org.empty and not ctx.svc_scope.empty:
            today = an.today_utc()
            ms = today.replace(day=1)
            tot = an.daily_total(ctx.svc_scope).loc[ms:]
            dim = calendar.monthrange(today.year, today.month)[1]
            budget = float(org.iloc[0]["budget"])
            days = pd.date_range(ms, periods=dim)
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=days, y=[budget * (i + 1) / dim for i in range(dim)], name="Budget pace", line=dict(color=MUTED_GREY, dash="dash", width=2)))
            fig.add_trace(go.Scatter(x=tot.index, y=tot.cumsum(), name="Actual cumulative", line=dict(color=PALETTE[0], width=2.5)))
            fc = org.iloc[0]["forecast"]
            if fc is not None and not pd.isna(fc) and len(tot):
                fig.add_trace(go.Scatter(x=[tot.index.max(), days[-1]], y=[tot.cumsum().iloc[-1], fc], name="Run-rate forecast", line=dict(color=PALETTE[1], dash="dot", width=2)))
            fig.add_hline(y=budget, line_color="#b91c1c", annotation_text=f"Monthly budget {usd(budget)}")
            style(fig, 340)
            st.subheader("Organisation: cumulative spend vs budget")
            plot(fig, "bud_chart")

    st.subheader("Local targets (optional)")
    st.caption("Shown ONLY for values you set above 0, always labelled 'local target' next to (never instead of) AWS "
               "Budgets. Leave 0 for none. The warning / critical % below apply to AWS Budgets too.")
    with st.form("budget_form"):
        bud = raw["budgets"]
        c = st.columns(3)
        org = c[0].number_input(f"Organisation monthly budget ({moneyfmt.currency()})", 0.0, 1e9, float(bud.get("organization_monthly") or 0), 1000.0)
        prod = c[1].number_input(f"Production monthly budget ({moneyfmt.currency()})", 0.0, 1e9, float(bud["environment_monthly"].get(ENV_PROD, 0)), 1000.0)
        nonp = c[2].number_input(f"Non-Production monthly budget ({moneyfmt.currency()})", 0.0, 1e9, float(bud["environment_monthly"].get(ENV_NONPROD, 0)), 1000.0)
        c = st.columns(2)
        warn = c[0].number_input("Warning at % of budget", 1, 200, int(bud["warn_pct"]))
        crit = c[1].number_input("Critical at % of budget", 1, 300, int(bud["critical_pct"]))
        st.markdown("**Per-account monthly budgets** (leave 0 for none)")
        acc = ctx.frames["accounts"][["account_id", "account"]].copy()
        acc["monthly_budget"] = acc["account_id"].map(lambda a: float(bud.get("account_monthly", {}).get(a, 0)))
        ed = st.data_editor(acc, hide_index=True, disabled=["account_id", "account"], key="bud_acc_editor", **STRETCH,
                            column_config={"monthly_budget": st.column_config.NumberColumn(f"Monthly budget ({moneyfmt.currency()})", min_value=0, format=f"{moneyfmt.symbol()}%.0f")})
        if st.form_submit_button("Save budgets", type="primary"):
            raw["budgets"].update({"organization_monthly": org, "warn_pct": warn, "critical_pct": crit,
                                   "environment_monthly": {k: v for k, v in ((ENV_PROD, prod), (ENV_NONPROD, nonp)) if v > 0},
                                   "account_monthly": {r.account_id: r.monthly_budget for r in ed.itertuples() if r.monthly_budget > 0}})
            save_config(raw)
            st.success("Budgets saved.")
            st.rerun()

    st.subheader("Account classification: Production vs Non-Production")
    st.caption("Rule order: (1) explicit override → (2) value of the environment tag (dominant tagged value of the "
               "account's cost, last 30 days) → (3) account name contains a production keyword → (4) default. "
               "'decided_by' shows which rule won. Changes apply to every page and to the scheduled reports.")
    cl = raw["classification"]
    gov = raw["governance"]
    c = st.columns([1.2, 2, 1.4])
    env_key = c[0].text_input("Environment tag key", gov.get("environment_tag_key", "env"), key="cl_envkey",
                              help="A cost allocation tag (must be activated in Billing → Cost allocation tags).")
    kw = c[1].text_input("Production keywords (comma-separated, matched against whole words in account names)",
                         ", ".join(cl["production_keywords"]), key="cl_kw")
    dflt = c[2].selectbox("Default environment for unmatched accounts", list(ENVIRONMENTS), index=list(ENVIRONMENTS).index(cl["default_environment"]), key="cl_def")
    tv = gov.get("environment_tag_values", {})
    c = st.columns(2)
    prod_vals = c[0].text_input("Env tag values meaning Production", ", ".join(tv.get(ENV_PROD, [])), key="cl_tv_p")
    np_vals = c[1].text_input("Env tag values meaning Non-Production", ", ".join(tv.get(ENV_NONPROD, [])), key="cl_tv_n")
    accs = ctx.frames["accounts"].copy()
    accs["override"] = accs["account_id"].map(lambda a: cl["account_overrides"].get(a, ""))
    ed2 = st.data_editor(accs.rename(columns={"environment": "effective_environment", "rule": "decided_by"}), hide_index=True, key="cl_editor", **STRETCH,
                         disabled=["account_id", "account", "effective_environment", "decided_by", "env_tag_value"],
                         column_config={"override": st.column_config.SelectboxColumn("Override", options=["", ENV_PROD, ENV_NONPROD]),
                                        "env_tag_value": st.column_config.Column(f"'{gov.get('environment_tag_key', 'env')}' tag value")})
    if st.button("Save classification", type="primary", key="cl_save"):
        raw["classification"]["production_keywords"] = [x.strip() for x in kw.split(",") if x.strip()]
        raw["classification"]["default_environment"] = dflt
        raw["governance"]["environment_tag_key"] = env_key.strip()
        raw["governance"]["environment_tag_values"] = {
            ENV_PROD: [x.strip() for x in prod_vals.split(",") if x.strip()],
            ENV_NONPROD: [x.strip() for x in np_vals.split(",") if x.strip()]}
        raw["classification"]["account_overrides"] = {r.account_id: r.override for r in ed2.itertuples() if r.override}
        save_config(raw)
        st.success("Classification saved.")
        st.rerun()

    st.subheader("Governance checks")
    for chk in an.governance_checks(ctx.frames, ctx.cfg):
        st.markdown(f"{'✅' if chk['ok'] else '⚠️'} **{chk['check']}**  \n<span style='color:#6b7280;font-size:13px'>{chk['detail']}</span>", unsafe_allow_html=True)


# ============================================================ governance
def _keep_untagged_top(df: pd.DataFrame, col: str, n: int = 7) -> pd.DataFrame:
    """Top-n values plus the '(untagged)'/'(uncategorized)' line, which is never folded into 'Other'."""
    special = {UNTAGGED, UNCATEGORIZED}
    totals = df[~df[col].isin(special)].groupby(col)["cost"].sum().sort_values(ascending=False)
    keep = set(totals.head(n).index) | special
    out = df.copy()
    out[col] = out[col].where(out[col].isin(keep), "Other")
    return out


def governance_page(ctx: Ctx):
    head(ctx, "Governance", "Cost allocation tag coverage, untagged spend, Cost Categories and AWS Budgets "
                            "(budget vs actual vs forecast)")
    banner(SLICES_NOTE, "info")
    tags = ctx.tags if ctx.tags is not None else ctx.frames.get("tags", pd.DataFrame())
    cats = ctx.cats if ctx.cats is not None else ctx.frames.get("cats", pd.DataFrame())
    in_rng = (lambda d: d[(d["date"] >= ctx.start) & (d["date"] <= ctx.end)] if d is not None and not d.empty else d)
    tags_r, cats_r = in_rng(tags), in_rng(cats)
    min_cov = float(ctx.cfg.get("governance", {}).get("tag_coverage_min_pct", 80))
    cov = an.tag_coverage(tags_r)
    b = ctx.budgets
    tracked = ctx.cfg.get("governance", {}).get("tag_keys", [])

    c = st.columns(4)
    with c[0]:
        kpi("Tag keys with cost data", str(len(cov)), f"configured: {', '.join(tracked) or 'none (only the env tag)'}")
    with c[1]:
        if cov.empty:
            kpi("Lowest tag coverage", "–", "no tag data")
        else:
            worst = cov.sort_values("coverage_pct").iloc[0]
            kpi("Lowest tag coverage", fmt_pct(worst["coverage_pct"]), f"'{worst['tag_key']}' · target ≥ {min_cov:.0f}%")
    with c[2]:
        n_cat = cats_r["category"].nunique() if cats_r is not None and not cats_r.empty else 0
        kpi("Cost Categories", str(n_cat), "with cost in the selected range")
    with c[3]:
        aws_n = int((b["source"] == an.SOURCE_AWS).sum()) if not b.empty else 0
        acct_n = int((b["scope"] == "Account").sum()) if not b.empty else 0
        kpi("AWS cost budgets", str(aws_n), f"{acct_n} per-account" if aws_n else "none in AWS")
    st.write("")
    for w in an.budget_warnings(b, ctx.frames.get("aws_budgets")):
        banner(w, "warn")

    t1, t2, t3, t4, t5 = st.tabs(["Tag coverage", "Untagged spend", "Cost Categories", "Budget vs actual vs forecast",
                                  "Tag keys in Cost Explorer"])
    with t1:
        st.caption("Coverage = tagged cost ÷ total cost for the selected date range and filters. Cost with no value "
                   "for the tag is '(untagged)'. Alerts use the last 7 complete days. Only ACTIVATED cost allocation "
                   "tags have cost data, and only from the day they were activated.")
        if cov.empty:
            st.info("No tag cost data stored. Activate cost allocation tags (Billing and Cost Management → Cost "
                    "allocation tags), add them to governance.tag_keys in config.json, then fetch again. The "
                    "environment tag key is always tracked.")
        else:
            a, bcol = st.columns([2, 3])
            with a:
                d = cov.sort_values("coverage_pct")
                fig = go.Figure(go.Bar(x=d["coverage_pct"], y=d["tag_key"], orientation="h", marker_cornerradius=4,
                                       marker_color=[PALETTE[0] if v >= min_cov else "#b91c1c" for v in d["coverage_pct"]],
                                       hovertemplate="%{y}: %{x:.1f}% tagged<extra></extra>"))
                fig.add_vline(x=min_cov, line_dash="dash", line_color=MUTED_GREY, annotation_text=f"target {min_cov:.0f}%")
                style(fig, max(220, 40 * len(d) + 80), legend=False, money_axis=None)
                fig.update_xaxes(range=[0, 100], ticksuffix="%")
                plot(fig, "gov_cov")
            with bcol:
                key = st.selectbox("Tag key", cov["tag_key"].tolist(), key="gov_tag_key")
                tk = tags_r[tags_r["tag_key"] == key]
                stacked_daily(_keep_untagged_top(tk, "tag_value"), "tag_value", {UNTAGGED: OTHER_GREY_DARK},
                              kind="line", key="gov_tag_daily", height=320)
            table(cov, "gov_cov_tbl", "tag_coverage", money=["total", "tagged", "untagged"], pct=["coverage_pct"],
                  rename={"coverage_pct": "Coverage"}, searchable=False)
            st.markdown("**Coverage per account**")
            table(an.tag_coverage(tags_r, by_account=True), "gov_cov_acc", "tag_coverage_by_account",
                  money=["total", "tagged", "untagged"], pct=["coverage_pct"], rename={"coverage_pct": "Coverage"})
    with t2:
        un = an.top_untagged(tags_r, 50)
        if un.empty:
            st.success("No untagged spend for the tracked tag keys in the selected range.") if not cov.empty else \
                st.info("No tag cost data stored yet.")
        else:
            hbar(un.assign(label=un["tag_key"] + " · " + un["account"]), "label", "untagged_cost", n=15, key="gov_untag_bar")
            table(un, "gov_untag_tbl", "untagged_spend", money=["untagged_cost"])
    with t3:
        names = sorted(cats_r["category"].unique()) if cats_r is not None and not cats_r.empty else []
        if not names:
            st.info("No Cost Categories are defined yet. Create them in Billing and Cost Management → Cost Categories "
                    "(e.g. 'Business Unit'); they appear here after the next fetch.")
        else:
            cat = st.selectbox("Cost Category", names, key="gov_cat")
            split = an.category_split(cats_r[cats_r["category"] == cat])
            a, bcol = st.columns([2, 3])
            with a:
                fig = go.Figure(go.Pie(labels=split["value"], values=split["cost"].clip(lower=0), hole=.6, sort=False,
                                       marker=dict(colors=[OTHER_GREY_DARK if v == UNCATEGORIZED else PALETTE[i % len(PALETTE)]
                                                           for i, v in enumerate(split["value"])],
                                                   line=dict(color="white", width=2)),
                                       hovertemplate="%{label}: $%{value:,.2f}<extra></extra>"))
                style(fig, 320, money_axis=None)
                plot(fig, "gov_cat_pie")
            with bcol:
                cd = cats_r[cats_r["category"] == cat]
                stacked_daily(_keep_untagged_top(cd, "value"), "value", {UNCATEGORIZED: OTHER_GREY_DARK},
                              key="gov_cat_daily", height=320)
            table(split, "gov_cat_tbl", "cost_category_split", money=["cost"], pct=["share_pct"], searchable=False)
    with t4:
        if b.empty:
            st.info("No budgets: create cost budgets in AWS Budgets (management account), ideally one per account.")
        else:
            src = b["source"].iloc[0]
            st.caption("Source: " + ("AWS Budgets (budgets:DescribeBudgets – CalculatedSpend.ActualSpend / ForecastedSpend)"
                                     if src == an.SOURCE_AWS else "local targets from config.json – not AWS budgets"))
            d = b.head(25)
            fig = go.Figure()
            fig.add_trace(go.Bar(name="Budget", x=d["name"], y=d["budget"], marker_color=OTHER_GREY,
                                 hovertemplate="%{x}<br>Budget $%{y:,.0f}<extra></extra>"))
            fig.add_trace(go.Bar(name="Actual", x=d["name"], y=d["mtd"], marker_color=PALETTE[0],
                                 hovertemplate="%{x}<br>Actual $%{y:,.0f}<extra></extra>"))
            fig.add_trace(go.Bar(name="Forecast", x=d["name"], y=d["forecast"], marker_color=PALETTE[1],
                                 hovertemplate="%{x}<br>Forecast $%{y:,.0f}<extra></extra>"))
            fig.update_layout(barmode="group")
            style(fig, 360)
            plot(fig, "gov_budget_bar")
            table(b, "gov_bud_tbl", "budget_vs_actual_vs_forecast", money=["budget", "mtd", "forecast"],
                  pct=["utilization_pct", "forecast_pct"],
                  rename={"mtd": "Actual", "utilization_pct": "Used", "forecast_pct": "Forecast % of budget",
                          "time_unit": "Period"})
            aws_raw = ctx.frames.get("aws_budgets")
            if aws_raw is not None and not aws_raw.empty:
                with st.expander(f"All AWS budgets in the latest snapshot ({aws_raw['snapshot_date'].iloc[0]})"):
                    table(aws_raw.drop(columns=["fetched_at"]), "gov_bud_raw", "aws_budgets_snapshot",
                          money=["limit_amount", "actual", "forecast"])
    with t5:
        tk = ctx.frames.get("tag_keys")
        if tk is None or tk.empty:
            st.info("Tag keys are discovered with ce:GetTags and ce:ListCostAllocationTags during a fetch (once a day).")
        else:
            st.caption("'seen_in_cost_explorer' = Cost Explorer has cost data for the key in the last 30 days. "
                       "'status' = cost allocation tag activation (Active / Inactive; Unknown = no "
                       "ce:ListCostAllocationTags permission). Track a key by adding it to governance.tag_keys.")
            show = tk.copy()
            show["tracked"] = show["tag_key"].isin(set(tracked) | {ctx.cfg.get("governance", {}).get("environment_tag_key", "")})
            table(show, "gov_keys", "tag_keys")


OTHER_GREY_DARK = "#6b7280"


# ============================================================ 10 e-mail
def _lines(text: str) -> list[str]:
    return [x.strip() for x in text.replace(";", "\n").replace(",", "\n").splitlines() if x.strip()]


def email_page(ctx: Ctx):
    head(ctx, "Email Notifications", "Two automated schedules, configurable thresholds and recipients")
    raw = ctx.raw_cfg
    e = raw["email"]
    st.markdown("""
| Schedule | Job | Contents |
|---|---|---|
| **Every 6 hours** | `run_monitor.py alerts` | Fetch available data → compare spend → new anomalies, service variations, resource-level increases |
| **Every 12 hours** | `run_monitor.py report` | Overall spend, Prod vs Non-Prod, accounts, top 10 services, top 20 resources, budgets, anomalies, recommendations |
""")
    banner("<b>Latency reminder:</b> the 6-hour job <i>checks</i> every 6 hours, but AWS only refreshes Cost Explorer on its own "
           "schedule (at least once every 24 hours). Many runs will see unchanged data and, by default, send no e-mail "
           "when there is nothing new. Alerts are never repeated.", "warn")
    if ctx.demo:
        banner("Demo mode: you can test e-mails with synthetic data (subject is marked DEMO DATA). Scheduled jobs refuse to run in demo mode.", "demo")

    t1, t2, t3, t4 = st.tabs(["SMTP & recipients", "Alert thresholds", "Send / preview", "Scheduler & log"])
    with t1:
        with st.form("email_form"):
            c = st.columns(3)
            enabled = c[0].checkbox("Enable e-mail notifications", e["enabled"])
            host = c[1].text_input("SMTP host", e["smtp_host"], placeholder="smtp.office365.com")
            port = c[2].number_input("SMTP port", 1, 65535, int(e["smtp_port"]))
            c = st.columns(3)
            sec = c[0].selectbox("Security", ["starttls", "ssl", "none"], index=["starttls", "ssl", "none"].index(e["security"]))
            user = c[1].text_input("SMTP username", e["username"])
            pwd = c[2].text_input("SMTP password (leave blank to keep / use env var)", "", type="password")
            c = st.columns(2)
            frm = c[0].text_input("From address", e["from_addr"], placeholder="aws-cost@yourcompany.com")
            prefix = c[1].text_input("Subject prefix", e["subject_prefix"])
            r6 = st.text_area("6-hour alert recipients (one per line)", "\n".join(e["recipients_6h"]))
            r12 = st.text_area("12-hour report recipients (one per line)", "\n".join(e["recipients_12h"]))
            c = st.columns(3)
            only_new = c[0].checkbox("6-hour e-mail only when there are NEW alerts", e["send_6h_only_if_new_alerts"])
            attach = c[1].checkbox("Attach Excel workbook to 12-hour report", e["attach_excel_12h"])
            url = c[2].text_input("Dashboard URL shown in e-mails", e["dashboard_url"])
            st.caption("Password safety: prefer the Windows environment variable COSTGOV_SMTP_PASSWORD. A password typed here is stored in plain text in config.json.")
            if st.form_submit_button("Save e-mail settings", type="primary"):
                e.update({"enabled": enabled, "smtp_host": host.strip(), "smtp_port": int(port), "security": sec, "username": user.strip(),
                          "from_addr": frm.strip(), "subject_prefix": prefix, "recipients_6h": _lines(r6), "recipients_12h": _lines(r12),
                          "send_6h_only_if_new_alerts": only_new, "attach_excel_12h": attach, "dashboard_url": url.strip()})
                if pwd:
                    e["password"] = pwd
                save_config(raw)
                st.success("Saved.")
                st.rerun()
    with t2:
        t = raw["thresholds"]
        with st.form("thr_form"):
            st.markdown("**Service level** (account × service)")
            c = st.columns(4)
            s_pct = c[0].number_input("Increase ≥ %", 1, 1000, int(t["service_pct_increase"]))
            s_abs = c[1].number_input(f"and ≥ {moneyfmt.currency()}/day", 0.0, 1e6, float(t["service_min_abs_usd"]))
            z = c[2].number_input("and ≥ z-score", 0.0, 20.0, float(t["z_score"]), 0.5)
            crit = c[3].number_input("Critical multiplier", 1.0, 50.0, float(t["critical_multiplier"]))
            st.markdown("**Resource level**")
            c = st.columns(2)
            r_pct = c[0].number_input("Increase ≥ % ", 1, 5000, int(t["resource_pct_increase"]))
            r_abs = c[1].number_input(f"and ≥ {moneyfmt.currency()}/day ", 0.0, 1e6, float(t["resource_min_abs_usd"]))
            st.markdown("**Organisation total**")
            c = st.columns(2)
            o_pct = c[0].number_input("Increase ≥ %  ", 1, 1000, int(t["org_daily_pct_increase"]))
            o_abs = c[1].number_input(f"and ≥ {moneyfmt.currency()}/day  ", 0.0, 1e7, float(t["org_daily_min_abs_usd"]))
            st.markdown("**Baseline**")
            c = st.columns(3)
            bd = c[0].number_input("Baseline days", 3, 60, int(t["baseline_days"]))
            mh = c[1].number_input("Minimum history days", 2, 30, int(t["min_history_days"]))
            mx = c[2].number_input("Max alerts per e-mail", 1, 200, int(t["max_alerts_per_email"]))
            ign = st.checkbox("Ignore today's partial day (recommended)", t["ignore_today_partial"])
            if st.form_submit_button("Save thresholds", type="primary"):
                t.update({"service_pct_increase": s_pct, "service_min_abs_usd": s_abs, "z_score": z, "critical_multiplier": crit,
                          "resource_pct_increase": r_pct, "resource_min_abs_usd": r_abs, "org_daily_pct_increase": o_pct,
                          "org_daily_min_abs_usd": o_abs, "baseline_days": bd, "min_history_days": mh, "max_alerts_per_email": mx,
                          "ignore_today_partial": ign})
                save_config(raw)
                st.success("Thresholds saved.")
                st.rerun()
    report = build_report(ctx.frames, ctx.cfg)
    with t3:
        a, b = st.columns(2)
        with a:
            st.markdown("**6-hour alert e-mail**")
            sub, html6, _ = emailer.build_alert_email(report, report["anomalies"], ctx.cfg, demo=ctx.demo)
            st.caption(f"Subject: {sub}")
            if st.button("Preview 6-hour e-mail", key="pv6"):
                st.session_state["pv"] = html6
            if st.button("Send 6-hour e-mail now (all current anomalies)", key="send6"):
                _send_now(ctx, "alerts-6h", sub, html6, "6-hour alert", e["recipients_6h"], [])
            if st.button("Run full alert check now (stores alerts, sends only NEW)", key="run6"):
                with st.spinner("Running…"):
                    new = monitor.store_alerts(ctx.conn, report["anomalies"], report["budgets"], ctx.cfg, governance=report.get("governance"))
                    st.success(f"{len(new)} new alert(s) recorded." if len(new) else "No new alerts since the last check.")
                    if len(new):
                        s2, h2, t2_ = emailer.build_alert_email(report, new, ctx.cfg, demo=ctx.demo)
                        ok = _send_now(ctx, "alerts-6h", s2, h2, "6-hour alert", e["recipients_6h"], [], t2_)
                        if ok:
                            db.mark_alerts_emailed(ctx.conn, [int(i) for i in new["alert_id"]])
        with b:
            st.markdown("**12-hour management report**")
            sub12, html12, txt12 = emailer.build_report_email(report, ctx.cfg, demo=ctx.demo)
            st.caption(f"Subject: {sub12}")
            if st.button("Preview 12-hour report", key="pv12"):
                st.session_state["pv"] = html12
            if st.button("Send 12-hour report now", key="send12"):
                att = [("aws-cost-report.xlsx", report_to_excel(report), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")] if e["attach_excel_12h"] else []
                _send_now(ctx, "report-12h", sub12, html12, "12-hour report", e["recipients_12h"], att, txt12)
        if st.button("Send a short test e-mail", key="send_test"):
            _send_now(ctx, "test", f"{e['subject_prefix']} test e-mail", "<p>Test e-mail from the AWS Cost Governance Dashboard.</p>",
                      "test", e["recipients_6h"] or e["recipients_12h"], [])
        if st.session_state.get("pv"):
            st.markdown("**Preview**")
            render_html(st.session_state["pv"], 760)
    with t4:
        st.markdown("**Windows Task Scheduler**")
        st.markdown("Install both jobs by running `install_scheduled_tasks.bat` (see README). Task names:  \n"
                    "• `AWS Cost Governance - 6h Alerts`  \n• `AWS Cost Governance - 12h Report`")
        if os.name == "nt":
            if st.button("Check scheduled task status", key="chk_tasks"):
                for name in ("AWS Cost Governance - 6h Alerts", "AWS Cost Governance - 12h Report"):
                    try:
                        out = subprocess.run(["schtasks", "/Query", "/TN", name, "/FO", "LIST", "/V"], capture_output=True, text=True, timeout=20)
                        st.code(out.stdout or out.stderr)
                    except Exception as exc:
                        st.error(f"{name}: {exc}")
        else:
            st.caption("Task status check is available when the dashboard runs on Windows.")
        st.markdown("**E-mail log**")
        log = pd.read_sql("SELECT sent_at, kind, recipients, subject, status, error FROM email_log ORDER BY id DESC LIMIT 200", ctx.conn)
        if log.empty:
            st.caption("No e-mails sent yet.")
        else:
            table(log, "mail_log", "email_log")


def _send_now(ctx: Ctx, kind, subject, html_, label, recipients, attachments, text="") -> bool:
    if not ctx.raw_cfg["email"]["smtp_host"] or not recipients:
        st.error("Configure the SMTP host and at least one recipient first (SMTP & recipients tab).")
        return False
    try:
        emailer.send_email(ctx.cfg, subject, html_, text or subject, recipients, attachments)
        db.log_email(ctx.conn, kind, recipients, subject, "sent")
        st.success(f"{label} sent to {', '.join(recipients)}")
        return True
    except Exception as exc:
        db.log_email(ctx.conn, kind, recipients, subject, "failed", str(exc))
        st.error(f"Sending failed: {exc}")
        return False


# ========================================================== 11 reports
def reports_page(ctx: Ctx):
    head(ctx, "Reports & Exports", "Download the stored data and the management report")
    if empty_state(ctx):
        return
    report = build_report(ctx.frames, ctx.cfg)
    st.subheader("Management report")
    c = st.columns(3)
    c[0].download_button("⬇ Management report (Excel)", report_to_excel(report), "aws_cost_management_report.xlsx",
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="rep_xlsx", **STRETCH)
    _, html12, _ = emailer.build_report_email(report, ctx.cfg, demo=ctx.demo)
    c[1].download_button("⬇ 12-hour report (HTML)", html12.encode("utf-8"), "aws_cost_12h_report.html", "text/html", key="rep_html", **STRETCH)
    wb = df_to_excel({"Service daily": ctx.svc.assign(date=ctx.svc["date"]).drop(columns=[]), "Resource daily": ctx.res,
                      "Region daily": ctx.reg.drop(columns=[c_ for c_ in ("account_id", "account", "environment") if c_ in ctx.reg])})
    c[2].download_button("⬇ All filtered data (Excel)", wb, "aws_cost_data.xlsx",
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="rep_all", **STRETCH)
    st.subheader("Datasets (reflect the current sidebar filters)")
    ds = {
        "Daily cost: account × service": ctx.svc[["date", "environment", "account_id", "account", "service", "cost"]],
        "Daily cost: resource (last 14 days stored)": ctx.res[["date", "environment", "account_id", "account", "service", "resource_id", "cost"]] if not ctx.res.empty else ctx.res,
        "Daily cost: region × service": ctx.reg[["date", "region", "service", "cost"]] if not ctx.reg.empty else ctx.reg,
        "Current anomalies": ctx.anoms, "Budget status": ctx.budgets,
    }
    for label, df, cols in (("Daily cost: tag values", ctx.tags, ["date", "tag_key", "tag_value", "environment",
                                                                  "account_id", "account", "cost"]),
                            ("Daily cost: Cost Categories", ctx.cats, ["date", "category", "value", "environment",
                                                                       "account_id", "account", "cost"])):
        if df is not None:
            d = df[(df["date"] >= ctx.start) & (df["date"] <= ctx.end)] if not df.empty else df
            ds[label] = d[cols] if not d.empty else d
    aws_b = ctx.frames.get("aws_budgets")
    if aws_b is not None:
        ds["AWS Budgets: latest snapshot"] = aws_b
    for name, df in ds.items():
        with st.expander(f"{name} – {len(df):,} rows"):
            if df.empty:
                st.caption("Empty.")
                continue
            out = df.copy()
            for c_ in out.columns:
                if pd.api.types.is_datetime64_any_dtype(out[c_]):
                    out[c_] = out[c_].dt.strftime("%Y-%m-%d")
            st.dataframe(out.head(200), hide_index=True, **STRETCH)
            if len(out) > 200:
                st.caption("Preview of the first 200 rows - the download contains all rows.")
            download_buttons(out, name.lower().replace(" ", "_").replace(":", "").replace("×", "x").replace("(", "").replace(")", ""), f"ds_{name}")
    st.subheader("Collection history")
    runs = pd.read_sql("SELECT started_at, kind, status, api_calls, rows_service, rows_resource, data_changed, message FROM runs ORDER BY id DESC LIMIT 200", ctx.conn)
    if runs.empty:
        st.caption("No runs recorded yet.")
    else:
        st.caption("'data_changed' = 1 means the fetched figures differed from what was stored, i.e. AWS had published new/restated data since the previous fetch.")
        table(runs, "runs_tbl", "run_history")
