"""Rytail AWS Billing dashboard (Streamlit).

Run locally:   streamlit run billing_app.py
Deploy:        Streamlit Community Cloud, main file = billing_app.py (see README "Rytail billing dashboard").

"Project" = AWS account. Data comes live from Cost Explorer (read-only, cached 6 h) using the keys in
Streamlit secrets; without keys the app shows clearly labelled demo data.
"""
from __future__ import annotations

import hmac
import html
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from costgov import billing as b

APP_TITLE = "Rytail Billing"
PURPLE = "#6d28d9"
PURPLE_DARK = "#4c1d95"
PURPLE_SOFT = "#f3effd"
ORANGE = "#ea8a1a"
INK = "#111827"
MUTED = "#6b7280"
GRID = "#eef0f4"
CACHE_TTL = 6 * 3600
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
PAGES = [
    ("Analytics", "dashboard", "Dashboard", ":material/dashboard:"),
    ("Analytics", "monthly", "Monthly Trends", ":material/calendar_month:"),
    ("Analytics", "daily", "Daily Cost", ":material/schedule:"),
    ("Infrastructure", "services", "Cost by Service", ":material/stacks:"),
]

def _svg(path: str, size: int = 18) -> str:
    """Inline lucide-style icon (decorative)."""
    return (f"<svg xmlns='http://www.w3.org/2000/svg' width='{size}' height='{size}' viewBox='0 0 24 24' fill='none' "
            f"stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>{path}</svg>")


ICON = {
    "card": _svg("<rect width='20' height='14' x='2' y='5' rx='2'/><line x1='2' x2='22' y1='10' y2='10'/>"),
    "receipt": _svg("<path d='M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z'/>"
                    "<path d='M16 8h-6a2 2 0 1 0 0 4h4a2 2 0 1 1 0 4H8'/><path d='M12 17.5v-11'/>"),
    "up": _svg("<polyline points='22 7 13.5 15.5 8.5 10.5 2 17'/><polyline points='16 7 22 7 22 13'/>"),
    "down": _svg("<polyline points='22 17 13.5 8.5 8.5 13.5 2 7'/><polyline points='16 17 22 17 22 11'/>"),
    "calendar": _svg("<rect width='18' height='18' x='3' y='4' rx='2'/><line x1='16' x2='16' y1='2' y2='6'/>"
                     "<line x1='8' x2='8' y1='2' y2='6'/><line x1='3' x2='21' y1='10' y2='10'/>"),
    "filter": _svg("<polygon points='22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3'/>", 15),
    "file": _svg("<path d='M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z'/><path d='M14 2v4a2 2 0 0 0 2 2h4'/>", 15),
}

st.set_page_config(page_title=APP_TITLE, page_icon=":material/receipt_long:", layout="wide",
                   initial_sidebar_state="expanded")

