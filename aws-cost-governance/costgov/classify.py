"""Production / Non-Production classification of AWS accounts.

Rule order (first match wins):
  1. override   - explicit entry in classification.account_overrides
  2. env-tag    - value of the cost allocation tag governance.environment_tag_key (default "env"),
                  taken as the account's dominant tagged value over the last 30 stored days
  3. name-rule  - account name contains a whole-word production keyword (prod, prd, production, live)
  4. default    - classification.default_environment
"""
from __future__ import annotations

import re

import pandas as pd

from .config import ENV_NONPROD, ENV_PROD, ENVIRONMENTS

UNTAGGED = "(untagged)"
UNCATEGORIZED = "(uncategorized)"
DEFAULT_ENV_TAG_VALUES = {
    ENV_PROD: ["prod", "production", "prd", "live"],
    ENV_NONPROD: ["dev", "development", "test", "testing", "qa", "staging", "stage", "stg", "uat", "sandbox",
                  "nonprod", "non-prod", "non-production", "preprod", "pre-prod", "demo"],
}


def _tokens(name: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", (name or "").lower()) if t}


def _norm(value: str) -> str:
    return re.sub(r"[\s_]+", "-", (value or "").strip().lower())


def env_from_tag(value: str | None, cfg: dict) -> str | None:
    """Map an env tag value to an environment by EXACT (case-insensitive) match; None if unknown.

    Exact matching avoids traps such as 'pre-prod' or 'non-prod' being read as 'prod'.
    """
    if not value or value == UNTAGGED:
        return None
    mapping = cfg.get("governance", {}).get("environment_tag_values") or DEFAULT_ENV_TAG_VALUES
    v = _norm(value)
    for env in (ENV_NONPROD, ENV_PROD):
        if v in {_norm(x) for x in mapping.get(env, [])}:
            return env
    return None


def classify_account(account_id: str, name: str, cfg: dict, env_tag_value: str | None = None) -> tuple[str, str]:
    """Return (environment, rule) where rule is 'override', 'env-tag', 'name-rule' or 'default'."""
    cl = cfg["classification"]
    override = cl.get("account_overrides", {}).get(str(account_id))
    if override in ENVIRONMENTS:
        return override, "override"
    tag_env = env_from_tag(env_tag_value, cfg)
    if tag_env:
        return tag_env, "env-tag"
    keywords = {k.strip().lower() for k in cl.get("production_keywords", []) if k.strip()}
    if keywords & _tokens(name):
        return ENV_PROD, "name-rule"
    return cl.get("default_environment"), "default"


def environment_map(accounts: list[tuple[str, str]], cfg: dict,
                    env_tags: dict[str, str] | None = None) -> dict[str, tuple[str, str]]:
    """accounts: [(account_id, name)] -> {account_id: (environment, rule)}"""
    env_tags = env_tags or {}
    return {str(a): classify_account(a, n, cfg, env_tags.get(str(a))) for a, n in accounts}


def dominant_tag_values(tags: pd.DataFrame, tag_key: str, days: int = 30) -> dict[str, str]:
    """{account_id: tag value carrying the most cost} for `tag_key`, ignoring untagged cost."""
    if tags is None or tags.empty or not tag_key:
        return {}
    t = tags[(tags["tag_key"] == tag_key) & (tags["tag_value"] != UNTAGGED)]
    if t.empty:
        return {}
    dates = pd.to_datetime(t["date"])
    t = t[dates >= dates.max() - pd.Timedelta(days=days - 1)]
    g = t.groupby(["account_id", "tag_value"])["cost"].sum().reset_index()
    g = g[g["cost"] > 0].sort_values("cost", ascending=False).drop_duplicates("account_id")
    return dict(zip(g["account_id"].astype(str), g["tag_value"]))
