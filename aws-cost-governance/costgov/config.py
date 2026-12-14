"""Configuration: defaults, load/save, paths. All settings live in config.json."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("COSTGOV_DATA_DIR", APP_DIR / "data"))
LOG_DIR = Path(os.environ.get("COSTGOV_LOG_DIR", APP_DIR / "logs"))
CONFIG_PATH = Path(os.environ.get("COSTGOV_CONFIG", APP_DIR / "config.json"))

ENV_PROD = "Production"
ENV_NONPROD = "Non-Production"
ENVIRONMENTS = (ENV_PROD, ENV_NONPROD)
NO_RESOURCE_ID = "(no resource ID)"

# Cost Explorer metrics this app supports. Unblended = what was billed before discounts are spread;
# Net* = after discounts/credits applied at line level; Amortized = upfront RI/SP fees spread over the term.
VALID_METRICS = ("UnblendedCost", "NetUnblendedCost", "AmortizedCost", "NetAmortizedCost")
DEFAULT_METRIC = "UnblendedCost"


class ConfigError(ValueError):
    """config.json contains an invalid value. The message says what to fix."""


DEFAULT_CONFIG: dict = {
    # "demo" = synthetic sample data in its own database (never mixed with live data)
    # "live" = real data fetched from AWS Cost Explorer
    "mode": "demo",
    "aws": {
        "profile": "",                 # AWS CLI profile name; blank = default credential chain
        "region": "us-east-1",         # Cost Explorer is a global service served from us-east-1
        "metric": DEFAULT_METRIC,      # one of VALID_METRICS
        "use_organizations": True,     # list accounts via AWS Organizations (management account)
        "backfill_days": 90,           # history pulled on the very first fetch (max ~420 = 14 months)
        "refresh_days": 3,             # days re-fetched on every run (AWS restates recent days)
        "resource_services_top_n": 25, # max services queried for resource-level detail per run
        "resource_min_service_cost": 1.0,
        "resource_refresh_hours": 24,  # skip billed resource-level queries if nothing changed and fetched more recently
        "include_credits_refunds": False,  # False = exclude Credit and Refund record types
        "request_pause_seconds": 0.3,  # pause between API calls to stay under rate limits
    },
    "classification": {
        "default_environment": ENV_NONPROD,
        # an account whose NAME contains one of these words (split on - _ space .) is Production
        "production_keywords": ["prod", "prd", "production", "live"],
        # explicit overrides win over keywords: {"123456789012": "Production"}
        "account_overrides": {},
    },
    "governance": {
        # cost allocation tag keys to track (must be ACTIVATED in Billing -> Cost allocation tags)
        "tag_keys": [],
        # tag whose value decides Production vs Non-Production (rule 2, after explicit overrides)
        "environment_tag_key": "env",
        # tag values (case-insensitive, exact) that map to each environment
        "environment_tag_values": {
            ENV_PROD: ["prod", "production", "prd", "live"],
            ENV_NONPROD: ["dev", "development", "test", "testing", "qa", "staging", "stage", "stg", "uat",
                          "sandbox", "nonprod", "non-prod", "non-production", "preprod", "pre-prod", "demo"],
        },
        "tag_coverage_min_pct": 80,     # alert when tagged cost / total cost falls below this
        "max_cost_categories": 10,      # each Cost Category costs one (paginated) API request per run
        "use_aws_budgets": True,        # AWS Budgets is the source of truth; config budgets are a fallback
    },
    "budgets": {
        # Optional LOCAL TARGETS. AWS Budgets is the source of truth; a local target is shown (labelled
        # "local target") ONLY when you set a non-zero value here. 0 / empty = none.
        "organization_monthly": 0,
        "environment_monthly": {},
        "account_monthly": {},
        "warn_pct": 80,
        "critical_pct": 100,
    },
    "thresholds": {
        "baseline_days": 14,              # history window used as the "normal" baseline
        "min_history_days": 7,            # no anomaly checks until this much history exists
        "z_score": 3.0,                   # service-level: must also exceed mean + z*std
        "service_pct_increase": 30,       # % above baseline average
        "service_min_abs_usd": 25,        # and at least this many USD above baseline average
        "resource_pct_increase": 50,
        "resource_min_abs_usd": 10,
        "org_daily_pct_increase": 15,
        "org_daily_min_abs_usd": 100,
        "critical_multiplier": 3,         # critical if increase >= multiplier * min_abs and >= 100%
        "ignore_today_partial": True,     # today's (incomplete) UTC day is never used for alerts
        "max_alerts_per_email": 25,
    },
    "email": {
        "enabled": False,
        "smtp_host": "",
        "smtp_port": 587,
        "security": "starttls",           # starttls | ssl | none
        "username": "",
        "password": "",                   # prefer env var COSTGOV_SMTP_PASSWORD
        "from_addr": "",
        "recipients_6h": [],
        "recipients_12h": [],
        "send_6h_only_if_new_alerts": True,
        "attach_excel_12h": True,
        "subject_prefix": "[AWS Cost Governance]",
        "dashboard_url": "http://localhost:8501",
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in (
            "account_overrides", "account_monthly", "environment_monthly", "environment_tag_values"
        ):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: Path | None = None) -> dict:
    path = Path(path or CONFIG_PATH)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path.exists():
        # utf-8-sig tolerates a BOM (Windows PowerShell 5.1 "Set-Content -Encoding utf8" writes one)
        with open(path, "r", encoding="utf-8-sig") as fh:
            cfg = deep_merge(cfg, json.load(fh))
    return cfg


def save_config(cfg: dict, path: Path | None = None) -> None:
    path = Path(path or CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:   # UTF-8 WITHOUT BOM
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def set_mode(mode: str, path: Path | None = None) -> dict:
    """Change only "mode" in config.json, keeping every other key exactly as written (no defaults added).

    Reads with utf-8-sig (BOM tolerated), validates, writes atomically as UTF-8 without BOM.
    """
    if mode not in ("demo", "live"):
        raise ConfigError(f"mode must be 'demo' or 'live' (got {mode!r}).")
    path = Path(path or CONFIG_PATH)
    raw: dict = {}
    if path.exists():
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = json.load(fh)
    raw["mode"] = mode
    require_valid(deep_merge(DEFAULT_CONFIG, raw))
    save_config(raw, path)
    return raw


def validate_config(cfg: dict) -> list[str]:
    """Return a list of human-readable problems (empty list = valid)."""
    problems = []
    if cfg.get("mode") not in ("demo", "live"):
        problems.append(f"config.json \"mode\" must be \"demo\" or \"live\" (found {cfg.get('mode')!r}).")
    metric = cfg.get("aws", {}).get("metric", DEFAULT_METRIC)
    if metric not in VALID_METRICS:
        problems.append(f"config.json \"aws.metric\" is {metric!r}, which is not supported. "
                        f"Use one of: {', '.join(VALID_METRICS)}.")
    gov = cfg.get("governance", {})
    if not isinstance(gov.get("tag_keys", []), list):
        problems.append("config.json \"governance.tag_keys\" must be a list of tag key strings, e.g. [\"team\", \"env\"].")
    try:
        pct = float(gov.get("tag_coverage_min_pct", 80))
        if not 0 <= pct <= 100:
            raise ValueError
    except (TypeError, ValueError):
        problems.append("config.json \"governance.tag_coverage_min_pct\" must be a number between 0 and 100.")
    return problems


def require_valid(cfg: dict) -> None:
    problems = validate_config(cfg)
    if problems:
        raise ConfigError(" ".join(problems))


def db_path(cfg: dict) -> Path:
    """Demo and live data are stored in separate files so they can never be mixed."""
    name = "demo.db" if cfg.get("mode", "demo") == "demo" else "costgov.db"
    return DATA_DIR / name
