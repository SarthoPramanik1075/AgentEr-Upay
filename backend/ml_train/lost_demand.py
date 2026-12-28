"""Stage `lost_demand` (module M1): does retraining on demand with the lost part of stock-out days restored help?

    python -m ml_train.run lost_demand       # -> backend/app/data/lost_demand.json   (about 1 minute)

Outcome on the synthetic data: NO. An oracle trained and served on the true demand has the same bias on stock-out days
as the current challenger, so that bias is a selection effect (stock-outs happen when demand comes in high), not a
training defect. The candidate is therefore not adopted; the served challenger is unchanged.

Training uses NO ground truth. Each pass
  1. corrects every agent's history with the previous model (app/ml/censoring.py, the same code the server runs),
  2. rebuilds the features from the corrected history (lags, levels and scales no longer contain the lost demand),
  3. replaces the label of each stock-out day by K draws of "demand given demand >= served" (multiple imputation,
     weight 1/K each) instead of the old single "P75 floor", and refits the quantile boosters,
  4. re-fits the conformal calibration on the August calibration month (uncensored days, as before).
Pass 0 is the current challenger; two passes are run and the change between them is reported.

The EVALUATION then reads the true demand from the CSV, only to score the models on the Sep-Dec test period:
  current challenger | M1 candidate | an oracle trained and served on true demand (an upper bound nobody can have).
"""
from __future__ import annotations

import copy
import json
import time
from datetime import datetime, timezone

import lightgbm as lgb
import numpy as np
import pandas as pd

from app import settings
from app.ml import liquidity_forecaster as lf
from app.ml.model_store import get_bundle
from app.ml.serving import agent_row_for_serving
from ml_train import censoring as cz, conformal, families as fam
from ml_train.data import GROUND_TRUTH, INTERNALS, SEED, masks, uncensored

K_DRAWS = 5
PASSES = 2
TRUTH = {"co": "true_cashout_demand", "ci": "true_cashin_demand"}


def _features(df: pd.DataFrame) -> pd.DataFrame:
    """Same as ml_train.data.load(), from an already-loaded (possibly corrected) ledger frame."""
    F = lf.make_features(df)
    stock = df[["agent_id", "date", "cash_stockout", "efloat_stockout"]].rename(
        columns={"date": "target_date", "cash_stockout": "so_c", "efloat_stockout": "so_e"})
    F = F.merge(stock, on=["agent_id", "target_date"], how="left")
    F["location_type"] = F["agent_id"].map(df.drop_duplicates("agent_id").set_index("agent_id")["location_type"])
    return F.reset_index(drop=True)


def correct_all(bundle: dict, df: pd.DataFrame, keep_quantiles: bool = False):
    """Every agent's ledger corrected with `bundle`; returns the corrected frame and the per-day records."""
    parts, recs = [], []
    for aid, g in df.groupby("agent_id", sort=True):
        g = g.sort_values("date").reset_index(drop=True)
        out, done = cz.correct_frame(bundle, g, agent_row_for_serving(bundle, aid), keep_quantiles)
        parts.append(out)
        recs += [{**r, "agent_id": aid} for r in done]
    return pd.concat(parts, ignore_index=True), recs


def _draw_table(recs: list, levels, rng) -> dict:
    """{(flow, agent, date): K draws of demand given demand >= served}."""
    out = {}
    for r in recs:
        for fl in ("co", "ci"):
            if f"{fl}_q" in r:
                out[(fl, r["agent_id"], r["date"])] = cz.conditional_draws(r[f"{fl}_q"], levels, r[f"{fl}_served"], K_DRAWS, rng)
    return out


