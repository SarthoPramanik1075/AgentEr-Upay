"""Alert cooldown and daily cap: flapping risk does not re-alert, the most severe alerts win the cap, and both are admin settings."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.models import Alert
from app.rules import business_rules as br
from app.services.alerts import alerts_for_payload
from app.services.context import Ctx

D0 = date(2025, 9, 10)


def payload(d, status="HIGH", report="ok", capital=False):
    return dict(agent=dict(agent_id="A05"), as_of=d.isoformat(), status=status,
                cash=dict(risk_pct=40.0, window_days=3), efloat=dict(risk_pct=10.0),
                reconciliation=dict(status=report, gap_pct=None),
                capital=dict(insufficient=capital, needed=50_000.0))


def _types(db, d):
    return sorted(db.scalars(select(Alert.type).where(Alert.agent_id == "A05", Alert.date == d.isoformat())))


def test_cooldown_stops_a_flapping_agent_from_re_alerting(client):
    from app.db import SessionLocal
    with SessionLocal() as db:
        ctx = Ctx(db)
        ctx.rules["alert_cooldown_days"] = 2
        assert alerts_for_payload(ctx, payload(D0), "WATCH") == 1                       # WATCH -> HIGH
        for k, expected in ((1, 0), (2, 0), (3, 1)):                                   # HIGH flaps back each night
            assert alerts_for_payload(ctx, payload(D0 + timedelta(days=k)), "WATCH") == expected, k
        db.rollback()

        ctx.rules["alert_cooldown_days"] = 0                                           # 0 switches the cooldown off
        assert alerts_for_payload(ctx, payload(D0), "WATCH") == 1
        assert alerts_for_payload(ctx, payload(D0 + timedelta(days=1)), "WATCH") == 1
        db.rollback()


def test_cooldown_never_hides_report_or_capital_alerts(client):
    from app.db import SessionLocal
    with SessionLocal() as db:
        ctx = Ctx(db)
        ctx.rules["alert_cooldown_days"] = 5
        for k in range(3):
            d = D0 + timedelta(days=k)
            alerts_for_payload(ctx, payload(d, status="LOW", report="missing"), "LOW")
            assert _types(db, d) == ["report_missing"]
        db.rollback()


def test_daily_cap_keeps_the_most_severe_alerts(client):
    from app.db import SessionLocal
    with SessionLocal() as db:
        ctx = Ctx(db)
        ctx.rules["alert_max_per_agent_day"] = 2
        n = alerts_for_payload(ctx, payload(D0, report="missing", capital=True), "LOW")
        assert n == 2 and _types(db, D0) == ["capital", "risk_high"]                  # info alert dropped first
        assert alerts_for_payload(ctx, payload(D0, report="missing", capital=True), "LOW") == 0   # cap already full

        ctx.rules["alert_max_per_agent_day"] = 1
        d1 = D0 + timedelta(days=1)
        db.add(Alert(agent_id="A05", date=d1.isoformat(), type="event_detected", severity="watch",
                     message="x", params="{}", status="open", created_at="t"))
        db.flush()
        assert alerts_for_payload(ctx, payload(d1, report="missing"), "LOW") == 0      # alerts from other sources count
        db.rollback()


def test_alert_rules_are_validated_whole_numbers():
    cur = dict(br.DEFAULT_RULES)
    out = br.validate_rules({"alert_cooldown_days": 3.0, "alert_max_per_agent_day": 5}, cur)
    assert out["alert_cooldown_days"] == 3 and isinstance(out["alert_cooldown_days"], int)
    for bad in ({"alert_cooldown_days": 1.5}, {"alert_cooldown_days": -1}, {"alert_cooldown_days": 15},
                {"alert_max_per_agent_day": 0}, {"alert_max_per_agent_day": 11}):
        with pytest.raises(ValueError):
            br.validate_rules(bad, cur)


def test_admin_can_change_alert_rules_but_agents_cannot(client, admin, agent_a01):
    r = client.put("/admin/config", json={"alert_cooldown_days": 4, "alert_max_per_agent_day": 2}, headers=admin)
    assert r.status_code == 200, r.text
    rules = client.get("/admin/config", headers=admin).json()["rules"]
    assert rules["alert_cooldown_days"] == 4 and rules["alert_max_per_agent_day"] == 2
    assert client.put("/admin/config", json={"alert_cooldown_days": 2.5}, headers=admin).status_code == 422
    assert client.put("/admin/config", json={"alert_cooldown_days": 1}, headers=agent_a01).status_code in (401, 403)
