"""Shared Streamlit UI helpers: styling, KPI cards, charts, searchable tables, exports."""
from __future__ import annotations

import html
import io

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from . import money as moneyfmt
from .config import ENV_NONPROD, ENV_PROD
from .reports import LATENCY_NOTE, df_to_excel

# Streamlit renamed use_container_width -> width="stretch" (1.50+)
_V = tuple(int(x) for x in st.__version__.split(".")[:2])
STRETCH = {"width": "stretch"} if _V >= (1, 50) else {"use_container_width": True}

# Validated categorical palette (fixed order, never cycled). Production/Non-Production take slots 1 and 2.
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER_GREY = "#9ca3af"
ENV_COLORS = {ENV_PROD: PALETTE[0], ENV_NONPROD: PALETTE[1]}
INK, MUTED, LINE, NAVY = "#1f2937", "#6b7280", "#e5e7eb", "#0f2a4a"
SEV = {"critical": ("#b91c1c", "▲ Critical"), "warning": ("#b45309", "● Warning")}

CSS = f"""
<style>
.block-container {{padding-top: 3.5rem; max-width: 1500px;}}
.kpi {{border:1px solid {LINE}; border-radius:10px; padding:14px 16px; background:#fff; height:100%;}}
.kpi .l {{font-size:11.5px; color:{MUTED}; text-transform:uppercase; letter-spacing:.05em;}}
.kpi .v {{font-size:27px; font-weight:700; color:{INK}; line-height:1.25; margin-top:2px;}}
.kpi .s {{font-size:12.5px; color:{MUTED}; margin-top:2px;}}
.kpi .up {{color:#b91c1c; font-weight:600;}} .kpi .down {{color:#15803d; font-weight:600;}}
.banner {{border-radius:8px; padding:9px 14px; font-size:13.5px; margin-bottom:10px;}}
.banner.demo {{background:#fef3c7; border:1px solid #f59e0b; color:#78350f;}}
.banner.info {{background:#eff6ff; border:1px solid #bfdbfe; color:#1e3a8a;}}
.banner.warn {{background:#fff7ed; border:1px solid #fdba74; color:#7c2d12;}}
.banner.live {{background:#ecfdf5; border:1px solid #6ee7b7; color:#065f46;}}
.mode-badge {{display:inline-block; padding:2px 10px; border-radius:999px; font-size:12px; font-weight:700; letter-spacing:.06em;}}
.mode-badge.live {{background:#dcfce7; color:#14532d; border:1px solid #16a34a;}}
.mode-badge.demo {{background:#fef3c7; color:#78350f; border:1px solid #d97706;}}
.crumb {{font-size:14px; color:{MUTED}; margin:4px 0 8px;}} .crumb b {{color:{INK};}}
h1, h2, h3 {{color:{NAVY};}}
</style>
"""


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def usd(v, d=0):
    """Money in the currency of the stored data (name kept for backwards compatibility)."""
    return moneyfmt.fmt(v, d)


def fmt_pct(v, signed=False):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "–"
    return f"{v:+.1f}%" if signed else f"{v:.1f}%"


def kpi(label: str, value: str, sub: str = "", delta_pct: float | None = None, up_is_bad: bool = True):
    d = ""
    if delta_pct is not None and not pd.isna(delta_pct):
        bad = (delta_pct > 0) == up_is_bad
        arrow = "▲" if delta_pct > 0 else "▼"
        d = f'<span class="{"up" if bad else "down"}">{arrow} {abs(delta_pct):.1f}%</span> '
    st.markdown(f'<div class="kpi"><div class="l">{html.escape(label)}</div><div class="v">{html.escape(value)}</div>'
                f'<div class="s">{d}{html.escape(sub)}</div></div>', unsafe_allow_html=True)


def banner(text: str, kind: str = "info"):
    st.markdown(f'<div class="banner {kind}">{text}</div>', unsafe_allow_html=True)


def latency_banner():
    banner(f"<b>Data latency:</b> {html.escape(LATENCY_NOTE)}", "info")


def color_map(values, fixed: dict | None = None) -> dict:
    """Stable colour per entity (never per rank): fixed order, 8th+ fold to grey."""
    cmap = dict(fixed or {})
    i = 0
    for v in values:
        if v in cmap:
            continue
        cmap[v] = PALETTE[i] if i < len(PALETTE) else OTHER_GREY
        i += 1
    return cmap


def fold_top(df: pd.DataFrame, col: str, n: int = 7, value="cost") -> pd.DataFrame:
    """Keep the top n categories by total, fold the rest into 'Other'."""
    totals = df.groupby(col)[value].sum().sort_values(ascending=False)
    keep = set(totals.head(n).index)
    out = df.copy()
    out[col] = out[col].where(out[col].isin(keep), "Other")
    return out


def style(fig: go.Figure, height: int = 360, legend: bool = True, money_axis: str | None = "y") -> go.Figure:
    fig.update_layout(template="plotly_white", height=height, margin=dict(l=10, r=10, t=30, b=10),
                      font=dict(family="Segoe UI, Arial, sans-serif", size=12, color=INK),
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None) if legend else None,
                      showlegend=legend, hoverlabel=dict(bgcolor="white"))
    fig.update_xaxes(showgrid=False, linecolor=LINE)
    fig.update_yaxes(gridcolor="#f0f1f3", zeroline=False)
    if money_axis == "y":
        fig.update_yaxes(tickprefix=moneyfmt.symbol(), separatethousands=True)
    elif money_axis == "x":
        fig.update_xaxes(tickprefix=moneyfmt.symbol(), separatethousands=True)
    return fig