class CensoredLightGBM(fam.LightGBM):
    """The challenger recipe, but stock-out labels are K imputed draws (weight 1/K) instead of a P75 floor."""
    name = "lightgbm_lost_demand"

    def fit_imputed(self, F, tr, va, draws: dict):
        cols = fam.COLS
        for flow, so in fam.FLOWS:
            c = (F[so] == 1).to_numpy()
            y = fam._rel(F, flow).to_numpy()
            keys = list(zip(F["agent_id"], F["target_date"]))
            idx_c = np.flatnonzero(c)
            idx = np.concatenate([np.flatnonzero(~c), np.repeat(idx_c, K_DRAWS)])
            yy = np.concatenate([y[~c], np.concatenate([draws.get((flow, *keys[i]), np.full(K_DRAWS, y[i] * F[f"{flow}_scale"].iat[i]))
                                                        for i in idx_c]) / np.repeat(F[f"{flow}_scale"].to_numpy()[idx_c], K_DRAWS)])
            ww = np.concatenate([np.ones((~c).sum()), np.full(len(idx_c) * K_DRAWS, 1.0 / K_DRAWS)])
            X = F[cols].to_numpy()[idx]
            trm, vam = tr.to_numpy()[idx], va.to_numpy()[idx]
            for tau in self.taus:
                p = {**fam.LGB_PARAMS, "alpha": tau}
                m = lgb.train(p, lgb.Dataset(X[trm], yy[trm], weight=ww[trm], feature_name=cols), 2000,
                              valid_sets=[lgb.Dataset(X[vam], yy[vam], weight=ww[vam], feature_name=cols)],
                              callbacks=[lgb.early_stopping(60, verbose=False)])
                self.models[flow][tau], self.info[(flow, tau)] = m, m.best_iteration
        return self


def _calibrate(Q0, F, M):
    scale = {f: F[f"{f}_scale"].to_numpy() for f in ("co", "ci")}
    cal = M["CAL"].to_numpy()
    return conformal.fit({f: (Q0[f] / scale[f][:, None])[cal] for f in Q0}, {f: (F[f"y_{f}"].to_numpy() / scale[f])[cal] for f in Q0},
                         {f: uncensored(F, f).to_numpy()[cal] for f in Q0}, F.location_type.to_numpy()[cal])


def _predict(bundle: dict, F: pd.DataFrame) -> dict:
    q = lf.predict_quantiles(bundle, F)
    calib = bundle.get("calibration")
    if not calib:
        return q
    t = F.location_type.to_numpy()
    return {f: conformal.apply(q[f], F[f"{f}_scale"].to_numpy(), calib[f], t) for f in q}


def _ledger():
    """Ledger frame without ground truth (as ml_train.data.load) and, separately, the truth for scoring only."""
    raw = pd.read_csv(settings.DATA_CSV, parse_dates=["date"]).sort_values(["agent_id", "date"]).reset_index(drop=True)
    truth = raw[["agent_id", "date", *TRUTH.values()]].rename(columns={"date": "target_date"})
    return raw.drop(columns=[c for c in GROUND_TRUTH + INTERNALS if c in raw.columns]), raw, truth


def _score(Q: dict, F: pd.DataFrame, truth: pd.DataFrame, ledger_df: pd.DataFrame) -> dict:
    """Test-period scores against the TRUE demand (evaluation only)."""
    T = F[["agent_id", "target_date", "origin_date"]].merge(truth, on=["agent_id", "target_date"], how="left")
    te = (F["target_date"] >= "2025-09-01").to_numpy()
    out = {}
    for fl, so in (("co", "so_c"), ("ci", "so_e")):
        y = T[TRUTH[fl]].to_numpy(float)
        c = (F[so] == 1).to_numpy()
        # rows whose 28-day history window holds at least one stock-out of this flow (lags / scale were contaminated)
        flag = ledger_df.set_index(["agent_id", "date"])["cash_stockout" if fl == "co" else "efloat_stockout"]
        cnt = flag.groupby(level=0).transform(lambda s: s.rolling(28, min_periods=1).sum())
        hist_c = (pd.Series(cnt.to_numpy(), index=flag.index).reindex(pd.MultiIndex.from_arrays([F["agent_id"], F["origin_date"]])).to_numpy() > 0)
        q = Q[fl]
        res = {}
        for name, k in (("stockout_days", te & c), ("normal_days", te & ~c), ("normal_days_after_stockout", te & ~c & hist_c)):
            yk, qk = y[k], q[k]
            res[name] = dict(n=int(k.sum()), bias=float((qk[:, 2].sum() - yk.sum()) / yk.sum()), wape=float(np.abs(qk[:, 2] - yk).sum() / yk.sum()),
                             coverage80=float(((yk >= qk[:, 0]) & (yk <= qk[:, 4])).mean()))
        by_type = {}
        for t in sorted(F.location_type.unique()):
            k = te & c & (F.location_type == t).to_numpy()
            if k.sum():
                by_type[t] = dict(n=int(k.sum()), bias=float((q[k, 2].sum() - y[k].sum()) / y[k].sum()))
        res["stockout_days_by_type"] = by_type
        out[fl] = res
    return out


