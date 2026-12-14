"""Read-only AWS access via Boto3: STS, Organizations, Cost Explorer and AWS Budgets.

Architecture: ONE read-only IAM user in the Organizations MANAGEMENT account (AWS CLI profile, default
"costgov"). Cost Explorer and Budgets clients are pinned to us-east-1.

Only these API calls are ever made (all read-only):
    sts:GetCallerIdentity (needs no IAM permission)
    ce:GetCostAndUsage, ce:GetCostAndUsageWithResources, ce:GetDimensionValues, ce:GetTags,
    ce:ListCostAllocationTags, ce:ListCostCategoryDefinitions
    budgets:DescribeBudgets (IAM action budgets:ViewBudget)
    organizations:ListAccounts, organizations:DescribeOrganization

Nothing is deployed to AWS. Credentials come from the standard AWS credential chain
(an AWS CLI profile or environment variables) and are never written by this app.
"""
from __future__ import annotations

import random
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import boto3
import botocore.exceptions as bexc
from botocore.config import Config

from .classify import UNCATEGORIZED, UNTAGGED
from .config import NO_RESOURCE_ID, VALID_METRICS, ConfigError

# One botocore config for every client (Cost Explorer, Budgets, Organizations, STS).
# botocore's own retries are disabled so there is exactly ONE retry layer: the exponential back-off loop in
# CostExplorerClient._call. NOTE: botocore treats the legacy key "max_attempts" as the number of RETRIES
# (max_attempts=1 becomes total_max_attempts=2, i.e. one hidden retry), so we set total_max_attempts=1:
# a single HTTP attempt per call, every retry decision made by _call.
BOTO_CONFIG = Config(retries={"total_max_attempts": 1, "mode": "standard"}, connect_timeout=15, read_timeout=90)

AUTH_CODES = {"UnrecognizedClientException", "InvalidClientTokenId", "ExpiredToken", "ExpiredTokenException",
              "SignatureDoesNotMatch", "AuthFailure", "InvalidSignatureException", "RequestExpired",
              "InvalidAccessKeyId"}
ACCESS_CODES = {"AccessDeniedException", "AccessDenied", "UnauthorizedOperation", "UnauthorizedAccess"}
THROTTLE_CODES = {"ThrottlingException", "Throttling", "LimitExceededException", "RequestLimitExceeded",
                  "TooManyRequestsException", "ThrottledException"}
NO_RESOURCE_MARKERS = {"", "noresourceid", "no resource id", "(no resource id)"}


class AwsError(Exception):
    """Base class."""


class AwsAuthError(AwsError):
    """Credentials missing, invalid or expired."""


class AwsAccessError(AwsError):
    """Credentials valid but IAM policy lacks a permission."""


class AwsConnectionError(AwsError):
    """Network problem reaching AWS."""


class AwsDataUnavailable(AwsError):
    """Requested data is not available (e.g. resource-level data not enabled)."""


class AwsApiError(AwsError):
    def __init__(self, message, code=""):
        super().__init__(message)
        self.code = code


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def make_session(profile: str = "", region: str = "us-east-1") -> boto3.Session:
    try:
        return boto3.Session(profile_name=profile or None, region_name=region or "us-east-1")
    except bexc.ProfileNotFound as exc:
        raise AwsAuthError(f"AWS profile '{profile}' was not found. Run 'aws configure --profile {profile}'.") from exc


