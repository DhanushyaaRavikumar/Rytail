"""Step 4: UTC dates, single retry layer, extended verify() / test-aws output."""
import inspect
from datetime import date, datetime, timedelta, timezone

import boto3
import pytest

import run_monitor
from costgov import aws_client
from costgov.aws_client import BOTO_CONFIG, CostExplorerClient, utc_today
from fakes import (ACCT_PROD, TODAY, FakeBudgets, FakeCE, FakeSession, aws_budget, ce_calls, client_error,
                   make_client)

FIXED = date(2026, 12, 14)


@pytest.fixture()
def fixed_utc(monkeypatch):
    monkeypatch.setattr(aws_client, "utc_today", lambda: FIXED)


# ------------------------------------------------------------------ UTC
def test_utc_today_is_utc():
    assert utc_today() == datetime.now(timezone.utc).date()
    assert "date.today()" not in inspect.getsource(aws_client)        # no local-time dates anywhere


def test_verify_and_account_fallback_use_utc(fixed_utc):
    fake = FakeCE()
    c = make_client(fake)
    c.verify()
    first = ce_calls(fake, "get_cost_and_usage")[0]
    assert first["TimePeriod"] == {"Start": "2026-12-13", "End": "2026-12-14"}
    res = ce_calls(fake, "get_cost_and_usage_with_resources")[0]
    assert res["TimePeriod"] == {"Start": "2026-12-12", "End": "2026-12-14"}           # last 2 days
    c._accounts_from_cost_explorer()
    dv = ce_calls(fake, "get_dimension_values")[0]
    assert dv["TimePeriod"] == {"Start": "2026-11-14", "End": "2026-12-15"}


# ------------------------------------------------------------- retries
def test_single_retry_layer(monkeypatch):
    monkeypatch.setenv("AWS_CONFIG_FILE", "NUL" if __import__("os").name == "nt" else "/dev/null")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "NUL" if __import__("os").name == "nt" else "/dev/null")
    assert BOTO_CONFIG.retries == {"total_max_attempts": 1, "mode": "standard"}
    real = CostExplorerClient(boto3.Session(region_name="us-east-1"))        # builds a client, makes NO call
    assert real.ce.meta.config.retries["total_max_attempts"] == 1           # botocore will not retry
    assert real.ce.meta.region_name in ("us-east-1", "aws-global")          # CE endpoint lives in us-east-1
    assert "us-east-1" in real.ce.meta.endpoint_url
    # Budgets is a global service: created in us-east-1, botocore reports its partition alias "aws-global"
    assert real.budgets.meta.region_name in ("us-east-1", "aws-global") and real.budgets.meta.config.retries["total_max_attempts"] == 1


def test_custom_backoff_is_the_only_retry():
    sleeps = []
    fake = FakeCE(fail_first=2, fail_code="ThrottlingException")
    c = make_client(fake, sleep=sleeps.append)
    c.service_costs(TODAY, TODAY + timedelta(days=1))
    assert len([s for s in sleeps if s >= 1]) == 2                           # two back-offs: 1-2s, then 2-3s
    assert c.api_calls == 3                                                  # 2 throttled + 1 success, nothing hidden


def test_throttling_gives_up_after_max_retries():
    c = make_client(FakeCE(fail_first=99), max_retries=3)
    with pytest.raises(aws_client.AwsApiError, match="Throttled"):
        c.service_costs(TODAY, TODAY + timedelta(days=1))
    assert c.api_calls == 4


# --------------------------------------------------------------- verify
def test_verify_all_pass(fixed_utc):
    budgets = FakeBudgets([aws_budget("org", 100, 50), aws_budget("acct", 10, 5, account=ACCT_PROD)])
    r = make_client(FakeCE(tags={"team": []}, categories={"BU": []}),
                    session=FakeSession(budgets=budgets)).verify()
    names = [c["check"] for c in r["checks"]]
    assert names == ["sts:GetCallerIdentity", "ce:GetCostAndUsage", "organizations:DescribeOrganization",
                     "organizations:ListAccounts", "ce:GetTags", "ce:ListCostAllocationTags",
                     "ce:ListCostCategoryDefinitions", "budgets:DescribeBudgets", "ce:GetCostAndUsageWithResources"]
    assert r["all_passed"] and r["ok"] and r["account_count"] == 2 and r["resource_level_enabled"] is True
    assert r["is_management_account"] is True
    assert "2 budget(s), 1 per-account" in r["checks"][7]["detail"]


