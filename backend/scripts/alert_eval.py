"""Offline evidence for alert quality: precision, recall and lead time (writes app/data/alert_eval.json).

For every agent and every night from START to END the app's own forecast is computed (same rules, calibration, cash input and
status bands as production). An ALERT for a balance is its status being HIGH (or HIGH or WATCH) that night. Each stock-out day
recorded in the ledger is an EVENT. The ledger was produced without our advice, so this measures how well the alerts would
have warned of what actually happened (the app recommends; it does not change the replayed ledger).

  recall       share of stock-out days preceded by an alert on at least one of the previous 1..L nights
  lead time    for a caught stock-out, the earliest of those nights (days of warning)
  precision    share of alert-nights followed by a stock-out of that balance within the forecast window (W) / within 7 days
  alert rate   alerts per agent-night

The same metrics are reported for two simple triggers, scored as if they were alerts: the agent habit (closing balance below
30% of capacity) and one fixed BDT threshold for every agent (the three-arm comparison's default).

Run from backend/:  python -m scripts.alert_eval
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
from statistics import median

warnings.filterwarnings("ignore")
_tmp = tempfile.mkdtemp(prefix="upay_alert_eval_")
os.environ["UPAY_VAR_DIR"] = _tmp
os.environ["UPAY_DB_URL"] = f"sqlite:///{Path(_tmp, 'eval.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal  # noqa: E402
from app.seeding import seed  # noqa: E402
from app.services import forecasts  # noqa: E402
from app.services.context import Ctx, ledger  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "app" / "data"
OUT = DATA / "alert_eval.json"
START, END = date(2025, 9, 1), date(2025, 12, 24)
LOOKBACK = 7                     # an alert up to 7 nights before a stock-out counts as a warning
KINDS = ("cash", "efloat")


def _score(alerts: dict, events: dict, windows: dict, agents: list[str], groups: dict[str, dict], nights: list[date]) -> dict:
    """alerts/events: {(agent, kind): set(dates)}; windows: {(agent, date): W}; groups: {grouping: {agent: group}}.
    Returns overall metrics and the same metrics per group of every grouping (agent type, volume tercile)."""
    def block(sel_agents):
        caught = leads = 0
        lead_list: list[int] = []
        n_events = n_alerts = tp_w = tp_7 = n_ep = tp_ep = 0
        for a in sel_agents:
            for k in KINDS:
                ev, al = events.get((a, k), set()), alerts.get((a, k), set())
                for t in ev:
                    if t < START + timedelta(days=1) or t > END + timedelta(days=1):
                        continue
                    n_events += 1
                    warned = [j for j in range(1, LOOKBACK + 1) if (t - timedelta(days=j)) in al]
                    if warned:
                        caught += 1
                        lead_list.append(max(warned))
                for d in al:
                    if (d - timedelta(days=1)) not in al:          # first night of a run: what a status-change alert would announce
                        n_ep += 1
                        tp_ep += any((d + timedelta(days=j)) in ev for j in range(1, 8))
                    n_alerts += 1
                    W = windows.get((a, d), 1)
                    tp_w += any((d + timedelta(days=j)) in ev for j in range(1, W + 1))
                    tp_7 += any((d + timedelta(days=j)) in ev for j in range(1, 8))
        leads = lead_list
        agent_nights = len(sel_agents) * len(nights) * len(KINDS)
        return dict(events=n_events, caught=caught, recall=round(caught / n_events, 3) if n_events else None,
                    median_lead_days=median(leads) if leads else None, mean_lead_days=round(sum(leads) / len(leads), 2) if leads else None,
                    alerts=n_alerts, precision_window=round(tp_w / n_alerts, 3) if n_alerts else None,
                    precision_7d=round(tp_7 / n_alerts, 3) if n_alerts else None,
                    alert_rate=round(n_alerts / agent_nights, 4), episodes=n_ep,
                    episode_precision_7d=round(tp_ep / n_ep, 3) if n_ep else None,
                    episodes_per_agent_week=round(7 * n_ep / (len(sel_agents) * len(nights)), 3))
    out = dict(overall=block(agents))
    for name, mapping in groups.items():
        out[name] = {g: dict(agents=sum(1 for a in agents if mapping[a] == g), **block([a for a in agents if mapping[a] == g]))
                     for g in sorted(set(mapping.values()))}
    return out


def main():
    t0 = time.time()
    seed(force=True)
    ledger.load()
    agents = sorted(ledger.agents)
    tiers = {a: ledger.agents[a]["location_type"] for a in agents}
    # volume terciles from Jan-Aug only (before the evaluated period), so the grouping uses no information from it
    vol = {a: float(ledger.frames[a].loc[ledger.frames[a]["date"] < "2025-09-01", ["observed_cashout", "observed_cashin"]].sum(axis=1).mean())
           for a in agents}
    ranked = sorted(agents, key=lambda a: vol[a])
    volume = {a: ("1_low", "2_mid", "3_high")[min(2, 3 * i // len(agents))] for i, a in enumerate(ranked)}
    groups = dict(by_tier=tiers, by_volume=volume)
    arms = json.loads((DATA / "three_arm.json").read_text(encoding="utf-8"))
    thr = next(a for a in arms["arms"] if a["key"] == "threshold")
    fix = dict(cash=thr["cash_threshold"], efloat=thr["efloat_threshold"])

    events: dict = defaultdict(set)
    for a in agents:
        g = ledger.frames[a]
        for r in g.itertuples():
            d = r.date.date()
            if r.cash_stockout == 1:
                events[(a, "cash")].add(d)
            if r.efloat_stockout == 1:
                events[(a, "efloat")].add(d)

    sys_high, sys_watch, habit, fixed = defaultdict(set), defaultdict(set), defaultdict(set), defaultdict(set)
    windows: dict = {}
    nights = []
    with SessionLocal() as db:
        ctx = Ctx(db)
        ctx.sim_date = END + timedelta(days=7)          # evaluate past nights; the replayed ledger is not changed
        d = START
        while d <= END:
            nights.append(d)
            for a in agents:
                p = forecasts.get_forecast(ctx, a, d)
                agent = ctx.agent(a)
                row = ledger.row(a, d)
                windows[(a, d)] = int(p["cash"]["window_days"])
                for k in KINDS:
                    st = p[k]["status"]
                    if st == "HIGH":
                        sys_high[(a, k)].add(d)
                    if st in ("HIGH", "WATCH"):
                        sys_watch[(a, k)].add(d)
                    bal = float(row["closing_cash"] if k == "cash" else row["closing_efloat"])
                    cap = float(agent["capacity_cash"] if k == "cash" else agent["capacity_efloat"])
                    if bal < 0.30 * cap:
                        habit[(a, k)].add(d)
                    if bal < fix[k]:
                        fixed[(a, k)].add(d)
            d += timedelta(days=1)
            if d.day == 1:
                print(f"  through {d - timedelta(days=1)}  {time.time() - t0:.0f}s")

    rules = {k: ctx.rules[k] for k in ("high_threshold", "watch_threshold") if k in ctx.rules}
    out = dict(
        stamp="Synthetic data. Stock-out days are those recorded in the ledger (produced without the app's advice); alerts come from the app's own forecast each night.",
        period=dict(start=START.isoformat(), end=END.isoformat(), nights=len(nights)), lookback_days=LOOKBACK, thresholds=rules,
        volume_terciles={a: dict(tercile=volume[a], mean_daily_flow=round(vol[a])) for a in agents},
        triggers=dict(
            system_high=_score(sys_high, events, windows, agents, groups, nights),
            system_high_or_watch=_score(sys_watch, events, windows, agents, groups, nights),
            habit_below_30pct=_score(habit, events, windows, agents, groups, nights),
            fixed_threshold=dict(cash_threshold=fix["cash"], efloat_threshold=fix["efloat"], **_score(fixed, events, windows, agents, groups, nights)),
        ),
        definitions=dict(recall=f"stock-out days with an alert on at least one of the previous 1..{LOOKBACK} nights",
                         lead_time="for a caught stock-out, the earliest warning night (days before)",
                         precision_window="alert-nights followed by a stock-out of that balance within the forecast's coverage window",
                         precision_7d="alert-nights followed by a stock-out of that balance within 7 days",
                         alert_rate="alerts per agent-night per balance",
                         episode="the first night of a run of consecutive alert-nights (what a status-change alert announces)",
                         episode_precision_7d="episodes followed by a stock-out of that balance within 7 days"),
    )
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for k, v in out["triggers"].items():
        o = v["overall"]
        print(f"{k:22s} recall {o['recall']}  lead {o['median_lead_days']}  precision(W) {o['precision_window']}  precision(7d) {o['precision_7d']}  rate {o['alert_rate']}  episodes {o['episodes']} ep-precision {o['episode_precision_7d']} per agent-week {o['episodes_per_agent_week']}  events {o['events']} alerts {o['alerts']}")
    print("written", OUT, f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
