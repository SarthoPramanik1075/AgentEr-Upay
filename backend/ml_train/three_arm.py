"""Stage `three_arm`: the project plan's head-to-head on identical demand.

  A  agent habit        : reorder below 30% of capacity, top up to 65%            (what agents do today)
  B  fixed threshold    : reorder below ONE BDT amount for every agent             (the "obvious rule" the plan argues against)
  C  our system (hybrid): habit buffer raised by the model's 95% requirement      (taken from policy_outcomes.json)

All three use the same demand series (stock-out days imputed from the model, no ground truth), the same starting balances,
working days and the same calibrated "agent notices a low balance" draws. The fixed threshold defaults to 30% of the median
agent's capacity and is also swept, so the comparison does not hinge on one chosen value.

    python -m ml_train.run three_arm      # -> backend/app/data/three_arm.json   (needs models/challenger_bundle.pkl)
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from app.ml.model_store import get_bundle
from ml_train import conformal, families as fam, replay
from ml_train.data import load
from ml_train.economics_prep import DATA, REPLAY_END, REPLAY_START, replay_inputs

SWEEP_CASH = (10_000, 15_000, 20_000, 25_000, 30_000, 40_000, 50_000, 75_000)


def _totals(r: dict) -> dict:
    return dict(stockout_days=int(round(float(np.sum(r["stockout_days"])))), unserved=int(round(float(np.sum(r["unserved"])))),
                orders=int(round(float(np.sum(r["orders"])))))


def _by_tier(r: dict, agents: list[str], tiers: dict) -> dict:
    out: dict[str, dict] = {}
    for i, a in enumerate(agents):
        t = out.setdefault(tiers[a], dict(agents=0, stockout_days=0.0, unserved=0.0, orders=0.0))
        t["agents"] += 1
        for k in ("stockout_days", "unserved", "orders"):
            t[k] += float(np.asarray(r[k])[i])
    return {k: {**v, **{m: int(round(v[m])) for m in ("stockout_days", "unserved", "orders")}} for k, v in sorted(out.items())}


def prepare():
    t0 = time.time()
    df, F = load()
    ch = get_bundle("challenger")
    assert ch.get("name") == "agent-liquidity-challenger", "models/challenger_bundle.pkl is required"
    lgbm = fam.LightGBM(taus=ch["quantiles"])
    lgbm.models = ch["models"]                   # the challenger's own boosters: identical to ml_train/out/lgbm_fitted.pkl
    Q0 = lgbm.predict(F)
    types_arr = F.location_type.to_numpy()
    Q = {f: conformal.apply(Q0[f], F[f"{f}_scale"].to_numpy(), ch["calibration"][f], types_arr) for f in Q0}
    agents = sorted(df.agent_id.unique())
    tiers = df.drop_duplicates("agent_id").set_index("agent_id")["location_type"].to_dict()
    dates = pd.date_range(REPLAY_START, REPLAY_END)
    base, calib = replay_inputs(df, F, Q, agents, dates, t0)

    stored = json.loads((DATA / "policy_outcomes.json").read_text(encoding="utf-8"))
    habit = replay.simulate("habit", **base)
    stored_habit = next(c for c in stored["configs"] if c["policy"] == "habit")
    assert np.allclose(habit["stockout_days"], stored_habit["stockout_days"]) and np.allclose(habit["orders"], stored_habit["orders"]), \
        "rebuilt replay inputs do not reproduce policy_outcomes.json; re-run the economics stage first"
    hybrid = next(c for c in stored["configs"] if c["policy"] == "hybrid" and c["coverage"] == 0.95 and c["buffer"] == 0.10 and c["up"] == 1.0)

    cap_c, cap_e = base["cap_c"], base["cap_e"]
    ratio = float(np.median(cap_e) / np.median(cap_c))
    fix_c = float(round(0.30 * np.median(cap_c), -3))
    fix_e = float(round(fix_c * ratio, -3))
    thr = replay.simulate("threshold", fix_c=fix_c, fix_e=fix_e, **base)
    sweep = []
    for c in SWEEP_CASH:
        r = replay.simulate("threshold", fix_c=c, fix_e=round(c * ratio, -3), **base)
        sweep.append(dict(cash_threshold=c, efloat_threshold=int(round(c * ratio, -3)), **_totals(r), by_tier=_by_tier(r, agents, tiers)))

    arms = [
        dict(key="habit", **_totals(habit), by_tier=_by_tier(habit, agents, tiers)),
        dict(key="threshold", cash_threshold=fix_c, efloat_threshold=fix_e, **_totals(thr), by_tier=_by_tier(thr, agents, tiers)),
        dict(key="hybrid", coverage=0.95, buffer=0.10, **_totals(hybrid), by_tier=_by_tier(hybrid, agents, tiers)),
    ]
    best = min(sweep, key=lambda s: (s["stockout_days"], s["orders"]))
    out = dict(
        stamp="Synthetic data. Replay of 16 agents, 1 Sep to 24 Dec 2025, identical demand for every arm; stock-out days imputed from the model (no ground truth).",
        period=dict(start=REPLAY_START, end=REPLAY_END, days=len(dates)), agents=agents, tiers=tiers,
        capacity_cash=[int(x) for x in cap_c], capacity_efloat=[int(x) for x in cap_e],
        arms=arms, threshold_sweep=sweep, best_threshold_in_sweep=dict(cash_threshold=best["cash_threshold"], stockout_days=best["stockout_days"], orders=best["orders"]),
        calibration=calib,
        method=dict(threshold_rule="reorder when a balance is below one BDT amount, the same for every agent; top up to max(65% of capacity, that amount)",
                    threshold_default="30% of the median agent's capacity (cash); e-float scaled by the median e-float/cash capacity ratio",
                    hybrid="habit buffer raised by the model's 95% requirement (safety buffer 10%, order up to the level)",
                    noticing="every arm uses the same calibrated draws for whether the agent acts on a low balance that day"),
    )
    (DATA / "three_arm.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"three arms ({time.time()-t0:.0f}s):")
    for a in arms:
        print(f"  {a['key']:10s} stock-out days {a['stockout_days']:4d}  unserved {a['unserved']:>10,}  orders {a['orders']:4d}")
    print(f"  threshold default: cash {fix_c:,.0f} / e-float {fix_e:,.0f} BDT")
    for s in sweep:
        print(f"  sweep cash {s['cash_threshold']:>6,}: stock-out days {s['stockout_days']:4d}  unserved {s['unserved']:>10,}  orders {s['orders']:4d}")


if __name__ == "__main__":
    prepare()
