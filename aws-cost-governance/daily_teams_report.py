"""Post yesterday's Rytail AWS spend to a Microsoft Teams channel.

Run every evening by GitHub Actions (.github/workflows/daily-teams-report.yml) or by hand:

    python daily_teams_report.py --demo --dry-run      # print the message, no AWS, no Teams
    python daily_teams_report.py                       # real: AWS keys + TEAMS_WEBHOOK_URL from environment

Environment variables:
    AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY   read-only key (same as the dashboard)
    TEAMS_WEBHOOK_URL       Teams Workflows "post to a channel when a webhook request is received" URL
    PRODUCTION_ACCOUNT_IDS  optional, comma-separated; otherwise accounts named *prod* are Production
    BUDGET_LIMIT            monthly limit per environment shown in the message (default 150)
    APP_URL                 optional dashboard link for the "Open dashboard" button
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

from costgov import billing as b


def build_dataset(today, demo: bool) -> b.Dataset:
    if demo:
        return b.load_dataset(today, None)
    import boto3

    ce = boto3.client("ce", region_name="us-east-1")
    yesterday = today - timedelta(days=1)
    start = min(b.month_start(yesterday), yesterday - timedelta(days=1))
    daily = b.fetch_costs(ce, start, today + timedelta(days=1), "DAILY")   # ~1-3 billed requests
    names = b.account_names_from_org(boto3.client("organizations", region_name="us-east-1"))
    b.apply_names(daily, names)
    currencies = set(daily["currency"])
    currency = currencies.pop() if len(currencies) == 1 else "USD"
    return b.Dataset(pd.DataFrame(columns=b.COLUMNS), daily, False, currency, today)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--demo", action="store_true", help="use demo data (no AWS calls)")
    ap.add_argument("--dry-run", action="store_true", help="print the Teams message instead of posting it")
    args = ap.parse_args(argv)

    today = datetime.now(timezone.utc).date()
    prod_ids = [i for i in os.environ.get("PRODUCTION_ACCOUNT_IDS", "").split(",") if i.strip()]
    limit = float(os.environ.get("BUDGET_LIMIT") or 150)
    try:
        ds = build_dataset(today, args.demo)
        summary = b.daily_summary(ds, prod_ids)
        payload = b.teams_card(summary, limit, os.environ.get("APP_URL", ""))
        if args.dry_run:
            print(json.dumps(payload, indent=2))   # ASCII-escaped: safe on any console
            return 0
        url = os.environ.get("TEAMS_WEBHOOK_URL", "").strip()
        if not url:
            print("TEAMS_WEBHOOK_URL is not set.", file=sys.stderr)
            return 2
        b.post_to_teams(url, payload)
    except b.BillingError as exc:
        print(f"Daily Teams report failed: {exc}", file=sys.stderr)
        return 1
    print(f"Posted {summary.day}: {b.format_money(summary.total, summary.currency)} to Teams.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