CSS = f"""
<style>
:root {{ --p:{PURPLE}; --pd:{PURPLE_DARK}; --ps:{PURPLE_SOFT}; --ink:{INK}; --muted:{MUTED}; }}
html, body, [class*="css"], .stApp {{ font-family: Inter, "Segoe UI", system-ui, -apple-system, sans-serif; }}
.stApp {{ background:#fbfaff; }}
.block-container {{ padding-top:1.2rem; padding-bottom:3rem; max-width:1500px; }}
header[data-testid="stHeader"] {{ background:transparent; }}
section[data-testid="stSidebar"] {{ background:#ffffff; border-right:1px solid #ece9f5; }}
.brand {{ display:flex; align-items:center; gap:.6rem; padding:.4rem .2rem 1rem; border-bottom:1px solid #ece9f5; margin-bottom:.8rem; }}
.brand-mark {{ width:38px; height:38px; border-radius:10px; background:linear-gradient(135deg,var(--p),{ORANGE});
  color:#fff; font-weight:800; display:flex; align-items:center; justify-content:center; font-size:1.05rem; }}
.brand-name {{ font-weight:800; letter-spacing:.06em; color:var(--pd); font-size:1.05rem; line-height:1.1; }}
.brand-sub {{ font-size:.62rem; letter-spacing:.22em; color:{ORANGE}; font-weight:700; }}
.nav-label {{ font-size:.7rem; font-weight:700; letter-spacing:.12em; color:var(--muted); margin:.9rem 0 .3rem .4rem; text-transform:uppercase; }}
section[data-testid="stSidebar"] .stButton button {{ justify-content:flex-start; border:0; background:transparent;
  color:#374151; font-weight:500; padding:.55rem .8rem; border-radius:10px; box-shadow:none; }}
section[data-testid="stSidebar"] .stButton button > div,
section[data-testid="stSidebar"] .stButton button p {{ justify-content:flex-start; text-align:left; width:100%; }}
section[data-testid="stSidebar"] .stButton button:hover {{ background:var(--ps); color:var(--pd); }}
section[data-testid="stSidebar"] .stButton button[kind="primary"] {{ background:var(--ps); color:var(--p); font-weight:650; }}
section[data-testid="stSidebar"] .stButton button:focus-visible {{ outline:2px solid var(--p); outline-offset:2px; }}
.topbar {{ display:flex; align-items:flex-end; gap:2rem; margin-bottom:.2rem; }}
.topbar h1 {{ font-size:1.65rem; font-weight:800; color:var(--ink); margin:0; padding:0; }}
.topbar .tab {{ font-weight:600; color:var(--ink); border-bottom:3px solid #c4b5fd; padding:0 .4rem .35rem; font-size:.95rem; }}
.topbar .mode {{ font-size:.72rem; font-weight:700; padding:.15rem .55rem; border-radius:999px; margin-bottom:.4rem; }}
.mode.demo {{ background:#fff7ed; color:#9a3412; border:1px solid #fdba74; }}
.mode.live {{ background:#ecfdf5; color:#065f46; border:1px solid #6ee7b7; }}
.demo-banner {{ border:1px solid #fdba74; background:#fffbf5; border-radius:12px; padding:.7rem 1rem; color:#7c2d12; font-size:.9rem; margin:.6rem 0 1rem; }}
.filters-chip {{ display:inline-flex; align-items:center; gap:.35rem; background:var(--ps); color:var(--p); font-weight:650;
  border-radius:8px; padding:.45rem .7rem; margin-top:1.75rem; font-size:.88rem; white-space:nowrap; }}
div[data-testid="stVerticalBlockBorderWrapper"] {{ background:#fff; border-radius:16px !important; border-color:#ebe7f3 !important; }}
.kpi {{ background:#fff; border:1px solid #ebe7f3; border-radius:16px; padding:1.1rem 1.2rem 1rem; height:100%;
  box-shadow:0 1px 2px rgba(17,24,39,.04); }}
.kpi-head {{ display:flex; align-items:center; gap:.7rem; }}
.kpi-icon {{ width:36px; height:36px; border-radius:10px; background:var(--ps); color:var(--p); display:flex; align-items:center;
  justify-content:center; font-size:1.05rem; }}
.kpi-label {{ font-size:.76rem; font-weight:700; letter-spacing:.08em; color:#374151; text-transform:uppercase; flex:1; }}
.chip {{ font-size:.72rem; font-weight:700; padding:.15rem .5rem; border-radius:6px; white-space:nowrap; }}
.chip.purple {{ background:var(--ps); color:var(--p); }}
.chip.good {{ background:#ecfdf5; color:#047857; }}
.chip.bad {{ background:#fef2f2; color:#b91c1c; }}
.chip.neutral {{ background:#f3f4f6; color:#374151; }}
.kpi-value {{ font-size:1.85rem; font-weight:800; color:var(--ink); margin:.7rem 0 .3rem; letter-spacing:-.01em; font-variant-numeric:tabular-nums; }}
.kpi-cap {{ font-size:.8rem; color:var(--muted); }}
.card-title {{ font-weight:700; color:var(--ink); font-size:1.02rem; margin:0; }}
.card-sub {{ color:var(--muted); font-size:.82rem; margin:.1rem 0 .4rem; }}
.note {{ color:var(--muted); font-size:.8rem; }}
.stDownloadButton button {{ background:var(--p); color:#fff; border:0; border-radius:10px; font-weight:650; padding:.55rem 1.1rem; }}
.stDownloadButton button:hover {{ background:var(--pd); color:#fff; }}
</style>
"""


