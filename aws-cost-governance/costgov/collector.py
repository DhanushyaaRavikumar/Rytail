"""Fetch cost data from AWS and store it in SQLite.

Data-latency facts that shape this module (also shown in the dashboard and e-mails):
  * Cost Explorer is refreshed by AWS on its own schedule (at least once every 24 hours).
    Calling it every 6 hours does NOT guarantee new numbers every 6 hours.
  * Today's (UTC) figures are partial and the last 1-2 days are restated, so every run
    re-fetches the most recent `refresh_days` days and replaces them.
  * Resource-level data only exists for the last 14 days. Older resource rows we stored
    earlier are kept; we can never back-fill them from AWS.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from . import db
from .aws_client import (AwsAccessError, AwsApiError, AwsAuthError, AwsDataUnavailable, AwsError,
                         CostExplorerClient, make_session)
from .config import DEFAULT_METRIC, require_valid

log = logging.getLogger("costgov.collector")

RESOURCE_WINDOW_DAYS = 14
MAX_HISTORY_DAYS = 420  # Cost Explorer keeps 14 months of daily data
SKIP_RESOURCE_SERVICES = ("Tax",)
SKIP_RESOURCE_PREFIXES = ("AWS Support",)


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _skip_for_resources(service: str) -> bool:
    return service in SKIP_RESOURCE_SERVICES or service.startswith(SKIP_RESOURCE_PREFIXES)


def collect(cfg: dict, conn, client: CostExplorerClient | None = None, force_backfill: bool = False,
            progress=None, today: date | None = None, run_kind: str = "collect") -> dict:
    """Run one collection cycle. Raises AwsAuthError / AwsAccessError on fatal problems."""
    progress = progress or (lambda msg: None)
    require_valid(cfg)                 # ConfigError before any AWS call
    aws = cfg["aws"]
    metric = aws.get("metric", DEFAULT_METRIC)
    today = today or utc_today()
    run_id = db.start_run(conn, run_kind)
    warnings: list[str] = []
    try:
        if client is None:
            session = make_session(aws.get("profile", ""), aws.get("region", "us-east-1"))
            client = CostExplorerClient(session, metric=metric,
                                        include_credits_refunds=aws.get("include_credits_refunds", False),
                                        pause=float(aws.get("request_pause_seconds", 0.3)))
        client.metric = metric
        client.include_credits_refunds = bool(aws.get("include_credits_refunds", False))
        fetched_at = db.utcnow_iso()

        # Never mix metrics: if stored rows use another metric, clear them and back-fill clean rows.
        other = db.stored_metrics(conn) - {metric}
        metric_switched = bool(other)
        if metric_switched:
            counts = db.switch_metric(conn, metric)
            force_backfill = True
            warnings.append(f"Cost metric changed from {', '.join(sorted(other))} to {metric}: stored service/region "
                            f"rows were cleared and history is being back-filled with {metric}. "
                            f"{counts.get('cost_resource_daily_archived', 0)} resource rows of the old metric were "
                            "moved to cost_resource_daily_archive (AWS cannot re-supply resource data older than 14 days).")

        progress("Verifying AWS identity and listing accounts…")
        accounts, source = client.list_accounts(aws.get("use_organizations", True))
        db.upsert_accounts(conn, accounts, source)

        has_history = conn.execute("SELECT 1 FROM cost_service_daily LIMIT 1").fetchone() is not None
        days = int(aws.get("refresh_days", 3))
        if force_backfill or not has_history:
            days = min(int(aws.get("backfill_days", 90)), MAX_HISTORY_DAYS)
        start, end_excl = today - timedelta(days=days - 1), today + timedelta(days=1)

        progress(f"Fetching service cost per account ({start} → {today})…")
        svc_rows = client.service_costs(start, end_excl)
        changed = db.replace_service_rows(conn, start.isoformat(), today.isoformat(), svc_rows, fetched_at, metric)
        currencies = sorted({r[-1] for r in svc_rows})
        if len(currencies) > 1:
            warnings.append(f"AWS returned more than one currency ({', '.join(currencies)}); totals mix currencies.")

        progress("Fetching region cost…")
        reg_rows = client.region_costs(start, end_excl)
        db.replace_region_rows(conn, start.isoformat(), today.isoformat(), reg_rows, fetched_at, metric)

        # ---- resource level: ONLY the last 14 days exist in Cost Explorer
        res_total, res_services = 0, 0
        has_res = conn.execute("SELECT 1 FROM cost_resource_daily LIMIT 1").fetchone() is not None
        # Resource queries are the expensive part (one billed API request per service). AWS only refreshes
        # Cost Explorer every ~24h, so skip them when nothing changed and they were fetched recently.
        skip_resources = False
        last_res = db.get_meta(conn, "last_resource_fetch")
        if has_res and not changed and not force_backfill and last_res:
            age_h = (datetime.now(timezone.utc) - datetime.strptime(last_res, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc)).total_seconds() / 3600
            skip_resources = age_h < float(aws.get("resource_refresh_hours", 24))
        res_days = RESOURCE_WINDOW_DAYS - 1 if (not has_res or force_backfill) else min(max(days, 3), RESOURCE_WINDOW_DAYS - 1)
        res_start = today - timedelta(days=res_days)
        recent_cut = (today - timedelta(days=RESOURCE_WINDOW_DAYS - 1)).isoformat()
        rows = conn.execute(
            "SELECT service, SUM(cost) AS c FROM cost_service_daily WHERE usage_date>=? GROUP BY service "
            "HAVING c>=? ORDER BY c DESC", (recent_cut, float(aws.get("resource_min_service_cost", 1.0)))).fetchall()
        services = [r["service"] for r in rows if not _skip_for_resources(r["service"])]
        services = [] if skip_resources else services[: int(aws.get("resource_services_top_n", 25))]
        no_resource_data: list[str] = []
        for i, service in enumerate(services, 1):
            progress(f"Fetching resource-level cost {i}/{len(services)}: {service}")
            try:
                r_rows = client.resource_costs(service, res_start, end_excl)
            except AwsDataUnavailable:
                # Resource-level data is enabled per service: one unavailable service must not hide the others.
                no_resource_data.append(service)
                continue
            except AwsApiError as exc:
                warnings.append(f"Resource-level fetch failed for '{service}': {exc}")
                continue
            db.replace_resource_rows(conn, service, res_start.isoformat(), today.isoformat(), r_rows, fetched_at, metric)
            res_total += len(r_rows)
            res_services += 1

        if res_services:
            db.set_meta(conn, "last_resource_fetch", fetched_at)
        if services:   # resource queries actually ran -> record which services had no resource-level data
            db.set_meta_json(conn, "no_resource_data", {"services": no_resource_data, "at": fetched_at})
        if no_resource_data:
            warnings.append(
                f"No resource-level data for {len(no_resource_data)} service(s): {', '.join(no_resource_data)}. "
                "Enable it in Billing and Cost Management → Cost Management preferences → 'Resource-level data at "
                "daily granularity' for these services (AWS says it can take up to 48 hours), or ignore it for "
                "services you do not need at resource level.")

        gov = collect_governance(cfg, conn, client, today, start, end_excl, force_backfill, fetched_at, metric,
                                 progress, warnings)
        progress("Reconciling stored totals with AWS (one GetCostAndUsage without GroupBy)…")
        recon = reconcile(conn, client, start, end_excl, today, metric, fetched_at, warnings)
        warnings.extend(client.notes)
        db.set_meta(conn, "last_collect_ok", fetched_at)
        if changed:
            db.set_meta(conn, "last_data_change", fetched_at)
        summary = {"ok": True, "api_calls": client.api_calls, "service_rows": len(svc_rows),
                   "region_rows": len(reg_rows), "resource_rows": res_total, "resource_services": res_services, "resource_skipped": skip_resources,
                   "no_resource_data": no_resource_data,
                   "accounts": len(accounts), "account_source": source, "data_changed": changed,
                   "metric": metric, "currency": currencies[0] if currencies else None,
                   "metric_switched": metric_switched, **gov, "reconciliation": recon,
                   "window": (start.isoformat(), today.isoformat()), "warnings": warnings}
        db.finish_run(conn, run_id, "ok" if not warnings else "ok-with-warnings",
                      "; ".join(warnings) or f"{len(svc_rows)} service rows", client.api_calls,
                      len(svc_rows), res_total, changed)
        return summary
    except AwsError as exc:
        db.finish_run(conn, run_id, "failed", str(exc), getattr(client, "api_calls", 0) if client else 0)
        log.error("Collection failed: %s", exc)
        raise
    except Exception as exc:  # unexpected bug - still leave a run record
        db.finish_run(conn, run_id, "failed", f"Unexpected error: {exc!r}")
        raise


RECON_ABS_TOLERANCE = 0.01     # currency units
RECON_PCT_TOLERANCE = 0.5      # percent


def recon_status(aws_total: float, app_total: float) -> tuple[float, float | None, str]:
    """(diff, diff_pct, 'match' | 'mismatch'). Mismatch when |diff| > 0.01 OR |diff| > 0.5 % of the AWS total.

    The percentage test only counts differences of at least half a cent, so float noise on near-zero days
    is never reported as a mismatch.
    """
    diff = round(app_total - aws_total, 6)
    pct = None if aws_total == 0 else abs(diff) / abs(aws_total) * 100
    bad = abs(diff) > RECON_ABS_TOLERANCE or (abs(diff) >= 0.005 and pct is not None and pct > RECON_PCT_TOLERANCE)
    return diff, (None if pct is None else round(pct, 4)), "mismatch" if bad else "match"


def reconcile(conn, client, start: date, end_excl: date, today: date, metric: str, fetched_at: str,
              warnings: list[str]) -> dict | None:
    """Compare the AWS daily total (no GroupBy, same metric and Credit/Refund filter) with the sum of the
    service rows just stored for the same window. Result stored per day + a summary in meta."""
    try:
        aws_days = client.daily_totals(start, end_excl)
    except (AwsAccessError, AwsAuthError, AwsApiError) as exc:
        warnings.append(f"Reconciliation skipped – {exc}")
        return None
    app = dict(conn.execute(
        "SELECT usage_date, SUM(cost) FROM cost_service_daily WHERE metric=? AND usage_date BETWEEN ? AND ? "
        "GROUP BY usage_date", (metric, start.isoformat(), today.isoformat())).fetchall())
    flt = client.record_type_filter_label()
    rows, bad = [], []
    for day in sorted(set(aws_days) | set(app)):
        aws_total, cur = aws_days.get(day, (0.0, "USD"))
        app_total = round(float(app.get(day) or 0.0), 6)
        diff, pct, status = recon_status(aws_total, app_total)
        rows.append({"usage_date": day, "metric": metric, "currency": cur, "aws_total": aws_total,
                     "app_total": app_total, "diff": diff, "diff_pct": pct, "status": status,
                     "partial": int(day == today.isoformat()), "record_type_filter": flt, "checked_at": fetched_at})
        if status == "mismatch":
            bad.append(day)
    db.replace_reconciliation(conn, rows)
    aws_sum = round(sum(r["aws_total"] for r in rows), 6)
    app_sum = round(sum(r["app_total"] for r in rows), 6)
    summary = {"checked_at": fetched_at, "window": [start.isoformat(), today.isoformat()], "metric": metric,
               "record_type_filter": flt, "days": len(rows), "mismatched_days": bad, "aws_total": aws_sum,
               "app_total": app_sum, "diff": round(app_sum - aws_sum, 6),
               "max_abs_diff": max((abs(r["diff"]) for r in rows), default=0.0),
               "status": "mismatch" if bad else "match", "currency": rows[0]["currency"] if rows else None}
    db.set_meta_json(conn, "reconciliation_last", summary)
    if bad:
        warnings.append(f"Reconciliation: stored totals differ from the AWS daily total on {len(bad)} day(s) "
                        f"({', '.join(bad[:5])}{'…' if len(bad) > 5 else ''}); largest difference "
                        f"{summary['max_abs_diff']:.2f}. Tolerance: {RECON_ABS_TOLERANCE} or {RECON_PCT_TOLERANCE}%.")
    return summary


def _hours_since(ts: str | None) -> float:
    if not ts:
        return 1e9
    try:
        then = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return 1e9
    return (datetime.now(timezone.utc) - then).total_seconds() / 3600


def tag_keys_to_track(cfg: dict) -> list[str]:
    gov = cfg.get("governance", {})
    keys = [str(k).strip() for k in gov.get("tag_keys", []) if str(k).strip()]
    env_key = str(gov.get("environment_tag_key") or "").strip()
    if env_key and env_key not in keys:
        keys.append(env_key)
    return keys


def collect_governance(cfg, conn, client, today, start, end_excl, force_backfill, fetched_at, metric,
                       progress, warnings) -> dict:
    """Tags, Cost Categories and AWS Budgets. Failures become warnings, never abort the cost fetch."""
    aws, gov = cfg["aws"], cfg.get("governance", {})
    backfill_start = today - timedelta(days=min(int(aws.get("backfill_days", 90)), MAX_HISTORY_DAYS) - 1)
    out = {"tag_rows": 0, "tag_keys_tracked": [], "category_rows": 0, "cost_categories": None, "aws_budgets": None}

    def guarded(label, fn):
        try:
            return fn()
        except (AwsAccessError, AwsAuthError) as exc:
            warnings.append(f"{label} skipped – {exc}")
        except AwsApiError as exc:
            warnings.append(f"{label} failed – {exc}")
        return None

    # --- tag key discovery (GetTags + ListCostAllocationTags): at most once a day, it rarely changes
    if force_backfill or _hours_since(db.get_meta(conn, "last_tag_discovery")) >= 24:
        progress("Discovering cost allocation tag keys…")
        found = guarded("Tag key discovery", lambda: client.discover_tag_keys(today - timedelta(days=30), end_excl))
        if found is not None:
            db.replace_tag_keys(conn, found, fetched_at)
            db.set_meta(conn, "last_tag_discovery", fetched_at)

    # --- cost per tag value (one paginated request per tag key per run)
    for key in tag_keys_to_track(cfg):
        new_key = not db.has_rows(conn, "cost_tag_daily", "tag_key=?", (key,))
        t_start = backfill_start if (force_backfill or new_key) else start
        progress(f"Fetching cost by tag '{key}'…")
        rows = guarded(f"Tag '{key}'", lambda: client.tag_costs(t_start, end_excl, key))
        if rows is None:
            continue
        db.replace_tag_rows(conn, key, t_start.isoformat(), today.isoformat(), rows, fetched_at, metric)
        out["tag_rows"] += len(rows)
        out["tag_keys_tracked"].append(key)

    # --- Cost Categories (definitions re-listed once a day, costs every run)
    cats = db.get_meta_json(conn, "cost_categories")
    if cats is None or force_backfill or _hours_since(db.get_meta(conn, "last_category_list")) >= 24:
        listed = guarded("Cost Categories", client.list_cost_categories)
        if listed is not None:
            cats = listed
            db.set_meta_json(conn, "cost_categories", cats)
            db.set_meta(conn, "last_category_list", fetched_at)
    if cats is not None:
        out["cost_categories"] = [c["name"] for c in cats]
        for c in cats[: int(gov.get("max_cost_categories", 10))]:
            name = c["name"]
            new_cat = not db.has_rows(conn, "cost_category_daily", "category=?", (name,))
            c_start = backfill_start if (force_backfill or new_cat) else start
            progress(f"Fetching cost by Cost Category '{name}'…")
            rows = guarded(f"Cost Category '{name}'", lambda: client.category_costs(name, c_start, end_excl))
            if rows is None:
                continue
            db.replace_category_rows(conn, name, c_start.isoformat(), today.isoformat(), rows, fetched_at, metric)
            out["category_rows"] += len(rows)

    # --- AWS Budgets of the management account (source of truth for budget vs actual vs forecast)
    if gov.get("use_aws_budgets", True):
        progress("Reading AWS Budgets…")

        def read_budgets():
            return client.list_budgets(client.caller_account())
        budgets = guarded("AWS Budgets (needs budgets:ViewBudget)", read_budgets)
        if budgets is not None:
            db.replace_budgets_snapshot(conn, today.isoformat(), budgets, fetched_at)
            out["aws_budgets"] = len(budgets)
    return out


__all__ = ["collect", "collect_governance", "AwsAuthError", "AwsAccessError"]
