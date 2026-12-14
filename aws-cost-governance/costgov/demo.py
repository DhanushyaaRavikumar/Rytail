"""Synthetic DEMO data so the dashboard can be explored before any AWS connection exists.

Everything here is fabricated for demonstration (fake account IDs, fake resource IDs).
It is written to a separate database (data/demo.db) and is never mixed with live data.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np

from . import db
from .config import NO_RESOURCE_ID

EC2 = "Amazon Elastic Compute Cloud - Compute"
EC2_OTHER = "EC2 - Other"
RDS = "Amazon Relational Database Service"
S3 = "Amazon Simple Storage Service"
EKS = "Amazon Elastic Kubernetes Service"
LAMBDA = "AWS Lambda"
CLOUDFRONT = "Amazon CloudFront"
REDSHIFT = "Amazon Redshift"
CLOUDWATCH = "AmazonCloudWatch"
DYNAMO = "Amazon DynamoDB"
ELASTICACHE = "Amazon ElastiCache"
OPENSEARCH = "Amazon OpenSearch Service"
ELB = "Elastic Load Balancing"
SUPPORT = "AWS Support (Business)"

# (account_id, name, email) - all fake
DEMO_ACCOUNTS = [
    ("111111111101", "acme-prod-core", "aws-prod-core@example.com"),
    ("111111111102", "acme-prod-data", "aws-prod-data@example.com"),
    ("111111111103", "acme-prod-web", "aws-prod-web@example.com"),
    ("111111111104", "acme-shared-services", "aws-shared@example.com"),
    ("111111111105", "acme-staging", "aws-staging@example.com"),
    ("111111111106", "acme-qa", "aws-qa@example.com"),
    ("111111111107", "acme-dev", "aws-dev@example.com"),
    ("111111111108", "acme-sandbox", "aws-sandbox@example.com"),
]
# No override needed any more: the demo's 'env' tag classifies acme-shared-services as Production (env-tag rule).
DEMO_PROD_OVERRIDES: dict = {}

# synthetic governance data (all fake)
DEMO_TAGS = {  # tag key -> {account: (value, share of the account's cost that carries the tag)}
    "env": {"111111111101": ("production", .96), "111111111102": ("prod", .94), "111111111103": ("prod", .95),
            "111111111104": ("production", .90), "111111111105": ("staging", .92), "111111111106": ("qa", .88),
            "111111111107": ("dev", .85), "111111111108": ("sandbox", .60)},
    "team": {"111111111101": ("platform", .82), "111111111102": ("data", .90), "111111111103": ("web", .76),
             "111111111104": ("platform", .70), "111111111105": ("platform", .65), "111111111106": ("qa", .72),
             "111111111107": ("web", .55), "111111111108": ("data", .30)},
    "cost-center": {"111111111101": ("CC-1001", .55), "111111111102": ("CC-2001", .62), "111111111103": ("CC-1002", .40),
                    "111111111104": ("CC-9000", .35), "111111111105": ("CC-1001", .45), "111111111106": ("CC-1001", .40),
                    "111111111107": ("CC-1002", .30), "111111111108": ("CC-2001", .10)},
}
DEMO_CATEGORY = ("Business Unit", {"111111111101": ("Retail", .92), "111111111102": ("Analytics", .95),
                                   "111111111103": ("Retail", .90), "111111111104": ("Shared Services", .85),
                                   "111111111105": ("Retail", .80), "111111111106": ("Retail", .80),
                                   "111111111107": ("Analytics", .75), "111111111108": (None, 0.0)})
DEMO_ACCOUNT_BUDGETS = {"111111111101": 30000, "111111111102": 22000, "111111111103": 11000}

BASE = {
    "111111111101": {EC2: 300, EC2_OTHER: 60, RDS: 140, S3: 35, EKS: 120, ELB: 30, CLOUDWATCH: 25, ELASTICACHE: 45},
    "111111111102": {EC2: 150, RDS: 90, S3: 110, REDSHIFT: 220, LAMBDA: 20, CLOUDWATCH: 15, OPENSEARCH: 70, DYNAMO: 30},
    "111111111103": {EC2: 130, CLOUDFRONT: 85, S3: 40, LAMBDA: 35, ELB: 25, DYNAMO: 40, CLOUDWATCH: 12, EC2_OTHER: 25},
    "111111111104": {SUPPORT: 60, CLOUDWATCH: 20, EC2: 30, S3: 12},
    "111111111105": {EC2: 70, RDS: 40, EKS: 45, S3: 10, CLOUDWATCH: 6},
    "111111111106": {EC2: 45, RDS: 25, S3: 6, LAMBDA: 5},
    "111111111107": {EC2: 85, RDS: 35, EKS: 40, S3: 12, LAMBDA: 8, CLOUDWATCH: 5},
    "111111111108": {EC2: 20, S3: 4, LAMBDA: 2},
}
NONPROD = {"111111111105", "111111111106", "111111111107", "111111111108"}
RESOURCE_SERVICES = {EC2, RDS, S3, LAMBDA, EKS, ELASTICACHE, DYNAMO, REDSHIFT, OPENSEARCH, ELB, CLOUDFRONT}
REGION_SPLIT = {
    "prod": {"us-east-1": 0.55, "eu-west-1": 0.25, "ap-south-1": 0.15, "us-west-2": 0.05},
    "nonprod": {"us-east-1": 0.80, "us-west-2": 0.20},
}
GLOBAL_SERVICES = {CLOUDFRONT, SUPPORT}
DEMO_METRIC = "UnblendedCost"
HISTORY_DAYS = 120


def _resource_ids(rng, acct: str, name: str, service: str, n: int) -> list[str]:
    ids = []
    for i in range(n):
        if service == EC2:
            ids.append("i-0" + "".join(rng.choice(list("0123456789abcdef"), 16)))
        elif service == S3:
            ids.append(f"{name}-{['logs', 'data', 'backups', 'assets', 'artifacts', 'exports'][i % 6]}-{i}")
        elif service == RDS:
            ids.append(f"arn:aws:rds:us-east-1:{acct}:db:{name}-db-{i + 1}")
        elif service == LAMBDA:
            ids.append(f"arn:aws:lambda:us-east-1:{acct}:function:{name}-fn-{i + 1}")
        elif service == EKS:
            ids.append(f"arn:aws:eks:us-east-1:{acct}:cluster/{name}-eks-{i + 1}")
        elif service == ELASTICACHE:
            ids.append(f"arn:aws:elasticache:us-east-1:{acct}:cluster:{name}-redis-{i + 1}")
        elif service == DYNAMO:
            ids.append(f"arn:aws:dynamodb:us-east-1:{acct}:table/{name}-table-{i + 1}")
        elif service == REDSHIFT:
            ids.append(f"arn:aws:redshift:us-east-1:{acct}:cluster:{name}-rs-{i + 1}")
        elif service == OPENSEARCH:
            ids.append(f"arn:aws:es:us-east-1:{acct}:domain/{name}-search-{i + 1}")
        elif service == ELB:
            ids.append(f"arn:aws:elasticloadbalancing:us-east-1:{acct}:loadbalancer/app/{name}-alb-{i + 1}/" +
                       "".join(rng.choice(list("0123456789abcdef"), 16)))
        elif service == CLOUDFRONT:
            ids.append("E" + "".join(rng.choice(list("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"), 13)))
    return ids


def generate(conn, today=None, seed: int = 42) -> dict:
    """(Re)generate demo data relative to today. Returns a small summary."""
    rng = np.random.default_rng(seed)
    now = datetime.now(timezone.utc)
    today = today or now.date()
    frac_today = max(0.15, (now.hour * 60 + now.minute) / 1440)
    yesterday = today - timedelta(days=1)
    fetched_at = db.utcnow_iso()

    for t in ("cost_service_daily", "cost_region_daily", "cost_resource_daily", "accounts", "alerts",
              "cost_tag_daily", "cost_category_daily", "budgets_snapshot", "tag_keys_seen"):
        with conn:
            conn.execute(f"DELETE FROM {t}")
    db.upsert_accounts(conn, [{"id": a, "name": n, "email": e, "status": "ACTIVE"} for a, n, e in DEMO_ACCOUNTS], "demo")

    # injected, clearly "demo" anomalies on the latest complete day
    spikes = {("111111111102", REDSHIFT): 2.6, ("111111111107", EC2): 3.6,
              ("111111111103", CLOUDFRONT): 2.0, ("111111111101", EC2_OTHER): 1.9}

    # fixed resource catalogue per (account, service)
    catalogue = {}
    for acct, name, _ in DEMO_ACCOUNTS:
        for service in BASE[acct]:
            if service in RESOURCE_SERVICES:
                n = int(max(2, min(10, round(BASE[acct][service] / 18))))
                weights = rng.dirichlet(np.ones(n) * 1.4)
                catalogue[(acct, service)] = (_resource_ids(rng, acct, name, service, n), weights,
                                              float(rng.uniform(0.82, 0.97)), int(rng.integers(0, n)))

    svc_rows, res_rows, region_agg = [], [], {}
    days = [today - timedelta(days=i) for i in range(HISTORY_DAYS - 1, -1, -1)]
    for di, d in enumerate(days):
        weekend = d.weekday() >= 5
        for acct, name, _ in DEMO_ACCOUNTS:
            nonprod = acct in NONPROD
            for service, base in BASE[acct].items():
                growth = 1 + 0.0009 * di
                wk = (0.55 if nonprod and service in (EC2, RDS, EKS) else 0.93) if weekend else 1.0
                noise = rng.lognormal(0, 0.035)
                base_cost = base * growth * wk * noise
                mult = spikes.get((acct, service), 1.0) if d == yesterday else 1.0
                cost = base_cost * mult
                if d == today:
                    cost *= frac_today
                    base_cost *= frac_today
                svc_rows.append((d.isoformat(), acct, service, round(cost, 4)))
                split_key = "nonprod" if nonprod else "prod"
                shares = {"global": 1.0} if service in GLOBAL_SERVICES else REGION_SPLIT[split_key]
                for region, share in shares.items():
                    k = (d.isoformat(), region, service)
                    region_agg[k] = region_agg.get(k, 0.0) + cost * share
                # resource level: only the last 14 days exist in real Cost Explorer
                if (today - d).days <= 13 and (acct, service) in catalogue:
                    ids, weights, coverage, spike_idx = catalogue[(acct, service)]
                    extra = cost - base_cost
                    attributed = 0.0
                    for i, rid in enumerate(ids):
                        c = base_cost * coverage * weights[i] * rng.lognormal(0, 0.02)
                        if i == spike_idx:
                            c += extra * coverage
                        attributed += c
                        res_rows.append((d.isoformat(), acct, service, rid, round(c, 4)))
                    res_rows.append((d.isoformat(), acct, service, NO_RESOURCE_ID, round(max(cost - attributed, 0), 4)))

    with conn:
        conn.executemany("INSERT OR REPLACE INTO cost_service_daily(usage_date,account_id,service,cost,fetched_at,"
                         "metric,currency) VALUES(?,?,?,?,?,?,?)",
                         [(d, a, s, c, fetched_at, DEMO_METRIC, "USD") for d, a, s, c in svc_rows])
        conn.executemany("INSERT OR REPLACE INTO cost_region_daily(usage_date,region,service,cost,fetched_at,"
                         "metric,currency) VALUES(?,?,?,?,?,?,?)",
                         [(d, r, s, round(c, 4), fetched_at, DEMO_METRIC, "USD") for (d, r, s), c in region_agg.items()])
        conn.executemany("INSERT OR REPLACE INTO cost_resource_daily(usage_date,account_id,service,resource_id,cost,"
                         "fetched_at,metric,currency) VALUES(?,?,?,?,?,?,?,?)",
                         [(d, a, s, r, c, fetched_at, DEMO_METRIC, "USD") for d, a, s, r, c in res_rows])
    _governance_demo(conn, svc_rows, today, fetched_at)
    db.set_meta(conn, "demo_generated_at", fetched_at)
    db.set_meta(conn, "last_collect_ok", fetched_at)
    db.set_meta(conn, "last_data_change", fetched_at)
    return {"service_rows": len(svc_rows), "resource_rows": len(res_rows), "days": HISTORY_DAYS}


def _governance_demo(conn, svc_rows, today, fetched_at):
    """Synthetic tag / Cost Category / AWS Budgets data derived from the demo service rows."""
    from .classify import UNCATEGORIZED, UNTAGGED
    day_acct: dict = {}
    for d, a, _s, c in svc_rows:
        day_acct[(d, a)] = day_acct.get((d, a), 0.0) + c
    tag_rows, cat_rows = [], []
    cat_name, cat_map = DEMO_CATEGORY
    for (d, a), total in day_acct.items():
        for key, mapping in DEMO_TAGS.items():
            value, share = mapping[a]
            tag_rows.append((d, key, value, a, round(total * share, 4), fetched_at, DEMO_METRIC, "USD"))
            tag_rows.append((d, key, UNTAGGED, a, round(total * (1 - share), 4), fetched_at, DEMO_METRIC, "USD"))
        value, share = cat_map[a]
        if value:
            cat_rows.append((d, cat_name, value, a, round(total * share, 4), fetched_at, DEMO_METRIC, "USD"))
        cat_rows.append((d, cat_name, UNCATEGORIZED, a, round(total * (1 - share), 4), fetched_at, DEMO_METRIC, "USD"))
    with conn:
        conn.executemany("INSERT OR REPLACE INTO cost_tag_daily(usage_date,tag_key,tag_value,account_id,cost,fetched_at,"
                         "metric,currency) VALUES(?,?,?,?,?,?,?,?)", tag_rows)
        conn.executemany("INSERT OR REPLACE INTO cost_category_daily(usage_date,category,value,account_id,cost,"
                         "fetched_at,metric,currency) VALUES(?,?,?,?,?,?,?,?)", cat_rows)
    month_start = today.replace(day=1).isoformat()
    import calendar
    dim = calendar.monthrange(today.year, today.month)[1]
    mtd = {a: sum(c for (d, aa), c in day_acct.items() if aa == a and d >= month_start) for a in BASE}
    elapsed = max(today.day - 0.5, 1)

    def fc(v):
        return round(v / elapsed * dim, 2)
    org_mtd = sum(mtd.values())
    budgets = [{"budget_name": "Organization monthly (demo)", "budget_type": "COST", "time_unit": "MONTHLY",
                "scope": "Organization", "account_id": "", "limit_amount": 90000.0, "actual": round(org_mtd, 2),
                "forecast": fc(org_mtd), "unit": "USD"}]
    for a, limit in DEMO_ACCOUNT_BUDGETS.items():
        name = dict((x[0], x[1]) for x in DEMO_ACCOUNTS)[a]
        budgets.append({"budget_name": f"{name} monthly (demo)", "budget_type": "COST", "time_unit": "MONTHLY",
                        "scope": "Account", "account_id": a, "limit_amount": float(limit), "actual": round(mtd[a], 2),
                        "forecast": fc(mtd[a]), "unit": "USD"})
    db.replace_budgets_snapshot(conn, today.isoformat(), budgets, fetched_at)
    db.replace_tag_keys(conn, [
        {"tag_key": "env", "seen_in_cost_explorer": True, "status": "Active", "type": "UserDefined"},
        {"tag_key": "team", "seen_in_cost_explorer": True, "status": "Active", "type": "UserDefined"},
        {"tag_key": "cost-center", "seen_in_cost_explorer": True, "status": "Active", "type": "UserDefined"},
        {"tag_key": "owner", "seen_in_cost_explorer": False, "status": "Inactive", "type": "UserDefined"},
        {"tag_key": "aws:createdBy", "seen_in_cost_explorer": False, "status": "Inactive", "type": "AWSGenerated"},
    ], fetched_at)


def ensure_demo(conn, force: bool = False) -> None:
    """Generate demo data if missing or stale (older than yesterday)."""
    today = datetime.now(timezone.utc).date()
    row = conn.execute("SELECT MAX(usage_date) AS d FROM cost_service_daily").fetchone()
    if force or not row["d"] or row["d"] < today.isoformat():
        generate(conn)
