"""Step 2: tags (+ '(untagged)' and coverage), Cost Categories, AWS Budgets, env-tag classification, alerts."""
import copy
import io
from datetime import timedelta

import pandas as pd
import pytest

from costgov import analytics as an
from costgov import db, emailer, money, monitor
from costgov.aws_client import budget_scope, split_group_value
from costgov.classify import UNCATEGORIZED, UNTAGGED, classify_account, dominant_tag_values, env_from_tag
from costgov.collector import collect
from costgov.config import DEFAULT_CONFIG, ENV_NONPROD, ENV_PROD
from costgov.reports import build_report, report_to_excel
from fakes import (ACCT_DEV, ACCT_PROD, TODAY, FakeBudgets, FakeCE, FakeSession, aws_budget, ce_calls, live_cfg,
                   make_client)

TAGS = {"team": [(ACCT_PROD, "platform", 60.0), (ACCT_PROD, "", 40.0), (ACCT_DEV, "", 50.0)],
        "env": [(ACCT_PROD, "production", 90.0), (ACCT_PROD, "", 10.0), (ACCT_DEV, "dev", 50.0)]}
CATS = {"Business Unit": [(ACCT_PROD, "Retail", 80.0), (ACCT_PROD, "", 20.0), (ACCT_DEV, "Analytics", 50.0)]}


@pytest.fixture(autouse=True)
def _usd():
    money.set_currency("USD")


def gov_cfg(**gov):
    c = live_cfg()
    c["governance"].update({"tag_keys": ["team"], **gov})
    return c


# ------------------------------------------------------------------ tags
def test_split_group_value():
    assert split_group_value("team$platform", UNTAGGED) == "platform"
    assert split_group_value("team$", UNTAGGED) == UNTAGGED
    assert split_group_value("Business Unit$", UNCATEGORIZED) == UNCATEGORIZED
    assert split_group_value("cc$a$b", UNTAGGED) == "a$b"          # only the first '$' separates key and value


