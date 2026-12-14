"""SQLite persistence for cost history, alerts, run log and email log.

Every cost row carries the Cost Explorer metric it was fetched with (UnblendedCost, ...) and the
currency AWS reported ("Unit"). Rows of different metrics are never mixed: when the configured
metric changes, the collector calls switch_metric() and back-fills clean rows.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .classify import dominant_tag_values, environment_map
from .config import DEFAULT_METRIC

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
    account_id TEXT PRIMARY KEY, name TEXT, email TEXT, status TEXT, source TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS cost_service_daily(
    usage_date TEXT NOT NULL, account_id TEXT NOT NULL, service TEXT NOT NULL,
    cost REAL NOT NULL, fetched_at TEXT NOT NULL,
    metric TEXT NOT NULL DEFAULT 'UnblendedCost', currency TEXT NOT NULL DEFAULT 'USD',
    PRIMARY KEY(usage_date, account_id, service, metric));
CREATE TABLE IF NOT EXISTS cost_region_daily(
    usage_date TEXT NOT NULL, region TEXT NOT NULL, service TEXT NOT NULL,
    cost REAL NOT NULL, fetched_at TEXT NOT NULL,
    metric TEXT NOT NULL DEFAULT 'UnblendedCost', currency TEXT NOT NULL DEFAULT 'USD',
    PRIMARY KEY(usage_date, region, service, metric));
CREATE TABLE IF NOT EXISTS cost_resource_daily(
    usage_date TEXT NOT NULL, account_id TEXT NOT NULL, service TEXT NOT NULL,
    resource_id TEXT NOT NULL, cost REAL NOT NULL, fetched_at TEXT NOT NULL,
    metric TEXT NOT NULL DEFAULT 'UnblendedCost', currency TEXT NOT NULL DEFAULT 'USD',
    PRIMARY KEY(usage_date, account_id, service, resource_id, metric));
CREATE INDEX IF NOT EXISTS ix_res_date ON cost_resource_daily(usage_date);
-- resource rows of a previous metric: kept (AWS cannot re-supply them) but never shown with current data
CREATE TABLE IF NOT EXISTS cost_resource_daily_archive(
    usage_date TEXT NOT NULL, account_id TEXT NOT NULL, service TEXT NOT NULL,
    resource_id TEXT NOT NULL, cost REAL NOT NULL, fetched_at TEXT NOT NULL,
    metric TEXT NOT NULL, currency TEXT NOT NULL,
    PRIMARY KEY(usage_date, account_id, service, resource_id, metric));
-- governance: cost by cost-allocation tag value ('(untagged)' = no value) and by Cost Category value
CREATE TABLE IF NOT EXISTS cost_tag_daily(
    usage_date TEXT NOT NULL, tag_key TEXT NOT NULL, tag_value TEXT NOT NULL, account_id TEXT NOT NULL,
    cost REAL NOT NULL, fetched_at TEXT NOT NULL, metric TEXT NOT NULL, currency TEXT NOT NULL,
    PRIMARY KEY(usage_date, tag_key, tag_value, account_id, metric));
CREATE TABLE IF NOT EXISTS cost_category_daily(
    usage_date TEXT NOT NULL, category TEXT NOT NULL, value TEXT NOT NULL, account_id TEXT NOT NULL,
    cost REAL NOT NULL, fetched_at TEXT NOT NULL, metric TEXT NOT NULL, currency TEXT NOT NULL,
    PRIMARY KEY(usage_date, category, value, account_id, metric));
-- one snapshot of every AWS Budget per UTC day (re-taken on every fetch that day)
CREATE TABLE IF NOT EXISTS budgets_snapshot(
    snapshot_date TEXT NOT NULL, budget_name TEXT NOT NULL, budget_type TEXT, time_unit TEXT, scope TEXT,
    account_id TEXT, limit_amount REAL, actual REAL, forecast REAL, unit TEXT, fetched_at TEXT NOT NULL,
    PRIMARY KEY(snapshot_date, budget_name));
CREATE TABLE IF NOT EXISTS tag_keys_seen(
    tag_key TEXT PRIMARY KEY, seen_in_cost_explorer INTEGER, status TEXT, type TEXT, last_used TEXT,
    fetched_at TEXT);
CREATE TABLE IF NOT EXISTS alerts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT UNIQUE, created_at TEXT,
    severity TEXT, kind TEXT, scope TEXT, message TEXT, details TEXT, emailed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT, kind TEXT,
    status TEXT, message TEXT, api_calls INTEGER DEFAULT 0, rows_service INTEGER DEFAULT 0,
    rows_resource INTEGER DEFAULT 0, data_changed INTEGER);
CREATE TABLE IF NOT EXISTS email_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, sent_at TEXT, kind TEXT, recipients TEXT,
    subject TEXT, status TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
-- A3: daily total straight from Cost Explorer (no GroupBy) vs the sum of stored service rows
CREATE TABLE IF NOT EXISTS reconciliation(
    usage_date TEXT NOT NULL, metric TEXT NOT NULL, currency TEXT, aws_total REAL, app_total REAL,
    diff REAL, diff_pct REAL, status TEXT, partial INTEGER DEFAULT 0, record_type_filter TEXT,
    checked_at TEXT NOT NULL, PRIMARY KEY(usage_date, metric));
"""

