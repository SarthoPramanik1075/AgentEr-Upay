"""Lost-demand correction (module M1, evaluated and NOT adopted: see ml_train/lost_demand.py).

On a stock-out day the ledger records only what was SERVED: real demand was at least that, usually more. A model that
learns from served amounts, and builds its lag features from them, under-forecasts exactly when the risk is highest.

The correction treats a stock-out day as censored ("demand >= served") and replaces the served amount by an estimate
taken from the model's own forecast for that day, conditional on being at least the served amount:

    u0      = F(served)                     F = the day-ahead (h=1) predictive distribution, calibrated
    median  = F^-1((1 + u0) / 2)            used for history / lag features (deterministic)
    draws   = F^-1(U(u0, 1))                used as training labels (multiple imputation, training only)

Days are corrected in date order and each one is forecast from the evening before with the already-corrected history,
so the correction of day d uses nothing after day d. If a model trained this way were ever served, the server would have
to correct its ledger history with this same function, so that the lag features mean the same thing in both.
No ground truth is used anywhere in this file.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.ml import conformal
from app.ml import liquidity_forecaster as lf
from app.ml.serving import serving_features

FLOWS = (("co", "observed_cashout", "cash_stockout"), ("ci", "observed_cashin", "efloat_stockout"))
WINDOW = 56                 # days of (corrected) history used to forecast a censored day; >= lf.MIN_HIST


def _knots(q: np.ndarray, levels) -> tuple[np.ndarray, np.ndarray]:
    """The piecewise-linear predictive CDF used by the risk engine (lf._inverse_cdf), as (values, levels) knots."""
    lo = max(0.0, q[0] - 0.75 * (q[2] - q[0]))
    hi = q[-1] + 0.75 * (q[-1] - q[2])
    return np.concatenate([[lo], q, [hi]]), np.concatenate([[0.0], levels, [1.0]])


def lower_bound_u(q: np.ndarray, levels, served: float) -> float:
    """F(served): the probability level of the served amount under the forecast (0..1)."""
    x, p = _knots(np.asarray(q, float), np.asarray(levels, float))
    x = np.maximum.accumulate(x)
    if served <= x[0]:
        return 0.0
    if served >= x[-1]:
        return 1.0
    return float(np.interp(served, x, p))


def conditional_value(q: np.ndarray, levels, served: float, u: float | np.ndarray) -> np.ndarray:
    """Inverse CDF at level u, never below the served amount (served is a hard floor on demand)."""
    x, p = _knots(np.asarray(q, float), np.asarray(levels, float))
    return np.maximum(np.interp(u, p, np.maximum.accumulate(x)), served)


def conditional_median(q: np.ndarray, levels, served: float) -> float:
    u0 = lower_bound_u(q, levels, served)
    return float(conditional_value(q, levels, served, (1.0 + u0) / 2.0))


def conditional_draws(q: np.ndarray, levels, served: float, k: int, rng: np.random.Generator) -> np.ndarray:
    """k draws of demand given demand >= served (stratified in [u0, 1] so k small still spans the tail)."""
    u0 = lower_bound_u(q, levels, served)
    u = u0 + (1.0 - u0) * (np.arange(k) + rng.random(k)) / k
    return conditional_value(q, levels, served, u)


def _day_ahead_quantiles(bundle: dict, hist: pd.DataFrame, agent_row: pd.Series, origin) -> dict:
    """Calibrated h=1 quantiles for the day after `origin`, from history up to `origin` (no balances needed)."""
    f = serving_features(bundle, hist, agent_row, origin, 0.0, 0.0).iloc[[0]]
    q = lf.predict_quantiles(bundle, f)
    calib = bundle.get("calibration")
    if calib:
        t = [agent_row["location_type"]]
        q = {fl: conformal.apply(q[fl], f[f"{fl}_scale"].to_numpy(), calib[fl], t) for fl in ("co", "ci")}
    return {fl: q[fl][0] for fl in ("co", "ci")}


def correct_frame(bundle: dict, frame: pd.DataFrame, agent_row: pd.Series, keep_quantiles: bool = False):
    """frame: ONE agent's ledger in date order with date, observed_cashout, observed_cashin, cash_stockout,
    efloat_stockout. Returns a copy whose observed_* hold the corrected demand on stock-out days, plus a list of
    the corrected days (with the forecast quantiles when keep_quantiles, for training-label draws).

    A stock-out day without lf.MIN_HIST days of history before it is left as served (nothing to forecast it from)."""
    levels = np.asarray(bundle["quantiles"], float)
    out = frame.reset_index(drop=True).copy()
    out["date"] = pd.to_datetime(out["date"])
    for _, col, _ in FLOWS:
        out[col] = out[col].astype(float)
    cens = {fl: (out[so].fillna(0).to_numpy() == 1) for fl, _, so in FLOWS}
    any_c = cens["co"] | cens["ci"]
    done = []
    for i in np.flatnonzero(any_c):
        if i < lf.MIN_HIST:
            continue
        origin = out.at[i - 1, "date"]
        hist = out.iloc[max(0, i - WINDOW):i][["date", "observed_cashout", "observed_cashin"]]
        q = _day_ahead_quantiles(bundle, hist, agent_row, origin)
        rec = dict(index=int(i), date=out.at[i, "date"])
        for fl, col, _ in FLOWS:
            if cens[fl][i]:
                served = float(out.at[i, col])
                rec[f"{fl}_served"] = served
                rec[f"{fl}_median"] = conditional_median(q[fl], levels, served)
                if keep_quantiles:
                    rec[f"{fl}_q"] = q[fl]
                out.at[i, col] = rec[f"{fl}_median"]
        done.append(rec)
    return out, done