def localize_currency(fig: go.Figure) -> go.Figure:
    """Replace the '$' placeholder in hover/text templates with the stored data's currency symbol."""
    sym = moneyfmt.symbol()
    if sym == "$":
        return fig
    for tr in fig.data:
        for attr in ("hovertemplate", "texttemplate"):
            val = getattr(tr, attr, None)
            if isinstance(val, str) and "$%{" in val:
                setattr(tr, attr, val.replace("$%{", sym + "%{"))
    return fig


def plot(fig, key=None):
    st.plotly_chart(localize_currency(fig), key=key, **STRETCH, config={"displaylogo": False})


def hbar(df: pd.DataFrame, label: str, value: str = "cost", n: int = 10, color=None, height=None, key=None,
         title: str | None = None):
    d = df.head(n).iloc[::-1]
    # keep the TAIL of long IDs/ARNs (that's the unique part) and make sure labels stay unique
    labels = d[label].astype(str).map(lambda x: x if len(x) <= 60 else "…" + x[-59:])
    labels = labels.where(~labels.duplicated(keep=False), labels + " ")
    fig = go.Figure(go.Bar(x=d[value], y=labels, orientation="h",
                           marker_color=color or PALETTE[0], marker_cornerradius=4,
                           hovertemplate="%{y}<br>$%{x:,.2f}<extra></extra>"))
    style(fig, height or max(240, 26 * len(d) + 60), legend=False, money_axis="x")
    if title:
        fig.update_layout(title=dict(text=title, font=dict(size=14), x=0))
    fig.update_yaxes(autorange=True, gridcolor="rgba(0,0,0,0)")
    plot(fig, key)


def stacked_daily(df: pd.DataFrame, group: str, fixed: dict | None = None, kind: str = "bar", height=380,
                  key=None, xcol="date"):
    d = df.groupby([xcol, group], as_index=False)["cost"].sum()
    cmap = color_map(list(d.groupby(group)["cost"].sum().sort_values(ascending=False).index), fixed)
    if "Other" in cmap:
        cmap["Other"] = OTHER_GREY
    if kind == "line":
        fig = px.line(d, x=xcol, y="cost", color=group, color_discrete_map=cmap, markers=False)
        fig.update_traces(line=dict(width=2))
    elif kind == "area":
        fig = px.area(d, x=xcol, y="cost", color=group, color_discrete_map=cmap)
    else:
        fig = px.bar(d, x=xcol, y="cost", color=group, color_discrete_map=cmap)
        fig.update_traces(marker_line_color="white", marker_line_width=1.5)
        fig.update_layout(barmode="stack")
    fig.update_traces(hovertemplate="%{x|%d %b %Y}<br>%{fullData.name}: $%{y:,.2f}<extra></extra>")
    style(fig, height)
    fig.update_yaxes(title=None)
    fig.update_xaxes(title=None)
    plot(fig, key)


# -------------------------------------------------------------------- tables
def _excel_bytes(df: pd.DataFrame, name: str) -> bytes:
    return df_to_excel({name: df})


def download_buttons(df: pd.DataFrame, name: str, key: str):
    c1, c2, _ = st.columns([1, 1, 6])
    csv = df.to_csv(index=False).encode("utf-8")
    c1.download_button("⬇ CSV", csv, f"{name}.csv", "text/csv", key=f"{key}_csv", **STRETCH)
    c2.download_button("⬇ Excel", _excel_bytes(df, name[:31]), f"{name}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"{key}_xlsx", **STRETCH)


def table(df: pd.DataFrame, key: str, name: str = "export", money: list[str] = (), pct: list[str] = (),
          spct: list[str] = (), searchable: bool = True, height: int | None = None, rename: dict | None = None,
          exports: bool = True, hide: list[str] = ()):
    """Searchable table with CSV/Excel export of exactly what is shown."""
    if df is None or df.empty:
        st.info("No rows to show for the current filters.")
        return df
    view = df.copy()
    if searchable:
        q = st.text_input("🔎 Search table", key=f"{key}_q", placeholder="type to filter any column…")
        if q:
            mask = view.astype(str).apply(lambda c: c.str.contains(q, case=False, regex=False)).any(axis=1)
            view = view[mask]
    cfgc = {}
    sym = moneyfmt.symbol()
    for c in money:
        if c in view:
            cfgc[c] = st.column_config.NumberColumn(rename.get(c, c) if rename else c, format=f"{sym}%,.2f")
    for c in pct:
        if c in view:
            cfgc[c] = st.column_config.NumberColumn(rename.get(c, c) if rename else c, format="%.1f%%")
    for c in spct:
        if c in view:
            cfgc[c] = st.column_config.NumberColumn(rename.get(c, c) if rename else c, format="%+.1f%%")
    if rename:
        for c, n in rename.items():
            if c in view and c not in cfgc:
                cfgc[c] = st.column_config.Column(n)
    for c in hide:
        if c in view:
            cfgc[c] = None
    st.caption(f"{len(view):,} row(s)")
    extra = {"height": height} if height else {}
    st.dataframe(view, hide_index=True, column_config=cfgc, **extra, **STRETCH)
    if exports:
        out = view.drop(columns=[c for c in hide if c in view])
        download_buttons(out, name, key)
    return view


def sev_label(s: str) -> str:
    return SEV.get(s, ("", s))[1]


def render_html(doc: str, height: int = 700):
    import streamlit.components.v1 as components
    components.html(doc, height=height, scrolling=True)