def translate_error(exc: Exception, what: str = "AWS") -> AwsError:
    """Map a botocore exception to one of our friendly error classes."""
    if isinstance(exc, AwsError):
        return exc
    if isinstance(exc, bexc.NoCredentialsError):
        return AwsAuthError("No AWS credentials found. Run 'aws configure --profile <name>' and enter the profile "
                            "name in the dashboard (or config.json aws.profile).")
    if isinstance(exc, bexc.PartialCredentialsError):
        return AwsAuthError(f"Incomplete AWS credentials: {exc}")
    if isinstance(exc, (bexc.EndpointConnectionError, bexc.ConnectTimeoutError, bexc.ReadTimeoutError,
                        bexc.ConnectionClosedError)):
        return AwsConnectionError(f"Cannot reach {what}: {exc}. Check the network / proxy settings.")
    if isinstance(exc, bexc.ClientError):
        err = exc.response.get("Error", {})
        code, msg = err.get("Code", ""), err.get("Message", str(exc))
        if code in AUTH_CODES:
            return AwsAuthError(f"AWS rejected the credentials ({code}): {msg}. The access key may be wrong, "
                                "deactivated or expired - refresh it with 'aws configure' / 'aws sso login'.")
        if code in ACCESS_CODES:
            return AwsAccessError(f"IAM permission missing for {what} ({code}): {msg}")
        if code == "DataUnavailableException":
            return AwsDataUnavailable(msg)
        return AwsApiError(f"{what} {code}: {msg}", code)
    return AwsApiError(f"{what}: {exc!r}")


def normalize_resource_id(value: str | None) -> str:
    v = (value or "").strip()
    return NO_RESOURCE_ID if v.lower() in NO_RESOURCE_MARKERS else v


def split_group_value(raw: str, empty_label: str) -> str:
    """Cost Explorer returns TAG / COST_CATEGORY group keys as 'key$value'. 'key$' = no value."""
    raw = raw or ""
    value = raw.split("$", 1)[1] if "$" in raw else raw
    return value.strip() or empty_label


def _amount_of(block) -> float | None:
    try:
        return float(block["Amount"])
    except (KeyError, TypeError, ValueError):
        return None


def budget_scope(b: dict) -> tuple[str, str]:
    """('Organization' | 'Account' | 'Account group' | 'Filtered', account id(s)) for one AWS budget."""
    cost_filters = b.get("CostFilters") or {}
    accts = list(cost_filters.get("LinkedAccount") or [])

    def walk(e):
        if isinstance(e, dict):
            d = e.get("Dimensions")
            if isinstance(d, dict) and d.get("Key") == "LINKED_ACCOUNT":
                accts.extend(d.get("Values") or [])
            for v in e.values():
                walk(v)
        elif isinstance(e, list):
            for v in e:
                walk(v)
    walk(b.get("FilterExpression"))
    accts = sorted(set(map(str, accts)))
    other = {k: v for k, v in cost_filters.items() if k != "LinkedAccount" and v}
    if len(accts) == 1:
        return "Account", accts[0]
    if accts:
        return "Account group", ",".join(accts)
    if other or b.get("FilterExpression"):
        return "Filtered", ""
    return "Organization", ""


def normalize_budget(b: dict) -> dict:
    spend = b.get("CalculatedSpend") or {}
    scope, acct = budget_scope(b)
    limit = b.get("BudgetLimit") or {}
    return {"budget_name": b.get("BudgetName", ""), "budget_type": b.get("BudgetType", "COST"),
            "time_unit": b.get("TimeUnit", "MONTHLY"), "scope": scope, "account_id": acct,
            "limit_amount": _amount_of(limit), "actual": _amount_of(spend.get("ActualSpend")),
            "forecast": _amount_of(spend.get("ForecastedSpend")),
            "unit": (limit.get("Unit") or (spend.get("ActualSpend") or {}).get("Unit") or "USD").upper()}


