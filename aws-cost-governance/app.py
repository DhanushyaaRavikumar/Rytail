"""AWS Cost Governance Dashboard - Streamlit entry point.

Run with:  streamlit run app.py     (or run_dashboard.bat on Windows)
"""
import json
import os
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

st.set_page_config(page_title="AWS Cost Governance", page_icon="💠", layout="wide", initial_sidebar_state="expanded")

from costgov import analytics as an  # noqa: E402
from costgov import db, views  # noqa: E402   (costgov.demo is imported lazily, in demo mode only)
from costgov.aws_client import AwsError, CostExplorerClient, make_session  # noqa: E402
from costgov.collector import collect  # noqa: E402
from costgov import money  # noqa: E402
from costgov.config import VALID_METRICS, db_path, load_config, save_config, validate_config  # noqa: E402
from costgov.monitor import effective_config  # noqa: E402
from costgov.ui import STRETCH, banner, inject_css  # noqa: E402

inject_css()

SECTIONS = ["Executive Overview", "Production Cost", "Non-Production Cost", "Account-Level Analysis",
            "Service-Level Analysis", "Resource-Level Analysis", "Cost Trends", "Cost Anomalies",
            "Budget & Governance", "Governance", "Email Notifications", "Reports & Exports"]


def local(ts: str | None) -> str:
    if not ts:
        return "never"
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone().strftime("%d %b %Y %H:%M")
    except ValueError:
        return ts


def _mtime(path) -> float:
    return max((os.path.getmtime(p) for p in (str(path), f"{path}-wal") if os.path.exists(p)), default=0.0)


@st.cache_data(show_spinner=False)
def load_cached(db_file: str, mtime: float, cls_json: str) -> dict:
    conn = db.connect(db_file)
    try:
        return db.load_frames(conn, json.loads(cls_json))
    finally:
        conn.close()


raw_cfg = load_config()
_problems = validate_config(raw_cfg)
if _problems:
    st.title("Configuration error")
    for p in _problems:
        st.error(p)
    st.markdown("Fix `config.json` (or delete it to start again from `config.example.json`) and reload this page.")
    st.stop()
cfg = effective_config(raw_cfg)
is_demo = raw_cfg["mode"] == "demo"
conn = db.connect(db_path(raw_cfg))
if is_demo:
    from costgov import demo  # noqa: E402  - never imported in live mode
    demo.ensure_demo(conn)

# --------------------------------------------------------------------- sidebar
sb = st.sidebar
sb.markdown("### 💠 AWS Cost Governance")
sb.markdown(f"<span class='mode-badge {'demo' if is_demo else 'live'}' role='status' aria-label='Data mode'>"
            f"{'DEMO' if is_demo else 'LIVE'}</span>", unsafe_allow_html=True)
page = sb.radio("Navigate", SECTIONS, key="nav", label_visibility="collapsed")
sb.divider()