def test_verify_reports_exact_missing_iam_actions(fixed_utc):
    fake = FakeCE(denied={"GetTags", "ListCostCategoryDefinitions"})
    r = make_client(fake, session=FakeSession(orgs=False, budgets=FakeBudgets(denied=True))).verify()
    by = {c["check"]: c for c in r["checks"]}
    assert by["ce:GetCostAndUsage"]["status"] == "PASS"
    for check, action in [("ce:GetTags", "ce:GetTags"), ("ce:ListCostCategoryDefinitions", "ce:ListCostCategoryDefinitions"),
                          ("budgets:DescribeBudgets", "budgets:ViewBudget"),
                          ("organizations:ListAccounts", "organizations:ListAccounts"),
                          ("organizations:DescribeOrganization", "organizations:DescribeOrganization")]:
        assert by[check]["status"] == "FAIL" and f"add IAM action '{action}'" in by[check]["detail"]
    assert r["ok"] is True and r["all_passed"] is False


def test_verify_resource_level_not_enabled_and_not_management(fixed_utc):
    from fakes import EC2
    r = make_client(FakeCE(resource_unavailable={EC2}), session=FakeSession(management=False)).verify()
    by = {c["check"]: c for c in r["checks"]}
    assert by["ce:GetCostAndUsageWithResources"]["status"] == "FAIL"
    assert "NOT enabled" in by["ce:GetCostAndUsageWithResources"]["detail"] and r["resource_level_enabled"] is False
    assert by["organizations:DescribeOrganization"]["status"] == "FAIL"
    assert "NOT from the management account" in by["organizations:DescribeOrganization"]["detail"]


def test_verify_stops_when_credentials_fail():
    r = make_client(session=FakeSession(identity_error=client_error("ExpiredToken", "expired"))).verify()
    assert [c["status"] for c in r["checks"]] == ["FAIL"] and r["ok"] is False and "STS" in r["errors"][0]


# ------------------------------------------------------------- test-aws CLI
def test_test_aws_cli_output(monkeypatch, capsys, fixed_utc):
    session = FakeSession(budgets=FakeBudgets(denied=True))
    monkeypatch.setattr(run_monitor, "make_session", lambda profile, region: session)
    real_init = CostExplorerClient.__init__

    def init(self, sess, **kw):
        real_init(self, sess, ce_client=FakeCE(), pause=0, sleep=lambda s: None, **kw)
    monkeypatch.setattr(CostExplorerClient, "__init__", init)
    code = run_monitor.main(["test-aws", "--profile", "costgov"])
    out = capsys.readouterr().out
    assert code == 1                                                         # one check failed
    assert "profile 'costgov'" in out
    assert "PASS  sts:GetCallerIdentity" in out and "PASS  ce:GetCostAndUsage" in out
    assert "FAIL  budgets:DescribeBudgets" in out and "add IAM action 'budgets:ViewBudget'" in out
    assert "Summary: 8/9 checks passed." in out
    for secret_word in ("aws_secret_access_key", "SecretAccessKey", "AKIA"):
        assert secret_word not in out                                        # never prints credentials


def test_cli_rejects_invalid_metric(monkeypatch, capsys):
    import costgov.config as cc
    real = cc.load_config

    def bad():
        c = real()
        c["aws"]["metric"] = "Wrong"
        return c
    monkeypatch.setattr(run_monitor, "load_config", bad)
    assert run_monitor.main(["test-aws"]) == 2
    assert "aws.metric" in capsys.readouterr().out