COST_TABLES = ("cost_service_daily", "cost_region_daily", "cost_resource_daily")
GOVERNANCE_TABLES = ("cost_tag_daily", "cost_category_daily")


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _columns(conn, table) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def migrate(conn) -> list[str]:
    """Bring an older database up to the current schema WITHOUT losing data.

    Only additive changes (ALTER TABLE ... ADD COLUMN with a constant default), so existing rows
    keep their values. Rows written before the metric column existed were always UnblendedCost/USD.
    """
    done = []
    for table in COST_TABLES:
        cols = _columns(conn, table)
        if "metric" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN metric TEXT NOT NULL DEFAULT '{DEFAULT_METRIC}'")
            done.append(f"{table}.metric")
        if "currency" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD'")
            done.append(f"{table}.currency")
    conn.commit()
    # Unique key must include the metric: (date, account, service/resource/tag/category, metric).
    # Older databases had a key without it -> rebuild the table, copying every row.
    for table in COST_TABLES + GOVERNANCE_TABLES:
        if "metric" not in primary_key(conn, table):
            cols = ", ".join(sorted(_columns(conn, table)))
            conn.execute(f"ALTER TABLE {table} RENAME TO {table}__old")
            conn.executescript(SCHEMA)                       # creates the table with the new key
            conn.execute(f"INSERT OR REPLACE INTO {table}({cols}) SELECT {cols} FROM {table}__old")
            conn.execute(f"DROP TABLE {table}__old")
            done.append(f"{table}.primary_key+metric")
    conn.commit()
    if done:
        conn.executescript(SCHEMA)                           # re-create indexes dropped with the old tables
    return done


def primary_key(conn, table) -> list[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [r[1] for r in sorted(rows, key=lambda r: r[5]) if r[5]]


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    conn.executescript(SCHEMA)
    migrate(conn)
    return conn


# ---------------------------------------------------------------- meta / runs
def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn, key, value):
    with conn:
        conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, str(value)))


def get_meta_json(conn, key, default=None):
    raw = get_meta(conn, key)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def set_meta_json(conn, key, value):
    set_meta(conn, key, json.dumps(value, default=str))


def start_run(conn, kind: str) -> int:
    with conn:
        cur = conn.execute("INSERT INTO runs(started_at, kind, status) VALUES(?,?,?)",
                           (utcnow_iso(), kind, "running"))
    return cur.lastrowid


def finish_run(conn, run_id: int, status: str, message: str = "", api_calls: int = 0,
               rows_service: int = 0, rows_resource: int = 0, data_changed=None):
    with conn:
        conn.execute(
            "UPDATE runs SET finished_at=?, status=?, message=?, api_calls=?, rows_service=?, "
            "rows_resource=?, data_changed=? WHERE id=?",
            (utcnow_iso(), status, message[:2000], api_calls, rows_service, rows_resource,
             None if data_changed is None else int(bool(data_changed)), run_id))