def test_tag_costs_grouping_untagged_and_pagination():
    fake = FakeCE(tags=TAGS)
    rows = make_client(fake).tag_costs(TODAY - timedelta(days=3), TODAY + timedelta(days=1), "team")
    call = ce_calls(fake, "get_cost_and_usage")[0]
    assert call["Granularity"] == "DAILY"
    assert call["GroupBy"] == [{"Type": "TAG", "Key": "team"}, {"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}]
    assert len(ce_calls(fake, "get_cost_and_usage")) == 2          # NextPageToken followed
    assert {r[0] for r in rows} == {(TODAY - timedelta(days=i)).isoformat() for i in range(4)}   # both pages
    one_day = [r for r in rows if r[0] == TODAY.isoformat()]
    assert sorted((r[2], r[3], r[4]) for r in one_day) == [(UNTAGGED, ACCT_PROD, 40.0), (UNTAGGED, ACCT_DEV, 50.0),
                                                           ("platform", ACCT_PROD, 60.0)]
    assert all(r[1] == "team" and r[5] == "USD" for r in rows)


def test_tag_coverage_maths():
    tags = pd.DataFrame({"date": pd.Timestamp("2026-12-10"), "tag_key": "team",
                         "tag_value": ["platform", UNTAGGED, UNTAGGED], "account_id": [ACCT_PROD, ACCT_PROD, ACCT_DEV],
                         "account": ["prod", "prod", "dev"], "environment": "x", "cost": [60.0, 40.0, 50.0]})
    cov = an.tag_coverage(tags).iloc[0]
    assert cov["total"] == 150 and cov["tagged"] == 60 and cov["untagged"] == 90
    assert cov["coverage_pct"] == pytest.approx(40.0)
    by = an.tag_coverage(tags, by_account=True).set_index("account_id")
    assert by.loc[ACCT_PROD, "coverage_pct"] == pytest.approx(60.0) and by.loc[ACCT_DEV, "coverage_pct"] == 0
    top = an.top_untagged(tags)
    assert list(top["account_id"]) == [ACCT_DEV, ACCT_PROD] and top["untagged_cost"].iloc[0] == 50


def test_collect_stores_tags_categories_budgets(tmp_path):
    conn = db.connect(tmp_path / "gov.db")
    budgets = FakeBudgets([aws_budget("org", 1000, 800, 1100), aws_budget("prod acct", 300, 290, 320, ACCT_PROD)])
    client = make_client(FakeCE(tags=TAGS, categories=CATS), session=FakeSession(budgets=budgets))
    s = collect(gov_cfg(), conn, client=client, today=TODAY)
    assert s["ok"] and set(s["tag_keys_tracked"]) == {"team", "env"}     # env tag key is always tracked
    assert s["cost_categories"] == ["Business Unit"] and s["category_rows"] > 0 and s["aws_budgets"] == 2
    vals = {r[0] for r in conn.execute("SELECT DISTINCT tag_value FROM cost_tag_daily WHERE tag_key='team'")}
    assert vals == {"platform", UNTAGGED}
    assert UNCATEGORIZED in {r[0] for r in conn.execute("SELECT DISTINCT value FROM cost_category_daily")}
    keys = {r["tag_key"]: r for r in conn.execute("SELECT * FROM tag_keys_seen")}
    assert set(keys) == {"env", "team"} and keys["team"]["status"] == "Active" and keys["team"]["seen_in_cost_explorer"]
    snap = db.latest_budgets(conn)
    assert set(snap["scope"]) == {"Organization", "Account"} and snap["snapshot_date"].iloc[0] == TODAY.isoformat()


def test_tag_rows_use_replace_recent_days_and_new_keys_backfill(tmp_path):
    conn = db.connect(tmp_path / "gov.db")
    cfg = gov_cfg()
    collect(cfg, conn, client=make_client(FakeCE(tags=TAGS)), today=TODAY)
    first = conn.execute("SELECT COUNT(*) FROM cost_tag_daily WHERE tag_key='team'").fetchone()[0]
    fake = FakeCE(tags=TAGS)
    collect(cfg, conn, client=make_client(fake), today=TODAY)
    tag_call = [c for c in ce_calls(fake, "get_cost_and_usage") if c.get("GroupBy") and c["GroupBy"][0]["Type"] == "TAG"][0]
    assert tag_call["TimePeriod"]["Start"] == (TODAY - timedelta(days=2)).isoformat()   # refresh window only
    assert conn.execute("SELECT COUNT(*) FROM cost_tag_daily WHERE tag_key='team'").fetchone()[0] == first  # no dupes
    cfg["governance"]["tag_keys"] = ["team", "owner"]                                    # newly added key
    fake = FakeCE(tags={**TAGS, "owner": [(ACCT_PROD, "alice", 5.0)]})
    collect(cfg, conn, client=make_client(fake), today=TODAY)
    owner = [c for c in ce_calls(fake, "get_cost_and_usage") if c.get("GroupBy") and c["GroupBy"][0] == {"Type": "TAG", "Key": "owner"}][0]
    assert owner["TimePeriod"]["Start"] == (TODAY - timedelta(days=9)).isoformat()       # back-filled


def test_tag_discovery_without_list_permission_reports_unknown():
    client = make_client(FakeCE(tags=TAGS, denied={"ListCostAllocationTags"}))
    found = client.discover_tag_keys(TODAY - timedelta(days=30), TODAY)
    assert {f["tag_key"] for f in found} == {"env", "team"} and {f["status"] for f in found} == {"Unknown"}
    assert any("ce:ListCostAllocationTags" in n for n in client.notes)


# ------------------------------------------------------------- categories
def test_no_cost_categories_is_friendly(tmp_path, cfg):
    conn = db.connect(tmp_path / "nocat.db")
    s = collect(gov_cfg(), conn, client=make_client(FakeCE(tags=TAGS)), today=TODAY)
    assert s["ok"] and s["cost_categories"] == [] and not any("Categor" in w for w in s["warnings"])
    frames = db.load_frames(conn, gov_cfg())
    r = build_report(frames, gov_cfg(), today=pd.Timestamp(TODAY))
    assert r["governance"]["category_names"] == []
    _, html12, _ = emailer.build_report_email(r, gov_cfg())
    assert "No Cost Categories are defined yet" in html12
    sheet = pd.read_excel(io.BytesIO(report_to_excel(r)), sheet_name="Governance", header=None)
    assert sheet.astype(str).apply(lambda c: c.str.contains("No Cost Categories are defined yet")).any().any()


def test_cost_category_costs_and_listing():
    fake = FakeCE(categories={**CATS, "Owner": [(ACCT_DEV, "ops", 1.0)]})
    client = make_client(fake)
    assert [c["name"] for c in client.list_cost_categories()] == ["Business Unit", "Owner"]   # NextToken paginated
    rows = client.category_costs("Business Unit", TODAY, TODAY + timedelta(days=1))
    call = [c for c in ce_calls(fake, "get_cost_and_usage")][0]
    assert call["GroupBy"][0] == {"Type": "COST_CATEGORY", "Key": "Business Unit"}
    assert sorted(r[2] for r in rows) == [UNCATEGORIZED, "Analytics", "Retail"]
    split = an.category_split(pd.DataFrame({"category": "Business Unit", "value": [r[2] for r in rows],
                                            "cost": [r[4] for r in rows]}))
    assert split["value"].iloc[-1] == UNCATEGORIZED and split["share_pct"].sum() == pytest.approx(100)


# ---------------------------------------------------------------- budgets
def test_budgets_pagination_and_parsing():
    items = [aws_budget(f"b{i}", 100, 50 + i, 90 + i, account=ACCT_PROD if i % 2 else None) for i in range(5)]
    fb = FakeBudgets(items, page_size=2)
    out = make_client(session=FakeSession(budgets=fb)).list_budgets(ACCT_PROD)
    assert len(out) == 5 and len(fb.calls) == 3 and fb.calls[1]["NextToken"] == "2"
    assert all(c["AccountId"] == ACCT_PROD for c in fb.calls)
    b1 = out[1]
    assert b1["scope"] == "Account" and b1["account_id"] == ACCT_PROD and b1["limit_amount"] == 100
    assert b1["actual"] == 51 and b1["forecast"] == 91 and b1["time_unit"] == "MONTHLY"
    assert out[0]["scope"] == "Organization"


@pytest.mark.parametrize("fb", [FakeBudgets([]), FakeBudgets(not_found=True)])
def test_budgets_empty(fb):
    assert make_client(session=FakeSession(budgets=fb)).list_budgets(ACCT_PROD) == []


def test_budget_without_forecast_and_filter_expression_scope():
    b = aws_budget("x", 10, 5)
    assert "ForecastedSpend" not in b["CalculatedSpend"]
    assert budget_scope({"FilterExpression": {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [ACCT_DEV]}}}) == \
        ("Account", ACCT_DEV)
    assert budget_scope({"CostFilters": {"Service": ["Amazon S3"]}}) == ("Filtered", "")


def test_budgets_denied_is_warning_not_crash(tmp_path):
    conn = db.connect(tmp_path / "deny.db")
    client = make_client(FakeCE(), session=FakeSession(budgets=FakeBudgets(denied=True)))
    s = collect(live_cfg(), conn, client=client, today=TODAY)
    assert s["ok"] and s["aws_budgets"] is None
    assert any("budgets:ViewBudget" in w for w in s["warnings"])


def test_budget_status_prefers_aws_and_labels_local_fallback(frames, cfg):
    assert an.budget_status(frames["svc"], cfg, aws_budgets=pd.DataFrame()).empty     # nothing invented
    assert any("No AWS cost budgets found" in w for w in an.budget_warnings(pd.DataFrame()))
    cfg_t = copy.deepcopy(cfg)
    cfg_t["budgets"]["organization_monthly"] = 5000
    local = an.budget_status(frames["svc"], cfg_t, aws_budgets=pd.DataFrame())
    assert set(local["source"]) == {an.SOURCE_LOCAL} == {"local target"}
    assert any("LOCAL TARGETS" in w for w in an.budget_warnings(local))
    aws = pd.DataFrame([dict(budget_name="Org", budget_type="COST", time_unit="MONTHLY", scope="Organization",
                             account_id="", limit_amount=1000.0, actual=950.0, forecast=1200.0, unit="USD"),
                        dict(budget_name="RI", budget_type="RI_UTILIZATION", time_unit="MONTHLY", scope="Organization",
                             account_id="", limit_amount=80.0, actual=70.0, forecast=None, unit="PERCENT")])
    st = an.budget_status(frames["svc"], cfg, aws_budgets=aws)
    assert list(st["source"]) == [an.SOURCE_AWS] and len(st) == 1           # non-COST budgets not compared
    row = st.iloc[0]
    assert row["utilization_pct"] == pytest.approx(95) and row["forecast_pct"] == pytest.approx(120)
    assert row["status"] == "Warning"
    warns = an.budget_warnings(st, aws)
    assert any("NO per-account budgets" in w for w in warns) and any("Non-cost budgets" in w for w in warns)


# --------------------------------------------------- environment classification
def test_env_tag_classification_order():
    c = copy.deepcopy(DEFAULT_CONFIG)
    assert classify_account("1", "acme-dev", c, env_tag_value="production") == (ENV_PROD, "env-tag")
    assert classify_account("1", "acme-prod", c, env_tag_value="staging") == (ENV_NONPROD, "env-tag")
    assert classify_account("1", "acme-prod", c, env_tag_value="weird") == (ENV_PROD, "name-rule")   # unknown -> next rule
    assert classify_account("1", "misc", c, env_tag_value=None) == (ENV_NONPROD, "default")
    c["classification"]["account_overrides"] = {"1": ENV_NONPROD}
    assert classify_account("1", "acme-prod", c, env_tag_value="prod") == (ENV_NONPROD, "override")   # override wins
    for v, env in [("PROD", ENV_PROD), ("Pre-Prod", ENV_NONPROD), ("non_prod", ENV_NONPROD), ("prod-ish", None)]:
        assert env_from_tag(v, c) == env


def test_dominant_env_tag_value_drives_load_frames(tmp_path):
    conn = db.connect(tmp_path / "env.db")
    tags = {"env": [(ACCT_PROD, "dev", 5.0), (ACCT_PROD, "production", 95.0), (ACCT_DEV, "", 50.0)]}
    collect(live_cfg(), conn, client=make_client(FakeCE(tags=tags)), today=TODAY)
    frames = db.load_frames(conn, live_cfg())
    acc = frames["accounts"].set_index("account_id")
    assert acc.loc[ACCT_PROD, "rule"] == "env-tag" and acc.loc[ACCT_PROD, "env_tag_value"] == "production"
    assert acc.loc[ACCT_DEV, "rule"] in ("name-rule", "default")              # untagged -> falls through
    assert dominant_tag_values(frames["tags"], "env") == {ACCT_PROD: "production"}


# ----------------------------------------------------------- alerts & outputs
def test_governance_alerts_dedupe_and_outputs(tmp_path):
    conn = db.connect(tmp_path / "alerts.db")
    budgets = FakeBudgets([aws_budget("org", 1000, 1100, 1300)])
    client = make_client(FakeCE(tags=TAGS, categories=CATS), session=FakeSession(budgets=budgets))
    cfg = gov_cfg(tag_coverage_min_pct=80)
    collect(cfg, conn, client=client, today=TODAY)
    frames = db.load_frames(conn, cfg)
    r = build_report(frames, cfg, today=pd.Timestamp(TODAY))
    gs = r["governance"]
    assert set(gs["tag_coverage"]["tag_key"]) == {"team", "env"}
    new = monitor.store_alerts(conn, r["anomalies"], r["budgets"], cfg, today=pd.Timestamp(TODAY), governance=gs)
    kinds = set(new["level"])
    assert {"Budget", "Governance"} <= kinds
    assert any("Tag coverage for 'team'" in m for m in new["message"])
    assert any("Over budget" in m.title() or "over budget" in m for m in new["message"])
    again = monitor.store_alerts(conn, r["anomalies"], r["budgets"], cfg, today=pd.Timestamp(TODAY), governance=gs)
    assert again.empty                                                        # never alerted twice
    _, html12, _ = emailer.build_report_email(r, cfg)
    for needle in ("9. Governance", "Tag coverage", "Top untagged spend", "Cost Category split",
                   "Budget vs actual vs forecast", "AWS Budgets", "NO per-account budgets"):
        assert needle in html12
    sheets = pd.read_excel(io.BytesIO(report_to_excel(r)), sheet_name=None, header=None)
    text = sheets["Governance"].astype(str).to_string()
    assert "Tag coverage by tag key" in text and "Budget vs actual vs forecast" in text and "Retail" in text
