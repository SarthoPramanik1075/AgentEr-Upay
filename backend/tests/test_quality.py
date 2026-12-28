"""M5 data-quality guard: each check, the degraded-mode baseline, and the path from a bad ledger day to the forecast and alert."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.ml import quality as qm
from app.services.context import ledger

D = date(2025, 9, 1)
LEVELS = [0.1, 0.25, 0.5, 0.75, 0.9]


def frame(n=40, seed=0):
    rng = np.random.default_rng(seed)
    dates = pd.date_range(end=pd.Timestamp(D), periods=n)
    return pd.DataFrame(dict(date=dates, observed_cashout=rng.uniform(40_000, 60_000, n), observed_cashin=rng.uniform(30_000, 50_000, n),
                             closing_cash=rng.uniform(20_000, 80_000, n), closing_efloat=rng.uniform(20_000, 80_000, n)))


def codes(g):
    return sorted({i["code"] for i in qm.check_history(g, D, 100_000, 100_000)[0]})


def test_clean_history_passes():
    assert codes(frame()) == []


@pytest.mark.parametrize("fault, expected", [
    (lambda g: g.drop(index=35), "missing_days"),
    (lambda g: g.assign(observed_cashin=g.observed_cashin.where(g.index != 30, np.nan)), "missing_days"),
    (lambda g: g.assign(observed_cashout=g.observed_cashout.where(g.index != 30, -5.0)), "impossible"),
    (lambda g: g.assign(closing_cash=g.closing_cash.where(g.index != 30, 9e7)), "impossible"),
    (lambda g: g.assign(observed_cashout=g.observed_cashout.where(g.index != 30, 600_000.0)), "spike"),
    (lambda g: g.assign(observed_cashin=g.observed_cashin.where(g.index != 30, 0.0)), "zero_flow"),
    (lambda g: g.assign(observed_cashout=g.observed_cashout.where(~g.index.isin([30, 31, 32]), 51_234.0)), "frozen"),
])
def test_each_fault_is_caught(fault, expected):
    assert expected in codes(fault(frame()))


def test_faults_outside_the_window_are_ignored():
    g = frame(60)
    g.loc[5, "observed_cashout"] = -1.0                                    # 55 days ago: the model no longer reads it
    assert codes(g) == []


def test_repair_replaces_only_failed_days_with_the_weekday_median():
    g = frame()
    g.loc[39, "observed_cashout"] = 5_000_000.0                            # the last day: a 100x spike
    g = g.drop(index=35)                                                   # and a missing day
    issues, bad = qm.check_history(g, D, 100_000, 100_000)
    r = qm.repair_history(g, D, bad).set_index("date")
    assert len(r) == 40 and r.index.is_monotonic_increasing                # the missing date is back, lags stay aligned
    for day in (pd.Timestamp(D), pd.Timestamp(D) - pd.Timedelta(days=4)):
        same = [x for x in pd.date_range(end=pd.Timestamp(D), periods=28) if x.weekday() == day.weekday() and x != day]
        assert r.at[day, "observed_cashout"] == pytest.approx(np.median(g.set_index("date").loc[same, "observed_cashout"]))
    untouched = g.set_index("date").index.difference([pd.Timestamp(D)])
    assert np.allclose(r.loc[untouched, "observed_cashout"], g.set_index("date").loc[untouched, "observed_cashout"])
    assert codes(r.reset_index()) == []                                    # the repaired history passes the checks


def test_widen_keeps_the_median_and_stretches_the_range():
    q = np.array([[80.0, 90.0, 100.0, 110.0, 120.0]])
    w = qm.widen(q, 1.5)
    assert w[0, 2] == 100.0 and w[0, 0] == 70.0 and w[0, 4] == 130.0
    assert (qm.widen(np.array([[1.0, 5.0, 10.0, 12.0, 14.0]]), 3.0) >= 0).all()


def test_drift_needs_enough_days_and_a_real_miss():
    assert qm.drift_issue([1.0] * 10, [2.0] * 10, [3.0] * 10) is None                   # too few days to judge
    y = [1.0] * 30
    assert qm.drift_issue(y, [0.0] * 30, [2.0] * 30) is None                           # all inside
    hit = qm.drift_issue(y, [2.0] * 30, [3.0] * 30)
    assert hit and hit["code"] == "drift" and hit["coverage"] == 0.0


def test_bad_ledger_day_switches_forecast_to_low_confidence_and_alerts(client, admin):
    ok = client.get("/agents/A03/forecast?explain=false", headers=admin).json()
    assert ok["quality"]["mode"] == "normal" and ok["quality"]["issues"] == [] and ok["model"]["mode"] == "normal"
    g = ledger.frames["A03"]
    g.loc[g.index[g["date"] == pd.Timestamp("2025-08-28")][0], "observed_cashout"] *= 10
    bad = client.get("/agents/A03/forecast?explain=false", headers=admin).json()
    assert bad["quality"]["mode"] == "degraded" and bad["model"]["mode"] == "degraded" and bad["quality"]["note"]
    assert bad["quality"]["action"] == "repaired_days"
    found = {i["code"]: i for i in bad["quality"]["issues"]}
    assert "spike" in found and found["spike"]["dates"] == ["2025-08-28"]
    p50 = lambda fc: sum(x["cashout"]["p50"] for x in fc["days"])
    assert abs(p50(bad) / p50(ok) - 1) < 0.10                               # the repaired day barely moves the forecast
    r = client.post("/sim/advance", headers=admin)
    assert r.status_code == 200, r.text
    alerts = client.get("/alerts?limit=200", headers=admin).json()
    items = alerts["items"] if isinstance(alerts, dict) else alerts
    assert any(a["type"] == "data_quality" and a["agent_id"] == "A03" for a in items)


def test_demo_fault_shows_low_confidence_then_clears_and_is_admin_only(client, admin, agent_a01):
    body = {"agent_id": "A05", "kind": "spike_10x"}
    assert client.post("/admin/data-faults", json=body, headers=agent_a01).status_code == 403
    assert client.post("/admin/data-faults", json={"agent_id": "A05", "kind": "delete_db"}, headers=admin).status_code == 422
    before = client.get("/agents/A05/forecast?explain=false", headers=admin).json()
    r = client.post("/admin/data-faults", json=body, headers=admin)
    assert r.status_code == 201, r.text
    assert r.json()["date"] == "2025-08-29" and r.json()["kind"] == "spike_10x"
    fc = client.get("/agents/A05/forecast?explain=false", headers=admin).json()
    assert fc["quality"]["mode"] == "degraded" and fc["quality"]["action"] == "repaired_days"
    assert client.get("/admin/data-faults", headers=admin).json()["items"][0]["agent_id"] == "A05"
    assert client.get("/agents/A01/forecast?explain=false", headers=admin).json()["quality"]["mode"] == "normal"   # others untouched
    assert client.delete("/admin/data-faults/A05", headers=admin).status_code == 200
    after = client.get("/agents/A05/forecast?explain=false", headers=admin).json()
    assert after["quality"]["mode"] == "normal" and after["days"] == before["days"]
    assert client.delete("/admin/data-faults/A05", headers=admin).status_code == 404
    log = client.get("/admin/audit?limit=5", headers=admin).json()
    assert {x["action"] for x in log} >= {"data_fault_inject", "data_fault_clear"}


@pytest.mark.parametrize("kind", ["missing_day", "negative_flow", "zero_flow", "stuck_feed"])
def test_every_demo_fault_is_caught(client, admin, kind):
    assert client.post("/admin/data-faults", json={"agent_id": "A02", "kind": kind}, headers=admin).status_code == 201
    assert client.get("/agents/A02/forecast?explain=false", headers=admin).json()["quality"]["mode"] == "degraded"