with sb.expander("⚙️ Data source & AWS connection", expanded=not is_demo and conn.execute("SELECT 1 FROM cost_service_daily LIMIT 1").fetchone() is None):
    choice = st.radio("Data source", ["Demo (sample data)", "Live (AWS)"], index=0 if is_demo else 1, key="mode_radio")
    want_demo = choice.startswith("Demo")
    if want_demo != is_demo:
        raw_cfg["mode"] = "demo" if want_demo else "live"
        save_config(raw_cfg)
        st.cache_data.clear()
        st.rerun()
    if is_demo:
        st.caption("Synthetic data in its own database. Nothing here comes from AWS.")
        if st.button("Regenerate demo data", **STRETCH):
            demo.generate(conn)
            st.cache_data.clear()
            st.rerun()
    else:
        aws = raw_cfg["aws"]
        prof = st.text_input("AWS CLI profile (blank = default credentials)", aws["profile"])
        use_org = st.checkbox("List accounts via AWS Organizations", aws["use_organizations"])
        credits = st.checkbox("Include credits & refunds in cost", aws["include_credits_refunds"])
        metric = st.selectbox("Cost metric", list(VALID_METRICS), index=list(VALID_METRICS).index(aws["metric"]),
                              key="metric_sel", help="Changing it makes the next fetch re-download history with the "
                                                     "new metric (metrics are never mixed).")
        if (prof, use_org, credits, metric) != (aws["profile"], aws["use_organizations"], aws["include_credits_refunds"],
                                                aws["metric"]):
            aws.update({"profile": prof.strip(), "use_organizations": use_org, "include_credits_refunds": credits,
                        "metric": metric})
            save_config(raw_cfg)
        st.caption("Credentials are read from the AWS credential chain (`aws configure --profile …`). They are never stored by this app.")
        if st.button("Test AWS connection", **STRETCH):
            try:
                client = CostExplorerClient(make_session(aws["profile"], aws["region"]), metric=aws["metric"],
                                            include_credits_refunds=credits)
                st.session_state["verify"] = client.verify()
            except AwsError as exc:
                st.session_state["verify"] = {"ok": False, "identity": None, "cost_explorer": False, "errors": [str(exc)],
                                              "checks": [{"status": "FAIL", "check": "sts:GetCallerIdentity",
                                                          "iam_action": "", "detail": str(exc)}]}
        v = st.session_state.get("verify")
        if v:
            if v.get("identity"):
                st.success(f"Authenticated as {v['identity']['Arn']}")
            for c in v.get("checks", []):
                st.markdown(f"{'✅' if c['status'] == 'PASS' else '❌'} **{c['status']}** `{c['check']}`  \n"
                            f"<span style='font-size:12px;color:#6b7280'>{c['detail']}</span>", unsafe_allow_html=True)
            passed = sum(c["status"] == "PASS" for c in v.get("checks", []))
            st.caption(f"{passed}/{len(v.get('checks', []))} checks passed. Each Cost Explorer request costs $0.01.")
        if st.button("Fetch latest data now", type="primary", **STRETCH):
            with st.status("Fetching from AWS Cost Explorer…", expanded=True) as status:
                try:
                    summary = collect(raw_cfg, conn, progress=st.write, run_kind="manual")
                    status.update(label="Fetch complete", state="complete")
                    st.session_state["last_fetch"] = summary
                    st.cache_data.clear()
                except AwsError as exc:
                    status.update(label="Fetch failed", state="error")
                    st.session_state["last_fetch"] = {"ok": False, "error": str(exc)}
        lf = st.session_state.get("last_fetch")
        if lf:
            if lf.get("ok"):
                st.success(f"{lf['service_rows']:,} service rows, {lf['resource_rows']:,} resource rows, {lf['api_calls']} API calls. "
                           + ("New/restated data found." if lf["data_changed"] else "AWS data unchanged since last fetch."))
                for w in lf["warnings"]:
                    st.warning(w)
            else:
                st.error(lf["error"])

fresh = db.data_freshness(conn)
_today_utc = datetime.now(timezone.utc).date().isoformat()
_latest = fresh["latest_usage_date"] or "–"
sb.caption(f"**Latest data day (UTC):** {_latest}{' (partial – today UTC)' if _latest == _today_utc else ''}  \n"
           f"**Last fetch:** {local(fresh['last_fetch'])}  \n**Data last changed:** {local(fresh['last_data_change'])}  \n"
           "AWS refreshes Cost Explorer about every 24 hours; today's UTC day is always partial.")

frames = load_cached(str(db_path(raw_cfg)), _mtime(db_path(raw_cfg)), json.dumps({"classification": cfg["classification"], "governance": cfg["governance"]}, sort_keys=True))
svc_all = frames["svc"]
meta = frames.get("meta") or {}
money.set_currency(meta.get("currency") or "USD")
active_metric = meta.get("metric") or raw_cfg["aws"]["metric"]
metric_line = f" &nbsp;·&nbsp; Cost metric: <b>{active_metric}</b> &nbsp;·&nbsp; Currency: <b>{money.currency()}</b>"

# ---------------------------------------------------------------- empty states
if is_demo:
    banner("<b>Demo data, not real costs.</b> Every number on every page is synthetic sample data (fake accounts and resources). "
           "Switch to <i>Live (AWS)</i> in the sidebar once your AWS access is set up." + metric_line, "demo")
else:
    banner("<b>LIVE</b> – figures come from AWS Cost Explorer via your read-only credentials. Cost Explorer data is "
           "delayed and restated by AWS." + metric_line, "live")
    if meta.get("metric") and meta["metric"] != raw_cfg["aws"]["metric"]:
        banner(f"Configured metric is <b>{raw_cfg['aws']['metric']}</b> but stored data is <b>{meta['metric']}</b>. "
               "The next fetch clears the old rows and back-fills history with the configured metric.", "warn")
    if len(meta.get("currencies", [])) > 1:
        banner(f"Stored data contains more than one currency ({', '.join(meta['currencies'])}); totals mix currencies.", "warn")

