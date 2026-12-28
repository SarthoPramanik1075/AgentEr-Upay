"""Data-quality guard (module M5): checks on the ledger history a forecast is built from, and what happens when they fail.

A forecast is only as good as its inputs. These checks run on the 28 days the model reads (its lags, levels and scales):

  missing_days    a date is absent or a flow is empty                                   -> degraded
  impossible      a negative flow or balance, or a value far beyond the agent's capacity -> degraded
  spike           a day more than SPIKE_X times the window median (corrupted feed)       -> degraded
  zero_flow       a flow recorded as exactly 0 (feeds that send 0 for "unknown")         -> degraded
  frozen          the same non-zero value FROZEN_DAYS days in a row (stuck feed)          -> degraded
  drift           the model's 80% band caught under DRIFT_MIN of the last 28 days         -> degraded (checked by the service)

What degraded mode does was decided by measurement (scripts/quality_eval.py), not assumed. Replacing the model by a
same-weekday baseline made the 7-day forecast error almost twice as large (about 29% vs 17% WAPE): the model copes with one bad
day far better than a simple baseline. So:
  a bad or missing day  -> REPAIRED: replaced by that weekday's clean median before the model reads the history
  drift                 -> WIDENED: the model's median is kept and its ranges are stretched by WIDEN

Thresholds sit well clear of the clean synthetic data (largest day 3.5x its 28-day median, no zeros, no repeats, no negatives,
balances at most 1.4x capacity), so a clean history never trips them; see scripts/quality_eval.py for the measured rates.
The ledger's own balance arithmetic is NOT checked: in this synthetic data opening != previous closing on 17% of days, so
such a check would flag every agent.

Either way the forecast is labelled low-confidence, the admin is alerted, and the risk engine runs unchanged.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

WINDOW = 28
SPIKE_X = 6.0
FROZEN_DAYS = 3
CAP_X = 3.0            # a flow or balance above 3x the agent's capacity cannot be real
DRIFT_MIN = 0.55       # P10-P90 should catch about 80%; under 55% over >= DRIFT_N days is not chance (binomial p < 0.001)
DRIFT_N = 20
WIDEN = 1.5
FLOWS = (("cashout", "observed_cashout"), ("cashin", "observed_cashin"))


def _issue(code: str, flow: str | None, dates: list, **params) -> dict:
    return dict(code=code, severity="degraded", flow=flow, dates=[pd.Timestamp(x).date().isoformat() for x in dates][:7], **params)


def check_history(frame: pd.DataFrame, d, cap_cash: float, cap_efloat: float) -> tuple[list[dict], np.ndarray]:
    """frame: one agent's ledger rows (date, observed_cashout, observed_cashin, closing_cash, closing_efloat), any length.
    Looks at the WINDOW days ending at d. Returns (issues, bad) where bad[i] marks window day i as unusable for the baseline."""
    d = pd.Timestamp(d)
    days = pd.date_range(d - timedelta(days=WINDOW - 1), d)
    w = frame[(frame["date"] >= days[0]) & (frame["date"] <= d)].drop_duplicates("date").set_index("date").reindex(days)
    issues, bad = [], np.zeros(WINDOW, bool)

    gone = w[["observed_cashout", "observed_cashin"]].isna().any(axis=1).to_numpy()
    if gone.any():
        issues.append(_issue("missing_days", None, list(days[gone]), count=int(gone.sum())))
        bad |= gone

    caps = {"observed_cashout": cap_cash, "observed_cashin": cap_cash, "closing_cash": cap_cash, "closing_efloat": cap_efloat}
    for col, cap in caps.items():
        v = w[col].to_numpy(float)
        odd = np.isfinite(v) & ((v < 0) | (v > CAP_X * cap))
        if odd.any():
            issues.append(_issue("impossible", col, list(days[odd]), column=col, value=float(v[odd][0]), capacity=float(cap)))
            bad |= odd

    for flow, col in FLOWS:
        v = w[col].to_numpy(float)
        ok = np.isfinite(v) & (v > 0) & ~bad
        if ok.sum() < 7:
            continue
        med = float(np.median(v[ok]))
        sp = np.isfinite(v) & (v > SPIKE_X * med)
        if sp.any():
            issues.append(_issue("spike", flow, list(days[sp]), ratio=round(float(v[sp].max() / med), 1)))
            bad |= sp
        zero = np.isfinite(v) & (v == 0)
        if zero.any():
            issues.append(_issue("zero_flow", flow, list(days[zero]), count=int(zero.sum())))
            bad |= zero
        same = np.isfinite(v[1:]) & (v[1:] == v[:-1]) & (v[1:] > 0)
        run = np.zeros(WINDOW, int)
        for i in range(1, WINDOW):
            run[i] = run[i - 1] + 1 if same[i - 1] else 0
        if (run >= FROZEN_DAYS - 1).any():
            hit = np.flatnonzero(run >= FROZEN_DAYS - 1)
            issues.append(_issue("frozen", flow, list(days[hit]), value=float(v[hit[0]])))
            bad[hit] = True
    return issues, bad


def drift_issue(y: list[float], lo: list[float], hi: list[float]) -> dict | None:
    """Coverage of the model's P10-P90 band over recent uncensored days (both flows pooled)."""
    ya, la, ha = (np.asarray(a, float) for a in (y, lo, hi))
    if len(ya) < DRIFT_N:
        return None
    cov = float(((ya >= la) & (ya <= ha)).mean())
    if cov >= DRIFT_MIN:
        return None
    return dict(code="drift", severity="degraded", flow=None, dates=[], coverage=round(cov, 3), n=int(len(y)), target=0.8)


def repair_history(frame: pd.DataFrame, d, bad: np.ndarray) -> pd.DataFrame:
    """The ledger with every window day that failed a check (or is missing) replaced by that weekday's clean median within the
    window (else the median of all clean days). Rows outside the window are untouched; missing dates are inserted, so the
    model's lags stay aligned. Measured: forecast error returns to within 0.5 points of the clean data (scripts/quality_eval.py)."""
    d = pd.Timestamp(d)
    days = pd.date_range(d - timedelta(days=WINDOW - 1), d)
    w = frame[frame["date"] <= d].drop_duplicates("date").set_index("date")
    full = w.reindex(w.index.union(days)).sort_index()
    dow = np.array([x.weekday() for x in days])
    for _, col in FLOWS:
        v = full.loc[days, col].to_numpy(float)
        ok = np.isfinite(v) & (v > 0) & ~bad
        if not ok.any():
            continue
        allmed = float(np.median(v[ok]))
        for i in np.flatnonzero(~ok):
            same = ok & (dow == dow[i])
            full.loc[days[i], col] = float(np.median(v[same])) if same.any() else allmed
    return full.rename_axis("date").reset_index()


def widen(q: np.ndarray, factor: float = WIDEN) -> np.ndarray:
    """Quantiles (rows x levels) stretched away from the median by `factor`; the median itself is unchanged."""
    q = np.asarray(q, float)
    mid = q[:, [q.shape[1] // 2]]
    return np.maximum(mid + factor * (q - mid), 0.0)