# ----------------------------------------------------------------------------- secrets & data
def _secrets() -> dict:
    try:
        return {k: st.secrets[k] for k in st.secrets}
    except Exception:  # no secrets.toml (local demo)
        return {}


def _password_gate(secrets: dict) -> None:
    """Optional shared password (secrets: app_password). Use Community Cloud viewer allow-lists too."""
    expected = str(secrets.get("app_password") or "")
    if not expected or st.session_state.get("auth_ok"):
        return
    st.markdown(CSS, unsafe_allow_html=True)
    st.title(APP_TITLE)
    with st.form("login"):
        pw = st.text_input("Password", type="password")
        ok = st.form_submit_button("Sign in", type="primary")
    if ok:
        if hmac.compare_digest(pw.encode(), expected.encode()):
            st.session_state["auth_ok"] = True
            st.rerun()
        st.error("Wrong password.")
    st.stop()


@st.cache_data(ttl=CACHE_TTL, show_spinner="Loading costs from AWS Cost Explorer…")
def load(today_iso: str, nonce: int) -> b.Dataset:
    """Cached for 6 h for all viewers (Cost Explorer data refreshes about once a day; each page is billed $0.01)."""
    secrets = _secrets()
    aws = secrets.get("aws") or {}
    today = date.fromisoformat(today_iso)
    names = {str(k): str(v) for k, v in (secrets.get("project_names") or {}).items()}
    rate = secrets.get("usd_to_inr_rate")
    if not (aws.get("access_key_id") and aws.get("secret_access_key")):
        ds = b.load_dataset(today, None)
    else:
        keys = (aws["access_key_id"], aws["secret_access_key"], aws.get("session_token"))
        ce = b.make_client("ce", *keys)
        if not names:
            names = b.account_names_from_org(b.make_client("organizations", *keys))
        ds = b.load_dataset(today, ce, months=int(secrets.get("months", 12)), days=int(secrets.get("daily_days", 90)),
                            inr_rate=float(rate) if rate else None, names=names)
    ds.loaded_at = datetime.now(timezone.utc).strftime("%d %b %Y %H:%M")
    return ds


# ----------------------------------------------------------------------------- UI pieces
def money(v, decimals: int = 2) -> str:
    return b.format_money(v, st.session_state.get("_currency", "INR"), decimals)


def sidebar() -> str:
    page = st.session_state.setdefault("page", "dashboard")
    with st.sidebar:
        st.markdown("<div class='brand'><div class='brand-mark' aria-hidden='true'>R</div><div>"
                    "<div class='brand-name'>RYTAIL</div><div class='brand-sub'>AWS BILLING</div></div></div>",
                    unsafe_allow_html=True)
        section = None
        for sec, key, label, icon in PAGES:
            if sec != section:
                st.markdown(f"<div class='nav-label'>{sec}</div>", unsafe_allow_html=True)
                section = sec
            if st.button(label, key=f"nav_{key}", icon=icon, width="stretch",
                         type="primary" if page == key else "secondary"):
                st.session_state["page"] = key
                st.rerun()
        st.markdown("<div style='height:1.2rem'></div>", unsafe_allow_html=True)
        if st.button("Refresh data", key="refresh", icon=":material/refresh:", width="stretch",
                     help="Reload from Cost Explorer now (otherwise cached for 6 hours; each request costs $0.01)."):
            st.session_state["nonce"] = st.session_state.get("nonce", 0) + 1
            load.clear()
            st.rerun()
    return page


