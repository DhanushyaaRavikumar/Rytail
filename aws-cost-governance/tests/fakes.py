"""Fake AWS clients (Cost Explorer, Organizations, STS, Budgets) used by the tests.

They mimic real response shapes - ResultsByTime / Groups / Keys / Metrics{<metric>:{Amount, Unit}},
NextPageToken / NextToken pagination and botocore ClientError codes - so no real AWS access is needed.
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

import botocore.exceptions as bexc

from costgov.aws_client import CostExplorerClient
from costgov.config import DEFAULT_CONFIG

TODAY = date(2026, 12, 14)
ACCT_PROD, ACCT_DEV = "111111111101", "222222222202"
EC2, S3, TAX, RDS = "Amazon Elastic Compute Cloud - Compute", "Amazon Simple Storage Service", "Tax", \
    "Amazon Relational Database Service"


def client_error(code, msg="x", op="op"):
    return bexc.ClientError({"Error": {"Code": code, "Message": msg}}, op)


def live_cfg(**aws):
    c = copy.deepcopy(DEFAULT_CONFIG)
    c["mode"] = "live"
    c["aws"]["backfill_days"] = 10
    c["aws"].update(aws)
    return c


class FakeCE:
    """Every query returns two pages (proves pagination). Amounts are reported under the
    metric that was REQUESTED, with a configurable currency Unit."""

    def __init__(self, unit="USD", resource_unavailable=(), tags=None, categories=None, fail_first=0,
                 fail_code="ThrottlingException", denied=(), cost_allocation_tags=None, scale=1.0,
                 total_offset=0.0):
        self.calls: list[tuple[str, dict]] = []
        self.unit = unit
        self.resource_unavailable = set(resource_unavailable)
        # tags: {tag_key: [(account, value, amount)]}; value "" = untagged
        self.tags = tags or {}
        # categories: {name: [(account, value, amount)]}
        self.categories = categories or {}
        self.cost_allocation_tags = cost_allocation_tags
        self.fail_left, self.fail_code = fail_first, fail_code
        self.denied = set(denied)
        self.scale = scale
        self.total_offset = total_offset      # makes the no-GroupBy total disagree (reconciliation tests)

    # ------------------------------------------------------------ helpers
    def _check(self, op):
        self.calls.append((op, None))
        if op in self.denied:
            raise client_error("AccessDeniedException", f"User is not authorized to perform: ce:{op}")
        if self.fail_left > 0:
            self.fail_left -= 1
            raise client_error(self.fail_code, "boom")

    def _days(self, period):
        s, e = date.fromisoformat(period["Start"]), date.fromisoformat(period["End"])
        return [s + timedelta(days=i) for i in range((e - s).days)]

    def _metric_block(self, metric, amount):
        m = {"Amount": str(amount)}
        if self.unit is not None:
            m["Unit"] = self.unit
        return {metric: m}

    def _paged(self, kw, groups_for_day):
        token = kw.get("NextPageToken")
        days = self._days(kw["TimePeriod"])
        half = max(1, len(days) // 2)
        chunk = days[:half] if not token else days[half:]
        metric = kw["Metrics"][0]
        resp = {"ResultsByTime": [
            {"TimePeriod": {"Start": d.isoformat(), "End": (d + timedelta(days=1)).isoformat()},
             "Groups": [{"Keys": keys, "Metrics": self._metric_block(metric, amt)} for keys, amt in groups_for_day(d)]}
            for d in chunk]}
        if not token and len(days) > 1:
            resp["NextPageToken"] = "page-2"
        return resp

    # ------------------------------------------------------------ API
    def get_cost_and_usage(self, **kw):
        self._check("GetCostAndUsage")
        self.calls[-1] = ("get_cost_and_usage", kw)
        groups = kw.get("GroupBy", [])
        keys = [(g["Type"], g["Key"]) for g in groups]
        s = self.scale
        if not groups:   # no GroupBy -> AWS returns a 'Total' block per day and no Groups
            resp = self._paged(kw, lambda d: [])
            for r in resp["ResultsByTime"]:
                r["Total"] = self._metric_block(kw["Metrics"][0], round(165.75 * s + self.total_offset, 6))
            return resp
        if keys == [("DIMENSION", "LINKED_ACCOUNT"), ("DIMENSION", "SERVICE")]:
            rows = [([ACCT_PROD, EC2], 100.5 * s), ([ACCT_PROD, S3], 20.25 * s), ([ACCT_DEV, EC2], 40.0 * s),
                    ([ACCT_DEV, TAX], 5.0 * s)]
        elif keys == [("DIMENSION", "REGION"), ("DIMENSION", "SERVICE")]:
            rows = [(["us-east-1", EC2], 140.5 * s), (["NoRegion", TAX], 5.0 * s)]
        elif keys == [("DIMENSION", "SERVICE")]:
            rows = [([EC2], 140.5 * s), ([S3], 20.25 * s)]
        elif keys and keys[0][0] == "TAG":
            tk = keys[0][1]
            rows = [([f"{tk}${v}", a], amt) for a, v, amt in self.tags.get(tk, [])]
        elif keys and keys[0][0] == "COST_CATEGORY":
            name = keys[0][1]
            rows = [([f"{name}${v}", a], amt) for a, v, amt in self.categories.get(name, [])]
        else:
            rows = []
        return self._paged(kw, lambda d: rows)

    def get_cost_and_usage_with_resources(self, **kw):
        self._check("GetCostAndUsageWithResources")
        self.calls[-1] = ("get_cost_and_usage_with_resources", kw)
        assert "Filter" in kw, "Filter is mandatory for GetCostAndUsageWithResources"
        f = kw["Filter"]
        svc = (f["And"][0] if "And" in f else f)["Dimensions"]["Values"][0]
        if svc in self.resource_unavailable:
            raise client_error("DataUnavailableException", f"Resource-level data not available for {svc}")
        start = date.fromisoformat(kw["TimePeriod"]["Start"])
        if start < TODAY - timedelta(days=13) and start < date.today() - timedelta(days=13):
            raise client_error("ValidationException", "start date is more than 14 days ago")
        return self._paged(kw, lambda d: [([ACCT_PROD, "i-0abc"], 60), ([ACCT_PROD, "NoResourceId"], 10),
                                          ([ACCT_DEV, ""], 5)])

    def get_dimension_values(self, **kw):
        self._check("GetDimensionValues")
        self.calls[-1] = ("get_dimension_values", kw)
        return {"DimensionValues": [{"Value": ACCT_PROD, "Attributes": {"description": "acme-prod"}}]}

    def get_tags(self, **kw):
        self._check("GetTags")
        self.calls[-1] = ("get_tags", kw)
        keys = sorted(self.tags)
        if not kw.get("NextPageToken"):
            return {"Tags": keys[:1], "NextPageToken": "t2"} if len(keys) > 1 else {"Tags": keys}
        return {"Tags": keys[1:]}

    def list_cost_allocation_tags(self, **kw):
        self._check("ListCostAllocationTags")
        self.calls[-1] = ("list_cost_allocation_tags", kw)
        items = self.cost_allocation_tags if self.cost_allocation_tags is not None else [
            {"TagKey": k, "Type": "UserDefined", "Status": "Active"} for k in sorted(self.tags)]
        if not kw.get("NextToken") and len(items) > 1:
            return {"CostAllocationTags": items[:1], "NextToken": "n2"}
        return {"CostAllocationTags": items[1:] if kw.get("NextToken") else items}

    def list_cost_category_definitions(self, **kw):
        self._check("ListCostCategoryDefinitions")
        self.calls[-1] = ("list_cost_category_definitions", kw)
        refs = [{"CostCategoryArn": f"arn:aws:ce::XXXX:costcategory/{i}", "Name": n, "NumberOfRules": 2}
                for i, n in enumerate(sorted(self.categories))]
        if not kw.get("NextToken") and len(refs) > 1:
            return {"CostCategoryReferences": refs[:1], "NextToken": "c2"}
        return {"CostCategoryReferences": refs[1:] if kw.get("NextToken") else refs}


class FakeBudgets:
    """budgets:DescribeBudgets with NextToken pagination. budgets=None raises NotFoundException (no budgets)."""

    def __init__(self, budgets=None, page_size=2, denied=False, not_found=False):
        self.budgets = budgets or []
        self.page_size = page_size
        self.denied, self.not_found = denied, not_found
        self.calls = []

    def describe_budgets(self, **kw):
        self.calls.append(kw)
        if self.denied:
            raise client_error("AccessDeniedException", "User is not authorized to perform: budgets:ViewBudget")
        if self.not_found:
            raise client_error("NotFoundException", "No budgets found")
        start = int(kw.get("NextToken") or 0)
        page = self.budgets[start:start + self.page_size]
        resp = {"Budgets": page} if page else {}
        if start + self.page_size < len(self.budgets):
            resp["NextToken"] = str(start + self.page_size)
        return resp


def aws_budget(name, limit, actual, forecast=None, account=None, time_unit="MONTHLY", btype="COST", unit="USD"):
    b = {"BudgetName": name, "BudgetLimit": {"Amount": str(limit), "Unit": unit}, "TimeUnit": time_unit,
         "BudgetType": btype, "CalculatedSpend": {"ActualSpend": {"Amount": str(actual), "Unit": unit}}}
    if forecast is not None:
        b["CalculatedSpend"]["ForecastedSpend"] = {"Amount": str(forecast), "Unit": unit}
    if account:
        b["CostFilters"] = {"LinkedAccount": [account]}
    return b


class FakeSession:
    profile_name = "costgov"

    def __init__(self, orgs=True, identity_error=None, budgets=None, management=True, n_accounts=2):
        self.orgs, self.identity_error = orgs, identity_error
        self.budgets = budgets or FakeBudgets()
        self.management = management
        self.n_accounts = n_accounts

    def client(self, name, **kw):
        s = self
        if name == "sts":
            class STS:
                def get_caller_identity(self):
                    if s.identity_error:
                        raise s.identity_error
                    return {"Account": ACCT_PROD, "Arn": "arn:aws:iam::XXXX:user/costgov", "UserId": "AIDXXXX"}
            return STS()
        if name == "organizations":
            class Org:
                def list_accounts(self, **kw):
                    if not s.orgs:
                        raise client_error("AccessDeniedException",
                                           "not authorized to perform: organizations:ListAccounts")
                    accts = [{"Id": ACCT_PROD, "Name": "acme-prod", "Email": "a@example.com", "Status": "ACTIVE"},
                             {"Id": ACCT_DEV, "Name": "acme-dev", "Email": "b@example.com", "Status": "ACTIVE"}]
                    if not kw.get("NextToken"):
                        return {"Accounts": accts[:1], "NextToken": "o2"}
                    return {"Accounts": accts[1:s.n_accounts]}

                def describe_organization(self):
                    if not s.orgs:
                        raise client_error("AccessDeniedException",
                                           "not authorized to perform: organizations:DescribeOrganization")
                    return {"Organization": {"ManagementAccountId": ACCT_PROD if s.management else "999999999999"}}
            return Org()
        if name == "budgets":
            return s.budgets
        raise KeyError(name)


def make_client(fake=None, metric="UnblendedCost", session=None, sleep=None, **kw):
    return CostExplorerClient(session or FakeSession(), ce_client=fake or FakeCE(), pause=0,
                              sleep=sleep or (lambda s: None), metric=metric, **kw)


def ce_calls(fake, op):
    return [kw for name, kw in fake.calls if name == op]
