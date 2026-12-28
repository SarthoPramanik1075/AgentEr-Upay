"""Offline evidence files (built by ml_train / scripts, synthetic data) and the fairness view assembled from them."""
from __future__ import annotations

import json
from functools import lru_cache

from .. import settings
from ..errors import ApiError

_HOW = {
    "model_evidence.json": "python -m ml_train.run main unseen paths assemble",
    "three_arm.json": "python -m ml_train.run three_arm",
    "alert_eval.json": "python -m scripts.alert_eval",
    "lost_demand.json": "python -m ml_train.run lost_demand",
    "quality_eval.json": "python -m scripts.quality_eval",
    "eid_scenarios.json": "python -m ml_train.run eid_scenarios",
}


@lru_cache(maxsize=8)
def _read(name: str) -> dict:
    path = settings.BACKEND / "app" / "data" / name
    if not path.exists():
        raise ApiError(404, "not_found", f"Run `{_HOW.get(name, name)}` (from backend/) to generate {name}")
    return json.loads(path.read_text(encoding="utf-8"))


def alert_evidence() -> dict:
    return _read("alert_eval.json")


def policy_arms() -> dict:
    return _read("three_arm.json")


def lost_demand() -> dict:
    return _read("lost_demand.json")


def quality() -> dict:
    return _read("quality_eval.json")


def eid_scenarios() -> dict:
    return _read("eid_scenarios.json")


def _pct_change(new: float, old: float) -> float | None:
    return round(100 * (new - old) / old, 1) if old else None


def fairness() -> dict:
    """Error, calibration, alert quality and stock-out reduction per agent type, and alert quality per volume tercile.
    Small groups (one or two agents) are flagged so differences are not over-read."""
    ev, arms, al = _read("model_evidence.json"), _read("three_arm.json"), _read("alert_eval.json")
    arm = {a["key"]: a for a in arms["arms"]}
    sys_alerts = al["triggers"]["system_high"]
    rows = []
    for tier, a in sorted(sys_alerts["by_tier"].items()):
        ch, sup = ev["by_type"]["lightgbm_ours_cqr"].get(tier), ev["by_type"]["supplied_bundle"].get(tier)
        h, y = arm["habit"]["by_tier"].get(tier), arm["hybrid"]["by_tier"].get(tier)
        rows.append(dict(
            tier=tier, agents=a["agents"], small_group=a["agents"] <= 2,
            wape_co=round(ch["co"]["wape"], 4) if ch else None, wape_ci=round(ch["ci"]["wape"], 4) if ch else None,
            wape_co_supplied=round(sup["co"]["wape"], 4) if sup else None,
            coverage80_co=round(ch["co"]["coverage80"], 4) if ch else None, coverage80_ci=round(ch["ci"]["coverage80"], 4) if ch else None,
            alert_recall=a["recall"], alert_precision_7d=a["precision_7d"], alert_rate=a["alert_rate"], stockout_events=a["events"],
            stockout_days_habit=h["stockout_days"] if h else None, stockout_days_hybrid=y["stockout_days"] if y else None,
            stockout_change_pct=_pct_change(y["stockout_days"], h["stockout_days"]) if h and y else None,
        ))
    volume = [dict(tercile=g, agents=v["agents"], alert_recall=v["recall"], alert_precision_7d=v["precision_7d"], alert_rate=v["alert_rate"],
                   stockout_events=v["events"]) for g, v in sorted(sys_alerts["by_volume"].items())]
    return dict(
        stamp="Synthetic data. Forecast error and calibration on the untouched test period (1 Sep to 31 Dec); alert quality and "
              "stock-outs from replays of 1 Sep to 24 Dec. Groups with one or two agents are flagged: read differences there with care.",
        by_tier=rows, by_volume=volume,
        overall=dict(alert_recall=sys_alerts["overall"]["recall"], alert_precision_7d=sys_alerts["overall"]["precision_7d"],
                     alert_rate=sys_alerts["overall"]["alert_rate"]),
        target_coverage80=0.80,
    )