# ------------------------------------------------------------------ accounts
def upsert_accounts(conn, accounts: list[dict], source: str):
    now = utcnow_iso()
    with conn:
        conn.executemany(
            "INSERT INTO accounts(account_id,name,email,status,source,updated_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(account_id) DO UPDATE SET name=excluded.name, email=excluded.email, "
            "status=excluded.status, source=excluded.source, updated_at=excluded.updated_at",
            [(str(a["id"]), a.get("name") or str(a["id"]), a.get("email", ""), a.get("status", ""), source, now)
             for a in accounts])


# ------------------------------------------------------------- metric control
def stored_metrics(conn) -> set[str]:
    out = set()
    for t in COST_TABLES + GOVERNANCE_TABLES:
        out |= {r[0] for r in conn.execute(f"SELECT DISTINCT metric FROM {t}").fetchall()}
    return out


def switch_metric(conn, metric: str) -> dict:
    """Remove rows of any other metric so metrics are never mixed.

    Service/region rows are deleted (AWS can re-supply up to 14 months of them). Resource rows are
    MOVED to cost_resource_daily_archive because AWS only keeps 14 days of resource data.
    """
    counts = {}
    with conn:
        for t in ("cost_service_daily", "cost_region_daily") + GOVERNANCE_TABLES:
            counts[t] = conn.execute(f"DELETE FROM {t} WHERE metric<>?", (metric,)).rowcount
        conn.execute(
            "INSERT OR REPLACE INTO cost_resource_daily_archive"
            "(usage_date,account_id,service,resource_id,cost,fetched_at,metric,currency) "
            "SELECT usage_date,account_id,service,resource_id,cost,fetched_at,metric,currency "
            "FROM cost_resource_daily WHERE metric<>?", (metric,))
        counts["cost_resource_daily_archived"] = conn.execute(
            "DELETE FROM cost_resource_daily WHERE metric<>?", (metric,)).rowcount
        conn.execute("DELETE FROM meta WHERE key IN ('last_resource_fetch')")
    return counts


# --------------------------------------------------------------- cost writes
def _snapshot(conn, table: str, key_cols: list[str], where: str, params: tuple) -> dict:
    rows = conn.execute(f"SELECT {', '.join(key_cols)}, cost FROM {table} WHERE {where}", params).fetchall()
    return {tuple(r[:-1]): round(r[-1], 2) for r in rows if round(r[-1], 2) != 0}