class CostExplorerClient:
    """Thin wrapper adding pagination, throttling back-off and friendly errors."""

    def __init__(self, session: boto3.Session, metric: str = "UnblendedCost", include_credits_refunds=False,
                 pause: float = 0.3, max_retries: int = 6, sleep=time.sleep, ce_client=None, budgets_client=None):
        if metric not in VALID_METRICS:
            raise ConfigError(f"Unsupported Cost Explorer metric {metric!r}. Use one of: {', '.join(VALID_METRICS)}.")
        self.session = session
        # Cost Explorer and AWS Budgets are global services served from us-east-1.
        self.ce = ce_client or session.client("ce", region_name="us-east-1", config=BOTO_CONFIG)
        self._budgets = budgets_client
        self.metric = metric
        self.include_credits_refunds = include_credits_refunds
        self.pause = pause
        self.max_retries = max_retries
        self._sleep = sleep
        self._last_call = 0.0
        self.api_calls = 0
        self.notes: list[str] = []

    # ------------------------------------------------------------- plumbing
    def _pace(self):
        wait = self.pause - (time.monotonic() - self._last_call)
        if wait > 0:
            self._sleep(wait)
        self._last_call = time.monotonic()

    def _call(self, fn, **params):
        attempt = 0
        while True:
            self._pace()
            try:
                self.api_calls += 1
                return fn(**params)
            except bexc.NoCredentialsError as exc:
                raise AwsAuthError("No AWS credentials found. Run 'aws configure' or set a profile in the app.") from exc
            except bexc.PartialCredentialsError as exc:
                raise AwsAuthError(f"Incomplete AWS credentials: {exc}") from exc
            except (bexc.EndpointConnectionError, bexc.ConnectTimeoutError, bexc.ReadTimeoutError,
                    bexc.ConnectionClosedError) as exc:
                if attempt >= 3:
                    raise AwsConnectionError(f"Cannot reach AWS: {exc}") from exc
                self._sleep(2 ** attempt)
                attempt += 1
            except bexc.ClientError as exc:
                err = exc.response.get("Error", {})
                code, msg = err.get("Code", ""), err.get("Message", str(exc))
                if code in THROTTLE_CODES:
                    if attempt >= self.max_retries:
                        raise AwsApiError(f"Throttled by AWS after {attempt} retries: {msg}", code) from exc
                    self._sleep(min(60.0, (2 ** attempt) + random.random()))
                    attempt += 1
                    continue
                if code in AUTH_CODES:
                    raise AwsAuthError(f"AWS rejected the credentials ({code}): {msg}") from exc
                if code in ACCESS_CODES:
                    raise AwsAccessError(f"IAM permission missing ({code}): {msg}") from exc
                if code == "DataUnavailableException":
                    raise AwsDataUnavailable(msg) from exc
                raise AwsApiError(f"{code}: {msg}", code) from exc

    def _paged(self, method: str, **kwargs):
        token = None
        while True:
            params = dict(kwargs)
            if token:
                params["NextPageToken"] = token
            resp = self._call(getattr(self.ce, method), **params)
            yield resp
            token = resp.get("NextPageToken")
            if not token:
                return

    def _paged_token(self, fn, **kwargs):
        """Pagination for APIs that use 'NextToken' (Organizations, Budgets, cost tags/categories lists)."""
        token = None
        while True:
            params = dict(kwargs)
            if token:
                params["NextToken"] = token
            resp = self._call(fn, **params)
            yield resp
            token = resp.get("NextToken")
            if not token:
                return

    @property
    def budgets(self):
        if self._budgets is None:
            self._budgets = self.session.client("budgets", region_name="us-east-1", config=BOTO_CONFIG)
        return self._budgets

    def _amount(self, group) -> float:
        try:
            return float(group["Metrics"][self.metric]["Amount"])
        except (KeyError, TypeError, ValueError):
            return 0.0

    def _unit(self, group) -> str:
        """Currency code AWS reports for the amount (e.g. 'USD'). Defaults to USD if absent."""
        try:
            return (group["Metrics"][self.metric].get("Unit") or "USD").upper()
        except (KeyError, TypeError, AttributeError):
            return "USD"

    def _record_type_filter(self):
        if self.include_credits_refunds:
            return None
        return {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}

    @staticmethod
    def _period(start: date, end: date):
        """start inclusive, end EXCLUSIVE (Cost Explorer semantics)."""
        return {"Start": start.isoformat(), "End": end.isoformat()}

    # ------------------------------------------------------------ verification
    def verify(self, probe_service: str | None = None) -> dict:
        """Genuinely test connectivity and every permission the app uses. Read-only calls only.

        Each check is PASS only if the real API call succeeded. On AccessDenied the detail names the exact
        IAM action to add. Cost Explorer requests made here cost about $0.01 each (5-7 in total).
        """
        out = {"ok": False, "all_passed": False, "identity": None, "cost_explorer": False, "organizations": None,
               "is_management_account": None, "account_count": None, "resource_level_enabled": None,
               "errors": [], "checks": [], "profile": getattr(self.session, "profile_name", None)}

        def add(check: str, action: str, ok: bool, detail: str):
            out["checks"].append({"status": "PASS" if ok else "FAIL", "check": check, "iam_action": action,
                                  "detail": detail})
            if not ok:
                out["errors"].append(f"{check}: {detail}")

        def why(exc: Exception, action: str) -> str:
            if isinstance(exc, AwsAccessError):
                return f"AccessDenied – add IAM action '{action}' to the policy of this IAM user. ({exc})"
            return str(exc)

        # 1. identity (needs no IAM permission)
        try:
            ident = self._call_sts()
            out["identity"] = ident
            add("sts:GetCallerIdentity", "(none needed)", True, f"{ident['Arn']} (account {ident['Account']})")
        except AwsError as exc:
            add("sts:GetCallerIdentity", "(none needed)", False, str(exc))
            out["errors"][-1] = f"STS: {exc}"
            return out
        today = utc_today()
        yesterday = today - timedelta(days=1)

        # 2. Cost Explorer basic query (by service, so we can pick a real service for the resource probe)
        top_service = None
        try:
            resp = self._call(self.ce.get_cost_and_usage, TimePeriod=self._period(yesterday, today),
                              Granularity="DAILY", Metrics=[self.metric],
                              GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])
            groups = [g for r in resp.get("ResultsByTime", []) for g in r.get("Groups", [])]
            if groups:
                top_service = max(groups, key=self._amount)["Keys"][0]
            out["cost_explorer"] = True
            add("ce:GetCostAndUsage", "ce:GetCostAndUsage", True,
                f"{len(groups)} service(s) with {self.metric} on {yesterday} (UTC)")
        except AwsError as exc:
            add("ce:GetCostAndUsage", "ce:GetCostAndUsage", False, why(exc, "ce:GetCostAndUsage"))

        # 3-4. Organizations: management account? how many accounts?
        org = self.session.client("organizations", region_name="us-east-1", config=BOTO_CONFIG)
        try:
            desc = self._call(org.describe_organization)["Organization"]
            mgmt = desc.get("ManagementAccountId", desc.get("MasterAccountId"))
            out["organizations"] = True
            out["is_management_account"] = mgmt == ident["Account"]
            add("organizations:DescribeOrganization", "organizations:DescribeOrganization", out["is_management_account"],
                "this is the Organizations MANAGEMENT account" if out["is_management_account"] else
                "credentials are NOT from the management account – Cost Explorer will only show this account. "
                "Use an IAM user in the management (payer) account.")
        except AwsError as exc:
            out["organizations"] = False
            add("organizations:DescribeOrganization", "organizations:DescribeOrganization", False,
                why(exc, "organizations:DescribeOrganization"))
        try:
            n = sum(len(p.get("Accounts") or []) for p in self._paged_token(org.list_accounts))
            out["account_count"] = n
            add("organizations:ListAccounts", "organizations:ListAccounts", True, f"{n} account(s) in the organization")
        except AwsError as exc:
            add("organizations:ListAccounts", "organizations:ListAccounts", False,
                why(exc, "organizations:ListAccounts") + " (the app falls back to account IDs without names)")

        # 5-7. governance read permissions
        try:
            keys = set()
            for page in self._paged("get_tags", TimePeriod=self._period(today - timedelta(days=30), today)):
                keys |= set(page.get("Tags") or [])
            add("ce:GetTags", "ce:GetTags", True, f"{len(keys)} cost allocation tag key(s) with data in the last 30 days")
        except AwsError as exc:
            add("ce:GetTags", "ce:GetTags", False, why(exc, "ce:GetTags"))
        try:
            items = [t for p in self._paged_token(self.ce.list_cost_allocation_tags, MaxResults=1000)
                     for t in (p.get("CostAllocationTags") or [])]
            active = sum(1 for t in items if t.get("Status") == "Active")
            add("ce:ListCostAllocationTags", "ce:ListCostAllocationTags", True,
                f"{len(items)} tag key(s), {active} activated for cost allocation")
        except AwsError as exc:
            add("ce:ListCostAllocationTags", "ce:ListCostAllocationTags", False, why(exc, "ce:ListCostAllocationTags"))
        try:
            cats = self.list_cost_categories()
            add("ce:ListCostCategoryDefinitions", "ce:ListCostCategoryDefinitions", True,
                f"{len(cats)} Cost Categor{'y' if len(cats) == 1 else 'ies'} defined" + ("" if cats else " (none yet)"))
        except AwsError as exc:
            add("ce:ListCostCategoryDefinitions", "ce:ListCostCategoryDefinitions", False,
                why(exc, "ce:ListCostCategoryDefinitions"))
        try:
            budgets = self.list_budgets(ident["Account"])
            per_acct = sum(1 for b in budgets if b["scope"] == "Account")
            add("budgets:DescribeBudgets", "budgets:ViewBudget", True,
                f"{len(budgets)} budget(s), {per_acct} per-account" + ("" if budgets else " (none yet)"))
        except AwsError as exc:
            add("budgets:DescribeBudgets", "budgets:ViewBudget", False, why(exc, "budgets:ViewBudget"))

        # 8. resource-level data (only the last 14 days exist; probe the last 2)
        svc = probe_service or top_service or "Amazon Elastic Compute Cloud - Compute"
        try:
            resp = self._call(self.ce.get_cost_and_usage_with_resources,
                              TimePeriod=self._period(today - timedelta(days=2), today), Granularity="DAILY",
                              Metrics=[self.metric], Filter={"Dimensions": {"Key": "SERVICE", "Values": [svc]}},
                              GroupBy=[{"Type": "DIMENSION", "Key": "RESOURCE_ID"}])
            n = len({g["Keys"][0] for r in resp.get("ResultsByTime", []) for g in r.get("Groups", [])})
            out["resource_level_enabled"] = True
            add("ce:GetCostAndUsageWithResources", "ce:GetCostAndUsageWithResources", True,
                f"resource-level data is ENABLED for '{svc}' ({n} resource ID(s) in the last 2 days)")
        except AwsDataUnavailable as exc:
            out["resource_level_enabled"] = False
            add("ce:GetCostAndUsageWithResources", "ce:GetCostAndUsageWithResources", False,
                f"resource-level data is NOT enabled (or not yet available) for '{svc}'. Enable 'Resource-level data "
                f"at daily granularity' in Cost Management preferences; AWS says allow up to 48 hours. ({exc})")
        except AwsError as exc:
            add("ce:GetCostAndUsageWithResources", "ce:GetCostAndUsageWithResources", False,
                why(exc, "ce:GetCostAndUsageWithResources"))

        out["ok"] = out["cost_explorer"]
        out["all_passed"] = all(c["status"] == "PASS" for c in out["checks"])
        return out

    def _call_sts(self) -> dict:
        sts = self.session.client("sts", region_name="us-east-1", config=BOTO_CONFIG)
        resp = self._call(sts.get_caller_identity)
        return {"Account": resp["Account"], "Arn": resp["Arn"], "UserId": resp["UserId"]}

    # ------------------------------------------------------------------ accounts
    def list_accounts(self, use_organizations: bool = True) -> tuple[list[dict], str]:
        """Returns (accounts, source). source is 'organizations' or 'cost-explorer'."""
        if use_organizations:
            try:
                org = self.session.client("organizations", region_name="us-east-1", config=BOTO_CONFIG)
                accounts = []
                for resp in self._paged_token(org.list_accounts):
                    for a in resp.get("Accounts", []):
                        accounts.append({"id": a["Id"], "name": a.get("Name", a["Id"]),
                                         "email": a.get("Email", ""), "status": a.get("Status", "")})
                if accounts:
                    return accounts, "organizations"
            except (AwsAccessError, AwsApiError) as exc:
                self.notes.append(f"Organizations unavailable ({exc}); falling back to account IDs from Cost Explorer.")
        return self._accounts_from_cost_explorer(), "cost-explorer"

    def _accounts_from_cost_explorer(self) -> list[dict]:
        today = utc_today()
        start = today - timedelta(days=30)
        out = {}
        for page in self._paged("get_dimension_values", TimePeriod=self._period(start, today + timedelta(days=1)),
                                Dimension="LINKED_ACCOUNT", Context="COST_AND_USAGE"):
            for dv in page.get("DimensionValues", []):
                out[dv["Value"]] = (dv.get("Attributes") or {}).get("description") or dv["Value"]
        return [{"id": k, "name": v} for k, v in out.items()]

    # ---------------------------------------------------------------- cost data
    def _grouped(self, method: str, params: dict, key_fn) -> list[tuple]:
        """Run a paginated grouped query and aggregate to [(day, *key, cost, currency)]."""
        agg: dict = defaultdict(float)
        units: dict = {}
        for page in self._paged(method, **params):
            for r in page.get("ResultsByTime", []):
                day = r["TimePeriod"]["Start"]
                for g in r.get("Groups", []):
                    k = (day, *key_fn(g["Keys"]))
                    agg[k] += self._amount(g)
                    units[k] = self._unit(g)
        return [(*k, round(c, 6), units[k]) for k, c in agg.items()]

    def service_costs(self, start: date, end: date) -> list[tuple]:
        """Daily cost by (account, service). Returns [(YYYY-MM-DD, account_id, service, cost, currency)]."""
        params = dict(TimePeriod=self._period(start, end), Granularity="DAILY", Metrics=[self.metric],
                      GroupBy=[{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"},
                               {"Type": "DIMENSION", "Key": "SERVICE"}])
        flt = self._record_type_filter()
        if flt:
            params["Filter"] = flt
        return self._grouped("get_cost_and_usage", params, lambda k: (k[0], k[1]))

    def daily_totals(self, start: date, end: date) -> dict[str, tuple[float, str]]:
        """Reconciliation: ONE GetCostAndUsage with NO GroupBy (same metric, same Credit/Refund filter).

        Returns {YYYY-MM-DD: (total, currency)} straight from AWS's 'Total' block.
        """
        params = self._with_base_filter(dict(TimePeriod=self._period(start, end), Granularity="DAILY",
                                             Metrics=[self.metric]))
        out: dict[str, tuple[float, str]] = {}
        for page in self._paged("get_cost_and_usage", **params):
            for r in page.get("ResultsByTime", []):
                block = {"Metrics": r.get("Total") or {}}       # Total = {metric: {Amount, Unit}}
                out[r["TimePeriod"]["Start"]] = (round(self._amount(block), 6), self._unit(block))
        return out

    def record_type_filter_label(self) -> str:
        return "RECORD_TYPE not in (Credit, Refund)" if not self.include_credits_refunds else "none (credits and refunds included)"

    def region_costs(self, start: date, end: date) -> list[tuple]:
        """Daily cost by (region, service). Returns [(YYYY-MM-DD, region, service, cost, currency)]."""
        params = dict(TimePeriod=self._period(start, end), Granularity="DAILY", Metrics=[self.metric],
                      GroupBy=[{"Type": "DIMENSION", "Key": "REGION"}, {"Type": "DIMENSION", "Key": "SERVICE"}])
        flt = self._record_type_filter()
        if flt:
            params["Filter"] = flt

        def key(k):
            region = k[0] or "global"
            return ("global" if region == "NoRegion" else region, k[1])
        return self._grouped("get_cost_and_usage", params, key)

    def resource_costs(self, service: str, start: date, end: date) -> list[tuple]:
        """Daily cost by (account, resource) for ONE service.

        GetCostAndUsageWithResources REQUIRES a filter and only accepts a period inside the last 14 days.
        Returns [(YYYY-MM-DD, account_id, resource_id, cost, currency)].
        """
        svc_filter = {"Dimensions": {"Key": "SERVICE", "Values": [service]}}
        base = self._record_type_filter()
        try:
            return self._resource_query(svc_filter if not base else {"And": [svc_filter, base]}, start, end)
        except AwsApiError as exc:
            if base and exc.code == "ValidationException":
                self.notes.append("Resource-level API rejected the Credit/Refund exclusion filter; "
                                  "resource-level figures may include credits/refunds.")
                return self._resource_query(svc_filter, start, end)
            raise

    def _resource_query(self, flt, start, end):
        params = dict(TimePeriod=self._period(start, end), Granularity="DAILY", Metrics=[self.metric], Filter=flt,
                      GroupBy=[{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"},
                               {"Type": "DIMENSION", "Key": "RESOURCE_ID"}])
        return self._grouped("get_cost_and_usage_with_resources", params,
                             lambda k: (k[0], normalize_resource_id(k[1])))

    # ------------------------------------------------------------ governance
    def _with_base_filter(self, params: dict) -> dict:
        flt = self._record_type_filter()
        if flt:
            params["Filter"] = flt
        return params

    def discover_tag_keys(self, start: date, end: date) -> list[dict]:
        """Tag keys Cost Explorer has data for (ce:GetTags) plus activation status (ce:ListCostAllocationTags).

        Returns [{tag_key, seen_in_cost_explorer, status, type, last_used}]. status is 'Active' / 'Inactive',
        or 'Unknown' when ce:ListCostAllocationTags is not permitted.
        """
        seen: set[str] = set()
        for page in self._paged("get_tags", TimePeriod=self._period(start, end)):
            seen |= set(page.get("Tags") or [])
        status: dict = {}
        try:
            for page in self._paged_token(self.ce.list_cost_allocation_tags, MaxResults=1000):
                for t in page.get("CostAllocationTags") or []:
                    status[t["TagKey"]] = t
        except AwsAccessError as exc:
            self.notes.append(f"Cannot read tag activation status (add ce:ListCostAllocationTags): {exc}")
        out = []
        for k in sorted(seen | set(status)):
            s = status.get(k, {})
            out.append({"tag_key": k, "seen_in_cost_explorer": k in seen, "status": s.get("Status", "Unknown"),
                        "type": s.get("Type", ""), "last_used": str(s.get("LastUsedDate") or "")})
        return out

    def tag_costs(self, start: date, end: date, tag_key: str) -> list[tuple]:
        """Daily cost by (tag value, account). Empty tag value ('key$') -> '(untagged)'.

        Returns [(YYYY-MM-DD, tag_key, tag_value, account_id, cost, currency)].
        """
        params = self._with_base_filter(dict(
            TimePeriod=self._period(start, end), Granularity="DAILY", Metrics=[self.metric],
            GroupBy=[{"Type": "TAG", "Key": tag_key}, {"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}]))
        return self._grouped("get_cost_and_usage", params,
                             lambda k: (tag_key, split_group_value(k[0], UNTAGGED), k[1]))

    def list_cost_categories(self) -> list[dict]:
        """Cost Category definitions (ce:ListCostCategoryDefinitions). Empty list if none are defined."""
        out = []
        for page in self._paged_token(self.ce.list_cost_category_definitions, MaxResults=100):
            for ref in page.get("CostCategoryReferences") or []:
                out.append({"name": ref.get("Name", ""), "arn": ref.get("CostCategoryArn", ""),
                            "rules": ref.get("NumberOfRules")})
        return out

    def category_costs(self, name: str, start: date, end: date) -> list[tuple]:
        """Daily cost by (cost category value, account). No value -> '(uncategorized)'.

        Returns [(YYYY-MM-DD, category, value, account_id, cost, currency)].
        """
        params = self._with_base_filter(dict(
            TimePeriod=self._period(start, end), Granularity="DAILY", Metrics=[self.metric],
            GroupBy=[{"Type": "COST_CATEGORY", "Key": name}, {"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}]))
        return self._grouped("get_cost_and_usage", params,
                             lambda k: (name, split_group_value(k[0], UNCATEGORIZED), k[1]))

    def list_budgets(self, account_id: str) -> list[dict]:
        """All AWS Budgets of `account_id` (budgets:DescribeBudgets -> IAM action budgets:ViewBudget).

        Uses CalculatedSpend.ActualSpend / ForecastedSpend, BudgetLimit and TimeUnit. An account with no
        budgets returns [] (AWS answers that case with NotFoundException or an empty list).
        """
        out = []
        try:
            for page in self._paged_token(self.budgets.describe_budgets, AccountId=str(account_id), MaxResults=100):
                out.extend(normalize_budget(b) for b in (page.get("Budgets") or []))
        except AwsApiError as exc:
            if exc.code == "NotFoundException":
                return []
            raise
        return out

    def caller_account(self) -> str:
        return self._call_sts()["Account"]
