"""Demo data faults (module M5 demo): inject one bad ledger day for an agent to show the data-quality guard working.

Only the in-memory ledger of the running app changes; the database is never touched. Reloading the ledger (a re-seed or an
API restart) clears every fault, and so does DELETE. The fault lands FAULT_LAG days before the simulation date, inside the
28 days the model reads, never on the origin day itself.
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd

from ..errors import ApiError
from . import adaptive, forecasts
from .context import Ctx, ledger, now_iso

FAULT_LAG = 3
KINDS = {
    "spike_10x": "cash-out recorded 10x too high",
    "missing_day": "the day is missing from the ledger",
    "negative_flow": "cash-out recorded as a negative number",
    "zero_flow": "cash-in recorded as 0",
    "stuck_feed": "cash-out stuck on the same value for 3 days",
}


def _drop_caches() -> None:
    """Forecast results are keyed by the guard's findings, but explanations and past-origin forecasts read the ledger directly."""
    forecasts._expl_cache.clear()
    adaptive._origins.clear()
    adaptive._risks.clear()


def listing() -> list[dict]:
    return [dict(agent_id=a, **{k: v for k, v in f.items() if k != "original"}) for a, f in sorted(ledger.faults.items())]


def inject(ctx: Ctx, agent_id: str, kind: str) -> dict:
    agent_id = agent_id.upper()
    if agent_id not in ledger.agents:
        raise ApiError(422, "validation_error", "Unknown agent")
    if kind not in KINDS:
        raise ApiError(422, "validation_error", "Unknown fault kind")
    if agent_id in ledger.faults:
        clear(agent_id)
    day = pd.Timestamp(ctx.sim_date - timedelta(days=FAULT_LAG))
    original = ledger.frames[agent_id]
    g = original.copy()
    hit = g.index[g["date"] == day]
    if len(hit) == 0:
        raise ApiError(422, "validation_error", "No ledger day to change at this simulation date")
    i = hit[0]
    if kind == "missing_day":
        g = g.drop(index=i).reset_index(drop=True)
    elif kind == "spike_10x":
        g.loc[i, "observed_cashout"] *= 10
    elif kind == "negative_flow":
        g.loc[i, "observed_cashout"] = -g.loc[i, "observed_cashout"]
    elif kind == "zero_flow":
        g.loc[i, "observed_cashin"] = 0.0
    elif kind == "stuck_feed":
        g.loc[i:i + 2, "observed_cashout"] = g.loc[i, "observed_cashout"]
    ledger.frames[agent_id] = g
    ledger.faults[agent_id] = dict(kind=kind, label=KINDS[kind], date=day.date().isoformat(), created_at=now_iso(), original=original)
    _drop_caches()
    return next(f for f in listing() if f["agent_id"] == agent_id)


def clear(agent_id: str) -> bool:
    f = ledger.faults.pop(agent_id.upper(), None)
    if f is None:
        return False
    ledger.frames[agent_id.upper()] = f["original"]
    _drop_caches()
    return True
