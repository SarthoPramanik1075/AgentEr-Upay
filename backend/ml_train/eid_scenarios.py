"""Stage `eid_scenarios` (module M4): what does it cost to believe the wrong Eid date, and does a mix of dates help?

    python -m ml_train.run eid_scenarios      # -> backend/app/data/eid_scenarios.json   (about 3 minutes)

For each 2025 Eid a model is trained WITHOUT that Eid (its weeks removed from training), so the test is out of sample. For the
14 forecast origins before the Eid, every agent is forecast under several beliefs about the date:
    the true date, one day early, one day late, and 50/50 mixes of the true date with a neighbour
(app/ml/scenarios.py: one forecast per date, mixed day by day). The risk engine then gives each belief's recommended cash level.

Scored against the TRUE demand (evaluation only): would the recommended level have covered the real peak drain over the
real closure window (shortfall rate and BDT), how much cash it asks to hold, and the daily forecast quality around Eid.
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from app import settings
from app.ml import liquidity_forecaster as lf
from app.ml import scenarios as sc
from app.ml.model_store import get_bundle
from ml_train import families as fam
from ml_train.data import masks
from ml_train.lost_demand import TRUTH, _calibrate, _features, _ledger, _predict

EIDS = {"fitr": ("2025-03-12", "2025-04-13"), "adha": ("2025-05-19", "2025-06-20")}      # weeks removed from training
ORIGIN_DAYS = 14
N_PATHS = 2000


def _calendar_df(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """The ledger with every calendar column rebuilt under `cfg` (what the model would believe)."""
    dates = sorted(df["date"].unique())
    cal = lf.build_calendar(list(dates) + [pd.Timestamp(dates[-1]) + pd.Timedelta(days=40)], cfg).iloc[:len(dates)]
    cal = cal.set_index("date")[lf.CAL_COLS]
    return df.drop(columns=[c for c in lf.CAL_COLS if c in df.columns]).merge(cal, left_on="date", right_index=True, how="left")


def _beliefs() -> dict:
    return {"true_date": {0: 1.0}, "one_day_early": {-1: 1.0}, "one_day_late": {1: 1.0},
            "mix_true_and_early": {0: 0.5, -1: 0.5}, "mix_true_and_late": {0: 0.5, 1: 0.5}}


def prepare():
    t0 = time.time()
    df, raw, truth = _ledger()
    base = get_bundle("challenger")
    cfg0 = base["calendar_config"]
    levels = np.asarray(base["quantiles"], float)
    F0 = _features(df)
    M = masks(F0)
    truth_idx = raw.set_index(["agent_id", "date"])
    caps = df.drop_duplicates("agent_id").set_index("agent_id")[["agent_capacity_cash", "agent_capacity_efloat"]]
    out = {}
    for which, (a, b) in EIDS.items():
        held = F0["target_date"].between(a, b)
        model = fam.LightGBM(taus=base["quantiles"]).fit(F0, M["TR"] & ~held, M["VA"])
        bundle = {**model.bundle({k: v for k, v in base.items() if k != "models"}), "calibration": _calibrate(model.predict(F0), F0, M)}
        eid = pd.Timestamp(cfg0[f"eid_{which}"])
        origins = [eid - pd.Timedelta(days=k) for k in range(ORIGIN_DAYS, 0, -1)]
        # quantiles per date shift, for every (agent, origin): {shift: {(agent, origin): (q_co, q_ci, closed_ahead, cash0)}}
        per_shift = {}
        for s in (-1, 0, 1):
            cfg = sc.shift_eid(cfg0, which, s)
            Fs = lf.make_features(_calendar_df(df, cfg), origins=origins)
            Fs["location_type"] = Fs["agent_id"].map(df.drop_duplicates("agent_id").set_index("agent_id")["location_type"])
            Fs = Fs.sort_values(["agent_id", "origin_date", "h"]).reset_index(drop=True)
            Q = _predict(bundle, Fs)
            per_shift[s] = {}
            for (aid, o), idx in Fs.groupby(["agent_id", "origin_date"]).groups.items():
                idx = np.asarray(idx)
                r = Fs.loc[idx[0]]
                per_shift[s][(aid, pd.Timestamp(o))] = (Q["co"][idx], Q["ci"][idx], int(r["closed_ahead_origin"]), float(r["cash0"]),
                                                        float(r["co_scale"]), float(r["ci_scale"]))
        res = {}
        for name, mix in _beliefs().items():
            n = short = 0
            short_bdt = held_bdt = 0.0
            pin, cov, pn = 0.0, 0, 0
            for (aid, o), true_v in per_shift[0].items():
                parts = [per_shift[s][(aid, o)] for s in mix]
                probs = list(mix.values())
                q_co = sc.mix_quantiles([p[0] for p in parts], probs, levels) if len(parts) > 1 else parts[0][0]
                q_ci = sc.mix_quantiles([p[1] for p in parts], probs, levels) if len(parts) > 1 else parts[0][1]
                closed = max(p[2] for p in parts)                           # the longest closure any believed date implies
                cap_c, cap_e = caps.loc[aid]
                seed = int(aid[1:]) * 7919 + o.toordinal()
                rs = lf.risk_summary(q_co, q_ci, levels, true_v[3], 0.0, cap_c, cap_e, closed, true_v[4], true_v[5],
                                     {"n_paths": N_PATHS}, np.random.default_rng(seed))
                buf = 0.10 * cap_c
                W_true = int(min(7, true_v[2] + 2))                          # the real closure window
                fut = [o + pd.Timedelta(days=k) for k in range(1, 8)]
                co = truth_idx.loc[[(aid, d) for d in fut], TRUTH["co"]].to_numpy(float)
                ci = truth_idx.loc[[(aid, d) for d in fut], TRUTH["ci"]].to_numpy(float)
                peak = max(float(np.cumsum(co - ci)[:W_true].max()), 0.0)
                need = rs["recommended_cash_level"] - buf
                n += 1
                short += int(peak > need)
                short_bdt += max(0.0, peak - need)
                held_bdt += rs["recommended_cash_level"]
                for k in range(7):                                         # daily cash-out forecast quality near Eid
                    if abs((fut[k] - eid).days) <= 3:
                        y, q = co[k], q_co[k]
                        d_ = y - q
                        pin += float(np.mean(np.maximum(levels * d_, (levels - 1) * d_))) / max(true_v[4], 1.0)
                        cov += int(q[0] <= y <= q[4])
                        pn += 1
            res[name] = dict(n=n, shortfall_rate=short / n, shortfall_bdt_per_case=short_bdt / n, recommended_cash_mean=held_bdt / n,
                             pinball_near_eid=pin / pn, coverage80_near_eid=cov / pn)
            print(f"{which} {name:22s} shortfall {100 * short / n:5.1f}%  {short_bdt / n:8.0f} BDT/case  hold {held_bdt / n:8.0f}  "
                  f"pinball {pin / pn:.4f} cov80 {cov / pn:.3f}  ({time.time() - t0:.0f}s)")
        out[which] = dict(eid_date=eid.date().isoformat(), held_out=dict(start=a, end=b), origins=dict(first=origins[0].date().isoformat(), last=origins[-1].date().isoformat()),
                          beliefs=res)

    def r(x):
        return {k: r(v) for k, v in x.items()} if isinstance(x, dict) else (round(x, 4) if isinstance(x, float) else x)
    doc = dict(stamp="Synthetic data. Each Eid's weeks are removed from training (out of sample); true demand read only to score.",
               method=dict(beliefs={k: {str(s): p for s, p in v.items()} for k, v in _beliefs().items()},
                           shortfall="the real peak cumulative net cash-out over the real closure window exceeds the recommended level minus the 10% buffer",
                           mixing="one forecast per date, predictive distributions mixed day by day (app/ml/scenarios.py); window = longest closure"),
               events={k: r(v) for k, v in out.items()})
    (settings.BACKEND / "app" / "data" / "eid_scenarios.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(f"done {time.time() - t0:.0f}s")
