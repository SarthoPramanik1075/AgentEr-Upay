"""M1 lost-demand correction: the imputation maths, no look-ahead, and the (not adopted) evidence endpoint."""
import numpy as np
import pandas as pd

from app import settings
from app.ml.model_store import get_bundle
from app.ml.serving import agent_row_for_serving
from ml_train import censoring as cz

LEVELS = [0.1, 0.25, 0.5, 0.75, 0.9]
Q = np.array([80.0, 90.0, 100.0, 110.0, 120.0])


def test_imputed_demand_is_never_below_what_was_served():
    for served in (0.0, 50.0, 100.0, 119.0, 500.0):
        assert cz.conditional_median(Q, LEVELS, served) >= served
        assert (cz.conditional_draws(Q, LEVELS, served, 5, np.random.default_rng(0)) >= served).all()


def test_conditional_median_sits_above_the_served_amount_inside_the_forecast():
    assert cz.lower_bound_u(Q, LEVELS, 100.0) == 0.5
    m = cz.conditional_median(Q, LEVELS, 100.0)          # median of the upper half = P75
    assert abs(m - 110.0) < 1e-9
    assert cz.conditional_median(Q, LEVELS, 10.0) == cz.conditional_median(Q, LEVELS, 0.0)   # below the support: plain median
    assert abs(cz.conditional_median(Q, LEVELS, 0.0) - 100.0) < 1e-9


def test_draws_span_the_upper_tail_and_are_reproducible():
    d1 = cz.conditional_draws(Q, LEVELS, 100.0, 5, np.random.default_rng(1))
    d2 = cz.conditional_draws(Q, LEVELS, 100.0, 5, np.random.default_rng(1))
    assert np.allclose(d1, d2) and np.all(np.diff(d1) > 0) and d1[0] < 110 < d1[-1]


def test_correction_uses_no_later_days_and_touches_only_stockout_days():
    df = pd.read_csv(settings.DATA_CSV, parse_dates=["date"])
    g = df[df.agent_id == "A01"].sort_values("date").reset_index(drop=True)
    g = g[["date", "observed_cashout", "observed_cashin", "cash_stockout", "efloat_stockout"]]
    b = get_bundle("challenger")
    row = agent_row_for_serving(b, "A01")
    cut = 200
    full, _ = cz.correct_frame(b, g, row)
    part, _ = cz.correct_frame(b, g.iloc[:cut], row)
    assert np.allclose(full.loc[:cut - 1, "observed_cashout"], part["observed_cashout"])          # future rows change nothing
    plain = (g["cash_stockout"] == 0).to_numpy()
    assert np.allclose(full.loc[plain, "observed_cashout"], g.loc[plain, "observed_cashout"])
    so = (g["cash_stockout"] == 1).to_numpy() & (np.arange(len(g)) >= 28)
    assert (full.loc[so, "observed_cashout"] >= g.loc[so, "observed_cashout"]).all()
    assert full.loc[so, "observed_cashout"].sum() > g.loc[so, "observed_cashout"].sum()


def test_lost_demand_evidence_is_admin_only_and_records_the_decision(client, admin, agent_a01):
    assert client.get("/admin/lost-demand", headers=agent_a01).status_code == 403
    r = client.get("/admin/lost-demand", headers=admin)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["adopted"] is False
    assert set(d["scores"]) == {"current_challenger", "m1_lost_demand", "oracle_true_demand"}
    for m in d["scores"].values():
        for fl in ("co", "ci"):
            assert m[fl]["stockout_days"]["n"] > 0 and m[fl]["normal_days"]["n"] > 1000
    for fl in ("co", "ci"):
        im = d["imputation"][fl]
        assert im["served_only"]["lost_recovered"] == 0
        assert im["p75_floor"]["lost_recovered"] > 0.5 and im["conditional_median"]["lost_recovered"] > 0.5