def _round(x):
    if isinstance(x, dict):
        return {k: _round(v) for k, v in x.items()}
    if isinstance(x, float):
        return round(x, 4)
    return x


def prepare():
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    df, raw, truth = _ledger()
    current = get_bundle("challenger")
    assert current.get("name") == "agent-liquidity-challenger", "models/challenger_bundle.pkl is required"
    levels = np.asarray(current["quantiles"], float)
    F_raw = _features(df)

    prev, passes, imputed_prev = current, [], None
    for k in range(1, PASSES + 1):
        dfk, recs = correct_all(prev, df, keep_quantiles=True)
        Fk = _features(dfk)
        assert len(Fk) == len(F_raw) and (Fk["target_date"].to_numpy() == F_raw["target_date"].to_numpy()).all()
        Mk = masks(Fk)
        model = CensoredLightGBM(taus=current["quantiles"]).fit_imputed(Fk, Mk["TR"], Mk["VA"], _draw_table(recs, levels, rng))
        calib = _calibrate(model.predict(Fk), Fk, Mk)
        bundle = {**model.bundle(copy.deepcopy({k2: v for k2, v in current.items() if k2 != "models"})),
                  "calibration": calib, "version": "2.1.0", "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "demand_correction": dict(method="conditional median of the day-ahead forecast given demand >= served",
                                            labels=f"{K_DRAWS} draws per stock-out day (multiple imputation)", window_days=cz.WINDOW, passes=k)}
        imp = np.array([r.get("co_median", np.nan) for r in recs] + [r.get("ci_median", np.nan) for r in recs])
        change = None if imputed_prev is None else float(np.nanmean(np.abs(imp - imputed_prev) / np.maximum(imputed_prev, 1.0)))
        passes.append(dict(pass_=k, corrected_days=len(recs), mean_relative_change_vs_previous_pass=change,
                           trees={f"{a}_{b}": int(v) for (a, b), v in model.info.items()}))
        print(f"pass {k}: {len(recs)} days corrected, change vs previous {change}, {time.time()-t0:.0f}s")
        prev, imputed_prev = bundle, imp

    # ---------------- evaluation (truth used from here on, for scoring only)
    df_m1, _ = correct_all(prev, df)                     # serve-time history: corrected by the candidate itself
    F_m1 = _features(df_m1)
    scores = {"current_challenger": _score(_predict(current, F_raw), F_raw, truth, df),
              "m1_lost_demand": _score(_predict(prev, F_m1), F_m1, truth, df)}
    oracle_df = raw.copy()
    oracle_df["observed_cashout"], oracle_df["observed_cashin"] = raw[TRUTH["co"]], raw[TRUTH["ci"]]
    oracle_df["cash_stockout"], oracle_df["efloat_stockout"] = 0, 0
    oracle_df = oracle_df.drop(columns=[c for c in GROUND_TRUTH + INTERNALS if c in oracle_df.columns])
    F_or = _features(oracle_df)
    Mo = masks(F_or)
    orc = fam.LightGBM(taus=current["quantiles"], censoring_aware=False).fit(F_or, Mo["TR"], Mo["VA"])
    ob = {**orc.bundle({k2: v for k2, v in current.items() if k2 != "models"}), "calibration": _calibrate(orc.predict(F_or), F_or, Mo)}
    assert (F_or["target_date"].to_numpy() == F_raw["target_date"].to_numpy()).all()
    F_or = F_or.assign(so_c=F_raw["so_c"].to_numpy(), so_e=F_raw["so_e"].to_numpy())   # score on the same stock-out days
    scores["oracle_true_demand"] = _score(_predict(ob, F_or), F_or, truth, df)

    hist = {}                                             # how much of the lost demand the corrected history restores
    for fl, col, so in cz.FLOWS:
        c = (raw[so] == 1) & (raw["date"] >= "2025-09-01")
        tr_, served = raw.loc[c, TRUTH[fl]].sum(), raw.loc[c, col].sum()
        corr = df_m1.set_index(["agent_id", "date"]).loc[pd.MultiIndex.from_frame(raw.loc[c, ["agent_id", "date"]]), col].sum()
        hist[fl] = dict(days=int(c.sum()), served_vs_true=float(served / tr_ - 1), corrected_vs_true=float(corr / tr_ - 1))

    imputation = _imputation_check(current, F_raw, raw, df)

    out = dict(stamp="Synthetic data. Test period 1 Sep to 31 Dec 2025. True demand is read only to score; training never sees it.",
               method=prev["demand_correction"], passes=passes, history_restoration=hist, imputation=imputation, scores=scores, adopted=False,
               notes=["Stock-out days are partly selected for high demand, so even the oracle under-forecasts them; "
                      "compare M1 with the oracle, not with zero.",
                      "Not adopted: no gain over the current challenger, which is already at the oracle's level.",
                      "The dependence (copula) estimate is unchanged; it was fitted on the previous challenger's residuals."])
    (settings.BACKEND / "app" / "data" / "lost_demand.json").write_text(json.dumps(_round(out), indent=1), encoding="utf-8")
    for name, s in scores.items():
        for fl in ("co", "ci"):
            a, b, c2 = s[fl]["stockout_days"], s[fl]["normal_days"], s[fl]["normal_days_after_stockout"]
            print(f"{name:20s} {fl} stock-out bias {a['bias']:+.3f} cov80 {a['coverage80']:.3f} | normal WAPE {b['wape']:.3f} bias {b['bias']:+.3f} "
                  f"cov80 {b['coverage80']:.3f} | after-stockout bias {c2['bias']:+.3f}")
    print("history:", hist, "\nimputation:", imputation, f"\ndone {time.time()-t0:.0f}s")


