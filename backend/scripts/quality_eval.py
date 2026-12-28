"""Offline evidence for the data-quality guard (module M5): writes app/data/quality_eval.json.

For every agent and every 7th night from START to END:
  clean      the guard runs on the untouched ledger                       -> false-alarm rate
  faults     one fault is injected into the 28 days the model reads       -> detection rate per fault type
             (a day dropped, a negative flow, a balance in the wrong unit, a 10x day, a flow sent as 0, a stuck feed,
              and two real level shifts of demand, x1.6 and x0.5, over the last 21 days, which only the drift check can see;
              a 2x day is included as a fault the guard is NOT designed to catch, so its limit is measured too)
For each trial the next 7 days' cash-out and cash-in P50 are scored (WAPE) and the P10-P90 band checked against what the
ledger recorded (uncensored days): the model fed the faulty history without a guard, the guarded forecast (bad days repaired,
or ranges widened on drift, when the guard fires), the same-weekday baseline the first design fell back to (kept for the
record: it was worse), and, for injected faults, the model on the clean history.

Run from backend/:  python -m scripts.quality_eval        (about 3 minutes)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import warnings
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

warnings.filterwarnings("ignore")
_tmp = tempfile.mkdtemp(prefix="upay_quality_eval_")
os.environ["UPAY_VAR_DIR"] = _tmp
os.environ["UPAY_DB_URL"] = f"sqlite:///{Path(_tmp, 'eval.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.ml import conformal, serving  # noqa: E402
from app.ml import quality as qm  # noqa: E402
from app.ml import liquidity_forecaster as lf  # noqa: E402
from app.ml.model_store import effective_model, get_bundle  # noqa: E402
from app.seeding import seed  # noqa: E402
from app.services import adaptive, quality  # noqa: E402
from app.services.context import Ctx, ledger  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "app" / "data" / "quality_eval.json"
START, END, STEP = date(2025, 3, 1), date(2025, 12, 20), 7
SHIFT_DAYS = 21


def _inject(g: pd.DataFrame, d: date, kind: str, rng) -> pd.DataFrame:
    """Returns a faulty copy of one agent's ledger. Point faults land on a random day 1..21 days before d (a missing row for d
    itself already stops the forecast: the app answers 404 'no ledger data')."""
    g = g.copy()
    pos = g.index[g["date"] == pd.Timestamp(d)][0] - int(rng.integers(1, 22))
    if kind == "missing_day":
        return g.drop(index=pos).reset_index(drop=True)
    if kind == "negative_flow":
        g.loc[pos, "observed_cashout"] = -g.loc[pos, "observed_cashout"]
    elif kind == "unit_error":
        g.loc[pos, "closing_cash"] = g.loc[pos, "closing_cash"] * 1000
    elif kind == "spike_10x":
        g.loc[pos, "observed_cashout"] *= 10
    elif kind == "spike_2x":
        g.loc[pos, "observed_cashout"] *= 2
    elif kind == "zero_flow":
        g.loc[pos, "observed_cashin"] = 0.0
    elif kind == "stuck_feed":
        g.loc[pos:pos + 2, "observed_cashout"] = g.loc[pos, "observed_cashout"]
    elif kind in ("shift_up_1.6x", "shift_down_0.5x"):
        f = 1.6 if kind.startswith("shift_up") else 0.5
        m = g["date"] > pd.Timestamp(d) - timedelta(days=SHIFT_DAYS)        # to the end of the series: the change is real
        g.loc[m, ["observed_cashout", "observed_cashin"]] *= f
    return g


FAULTS = ("missing_day", "negative_flow", "unit_error", "spike_10x", "zero_flow", "stuck_feed", "shift_up_1.6x", "shift_down_0.5x", "spike_2x")
SHIFTS = ("shift_up_1.6x", "shift_down_0.5x")


def _model_q(bundle, g, aid, d, tier):
    hist = g[g["date"] <= pd.Timestamp(d)].tail(60)[["date", "observed_cashout", "observed_cashin"]]
    f = serving.serving_features(bundle, hist, serving.agent_row_for_serving(bundle, aid), d, 0.0, 0.0)
    q = lf.predict_quantiles(bundle, f)
    cal = bundle.get("calibration")
    if cal:
        q = {k: conformal.apply(q[k], f[f"{k}_scale"].to_numpy(), cal[k], [tier] * len(f)) for k in q}
    return q


def _baseline(g, d, aid, agent, levels):
    """The first design's fallback, kept only to report why it was dropped: per target weekday, the median of that weekday's
    clean days in the window, with the clean days' spread around their weekday median widened by qm.WIDEN."""
    issues, bad = qm.check_history(g[g["date"] <= pd.Timestamp(d)], d, agent["capacity_cash"], agent["capacity_efloat"])
    days = pd.date_range(pd.Timestamp(d) - timedelta(days=qm.WINDOW - 1), pd.Timestamp(d))
    w = g.drop_duplicates("date").set_index("date").reindex(days)
    dow = np.array([x.weekday() for x in days])
    out = {}
    for key, col in (("co", "observed_cashout"), ("ci", "observed_cashin")):
        v = w[col].to_numpy(float)
        ok = np.isfinite(v) & (v > 0) & ~bad
        allmed = float(np.median(v[ok]))
        wmed = {k: (float(np.median(v[ok & (dow == k)])) if (ok & (dow == k)).any() else allmed) for k in range(7)}
        ratios = np.array([v[i] / wmed[dow[i]] for i in np.flatnonzero(ok)])
        r = np.maximum.accumulate(np.maximum(1.0 + qm.WIDEN * (np.quantile(ratios, levels) - np.median(ratios)), 0.0))
        base = np.array([wmed[(pd.Timestamp(d) + timedelta(days=h)).weekday()] for h in range(1, 8)])
        out[key] = base[:, None] * r[None, :]
    return out


