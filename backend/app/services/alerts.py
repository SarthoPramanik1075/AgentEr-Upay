"""Alert generation (runs inside the nightly pipeline) and helpers. Wording is neutral: gaps are prompts to verify."""
from __future__ import annotations

import json
from datetime import date, timedelta

from sqlalchemy import select

from .. import settings
from ..models import Alert
from ..rules.business_rules import STATUS_RANK
from .context import Ctx, ledger, now_iso
from .forecasts import get_forecast


def add_alert(ctx: Ctx, agent_id: str, d: date, type_: str, severity: str, message: str, params: dict) -> bool:
    exists = ctx.db.scalar(select(Alert.id).where(Alert.agent_id == agent_id, Alert.date == d.isoformat(), Alert.type == type_))
    if exists:
        return False
    ctx.db.add(Alert(agent_id=agent_id, date=d.isoformat(), type=type_, severity=severity, message=message,
                     params=json.dumps(params), status="open", created_at=now_iso()))
    ctx.db.flush()                                             # autoflush is off: later checks must see this row
    return True


SEVERITY_RANK = {"high": 0, "watch": 1, "info": 2}
COOLDOWN_TYPES = ("risk_high", "risk_watch")


def _in_cooldown(ctx: Ctx, agent_id: str, d: date, type_: str, days: int) -> bool:
    """True when the same risk alert was already raised for this agent in the previous `days` days."""
    if days <= 0:
        return False
    lo = (d - timedelta(days=days)).isoformat()
    return ctx.db.scalar(select(Alert.id).where(Alert.agent_id == agent_id, Alert.type == type_,
                                                Alert.date >= lo, Alert.date < d.isoformat()).limit(1)) is not None


def alerts_for_payload(ctx: Ctx, p: dict, prev_status: str | None) -> int:
    aid, d = p["agent"]["agent_id"], date.fromisoformat(p["as_of"])
    cand: list[tuple[str, str, str, dict]] = []
    c, e, W = p["cash"]["risk_pct"], p["efloat"]["risk_pct"], p["cash"]["window_days"]
    params = dict(cash_pct=c, efloat_pct=e, window_days=W)
    prev_rank = STATUS_RANK.get(prev_status or "", -1)
    if p["status"] == "HIGH" and prev_rank < STATUS_RANK["HIGH"]:
        cand.append(("risk_high", "high",
                     f"{aid}: HIGH run-out risk before the next possible top-up (cash {c:.0f}%, e-float {e:.0f}%, {W}-day window).", params))
    elif p["status"] == "WATCH" and prev_rank < STATUS_RANK["WATCH"]:
        cand.append(("risk_watch", "watch",
                     f"{aid}: WATCH - run-out risk is rising (cash {c:.0f}%, e-float {e:.0f}%, {W}-day window).", params))
    rec = p["reconciliation"]
    if rec["status"] == "missing":
        cand.append(("report_missing", "info",
                     f"{aid}: no cash report for {d.isoformat()}. Estimated from the ledger, not confirmed today.", {}))
    elif rec["status"] == "pending":
        cand.append(("report_requested", "info", f"{aid}: daily cash report requested for {d.isoformat()}.", {}))
    elif rec["status"] == "needs_verification":
        gp = round(100 * rec["gap_pct"], 1) if rec["gap_pct"] is not None else None
        cand.append(("report_gap", "watch",
                     f"{aid}: reported cash differs from the ledger-implied cash"
                     + (f" by {gp:+.1f}%" if gp is not None else "") + ". Marked for verification; ledger value used.",
                     dict(gap_pct=gp)))
    qa = p.get("quality") or {}
    if qa.get("mode") == "degraded":
        what = "; ".join(sorted({i["label"] for i in qa["issues"]}))
        cand.append(("data_quality", "watch",
                     f"{aid}: low-confidence forecast, data issue found ({what}). A same-weekday baseline is used until the data is fixed.",
                     dict(codes=sorted({i["code"] for i in qa["issues"]}))))
    if p["capital"]["insufficient"]:
        cand.append(("capital", "watch",
                     f"{aid}: total float may be too small for the coming window; extra capital of about BDT {p['capital']['needed']:,.0f} suggested.",
                     dict(needed=p["capital"]["needed"])))
    if not cand:
        return 0

    cooldown = int(ctx.rules.get("alert_cooldown_days", 0))
    cap = int(ctx.rules.get("alert_max_per_agent_day", 99))
    today = set(ctx.db.scalars(select(Alert.type).where(Alert.agent_id == aid, Alert.date == d.isoformat())))
    cand = [x for x in cand if x[0] not in today
            and not (x[0] in COOLDOWN_TYPES and _in_cooldown(ctx, aid, d, x[0], cooldown))]
    cand.sort(key=lambda x: SEVERITY_RANK.get(x[1], 9))       # stable: keeps the order above within a severity
    n = 0
    for type_, sev, msg, prm in cand[:max(0, cap - len(today))]:
        n += add_alert(ctx, aid, d, type_, sev, msg, prm)
    return n


def raise_alerts(ctx: Ctx, d: date) -> int:
    """Evaluate all agents at date d (compares with d-1 for risk-status transitions)."""
    created = 0
    prev_d = d - timedelta(days=1)
    for aid in sorted(ledger.agents):
        p = get_forecast(ctx, aid, d)
        prev = None
        if prev_d >= date.fromisoformat(settings.SIM_MIN_DATE):
            prev = get_forecast(ctx, aid, prev_d)["status"]
        created += alerts_for_payload(ctx, p, prev)
    ctx.db.flush()
    return created


def alert_dict(a: Alert) -> dict:
    return dict(id=a.id, agent_id=a.agent_id, date=a.date, type=a.type, severity=a.severity, message=a.message,
                params=json.loads(a.params or "{}"), status=a.status, created_at=a.created_at, acked_by=a.acked_by, acked_at=a.acked_at)