def _replace(conn, table: str, key_cols: list[str], where: str, params: tuple, rows: list[tuple],
             fetched_at: str, metric: str) -> bool:
    """Atomically replace the rows matching `where` with `rows` (key..., cost, currency).

    Returns True if the stored figures changed (cent precision), i.e. AWS published new/restated data.
    """
    before = _snapshot(conn, table, key_cols, where, params)
    cols = key_cols + ["cost", "currency", "fetched_at", "metric"]
    with conn:
        conn.execute(f"DELETE FROM {table} WHERE {where}", params)
        conn.executemany(f"INSERT OR REPLACE INTO {table}({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                         [(*r[:-1], r[-1] or "USD", fetched_at, metric) for r in rows])
    after = _snapshot(conn, table, key_cols, where, params)
    return before != after


def replace_service_rows(conn, start: str, end_incl: str, rows, fetched_at: str, metric: str = DEFAULT_METRIC) -> bool:
    """rows = [(date, account_id, service, cost, currency)]. Returns data_changed."""
    return _replace(conn, "cost_service_daily", ["usage_date", "account_id", "service"],
                    "usage_date BETWEEN ? AND ?", (start, end_incl), rows, fetched_at, metric)


def replace_region_rows(conn, start, end_incl, rows, fetched_at, metric: str = DEFAULT_METRIC) -> bool:
    """rows = [(date, region, service, cost, currency)]"""
    return _replace(conn, "cost_region_daily", ["usage_date", "region", "service"],
                    "usage_date BETWEEN ? AND ?", (start, end_incl), rows, fetched_at, metric)


def replace_resource_rows(conn, service, start, end_incl, rows, fetched_at, metric: str = DEFAULT_METRIC) -> bool:
    """rows = [(date, account_id, resource_id, cost, currency)] for one service."""
    full = [(d, a, service, r, c, cur) for d, a, r, c, cur in rows]
    return _replace(conn, "cost_resource_daily", ["usage_date", "account_id", "service", "resource_id"],
                    "service=? AND usage_date BETWEEN ? AND ?", (service, start, end_incl), full, fetched_at, metric)


def replace_tag_rows(conn, tag_key, start, end_incl, rows, fetched_at, metric: str = DEFAULT_METRIC) -> bool:
    """rows = [(date, tag_key, tag_value, account_id, cost, currency)] for one tag key."""
    return _replace(conn, "cost_tag_daily", ["usage_date", "tag_key", "tag_value", "account_id"],
                    "tag_key=? AND usage_date BETWEEN ? AND ?", (tag_key, start, end_incl), rows, fetched_at, metric)


def replace_category_rows(conn, category, start, end_incl, rows, fetched_at, metric: str = DEFAULT_METRIC) -> bool:
    """rows = [(date, category, value, account_id, cost, currency)] for one Cost Category."""
    return _replace(conn, "cost_category_daily", ["usage_date", "category", "value", "account_id"],
                    "category=? AND usage_date BETWEEN ? AND ?", (category, start, end_incl), rows, fetched_at, metric)


def has_rows(conn, table: str, where: str = "1=1", params: tuple = ()) -> bool:
    return conn.execute(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1", params).fetchone() is not None


def replace_budgets_snapshot(conn, snapshot_date: str, budgets: list[dict], fetched_at: str):
    cols = ["budget_name", "budget_type", "time_unit", "scope", "account_id", "limit_amount", "actual", "forecast", "unit"]
    with conn:
        conn.execute("DELETE FROM budgets_snapshot WHERE snapshot_date=?", (snapshot_date,))
        conn.executemany(
            f"INSERT OR REPLACE INTO budgets_snapshot(snapshot_date, {', '.join(cols)}, fetched_at) "
            f"VALUES(?, {', '.join('?' * len(cols))}, ?)",
            [(snapshot_date, *[b.get(c) for c in cols], fetched_at) for b in budgets])


def latest_budgets(conn) -> pd.DataFrame:
    return pd.read_sql("SELECT * FROM budgets_snapshot WHERE snapshot_date=(SELECT MAX(snapshot_date) FROM "
                       "budgets_snapshot) ORDER BY scope, budget_name", conn)


def replace_tag_keys(conn, items: list[dict], fetched_at: str):
    with conn:
        conn.execute("DELETE FROM tag_keys_seen")
        conn.executemany("INSERT INTO tag_keys_seen(tag_key, seen_in_cost_explorer, status, type, last_used, fetched_at) "
                         "VALUES(?,?,?,?,?,?)",
                         [(i["tag_key"], int(bool(i.get("seen_in_cost_explorer"))), i.get("status", ""),
                           i.get("type", ""), i.get("last_used", ""), fetched_at) for i in items])


# -------------------------------------------------------------------- alerts
def insert_alert(conn, dedupe_key, severity, kind, scope, message, details=None):
    """Returns new alert id, or None if this alert (same dedupe key) already exists."""
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO alerts(dedupe_key, created_at, severity, kind, scope, message, details) "
                "VALUES(?,?,?,?,?,?,?)",
                (dedupe_key, utcnow_iso(), severity, kind, scope, message, json.dumps(details or {}, default=str)))
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def mark_alerts_emailed(conn, ids):
    if ids:
        with conn:
            conn.executemany("UPDATE alerts SET emailed=1 WHERE id=?", [(i,) for i in ids])


def log_email(conn, kind, recipients, subject, status, error=""):
    with conn:
        conn.execute("INSERT INTO email_log(sent_at,kind,recipients,subject,status,error) VALUES(?,?,?,?,?,?)",
                     (utcnow_iso(), kind, ", ".join(recipients), subject, status, error[:1000]))


def last_email(conn, kind, status="sent"):
    row = conn.execute("SELECT sent_at FROM email_log WHERE kind=? AND status=? ORDER BY id DESC LIMIT 1",
                       (kind, status)).fetchone()
    return row["sent_at"] if row else None


# ------------------------------------------------------------- reconciliation
def replace_reconciliation(conn, rows: list[dict]):
    cols = ["usage_date", "metric", "currency", "aws_total", "app_total", "diff", "diff_pct", "status", "partial",
            "record_type_filter", "checked_at"]
    with conn:
        conn.executemany(f"INSERT OR REPLACE INTO reconciliation({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                         [tuple(r.get(c) for c in cols) for r in rows])


def load_reconciliation(conn, metric: str | None = None) -> pd.DataFrame:
    q, p = "SELECT * FROM reconciliation", ()
    if metric:
        q, p = q + " WHERE metric=?", (metric,)
    return pd.read_sql(q + " ORDER BY usage_date DESC", conn, params=p)


# ------------------------------------------------------------------- frames
def data_meta(conn) -> dict:
    """Metric and currency of the stored data (most common value; normally there is exactly one)."""
    m = conn.execute("SELECT metric, COUNT(*) n FROM cost_service_daily GROUP BY metric ORDER BY n DESC").fetchall()
    c = conn.execute("SELECT currency, COUNT(*) n FROM cost_service_daily GROUP BY currency ORDER BY n DESC").fetchall()
    return {"metric": m[0]["metric"] if m else None, "metrics": [r["metric"] for r in m],
            "currency": c[0]["currency"] if c else "USD", "currencies": [r["currency"] for r in c]}


def load_frames(conn, cfg) -> dict[str, pd.DataFrame]:
    """Load all cost tables as DataFrames with account name and environment attached."""
    acc = pd.read_sql("SELECT account_id, name FROM accounts", conn)
    svc = pd.read_sql("SELECT usage_date AS date, account_id, service, cost FROM cost_service_daily", conn)
    res = pd.read_sql("SELECT usage_date AS date, account_id, service, resource_id, cost FROM cost_resource_daily", conn)
    reg = pd.read_sql("SELECT usage_date AS date, region, service, cost FROM cost_region_daily", conn)
    tags = pd.read_sql("SELECT usage_date AS date, tag_key, tag_value, account_id, cost FROM cost_tag_daily", conn)
    cats = pd.read_sql("SELECT usage_date AS date, category, value, account_id, cost FROM cost_category_daily", conn)
    tag_keys = pd.read_sql("SELECT tag_key, seen_in_cost_explorer, status, type, last_used, fetched_at "
                           "FROM tag_keys_seen ORDER BY tag_key", conn)

    names = dict(zip(acc["account_id"].astype(str), acc["name"]))
    ids = set(map(str, svc["account_id"].unique())) | set(map(str, res["account_id"].unique())) | set(names)
    tags["account_id"] = tags["account_id"].astype(str)
    env_key = cfg.get("governance", {}).get("environment_tag_key", "")
    env_tags = dominant_tag_values(tags, env_key)
    env = environment_map([(i, names.get(i, i)) for i in sorted(ids | set(tags["account_id"]) | set(cats["account_id"].astype(str)))],
                          cfg, env_tags)

    def enrich(df):
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
        if "account_id" in df:
            df["account_id"] = df["account_id"].astype(str)
            df["account"] = df["account_id"].map(lambda a: names.get(a, a))
            df["environment"] = df["account_id"].map(lambda a: env[a][0])
        return df

    accounts = pd.DataFrame(
        [{"account_id": i, "account": names.get(i, i), "environment": env[i][0], "rule": env[i][1],
          "env_tag_value": env_tags.get(i, "")} for i in sorted(ids)],
        columns=["account_id", "account", "environment", "rule", "env_tag_value"])
    return {"svc": enrich(svc), "res": enrich(res), "reg": enrich(reg), "tags": enrich(tags), "cats": enrich(cats),
            "aws_budgets": latest_budgets(conn), "tag_keys": tag_keys, "accounts": accounts, "meta": data_meta(conn)}


def data_freshness(conn) -> dict:
    row = conn.execute("SELECT MAX(usage_date) AS d, MAX(fetched_at) AS f FROM cost_service_daily").fetchone()
    last_ok = get_meta(conn, "last_collect_ok")
    last_changed = get_meta(conn, "last_data_change")
    return {"latest_usage_date": row["d"], "last_fetch": row["f"], "last_collect_ok": last_ok,
            "last_data_change": last_changed}
