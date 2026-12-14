"""Rytail AWS Billing dashboard (Streamlit).

Run locally:   streamlit run billing_app.py
Deploy:        Streamlit Community Cloud, main file = billing_app.py (see README "Rytail billing dashboard").

"Project" = AWS account. Data comes live from Cost Explorer (read-only, cached 6 h) using the keys in
Streamlit secrets; without keys the app shows clearly labelled demo data.
"""
from __future__ import annotations

import html
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from costgov import auth as au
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
    ("Settings", "account", "My account", ":material/person:"),
    ("Settings", "users", "Users", ":material/group:"),          # admins only
]
DATA_PAGES = {"dashboard", "monthly", "daily", "services"}
LOCAL_USER_DB = Path(__file__).resolve().parent / "data" / "billing_users.db"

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
.who {{ font-size:.8rem; color:var(--muted); margin:1.2rem .4rem .4rem; }}
.login-brand {{ display:flex; align-items:center; gap:.7rem; justify-content:center; margin:8vh 0 .6rem; }}
.login-title {{ text-align:center; font-size:1.5rem !important; font-weight:800; color:var(--ink); margin:.4rem 0 .2rem; }}
.login-help {{ color:var(--muted); font-size:.85rem; text-align:center; margin:.3rem 0 .8rem; }}
.bud {{ background:#fff; border:1px solid #ebe7f3; border-radius:16px; padding:1rem 1.2rem; height:100%; }}
.bud-head {{ display:flex; justify-content:space-between; align-items:center; gap:.5rem; }}
.bud-name {{ font-weight:700; color:var(--ink); }}
.bud-val {{ font-size:1.35rem; font-weight:800; color:var(--ink); margin:.45rem 0 .35rem; font-variant-numeric:tabular-nums; }}
.bud-val span {{ font-size:.85rem; font-weight:500; color:var(--muted); }}
.bud-bar {{ height:8px; background:#f1f0f6; border-radius:99px; overflow:hidden; }}
.bud-bar > div {{ height:100%; border-radius:99px; }}
.bud-cap {{ font-size:.78rem; color:var(--muted); margin-top:.4rem; }}
.lvl-ok {{ background:#059669; }} .lvl-warning {{ background:#d97706; }} .lvl-critical {{ background:#dc2626; }}
.chip.ok {{ background:#ecfdf5; color:#047857; }} .chip.warning {{ background:#fffbeb; color:#b45309; }}
.chip.critical {{ background:#fef2f2; color:#b91c1c; }}
</style>
"""
HIDE_SIDEBAR = """<style>section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
[data-testid="stExpandSidebarButton"] { display:none !important; }</style>"""


# ----------------------------------------------------------------------------- secrets & data
def _secrets() -> dict:
    try:
        return {k: st.secrets[k] for k in st.secrets}
    except Exception:  # no secrets.toml (local demo)
        return {}


# ----------------------------------------------------------------------------- login
@st.cache_resource(show_spinner=False)
def _cached_store(url: str, code_version: float) -> au.AuthStore:
    return au.AuthStore(url)


def get_store(url: str) -> au.AuthStore:
    """One store per database; rebuilt (with a freshly imported auth module) after a code update."""
    import importlib
    version = Path(au.__file__).stat().st_mtime
    store = _cached_store(url, version)
    if not hasattr(store, "ensure_user"):          # object from an older code version still in memory
        importlib.reload(au)
        _cached_store.clear()
        store = _cached_store(url, Path(au.__file__).stat().st_mtime)
    return store


def auth_settings(secrets: dict) -> tuple[dict, str, bool]:
    """([auth] block, database URL, True if the URL is a real hosted database)."""
    cfg = dict(secrets.get("auth") or {})
    if cfg.get("database_url"):
        return cfg, str(cfg["database_url"]), True
    LOCAL_USER_DB.parent.mkdir(exist_ok=True)
    return cfg, f"sqlite:///{LOCAL_USER_DB.as_posix()}", False


def smtp_settings(secrets: dict) -> au.SmtpConfig | None:
    return au.SmtpConfig.from_secrets(secrets.get("smtp"))


def auth_card_start(subtitle: str):
    st.markdown(CSS + HIDE_SIDEBAR, unsafe_allow_html=True)
    _, mid, _ = st.columns([1, 1.15, 1])
    mid.markdown("<div class='login-brand'><div class='brand-mark' aria-hidden='true'>R</div><div>"
                 "<div class='brand-name'>RYTAIL</div><div class='brand-sub'>AWS BILLING</div></div></div>"
                 f"<h1 class='login-title'>{html.escape(subtitle)}</h1>", unsafe_allow_html=True)
    return mid


def login_page(store: au.AuthStore, secrets: dict) -> None:
    mid = auth_card_start("Sign in" if st.session_state.get("auth_view") != "forgot" else "Forgot password")
    with mid:
        email_on = smtp_settings(secrets) is not None and bool(secrets.get("app_url"))
        if st.session_state.get("auth_view") == "forgot" and not email_on:
            st.info("Ask your administrator to set a new temporary password for you (Users page). "
                    "You can then change it under My account.", icon=":material/info:")
            if st.button("← Back to sign in", key="to_login", type="tertiary"):
                st.session_state["auth_view"] = "login"
                st.rerun()
            return
        if st.session_state.get("auth_view") == "forgot":
            st.markdown("<p class='login-help'>Enter your username or e-mail. We'll e-mail you a link to choose a "
                        "new password.</p>", unsafe_allow_html=True)
            with st.form("forgot_form", border=True):
                login = st.text_input("Username or e-mail", key="forgot_login", autocomplete="username")
                sent = st.form_submit_button("Send reset link", type="primary", width="stretch")
            if sent:
                try:
                    au.request_reset(store, smtp_settings(secrets), login, str(secrets.get("app_url", "")))
                    st.success("If an account matches, we've sent a reset link to its e-mail. "
                               "It expires in 30 minutes. Check your spam folder too.")
                except au.AuthError as exc:
                    st.error(str(exc))
            if st.button("← Back to sign in", key="to_login", type="tertiary"):
                st.session_state["auth_view"] = "login"
                st.rerun()
            return
        with st.form("login_form", border=True):
            user = st.text_input("Username", key="login_user", autocomplete="username")
            pw = st.text_input("Password", type="password", key="login_pw", autocomplete="current-password")
            ok = st.form_submit_button("Sign in", type="primary", width="stretch")
        if ok:
            try:
                st.session_state["user"] = store.authenticate(user, pw).username
                st.session_state.pop("login_pw", None)
                st.rerun()
            except au.AuthError as exc:
                st.error(str(exc))
        if st.button("Forgot password?", key="to_forgot", type="tertiary"):
            st.session_state["auth_view"] = "forgot"
            st.rerun()
        help_text = ("First time here? Use <b>Forgot password</b> to set your password, or open the invitation "
                     "e-mail you received." if email_on else
                     "First time here? Sign in with the temporary password your administrator gave you, then "
                     "change it under <b>My account</b>.")
        st.markdown(f"<p class='login-help'>{help_text}</p>", unsafe_allow_html=True)


def reset_page(store: au.AuthStore, token: str) -> None:
    mid = auth_card_start("Choose a new password")
    with mid:
        if st.session_state.get("reset_done"):
            st.success("Your password is set. You can sign in now.")
            if st.button("Go to sign in", key="reset_to_login", type="primary", width="stretch"):
                st.session_state.pop("reset_done", None)
                st.query_params.clear()
                st.rerun()
            return
        username = store.check_token(token)
        if not username:
            st.error("This link has expired or was already used. Request a new one with Forgot password.")
            if st.button("Back to sign in", key="reset_back", width="stretch"):
                st.query_params.clear()
                st.rerun()
            return
        st.markdown(f"<p class='login-help'>Account: <b>{html.escape(username)}</b>. Use at least "
                    f"{au.MIN_PASSWORD} characters, mixing letters with numbers or symbols.</p>", unsafe_allow_html=True)
        with st.form("reset_form", border=True):
            p1 = st.text_input("New password", type="password", key="reset_p1", autocomplete="new-password")
            p2 = st.text_input("Repeat new password", type="password", key="reset_p2", autocomplete="new-password")
            ok = st.form_submit_button("Save password", type="primary", width="stretch")
        if ok:
            if p1 != p2:
                st.error("The two passwords are different.")
            else:
                try:
                    store.reset_with_token(token, p1)
                    st.session_state["reset_done"] = True
                    st.rerun()
                except au.AuthError as exc:
                    st.error(str(exc))


def require_login(secrets: dict) -> tuple[au.User | None, au.AuthStore | None]:
    """Login is required whenever [auth] or [aws] is configured. Plain local demo (no secrets) stays open."""
    aws_on = bool((secrets.get("aws") or {}).get("access_key_id"))
    cfg, url, _ = auth_settings(secrets)
    if not cfg and not aws_on:
        return None, None
    if not cfg:
        st.error("Add an [auth] section (admin_username, admin_password) to the app's secrets "
                 "to turn on the login page. Costs are hidden until then.")
        st.stop()
    try:
        store = get_store(url)
        store.ensure_admin(str(cfg.get("admin_username", "")), str(cfg.get("admin_email") or "") or None,
                           str(cfg.get("admin_password") or "") or None)
        for name, pw in dict(cfg.get("users") or {}).items():       # [auth.users] name = "password"
            try:
                store.ensure_user(str(name), str(pw))
            except au.AuthError as exc:
                st.warning(f"User '{name}' in secrets was skipped: {exc}")
    except au.AuthError as exc:
        st.error(f"Admin account in secrets is invalid: {exc}")
        st.stop()
    except Exception as exc:  # database unreachable / wrong URL (never echo the URL: it holds a password)
        st.error(f"Could not connect to the user database ({type(exc).__name__}). Check [auth] database_url.")
        st.stop()
    token = st.query_params.get("reset")
    if token:
        reset_page(store, token)
        st.stop()
    username = st.session_state.get("user")
    user = store.get_user(username) if username else None
    if user is None:
        st.session_state.pop("user", None)
        login_page(store, secrets)
        st.stop()
    return user, store


@st.cache_data(ttl=CACHE_TTL, show_spinner="Loading costs from AWS Cost Explorer…")
def load(today_iso: str, nonce: int) -> b.Dataset:
    """Cached for 6 h for all viewers (Cost Explorer data refreshes about once a day; each page is billed $0.01)."""
    secrets = _secrets()
    aws = secrets.get("aws") or {}
    today = date.fromisoformat(today_iso)
    names = {str(k): str(v) for k, v in (secrets.get("project_names") or {}).items()}
    if not (aws.get("access_key_id") and aws.get("secret_access_key")):
        ds = b.load_dataset(today, None)
    else:
        keys = (aws["access_key_id"], aws["secret_access_key"], aws.get("session_token"))
        ce = b.make_client("ce", *keys)
        if not names:
            names = b.account_names_from_org(b.make_client("organizations", *keys))

        def read_budgets() -> list[dict]:
            try:
                account_id = b.make_client("sts", *keys).get_caller_identity()["Account"]
            except Exception:
                raise b.BillingError("Budgets could not be read (account id unavailable).") from None
            return b.fetch_budgets(b.make_client("budgets", *keys), account_id)

        ds = b.load_dataset(today, ce, months=int(secrets.get("months", 12)), days=int(secrets.get("daily_days", 90)),
                            names=names, budgets_reader=read_budgets)
    ds.loaded_at = datetime.now(timezone.utc).strftime("%d %b %Y %H:%M")
    return ds


# ----------------------------------------------------------------------------- UI pieces
def money(v, decimals: int = 2) -> str:
    return b.format_money(v, st.session_state.get("_currency", "USD"), decimals)


def sidebar(user: au.User | None) -> str:
    pages = [p for p in PAGES if (user is not None or p[0] != "Settings") and (p[1] != "users" or (user and user.is_admin))]
    keys = {p[1] for p in pages}
    page = st.session_state.setdefault("page", "dashboard")
    if page not in keys:
        page = st.session_state["page"] = "dashboard"
    with st.sidebar:
        st.markdown("<div class='brand'><div class='brand-mark' aria-hidden='true'>R</div><div>"
                    "<div class='brand-name'>RYTAIL</div><div class='brand-sub'>AWS BILLING</div></div></div>",
                    unsafe_allow_html=True)
        section = None
        for sec, key, label, icon in pages:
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
        if user is not None:
            st.markdown(f"<div class='who'>Signed in as <b>{html.escape(user.username)}</b>"
                        f"{' · admin' if user.is_admin else ''}</div>", unsafe_allow_html=True)
            if st.button("Sign out", key="sign_out", icon=":material/logout:", width="stretch"):
                for k in ("user", "page", "auth_view"):
                    st.session_state.pop(k, None)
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
    fig.update_yaxes(**money_ticks(float(rows["overall"].max()), st.session_state.get("_currency", "USD")))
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
    fig.update_yaxes(rangemode="tozero", **money_ticks(float(s.max()), st.session_state.get("_currency", "USD")))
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

LEVEL_ICON = {"ok": "✓", "warning": "!", "critical": "✕"}


def budget_section(ds: b.Dataset) -> None:
    """AWS Budgets status (AWS e-mails the alerts itself; this repeats them in the app)."""
    if ds.budgets is None:
        if ds.budget_note:
            st.caption(ds.budget_note)
        return
    if not ds.budgets:
        st.info("No AWS budgets yet. Create a **Production** and a **Non-Production** budget of $150/month in "
                "AWS Billing → Budgets to get e-mail alerts (README section 0c).", icon=":material/notifications:")
        return
    for row in ds.budgets:
        level, text = b.budget_status(row)
        used = row["actual"] / row["limit"] if row["limit"] else 0
        msg = f"**{row['name']}** budget: {money(row['actual'])} of {money(row['limit'])} this month. {text}."
        if level == "critical":
            st.error(msg, icon=":material/error:")
        elif used >= 0.8:                 # banner for real spend only; a forecast warning stays on the card
            st.warning(msg, icon=":material/warning:")
    rows = ds.budgets[:4]
    for col, row in zip(st.columns(len(rows)), rows):
        level, text = b.budget_status(row)
        pct = min(100.0, row["actual"] / row["limit"] * 100) if row["limit"] else 0
        fc = f"Forecast {money(row['forecast'])} by month end" if row.get("forecast") is not None else "No forecast yet"
        col.markdown(
            f"<div class='bud' role='group' aria-label='{html.escape(row['name'])} budget'><div class='bud-head'>"
            f"<span class='bud-name'>{html.escape(row['name'])}</span>"
            f"<span class='chip {level}'>{LEVEL_ICON[level]} {html.escape(text)}</span></div>"
            f"<div class='bud-val'>{html.escape(money(row['actual']))} <span>of {html.escape(money(row['limit']))} "
            f"{'per month' if row.get('period') == 'MONTHLY' else ''}</span></div>"
            f"<div class='bud-bar' role='progressbar' aria-valuenow='{pct:.0f}' aria-valuemin='0' aria-valuemax='100'>"
            f"<div class='lvl-{level}' style='width:{pct:.1f}%'></div></div>"
            f"<div class='bud-cap'>{html.escape(fc)} · AWS Budgets</div></div>", unsafe_allow_html=True)
    st.markdown("<div style='height:1rem'></div>", unsafe_allow_html=True)


def page_account(user: au.User, store: au.AuthStore) -> None:
    with st.container(border=True):
        card_header("My account")
        st.markdown(f"Username **{user.username}**" + (f" · e-mail **{user.email}**" if user.email else "")
                    + (" · administrator" if user.is_admin else ""))
    with st.container(border=True):
        card_header("Change password", f"At least {au.MIN_PASSWORD} characters, mixing letters with numbers or symbols")
        with st.form("change_pw", clear_on_submit=True, border=False):
            cur = st.text_input("Current password", type="password", autocomplete="current-password")
            p1 = st.text_input("New password", type="password", autocomplete="new-password")
            p2 = st.text_input("Repeat new password", type="password", autocomplete="new-password")
            ok = st.form_submit_button("Change password", type="primary")
        if ok:
            if p1 != p2:
                st.error("The two new passwords are different.")
            else:
                try:
                    store.change_password(user.username, cur, p1)
                    st.success("Password changed.")
                except au.AuthError as exc:
                    st.error(str(exc))


def page_users(user: au.User, store: au.AuthStore, secrets: dict) -> None:
    _, _, persistent = auth_settings(secrets)
    if not persistent:
        st.warning("Users are stored locally. Streamlit Cloud clears local files when it restarts the app, so people "
                   "added on this page (and password changes) are lost then. To keep someone permanently, add them "
                   "in the app's Secrets under [auth.users] as  name = \"password\".", icon=":material/warning:")
    people = store.list_users()
    with st.container(border=True):
        card_header("Users", f"{len(people)} account{'s' if len(people) != 1 else ''}")
        st.dataframe(pd.DataFrame([{
            "Username": u.username, "E-mail": u.email or "–", "Role": "Admin" if u.is_admin else "Viewer",
            "Password set": "Yes" if u.has_password else "Not yet",
            "Last sign-in": datetime.fromtimestamp(u.last_login, timezone.utc).strftime("%d %b %Y %H:%M UTC")
            if u.last_login else "Never"} for u in people]), hide_index=True, width="stretch")
    email_on = smtp_settings(secrets) is not None and bool(secrets.get("app_url"))
    with st.container(border=True):
        if email_on:
            card_header("Add a user", "They get an e-mail with a link to set their own password (valid 48 hours)")
        else:
            card_header("Add a user", "Give them the username and temporary password yourself; they change it "
                                      "under My account")
        with st.form("invite", clear_on_submit=True, border=False):
            c1, c2, c3, c4 = st.columns([1, 1.4, 1.2, 0.5], vertical_alignment="bottom")
            name = c1.text_input("Username")
            email = c2.text_input("E-mail" if email_on else "E-mail (optional)")
            temp = None if email_on else c3.text_input("Temporary password", type="password",
                                                       autocomplete="new-password")
            admin = c4.checkbox("Admin")
            ok = st.form_submit_button("Send invitation" if email_on else "Create user", type="primary")
        if ok:
            try:
                if email_on:
                    au.invite_user(store, smtp_settings(secrets), name, email, admin, str(secrets.get("app_url", "")))
                    st.success(f"Invitation sent to {email.strip().lower()}.")
                else:
                    created = store.create_user(name, email, is_admin=admin, password=temp or "")
                    st.success(f"Created {created.username}. Tell them their temporary password in person or by "
                               "phone, not in the same message as the link.")
            except au.AuthError as exc:
                st.error(str(exc))
    people = store.list_users()                      # includes anyone just added
    others = [u.username for u in people if u.username != user.username]
    if others:
        with st.container(border=True):
            card_header("Reset a password", "Sets a temporary password and unlocks the account")
            with st.form("admin_reset", clear_on_submit=True, border=False):
                c1, c2 = st.columns([1, 1.4], vertical_alignment="bottom")
                who = c1.selectbox("User", others, key="reset_target")
                newpw = c2.text_input("New temporary password", type="password", autocomplete="new-password")
                ok = st.form_submit_button("Set password")
            if ok:
                try:
                    store.set_password(who, newpw or "")
                    st.success(f"New temporary password set for {who}.")
                except au.AuthError as exc:
                    st.error(str(exc))
    if others:
        with st.container(border=True):
            card_header("Remove a user")
            c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
            target = c1.selectbox("User", others, key="remove_target")
            if c2.button("Remove", key="remove_user", type="secondary"):
                victim = next(u for u in people if u.username == target)
                if victim.is_admin and store.admin_count() <= 1:
                    st.error("Keep at least one administrator.")
                else:
                    store.delete_user(target)
                    st.success(f"Removed {target}.")
                    st.rerun()


# ----------------------------------------------------------------------------- main
def topbar(page: str, demo: bool | None) -> None:
    label = next(lbl for _, k, lbl, _ in PAGES if k == page)
    mode = "" if demo is None else ("<span class='mode demo'>● DEMO</span>" if demo else "<span class='mode live'>● LIVE</span>")
    st.markdown(f"<div class='topbar'><h1>{APP_TITLE}</h1><span class='tab'>▢ {html.escape(label)}</span>{mode}</div>",
                unsafe_allow_html=True)


def main() -> None:
    secrets = _secrets()
    user, store = require_login(secrets)
    st.markdown(CSS, unsafe_allow_html=True)
    page = sidebar(user)
    if page in ("account", "users") and user is not None and store is not None:
        topbar(page, None)
        if page == "account":
            page_account(user, store)
        else:
            page_users(user, store, secrets)
        return

    today = datetime.now(timezone.utc).date()
    try:
        ds = load(today.isoformat(), st.session_state.get("nonce", 0))
    except b.BillingError as exc:
        st.error(str(exc), icon=":material/error:")
        st.caption("Check the [aws] keys in the app's Secrets settings. The keys are never shown here.")
        st.stop()
    st.session_state["_currency"] = ds.currency if ds.currency != "MIXED" else "USD"

    topbar(page, ds.demo)
    if ds.demo:
        st.markdown("<div class='demo-banner'><b>Demo data, not real costs.</b> Add the <code>[aws]</code> keys in "
                    "Streamlit secrets to show Rytail's real AWS bill.</div>", unsafe_allow_html=True)
    if ds.currency == "MIXED":
        st.warning("Cost Explorer returned more than one currency; totals mix currencies.")
    if page == "dashboard":
        budget_section(ds)
    f = filter_bar(ds)
    st.markdown("<div style='height:.6rem'></div>", unsafe_allow_html=True)
    RENDER[page](ds, f)
    st.markdown(f"<p class='note' style='margin-top:1.5rem'>Data: AWS Cost Explorer, {b.METRIC}, credits and refunds "
                f"excluded · loaded {ds.loaded_at} UTC, cached up to 6 h · "
                "Cost Explorer itself refreshes about once every 24 hours.</p>", unsafe_allow_html=True)


main()
