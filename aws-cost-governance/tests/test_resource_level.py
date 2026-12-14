"""Step 3: resource-level fixes - DataUnavailable no longer stops the loop; stored history and gap days."""
from datetime import timedelta

import pandas as pd

from costgov import analytics as an
from costgov import db
from costgov.collector import collect
from fakes import EC2, S3, TODAY, FakeCE, ce_calls, live_cfg, make_client


def test_unavailable_service_is_recorded_and_loop_continues(tmp_path):
    conn = db.connect(tmp_path / "res.db")
    fake = FakeCE(resource_unavailable={EC2})            # EC2 is the most expensive -> queried FIRST
    s = collect(live_cfg(), conn, client=make_client(fake), today=TODAY)
    queried = [c["Filter"]["And"][0]["Dimensions"]["Values"][0] for c in ce_calls(fake, "get_cost_and_usage_with_resources")]
    assert queried[0] == EC2 and S3 in queried           # old code stopped ('break') after EC2
    assert s["no_resource_data"] == [EC2]
    assert {r[0] for r in conn.execute("SELECT DISTINCT service FROM cost_resource_daily")} == {S3}
    assert any(EC2 in w and "No resource-level data" in w for w in s["warnings"])
    assert db.get_meta_json(conn, "no_resource_data")["services"] == [EC2]


def test_no_resource_data_list_clears_when_services_work_again(tmp_path):
    conn = db.connect(tmp_path / "res.db")
    collect(live_cfg(), conn, client=make_client(FakeCE(resource_unavailable={EC2})), today=TODAY)
    s = collect(live_cfg(), conn, client=make_client(FakeCE(scale=2.0)), today=TODAY)  # data changed -> re-queried
    assert s["no_resource_data"] == [] and db.get_meta_json(conn, "no_resource_data")["services"] == []


def test_resource_history_oldest_newest_and_gaps():
    days = [pd.Timestamp("2026-11-20") + timedelta(days=i) for i in (0, 1, 2, 6, 7)]
    res = pd.DataFrame({"date": days, "account_id": "1", "service": "S3", "resource_id": "b", "cost": 1.0})
    h = an.resource_history(res)
    assert h["oldest"] == days[0] and h["newest"] == days[-1] and h["days_stored"] == 5
    assert [d.day for d in h["gaps"]] == [23, 24, 25]
    assert an.resource_history(res.iloc[0:0])["oldest"] is None


def test_resource_window_never_exceeds_14_days(tmp_path):
    conn = db.connect(tmp_path / "res.db")
    fake = FakeCE()
    collect(live_cfg(backfill_days=90), conn, client=make_client(fake), today=TODAY)
    for c in ce_calls(fake, "get_cost_and_usage_with_resources"):
        assert c["TimePeriod"]["Start"] >= (TODAY - timedelta(days=13)).isoformat()
        assert c["TimePeriod"]["End"] == (TODAY + timedelta(days=1)).isoformat()
