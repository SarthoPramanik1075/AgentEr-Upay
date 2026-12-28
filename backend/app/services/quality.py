"""Data-quality guard (module M5), service side: runs the checks for one agent and night and decides the forecast mode."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from ..ml import quality as qm
from . import adaptive
from .context import Ctx, ledger

LABELS = {
    "missing_days": "days missing from the ledger",
    "impossible": "an impossible value (negative, or far above capacity)",
    "spike": "a day far outside the usual range",
    "zero_flow": "a flow recorded as exactly zero",
    "frozen": "the same value repeated day after day",
    "drift": "the model has been missing actual demand",
}


def drift(model: str, agent_id: str, d: date) -> dict | None:
    """Coverage of the model's one-day-ahead P10-P90 band over the last 28 recorded, uncensored days (both flows pooled)."""
    g = ledger.frames[agent_id]
    flags = g[g["date"] <= pd.Timestamp(d)].set_index("date")[["cash_stockout", "efloat_stockout"]]
    y, lo, hi = [], [], []
    for od, f7, qco, qci in adaptive._origin_rows(model, agent_id, d):
        t = od + timedelta(days=1)
        if (pd.Timestamp(d) - t).days >= qm.WINDOW or t not in flags.index:
            continue
        r1 = f7.iloc[0]
        for q, yv, so in ((qco[0], r1["y_co"], flags.at[t, "cash_stockout"]), (qci[0], r1["y_ci"], flags.at[t, "efloat_stockout"])):
            if so or not np.isfinite(yv):
                continue
            y.append(float(yv))
            lo.append(float(q[0]))
            hi.append(float(q[4]))
    return qm.drift_issue(y, lo, hi)


def assess(ctx: Ctx, agent_id: str, d: date, model: str) -> dict:
    """{mode: 'normal' | 'degraded', action, issues, history (repaired ledger or None), widen (factor or None), signature}."""
    agent = ctx.agent(agent_id)
    frame = ledger.frames[agent_id]
    issues, bad = qm.check_history(frame[frame["date"] <= pd.Timestamp(d)], d, agent["capacity_cash"], agent["capacity_efloat"])
    if not issues:                 # drift is only meaningful when the inputs themselves are sound
        dr = drift(model, agent_id, d)
        if dr:
            issues.append(dr)
    for i in issues:
        i["label"] = LABELS[i["code"]]
    degraded = any(i["severity"] == "degraded" for i in issues)
    point = [i for i in issues if i["code"] != "drift"]
    action = "repaired_days" if point else ("widened_ranges" if degraded else None)
    history = qm.repair_history(frame, d, bad) if point else None
    sig = "ok" if not issues else "|".join(f"{i['code']}:{i.get('flow')}:{','.join(i['dates'])}" for i in issues)
    return dict(mode="degraded" if degraded else "normal", action=action, issues=issues, history=history,
                widen=qm.WIDEN if action == "widened_ranges" else None, signature=sig)


def public(qa: dict) -> dict:
    """The part of the assessment that goes into the forecast payload."""
    notes = {"repaired_days": "Low confidence: some recorded days failed a data check. The model used estimates for those days "
                              "(the same weekday's usual value) instead of the recorded values. Fix or confirm the data.",
             "widened_ranges": "Low confidence: the model has been missing actual demand lately, so its ranges are widened."}
    return dict(mode=qa["mode"], action=qa["action"], issues=qa["issues"], window_days=qm.WINDOW, note=notes.get(qa["action"]))