def _score(acc, q, g, d):
    fut = g[(g["date"] > pd.Timestamp(d)) & (g["date"] <= pd.Timestamp(d) + timedelta(days=7))].reset_index(drop=True)
    for k, col, so in (("co", "observed_cashout", "cash_stockout"), ("ci", "observed_cashin", "efloat_stockout")):
        for h in range(min(len(fut), 7)):
            if fut.at[h, so]:
                continue
            y = float(fut.at[h, col])
            acc["abs"] += abs(q[k][h, 2] - y)
            acc["sum"] += y
            acc["n"] += 1
            acc["in"] += int(q[k][h, 0] <= y <= q[k][h, 4])


def main():
    t0 = time.time()
    seed(force=True)
    ledger.load()
    rng = np.random.default_rng(7)
    clean = {a: g.copy() for a, g in ledger.frames.items()}
    nights = [START + timedelta(days=k) for k in range(0, (END - START).days + 1, STEP)]
    det = defaultdict(lambda: dict(trials=0, detected=0, codes=defaultdict(int)))
    err = defaultdict(lambda: defaultdict(lambda: dict(abs=0.0, sum=0.0, n=0, **{"in": 0})))
    with SessionLocal() as db:
        ctx = Ctx(db)
        ctx.sim_date = date(2025, 12, 31)
        model = effective_model(ctx.rules["model_choice"])
        bundle = get_bundle(model)
        for d in nights:
            for aid in sorted(ledger.agents):
                tier = ledger.agents[aid]["location_type"]
                ledger.frames[aid] = clean[aid]
                qa = quality.assess(ctx, aid, d, model)
                det["clean"]["trials"] += 1
                det["clean"]["detected"] += int(qa["mode"] == "degraded")
                for i in qa["issues"]:
                    det["clean"]["codes"][i["code"]] += 1
                q_clean = _model_q(bundle, clean[aid], aid, d, tier)
                for kind in FAULTS:
                    g = _inject(clean[aid], d, kind, rng)
                    ledger.frames[aid] = g
                    if kind in SHIFTS:
                        adaptive._origins.clear()             # the drift check must see the shifted history
                    qa = quality.assess(ctx, aid, d, model)
                    det[kind]["trials"] += 1
                    det[kind]["detected"] += int(qa["mode"] == "degraded")
                    for i in qa["issues"]:
                        det[kind]["codes"][i["code"]] += 1
                    q_bad = _model_q(bundle, g, aid, d, tier)
                    if qa["action"] == "repaired_days":
                        q_guard = _model_q(bundle, qa["history"], aid, d, tier)
                    elif qa["action"] == "widened_ranges":
                        q_guard = {k: qm.widen(q_bad[k], qa["widen"]) for k in q_bad}
                    else:
                        q_guard = q_bad
                    if qa["mode"] == "degraded":
                        _score(err[kind]["baseline_first_design"], _baseline(g, d, aid, ledger.agents[aid], bundle["quantiles"]), g if kind in SHIFTS else clean[aid], d)
                    truth = g if kind in SHIFTS else clean[aid]                      # point faults do not change real demand
                    _score(err[kind]["model_on_faulty_data"], q_bad, truth, d)
                    _score(err[kind]["guarded"], q_guard, truth, d)
                    if kind not in SHIFTS:
                        _score(err[kind]["model_on_clean_data"], q_clean, truth, d)
                    if kind in SHIFTS:
                        adaptive._origins.clear()
                    ledger.frames[aid] = clean[aid]
            print(f"{d} done, {time.time() - t0:.0f}s", flush=True)

    def fin(a):
        return dict(wape=round(a["abs"] / a["sum"], 4) if a["sum"] else None, coverage80=round(a["in"] / a["n"], 3) if a["n"] else None, n=a["n"])

    out = dict(
        stamp="Synthetic data. Faults injected into the ledger the app reads; every 7th night from 1 Mar to 20 Dec 2025, 16 agents.",
        period=dict(start=START.isoformat(), end=END.isoformat(), step_days=STEP, nights=len(nights)),
        model=dict(choice=model, version=bundle.get("version")),
        detection={k: dict(trials=v["trials"], detected=v["detected"], rate=round(v["detected"] / v["trials"], 4), codes=dict(v["codes"]))
                   for k, v in det.items()},
        forecast_error={k: {m: fin(a) for m, a in v.items()} for k, v in err.items()},
        designed_to_catch=[f for f in FAULTS if f != "spike_2x"],
        notes=["guarded = the model on the history with failed days repaired (that weekday's clean median), or with widened ranges on drift. "
               "baseline_first_design = the fallback first planned (a same-weekday baseline): it roughly doubled the error, so it is not used.",
               "spike_2x is inside the range of real demand days (up to 3.5x the 28-day median in clean data) and is not meant to be caught.",
               "Level shifts are real changes of demand, so the next 7 days are shifted too; only the drift check can see them.",
               "Forecast error: next 7 days, P50 WAPE and P10-P90 hit rate against the recorded ledger, uncensored days."])
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for k, v in out["detection"].items():
        e = out["forecast_error"].get(k, {})
        line = " | ".join(f"{m} WAPE {x['wape']} cov {x['coverage80']}" for m, x in e.items())
        print(f"{k:16s} detected {v['detected']:4d}/{v['trials']:4d} ({100 * v['rate']:5.1f}%) {dict(v['codes'])}  {line}")
    print(f"written {OUT.name}, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
