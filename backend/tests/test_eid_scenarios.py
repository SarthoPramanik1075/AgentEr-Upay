"""M4 Eid date scenarios: shifting the calendar, mixing distributions, the rules, and the forecast near an uncertain Eid."""
import numpy as np
import pytest

from app.ml import liquidity_forecaster as lf
from app.ml import scenarios as sc
from app.rules import business_rules as br

L = [0.1, 0.25, 0.5, 0.75, 0.9]


def test_shift_moves_the_eid_and_its_holiday_window_only():
    cfg = lf.DEFAULT_CALENDAR_CONFIG
    s = sc.shift_eid(cfg, "fitr", 1)
    assert s["eid_fitr"] == "2025-04-01" and s["eid_adha"] == cfg["eid_adha"]
    assert ("2025-03-30", "2025-04-03") in s["holiday_windows"] and ("2025-06-05", "2025-06-10") in s["holiday_windows"]
    assert cfg["eid_fitr"] == "2025-03-31"                                  # the original is not changed


def test_mixing_identical_scenarios_changes_nothing_and_a_mix_lies_between():
    q = np.array([[80.0, 90.0, 100.0, 110.0, 120.0], [50.0, 60.0, 70.0, 80.0, 90.0]])
    assert np.allclose(sc.mix_quantiles([q, q], [0.3, 0.7], L), q, atol=0.1)
    m = sc.mix_quantiles([q, q * 2], [0.5, 0.5], L)
    assert (np.diff(m, axis=1) >= 0).all()
    assert (m[:, 2] > q[:, 2]).all() and (m[:, 2] < 2 * q[:, 2]).all()
    assert (sc.mix_quantiles([q, q * 2], [0.9, 0.1], L)[:, 2] < m[:, 2]).all()     # more weight, closer to that scenario


def test_eid_rules_are_validated_and_turned_into_beliefs():
    cur = dict(br.DEFAULT_RULES)
    assert br.eid_beliefs(cur) == {}
    ok = br.validate_rules({"eid_adha_p_early": 0.2, "eid_adha_p_late": 0.3}, cur)
    assert br.eid_beliefs(ok) == {"adha": {-1: 0.2, 0: pytest.approx(0.5), 1: 0.3}}
    for bad in ({"eid_fitr_p_late": 0.95}, {"eid_fitr_p_early": 0.5, "eid_fitr_p_late": 0.5}, {"eid_adha_p_early": -0.1}):
        with pytest.raises(ValueError):
            br.validate_rules(bad, cur)
    assert br.config_hash(ok) != br.config_hash(cur)


def test_forecast_near_an_uncertain_eid_mixes_dates_and_says_so(client, admin):
    assert client.post("/sim/jump", json={"date": "2025-03-27"}, headers=admin).status_code == 200
    base = client.get("/agents/A01/forecast?explain=false", headers=admin).json()
    assert base["eid"] is None
    assert client.put("/admin/config", json={"eid_fitr_p_late": 0.4}, headers=admin).status_code == 200
    mix = client.get("/agents/A01/forecast?explain=false", headers=admin).json()
    assert mix["eid"]["which"] == "fitr" and [s["date"] for s in mix["eid"]["scenarios"]] == ["2025-03-31", "2025-04-01"]
    assert [s["probability"] for s in mix["eid"]["scenarios"]] == [0.6, 0.4]
    assert [x["cashout"]["p50"] for x in mix["days"]] != [x["cashout"]["p50"] for x in base["days"]]
    assert client.put("/admin/config", json={"eid_fitr_p_late": 0.95}, headers=admin).status_code == 422


def test_uncertainty_far_from_eid_changes_nothing(client, admin):
    base = client.get("/agents/A01/forecast?explain=false", headers=admin).json()        # 1 Sep: no Eid within 40 days
    client.put("/admin/config", json={"eid_adha_p_early": 0.3}, headers=admin)
    after = client.get("/agents/A01/forecast?explain=false", headers=admin).json()
    assert after["eid"] is None and after["days"] == base["days"]