if svc_all.empty:
    st.title("No data yet: run backfill")
    st.markdown("""
Live mode is on, but no cost data has been fetched yet. Nothing is shown rather than anything being invented:
live mode reads only `data/costgov.db` and never shows synthetic numbers.

Run the first backfill in PowerShell: `.\\venv\\Scripts\\python.exe run_monitor.py backfill --profile costgov`
(or use **Fetch latest data now** in the sidebar).

1. Make sure AWS credentials exist on this computer (`aws configure --profile costgov`) and the IAM user has the read-only policy in `iam_policy.json`.
2. Open **⚙️ Data source & AWS connection** in the sidebar, enter the profile name and press **Test AWS connection**.
3. Press **Fetch latest data now** (first run pulls the configured history, default 90 days, plus the last 14 days of resource detail).
4. Enable **Resource-level data** in AWS *Billing and Cost Management → Cost Management preferences* for resource detail (allow up to 48 hours).

Prefer to explore first? Choose **Demo (sample data)** in the same panel.
""")
    st.stop()

# --------------------------------------------------------------------- filters
sb.divider()
sb.markdown("**Filters**")
max_date = svc_all["date"].max()
preset = sb.selectbox("Date range", ["Last 7 days", "Last 14 days", "Last 30 days", "Last 60 days", "Last 90 days",
                                     "Month to date", "All stored data", "Custom"], index=2, key="preset")
min_date = svc_all["date"].min()
if preset == "Custom":
    rng = sb.date_input("Custom range", (max(min_date, max_date - pd.Timedelta(days=29)).date(), max_date.date()),
                        min_value=min_date.date(), max_value=max_date.date(), key="custom_rng")
    if isinstance(rng, tuple) and len(rng) == 2:
        start, end = pd.Timestamp(rng[0]), pd.Timestamp(rng[1])
    else:
        start, end = max(min_date, max_date - pd.Timedelta(days=29)), max_date
elif preset == "Month to date":
    start, end = max(min_date, an.today_utc().replace(day=1)), max_date
elif preset == "All stored data":
    start, end = min_date, max_date
else:
    days = int(preset.split()[1])
    start, end = max(min_date, max_date - pd.Timedelta(days=days - 1)), max_date
envs = sb.multiselect("Environment", ["Production", "Non-Production"], default=["Production", "Non-Production"], key="f_env")
acct_opts = sorted(frames["accounts"]["account"].unique())
accts = sb.multiselect("Accounts", acct_opts, default=[], placeholder="All accounts", key="f_acct")


def scope(df: pd.DataFrame) -> pd.DataFrame:
    if "environment" not in df:
        return df
    df = df[df["environment"].isin(envs)]
    return df[df["account"].isin(accts)] if accts else df


svc_scope = scope(svc_all)
res_scope_all = scope(frames["res"])
inrange = lambda d: d[(d["date"] >= start) & (d["date"] <= end)]  # noqa: E731
ctx = views.Ctx(
    cfg=cfg, raw_cfg=raw_cfg, conn=conn, frames=frames, demo=is_demo, start=start, end=end,
    svc_scope=svc_scope, svc=inrange(svc_scope), res=inrange(res_scope_all), reg=inrange(frames["reg"]),
    latest=an.latest_complete_date(svc_scope, cfg), k=an.kpis(svc_scope, cfg),
    anoms=an.detect_anomalies(svc_scope, res_scope_all, cfg),
    budgets=an.budget_status(svc_all, cfg, aws_budgets=frames["aws_budgets"]),
    tags=scope(frames["tags"]), cats=scope(frames["cats"]))
sb.caption("Budgets always use all accounts (filters do not apply to them).")

DISPATCH = {
    "Executive Overview": views.executive,
    "Production Cost": lambda c: views.env_page(c, "Production"),
    "Non-Production Cost": lambda c: views.env_page(c, "Non-Production"),
    "Account-Level Analysis": views.accounts_page,
    "Service-Level Analysis": views.services_page,
    "Resource-Level Analysis": views.resources_page,
    "Cost Trends": views.trends_page,
    "Cost Anomalies": views.anomalies_page,
    "Budget & Governance": views.budget_page,
    "Governance": views.governance_page,
    "Email Notifications": views.email_page,
    "Reports & Exports": views.reports_page,
}
DISPATCH[page](ctx)
