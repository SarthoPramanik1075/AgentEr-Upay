"""Eid date scenarios (module M4): the moon-sighting date of an Eid is uncertain until the evening before.

A scenario is the calendar with one Eid moved by a whole number of days (its holiday window moves with it). The forecast is
run once per scenario; the scenarios' predictive distributions are mixed day by day with their probabilities, and the
risk engine runs unchanged on the mixed quantiles. The coverage window uses the longest closure of any scenario, so the
recommended level is safe for every date still possible.
"""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd

GRID = 600


def shift_eid(cfg: dict, which: str, days: int) -> dict:
    """Calendar config with Eid `which` ('fitr' | 'adha') moved by `days`, and the holiday window containing it moved too."""
    out = copy.deepcopy(cfg)
    key = f"eid_{which}"
    old = pd.Timestamp(cfg[key])
    out[key] = (old + pd.Timedelta(days=days)).date().isoformat()
    wins = []
    for a, b in cfg["holiday_windows"]:
        a, b = pd.Timestamp(a), pd.Timestamp(b)
        if a <= old <= b:
            a, b = a + pd.Timedelta(days=days), b + pd.Timedelta(days=days)
        wins.append((a.date().isoformat(), b.date().isoformat()))
    out["holiday_windows"] = wins
    return out


def _cdf_knots(q: np.ndarray, levels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The risk engine's piecewise-linear predictive CDF (liquidity_forecaster._inverse_cdf) as (values, levels)."""
    lo = max(0.0, q[0] - 0.75 * (q[2] - q[0]))
    hi = q[-1] + 0.75 * (q[-1] - q[2])
    return np.maximum.accumulate(np.concatenate([[lo], q, [hi]])), np.concatenate([[0.0], levels, [1.0]])


def mix_quantiles(qs: list[np.ndarray], probs: list[float], levels) -> np.ndarray:
    """qs: per scenario (days, n_q) quantiles; probs sum to 1. Returns the (days, n_q) quantiles of the mixture."""
    levels = np.asarray(levels, float)
    probs = np.asarray(probs, float) / np.sum(probs)
    days = qs[0].shape[0]
    out = np.zeros_like(qs[0], dtype=float)
    for k in range(days):
        knots = [_cdf_knots(np.asarray(q[k], float), levels) for q in qs]
        x = np.linspace(min(v[0] for v, _ in knots), max(v[-1] for v, _ in knots), GRID)
        F = sum(p * np.interp(x, v, lv) for p, (v, lv) in zip(probs, knots))
        out[k] = np.interp(levels, np.maximum.accumulate(F), x)
    return out