def _imputation_check(bundle, F, raw, df, end="2025-12-24") -> dict:
    """Estimating the demand of a stock-out day: served only vs the replay's P75 floor vs the M1 conditional median.
    Scored against the true demand over the whole year (evaluation only)."""
    Q = _predict(bundle, F)
    h1 = (F.h == 1).to_numpy()
    dfc, _ = correct_all(bundle, df)
    out = {}
    for fl, col, so in cz.FLOWS:
        q75 = pd.Series(Q[fl][h1, 3], index=pd.MultiIndex.from_frame(F.loc[h1, ["agent_id", "target_date"]]))
        c = (raw[so] == 1) & (raw["date"] <= end)
        idx = pd.MultiIndex.from_frame(raw.loc[c, ["agent_id", "date"]])
        served, true = raw.loc[c, col].to_numpy(float), raw.loc[c, TRUTH[fl]].to_numpy(float)
        p75 = np.maximum(served, q75.reindex(idx).to_numpy())
        ok = ~np.isnan(p75)                                  # the first 28 days have no forecast
        cm = dfc.set_index(["agent_id", "date"]).loc[idx, col].to_numpy(float)
        res = dict(days=int(ok.sum()))
        for name, est in (("served_only", served), ("p75_floor", p75), ("conditional_median", cm)):
            e, s_, t_ = est[ok], served[ok], true[ok]
            res[name] = dict(total_vs_true=float(e.sum() / t_.sum() - 1), lost_recovered=float((e - s_).sum() / (t_ - s_).sum()),
                             mae_share=float(np.abs(e - t_).sum() / t_.sum()))
        out[fl] = res
    return out