def filter_bar(ds: b.Dataset) -> b.Filters:
    data = pd.concat([ds.monthly, ds.daily], ignore_index=True)
    with st.container(border=True):
        c0, c1, c2, c3, c4, c5 = st.columns([0.8, 1.4, 1.6, 1.1, 1.0, 1.4], vertical_alignment="bottom")
        c0.markdown(f"<span class='filters-chip'>{ICON['filter']} Filters</span>", unsafe_allow_html=True)
        accounts = ["All Projects"] + b.options(data["account"])
        services = ["All Services"] + b.options(data["service"])
        years = ["All Years"] + [str(y) for y in b.options(data["period"].dt.year)][::-1]
        acc = c1.selectbox("Project", accounts, key="f_project")
        svc = c2.selectbox("Service", services, key="f_service")
        mon = c3.selectbox("Month", ["All Months"] + MONTHS, key="f_month")
        yr = c4.selectbox("Year", years, key="f_year")
        lo = ds.daily_min or ds.today
        presets = {"All Dates": None, "Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90, "Custom range…": -1}
        choice = c5.selectbox("Date", list(presets), key="f_date")
        rng = None
        days = presets[choice]
        if days == -1:
            picked = st.date_input("Date range (UTC)", value=(max(lo, ds.today - timedelta(days=29)), ds.today),
                                   min_value=lo, max_value=ds.today, key="f_range", format="DD/MM/YYYY")
            if isinstance(picked, (tuple, list)) and len(picked) == 2:
                rng = (picked[0], picked[1])
        elif days:
            rng = (max(lo, ds.today - timedelta(days=days - 1)), ds.today)
        if rng:
            st.caption(f"Daily data is available from {lo:%d %b %Y} (last {len(ds.daily['period'].unique())} days).")
    return b.Filters(
        account=None if acc == "All Projects" else acc,
        service=None if svc == "All Services" else svc,
        month=None if mon == "All Months" else MONTHS.index(mon) + 1,
        year=None if yr == "All Years" else int(yr),
        date_range=rng,
    )


def kpi(icon: str, label: str, value: str, caption: str, chip: str, chip_cls: str = "purple") -> str:
    return (f"<div class='kpi' role='group' aria-label='{html.escape(label)}'><div class='kpi-head'>"
            f"<div class='kpi-icon' aria-hidden='true'>{icon}</div><div class='kpi-label'>{html.escape(label)}</div>"
            f"<span class='chip {chip_cls}'>{html.escape(chip)}</span></div>"
            f"<div class='kpi-value'>{html.escape(value)}</div><div class='kpi-cap'>{html.escape(caption)}</div></div>")


def card_header(title: str, sub: str = "") -> None:
    st.markdown(f"<p class='card-title'>{html.escape(title)}</p>" + (f"<p class='card-sub'>{html.escape(sub)}</p>" if sub else ""),
                unsafe_allow_html=True)


def base_layout(fig: go.Figure, height: int) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=8, r=16, t=16, b=8), plot_bgcolor="#fff", paper_bgcolor="#fff",
        font=dict(family="Inter, Segoe UI, sans-serif", size=12, color="#374151"), showlegend=False,
        hoverlabel=dict(bgcolor="#fff", bordercolor="#e5e7eb", font=dict(color=INK, size=12)),
        bargap=0.35,
    )
    fig.update_xaxes(showgrid=False, linecolor="#e5e7eb", ticks="", tickfont=dict(color=MUTED))
    fig.update_yaxes(gridcolor=GRID, zeroline=False, tickfont=dict(color=MUTED))
    return fig


CHART_CONFIG = {"displayModeBar": False, "responsive": True}


