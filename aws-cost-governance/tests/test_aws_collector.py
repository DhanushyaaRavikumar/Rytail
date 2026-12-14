"""Collector + AWS client tested against a FAKE Cost Explorer (no real AWS access needed).

The fake mimics the real response shapes (ResultsByTime / Groups / Keys / NextPageToken)
and error codes, so pagination, throttling back-off, auth/permission failures and missing
resource IDs are all exercised.
"""
from datetime import date, timedelta

import botocore.exceptions as bexc
import pytest

from costgov import db
from costgov.aws_client import (AwsAccessError, AwsAuthError, AwsDataUnavailable, CostExplorerClient)
from costgov.collector import collect
from costgov.config import NO_RESOURCE_ID, DEFAULT_CONFIG
import copy

TODAY = date(2026, 12, 14)


def client_error(code, msg="x"):
    return bexc.ClientError({"Error": {"Code": code, "Message": msg}}, "op")


class FakeCE:
    """Returns 2 pages for every query; can inject failures."""

    def __init__(self, fail_first=0, fail_code="ThrottlingException", resource_error=None):
        self.calls = []
        self.fail_left = fail_first
        self.fail_code = fail_code
        self.resource_error = resource_error

    def _days(self, period):
        s, e = date.fromisoformat(period["Start"]), date.fromisoformat(period["End"])
        return [s + timedelta(days=i) for i in range((e - s).days)]

    def _page(self, kwargs, builder):
        token = kwargs.get("NextPageToken")
        days = self._days(kwargs["TimePeriod"])
        half = max(1, len(days) // 2)
        chunk = days[:half] if not token else days[half:]
        resp = {"ResultsByTime": [{"TimePeriod": {"Start": d.isoformat(), "End": (d + timedelta(days=1)).isoformat()},
                                   "Groups": builder(d)} for d in chunk]}
        if not token and len(days) > 1:
            resp["NextPageToken"] = "p2"
        return resp

    def _maybe_fail(self):
        if self.fail_left > 0:
            self.fail_left -= 1
            raise client_error(self.fail_code, "boom")

    def get_cost_and_usage(self, **kw):
        self.calls.append(("get_cost_and_usage", kw))
        self._maybe_fail()
        keys = [g["Key"] for g in kw.get("GroupBy", [])]
        if keys == ["LINKED_ACCOUNT", "SERVICE"]:
            b = lambda d: [{"Keys": [a, s], "Metrics": {"UnblendedCost": {"Amount": str(amt), "Unit": "USD"}}}
                           for a, s, amt in (("111111111101", "Amazon Elastic Compute Cloud - Compute", 100.5),
                                             ("111111111101", "Amazon Simple Storage Service", 20.25),
                                             ("222222222202", "Amazon Elastic Compute Cloud - Compute", 40.0),
                                             ("222222222202", "Tax", 5.0))]
        elif keys == ["REGION", "SERVICE"]:
            b = lambda d: [{"Keys": ["us-east-1", "Amazon Elastic Compute Cloud - Compute"], "Metrics": {"UnblendedCost": {"Amount": "100"}}},
                           {"Keys": ["NoRegion", "Tax"], "Metrics": {"UnblendedCost": {"Amount": "5"}}}]
        else:
            b = lambda d: []
        return self._page(kw, b)

    def get_cost_and_usage_with_resources(self, **kw):
        self.calls.append(("get_cost_and_usage_with_resources", kw))
        if self.resource_error:
            raise client_error(self.resource_error, "Resource-level data is not enabled")
        assert "Filter" in kw, "Filter is mandatory for GetCostAndUsageWithResources"
        assert (date.fromisoformat(kw["TimePeriod"]["Start"]) >= TODAY - timedelta(days=13)), "resource window must be <=14 days"
        b = lambda d: [
            {"Keys": ["111111111101", "i-0abc"], "Metrics": {"UnblendedCost": {"Amount": "60"}}},
            {"Keys": ["111111111101", "NoResourceId"], "Metrics": {"UnblendedCost": {"Amount": "10"}}},
            {"Keys": ["222222222202", ""], "Metrics": {"UnblendedCost": {"Amount": "5"}}}]
        return self._page(kw, b)

    def get_dimension_values(self, **kw):
        return {"DimensionValues": [{"Value": "111111111101", "Attributes": {"description": "acme-prod"}}]}

    # governance APIs: nothing defined in this account
    def get_tags(self, **kw):
        return {"Tags": []}

    def list_cost_allocation_tags(self, **kw):
        return {"CostAllocationTags": []}

    def list_cost_category_definitions(self, **kw):
        return {"CostCategoryReferences": []}


class FakeSession:
    profile_name = "fake"

    def __init__(self, orgs=True, identity_error=None):
        self.orgs, self.identity_error = orgs, identity_error

    def client(self, name, **kw):
        s = self
        if name == "sts":
            class STS:
                def get_caller_identity(self):
                    if s.identity_error:
                        raise s.identity_error
                    return {"Account": "111111111101", "Arn": "arn:aws:iam::111111111101:user/costgov", "UserId": "AID"}
            return STS()
        if name == "organizations":
            class Org:
                def list_accounts(self, **kw):
                    if not s.orgs:
                        raise client_error("AccessDeniedException", "no org perms")
                    return {"Accounts": [{"Id": "111111111101", "Name": "acme-prod", "Email": "a@x", "Status": "ACTIVE"},
                                         {"Id": "222222222202", "Name": "acme-dev", "Email": "b@x", "Status": "ACTIVE"}]}

                def describe_organization(self):
                    return {"Organization": {"ManagementAccountId": "111111111101"}}
            return Org()
        if name == "budgets":
            class Budgets:
                def describe_budgets(self, **kw):
                    return {}
            return Budgets()
        raise KeyError(name)


def make_client(fake, **kw):
    return CostExplorerClient(FakeSession(**kw.pop("session", {})), ce_client=fake, pause=0, sleep=lambda s: None, **kw)


@pytest.fixture()
def live_cfg():
    c = copy.deepcopy(DEFAULT_CONFIG)
    c["mode"] = "live"
    c["aws"]["backfill_days"] = 10
    return c


def test_pagination_and_aggregation(tmp_path, live_cfg):
    conn = db.connect(tmp_path / "live.db")
    fake = FakeCE()
    s = collect(live_cfg, conn, client=make_client(fake), today=TODAY)
    assert s["ok"] and s["accounts"] == 2 and s["account_source"] == "organizations"
    # 10 days x 4 service rows -> proves BOTH pages were consumed
    assert s["service_rows"] == 40
    assert conn.execute("SELECT COUNT(DISTINCT usage_date) FROM cost_service_daily").fetchone()[0] == 10
    # exclusion of credits/refunds is sent by default
    first = [c for c in fake.calls if c[0] == "get_cost_and_usage"][0][1]
    assert first["Filter"] == {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}


def test_resource_level_window_missing_ids_and_skips(tmp_path, live_cfg):
    conn = db.connect(tmp_path / "live.db")
    fake = FakeCE()
    collect(live_cfg, conn, client=make_client(fake), today=TODAY)
    queried = {c[1]["Filter"]["And"][0]["Dimensions"]["Values"][0] for c in fake.calls if c[0] == "get_cost_and_usage_with_resources"}
    assert "Tax" not in queried                      # services without resource IDs are not queried
    ids = {r[0] for r in conn.execute("SELECT DISTINCT resource_id FROM cost_resource_daily")}
    assert ids == {"i-0abc", NO_RESOURCE_ID}         # 'NoResourceId' and '' both normalised
    assert conn.execute("SELECT MIN(usage_date) FROM cost_resource_daily").fetchone()[0] >= (TODAY - timedelta(days=13)).isoformat()


def test_refresh_replaces_recent_days_and_detects_change(tmp_path, live_cfg):
    conn = db.connect(tmp_path / "live.db")
    collect(live_cfg, conn, client=make_client(FakeCE()), today=TODAY)
    s2 = collect(live_cfg, conn, client=make_client(FakeCE()), today=TODAY)
    assert s2["data_changed"] is False               # identical numbers => AWS had no new data
    assert s2["resource_skipped"] is True and s2["resource_rows"] == 0   # saves billed API calls
    assert s2["window"][0] == (TODAY - timedelta(days=2)).isoformat()   # refresh_days=3
    assert conn.execute("SELECT COUNT(*) FROM cost_service_daily").fetchone()[0] == 40  # no duplicates


def test_throttling_is_retried(tmp_path, live_cfg):
    conn = db.connect(tmp_path / "live.db")
    sleeps = []
    c = CostExplorerClient(FakeSession(), ce_client=FakeCE(fail_first=3), pause=0, sleep=sleeps.append)
    s = collect(live_cfg, conn, client=c, today=TODAY)
    assert s["ok"] and len(sleeps) >= 3 and max(sleeps) >= 4   # exponential back-off happened


@pytest.mark.parametrize("code,exc", [("UnrecognizedClientException", AwsAuthError), ("ExpiredToken", AwsAuthError),
                                      ("AccessDeniedException", AwsAccessError)])
def test_auth_and_permission_failures_are_reported(tmp_path, live_cfg, code, exc):
    conn = db.connect(tmp_path / "live.db")
    with pytest.raises(exc):
        collect(live_cfg, conn, client=make_client(FakeCE(fail_first=99, fail_code=code)), today=TODAY)
    row = conn.execute("SELECT status FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    assert row["status"] == "failed"                 # failure is recorded, never silently ignored


def test_resource_level_not_enabled_is_a_warning_not_a_crash(tmp_path, live_cfg):
    conn = db.connect(tmp_path / "live.db")
    s = collect(live_cfg, conn, client=make_client(FakeCE(resource_error="DataUnavailableException")), today=TODAY)
    assert s["ok"] and s["resource_rows"] == 0
    assert any("No resource-level data for" in w for w in s["warnings"])
    assert s["no_resource_data"]                      # every queried service is listed, none silently skipped
    assert s["service_rows"] > 0                      # service-level data still stored


def test_organizations_fallback_to_cost_explorer(tmp_path, live_cfg):
    conn = db.connect(tmp_path / "live.db")
    s = collect(live_cfg, conn, client=make_client(FakeCE(), session={"orgs": False}), today=TODAY)
    assert s["account_source"] == "cost-explorer"


def test_missing_credentials_message():
    class Boom:
        def get_cost_and_usage(self, **kw):
            raise bexc.NoCredentialsError()
    c = CostExplorerClient(FakeSession(), ce_client=Boom(), pause=0)
    with pytest.raises(AwsAuthError, match="No AWS credentials"):
        c.service_costs(TODAY, TODAY + timedelta(days=1))


def test_verify_reports_truthfully():
    ok = make_client(FakeCE()).verify()
    assert ok["ok"] and ok["cost_explorer"] and ok["is_management_account"] is True
    bad = make_client(FakeCE(), session={"identity_error": client_error("InvalidClientTokenId", "bad")}).verify()
    assert bad["ok"] is False and bad["identity"] is None and "STS" in bad["errors"][0]
    denied = make_client(FakeCE(fail_first=99, fail_code="AccessDeniedException")).verify()
    assert denied["ok"] is False and denied["cost_explorer"] is False