def money_ticks(max_value: float, currency: str, n: int = 5) -> dict:
    """Axis ticks in the bill's own units (L / Cr for INR) instead of plotly's k / M."""
    if not max_value or max_value <= 0:
        return {}
    raw = max_value / n
    mag = 10 ** int(f"{raw:e}".split("e")[1])
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    vals = [i * step for i in range(int(max_value // step) + 2)]
    return dict(tickvals=vals, ticktext=[b.format_compact(v, currency) for v in vals])


def table(df: pd.DataFrame, money_cols: list[str], label: str = "View as table") -> None:
    with st.expander(label):
        out = df.copy()
        for c in money_cols:
            out[c] = out[c].map(money)
        st.dataframe(out, hide_index=True, width="stretch")


def empty(msg: str = "No cost for these filters.") -> None:
    st.info(msg, icon=":material/info:")


# ----------------------------------------------------------------------------- charts
def monthly_chart(series: pd.Series, currency: str, partial: pd.Period | None) -> go.Figure:
    x = [p.strftime("%b %Y") if len({q.year for q in series.index}) > 1 else p.strftime("%b") for p in series.index]
    y = series.values.astype(float)
    labels = [b.format_compact(v, currency) + ("*" if p == partial else "") for p, v in zip(series.index, y)]
    hover = [money(v) + (" · month to date (partial)" if p == partial else "") for p, v in zip(series.index, y)]
    fig = go.Figure()
    fig.add_bar(x=x, y=y, marker=dict(color=PURPLE, cornerradius=4), text=labels, textposition="outside",
                textfont=dict(color=INK, size=11), cliponaxis=False, customdata=hover,
                hovertemplate="%{x}<br><b>%{customdata}</b><extra></extra>", name="Monthly cost")
    fig.add_scatter(x=x, y=y, mode="lines+markers", line=dict(color=ORANGE, width=2, shape="spline"),
                    marker=dict(size=8, color=ORANGE, line=dict(color="#fff", width=2)), hoverinfo="skip", name="Trend")
    fig.update_yaxes(rangemode="tozero", range=[0, float(y.max()) * 1.12], **money_ticks(float(y.max()), currency))
    return base_layout(fig, 380)


def ranking_chart(df: pd.DataFrame, col: str, currency: str, top: int = 15) -> go.Figure:
    d = df.head(top).iloc[::-1]
    fig = go.Figure(go.Bar(
        x=d["amount"], y=d[col], orientation="h", marker=dict(color=PURPLE, cornerradius=4),
        text=[b.format_money(v, currency, 2).lstrip("₹$") for v in d["amount"]], textposition="outside",
        textfont=dict(color=INK, size=11), cliponaxis=False, customdata=[money(v) for v in d["amount"]],
        hovertemplate="%{y}<br><b>%{customdata}</b><extra></extra>",
    ))
    fig.update_xaxes(showgrid=True, gridcolor=GRID, rangemode="tozero", **money_ticks(float(d["amount"].max()), currency, 4))
    fig.update_yaxes(gridcolor="rgba(0,0,0,0)", automargin=True, tickfont=dict(color=PURPLE_DARK, size=12))
    fig = base_layout(fig, max(220, 38 * len(d) + 60))
    fig.update_layout(margin=dict(l=8, r=90, t=8, b=8), bargap=0.3)
    return fig


def stacked_net_tax(rows: pd.DataFrame) -> go.Figure:
    x = rows["m"].map(lambda m: m.strftime("%b %y"))
    fig = go.Figure()
    fig.add_bar(x=x, y=rows["net"], name="Net (before tax)", marker=dict(color=PURPLE, line=dict(color="#fff", width=2)),
                customdata=rows["net"].map(money), hovertemplate="%{x}<br>Net: <b>%{customdata}</b><extra></extra>")
    fig.add_bar(x=x, y=rows["tax"], name="Tax", marker=dict(color=ORANGE, cornerradius=4, line=dict(color="#fff", width=2)),
                customdata=rows["tax"].map(money), hovertemplate="%{x}<br>Tax: <b>%{customdata}</b><extra></extra>")
    fig = base_layout(fig, 380)
    fig.update_layout(barmode="stack", showlegend=True,
                      legend=dict(orientation="h", y=1.08, x=0, traceorder="normal", font=dict(color="#374151")))
    fig.update_xaxes(tickangle=0)
    fig.update_yaxes(**money_ticks(float(rows["overall"].max()), st.session_state.get("_currency", "INR")))
    return fig


def daily_chart(s: pd.Series, today: date) -> go.Figure:
    fig = go.Figure()
    fig.add_scatter(x=s.index, y=s.values, mode="lines", line=dict(color=PURPLE, width=2), fill="tozeroy",
                    fillcolor="rgba(109,40,217,.08)", customdata=[money(v) for v in s.values],
                    hovertemplate="%{x|%d %b %Y}<br><b>%{customdata}</b><extra></extra>")
    if len(s) and s.index.max().date() == today:
        fig.add_vline(x=pd.Timestamp(today), line=dict(color=MUTED, dash="dot", width=1))
        fig.add_annotation(x=pd.Timestamp(today), y=1, yref="paper", text="today (partial)", showarrow=False,
                           xanchor="right", font=dict(color=MUTED, size=11))
    fig.update_yaxes(rangemode="tozero", **money_ticks(float(s.max()), st.session_state.get("_currency", "INR")))
    fig = base_layout(fig, 360)
    fig.update_layout(hovermode="x unified")
    return fig


# ----------------------------------------------------------------------------- pages
def page_dashboard(ds: b.Dataset, f: b.Filters) -> None:
    cur = ds.currency
    df = b.scoped(ds, f)
    overall, net, tax = b.split_tax(df)
    n_projects = df.loc[df["amount"] > 0, "account"].nunique()
    growth = b.mom_growth(b.apply_filters(ds.monthly, b.Filters(f.account, f.service), use_dates=False), ds.today)

    c1, c2, c3 = st.columns(3)
    c1.markdown(kpi(ICON["card"], "Overall cost", money(overall), f"Including tax · across {n_projects} active project"
                    + ("s" if n_projects != 1 else ""), "Incl. Tax"), unsafe_allow_html=True)
    c2.markdown(kpi(ICON["receipt"], "Net cost", money(net), f"Before tax · tax {money(tax)}", "Before Tax"), unsafe_allow_html=True)
    if growth.change is None:
        c3.markdown(kpi(ICON["up"], "MoM growth", "–", growth.label, "n/a", "neutral"), unsafe_allow_html=True)
    else:
        down = growth.change < 0
        chip = ("↓ " if down else "↑ ") + (f"{growth.pct:+.1f}%" if growth.pct is not None else "new")
        cap = growth.label + (f" · {growth.note}" if growth.note else "")
        c3.markdown(kpi(ICON["down"] if down else ICON["up"], "MoM growth", money(growth.change), cap, chip, "good" if down else "bad"),
                    unsafe_allow_html=True)
    st.markdown("<div style='height:1rem'></div>", unsafe_allow_html=True)

    left, right = st.columns([1.15, 1])
    with left, st.container(border=True):
        card_header("Monthly Cost Trends", "Historical billing trajectory (incl. tax)")
        series = b.monthly_totals(df)
        if series.empty:
            empty()
        else:
            current = pd.Period(ds.today, "M")
            st.plotly_chart(monthly_chart(series, cur, current if current in series.index else None),
                            config=CHART_CONFIG, width="stretch", key="monthly_chart")
            if current in series.index:
                st.markdown(f"<span class='note'>* {current.strftime('%b')} is month to date (partial).</span>",
                            unsafe_allow_html=True)
            table(pd.DataFrame({"Month": [p.strftime("%b %Y") for p in series.index], "Cost": series.values}), ["Cost"])
    with right, st.container(border=True):
        by_proj = b.by_dimension(df, "account")
        card_header("Project Cost Breakdown", f"{len(by_proj)} project{'s' if len(by_proj) != 1 else ''} · click a bar to see its services")
        if by_proj.empty:
            empty()
            selected = None
        else:
            event = st.plotly_chart(ranking_chart(by_proj, "account", cur), config=CHART_CONFIG, width="stretch",
                                    key="project_chart", on_select="rerun", selection_mode="points")
            points = (event or {}).get("selection", {}).get("points", []) if event else []
            selected = points[0].get("y") if points else None
            table(by_proj.rename(columns={"account": "Project", "amount": "Cost"}), ["Cost"])

    if not by_proj.empty:
        project = selected or f.account or by_proj.iloc[0]["account"]
        with st.container(border=True):
            svc = b.by_dimension(df[df["account"] == project], "service")
            card_header(f"Services in {project}", "Click another project above to switch" if not f.account else "")
            if svc.empty:
                empty()
            else:
                st.plotly_chart(ranking_chart(svc, "service", cur, top=12), config=CHART_CONFIG,
                                width="stretch", key="project_services")
                total = svc["amount"].sum()
                svc["Share"] = (svc["amount"] / total * 100).round(1).astype(str) + "%" if total else "–"
                table(svc.rename(columns={"service": "Service", "amount": "Cost"}), ["Cost"])


def page_monthly(ds: b.Dataset, f: b.Filters) -> None:
    df = b.scoped(ds, f)
    if df.empty:
        return empty()
    p = df.assign(m=df["period"].dt.to_period("M"), is_tax=df["service"] == b.TAX_SERVICE)
    rows = (p.groupby(["m", "is_tax"])["amount"].sum().unstack(fill_value=0.0)
            .reindex(columns=[False, True], fill_value=0.0).rename(columns={False: "net", True: "tax"}).sort_index())
    rows["overall"] = rows["net"] + rows["tax"]
    rows["MoM %"] = (rows["overall"].pct_change() * 100).round(1)
    rows = rows.reset_index()
    rows["Month"] = rows["m"].map(lambda m: m.strftime("%b %Y") + (" (partial)" if m == pd.Period(ds.today, "M") else ""))
    with st.container(border=True):
        card_header("Monthly cost: net vs tax", "Stacked: net (before tax) + tax = overall")
        st.plotly_chart(stacked_net_tax(rows), config=CHART_CONFIG, width="stretch", key="net_tax")
    with st.container(border=True):
        card_header("Month by month", "MoM % compares each month with the previous one; the current month is partial")
        out = rows[["Month", "net", "tax", "overall", "MoM %"]].rename(columns={"net": "Net (before tax)", "tax": "Tax", "overall": "Overall"})
        for c in ["Net (before tax)", "Tax", "Overall"]:
            out[c] = out[c].map(money)
        out["MoM %"] = out["MoM %"].map(lambda v: "–" if pd.isna(v) else f"{v:+.1f}%")
        st.dataframe(out, hide_index=True, width="stretch")
    with st.container(border=True):
        card_header("Projects by month")
        pivot = p.pivot_table(index="account", columns="m", values="amount", aggfunc="sum", fill_value=0.0)
        pivot = pivot.loc[pivot.sum(axis=1).sort_values(ascending=False).index]
        pivot.columns = [c.strftime("%b %Y") for c in pivot.columns]
        st.dataframe(pivot.map(money).rename_axis("Project").reset_index(), hide_index=True, width="stretch")


def page_daily(ds: b.Dataset, f: b.Filters) -> None:
    df = b.apply_filters(ds.daily, f, use_dates=True)
    if not f.date_range and not (f.year or f.month):
        df = df[df["period"] >= pd.Timestamp(ds.today - timedelta(days=29))]
        st.caption("Showing the last 30 days. Use the Date filter for another range.")
    if df.empty:
        return empty()
    s = df.groupby("period")["amount"].sum().sort_index()
    complete = s[s.index < pd.Timestamp(ds.today)]
    c1, c2, c3 = st.columns(3)
    c1.markdown(kpi(ICON["card"], "Total in range", money(s.sum()), f"{s.index.min():%d %b} – {s.index.max():%d %b %Y} (UTC)", "Incl. Tax"),
                unsafe_allow_html=True)
    c2.markdown(kpi(ICON["calendar"], "Daily average", money(complete.mean() if len(complete) else None), "Complete days only (today excluded)", "Avg"),
                unsafe_allow_html=True)
    if len(complete):
        top_day = complete.idxmax()
        c3.markdown(kpi(ICON["up"], "Highest day", money(complete.max()), f"{top_day:%a %d %b %Y}", "Peak"), unsafe_allow_html=True)
    st.markdown("<div style='height:1rem'></div>", unsafe_allow_html=True)
    with st.container(border=True):
        card_header("Daily cost", "Cost Explorer refreshes about once every 24 hours; today (UTC) is partial")
        st.plotly_chart(daily_chart(s, ds.today), config=CHART_CONFIG, width="stretch", key="daily_chart")
        table(pd.DataFrame({"Date": s.index.date, "Cost": s.values})[::-1], ["Cost"])


def page_services(ds: b.Dataset, f: b.Filters) -> None:
    df = b.scoped(ds, f)
    svc = b.by_dimension(df, "service")
    if svc.empty:
        return empty()
    total = svc["amount"].sum()
    with st.container(border=True):
        card_header("Cost by service", f"Top {min(15, len(svc))} of {len(svc)} services · Tax is shown as its own line")
        st.plotly_chart(ranking_chart(svc, "service", ds.currency), config=CHART_CONFIG, width="stretch",
                        key="services_chart")
    with st.container(border=True):
        card_header("All services")
        per_proj = df.groupby("service")["account"].nunique()
        out = svc.assign(Share=(svc["amount"] / total * 100).round(1).astype(str) + "%" if total else "–",
                         Projects=svc["service"].map(per_proj))
        out["amount"] = out["amount"].map(money)
        st.dataframe(out.rename(columns={"service": "Service", "amount": "Cost"}), hide_index=True, width="stretch")


RENDER = {"dashboard": page_dashboard, "monthly": page_monthly, "daily": page_daily, "services": page_services}


# ----------------------------------------------------------------------------- main
def main() -> None:
    secrets = _secrets()
    _password_gate(secrets)
    st.markdown(CSS, unsafe_allow_html=True)
    page = sidebar()
    today = datetime.now(timezone.utc).date()
    try:
        ds = load(today.isoformat(), st.session_state.get("nonce", 0))
    except b.BillingError as exc:
        st.error(str(exc), icon=":material/error:")
        st.caption("Check the [aws] keys in the app's Secrets settings. The keys are never shown here.")
        st.stop()
    st.session_state["_currency"] = ds.currency if ds.currency != "MIXED" else "USD"

    title_col, export_col = st.columns([4, 1], vertical_alignment="bottom")
    mode = "<span class='mode demo'>● DEMO</span>" if ds.demo else "<span class='mode live'>● LIVE</span>"
    label = next(lbl for _, k, lbl, _ in PAGES if k == page)
    title_col.markdown(f"<div class='topbar'><h1>{APP_TITLE}</h1><span class='tab'>▢ {label}</span>{mode}</div>",
                       unsafe_allow_html=True)
    if ds.demo:
        st.markdown("<div class='demo-banner'><b>Demo data, not real costs.</b> Add the <code>[aws]</code> keys in "
                    "Streamlit secrets to show Rytail's real AWS bill.</div>", unsafe_allow_html=True)
    if ds.currency == "MIXED":
        st.warning("Cost Explorer returned more than one currency; totals mix currencies.")
    elif ds.currency != "INR":
        st.info(f"AWS reports these costs in {ds.currency}. Set usd_to_inr_rate in secrets to show rupees.",
                icon=":material/currency_rupee:")

    f = filter_bar(ds)
    export_col.download_button("Export Report", data=b.excel_report(ds, f), icon=":material/download:",
                               file_name=f"rytail-billing-{today:%Y%m%d}.xlsx", width="stretch",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.markdown("<div style='height:.6rem'></div>", unsafe_allow_html=True)
    RENDER[page](ds, f)
    st.markdown(f"<p class='note' style='margin-top:1.5rem'>Data: AWS Cost Explorer, {b.METRIC}, credits and refunds "
                f"excluded · loaded {ds.loaded_at} UTC, cached up to 6 h · "
                "Cost Explorer itself refreshes about once every 24 hours.</p>", unsafe_allow_html=True)


main()
