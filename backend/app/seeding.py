"""DATA PREPARATION ONLY (no model inference here): CSV -> SQLite.

Column policy:
  safe ledger columns        -> `daily`
  reported_cash/report_missing -> `reports` (reconciled with the rules in rules/business_rules.py)
  true_* / unserved_*          -> `ground_truth` (isolated, read only by the admin Demo-reveal service)
  base_cashout/base_cashin/noise_std (generator internals) -> NEVER loaded
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from sqlalchemy import text

from . import settings
from .auth import hash_password
from .db import SessionLocal, engine
from .ledger_source import get_source, report_rows, validate
from .migrate import reset_db
from .models import ConfigRow, User
from .rules.business_rules import DEFAULT_RULES

DEMO_PASSWORDS = {"admin": "admin123"}   # agents: password = "agent" + lowercase id, e.g. agenta01


def agent_password(agent_id: str) -> str:
    return f"agent{agent_id.lower()}"


def demo_password(username: str) -> str:
    """The published demo password for a seeded user (refused at login when demo mode is off)."""
    return DEMO_PASSWORDS.get(username) or agent_password(username)


def admin_password() -> str:
    """UPAY_ADMIN_PASSWORD when set (needed outside demo mode), otherwise the demo password."""
    return os.getenv("UPAY_ADMIN_PASSWORD") or DEMO_PASSWORDS["admin"]


def is_seeded() -> bool:
    with engine.connect() as c:
        try:
            return (c.execute(text("select count(*) from daily")).scalar() or 0) > 0
        except Exception:
            return False


def seed(force: bool = False, csv_path=None) -> dict:
    if not force and is_seeded():
        return {"seeded": False}
    reset_db(engine)                     # schema comes from the migrations, so a seeded database is at head
    source = get_source(csv_path=csv_path)
    batch = validate(source.snapshot())
    agents, df = batch.agents, batch.daily
    agents.to_sql("agents", engine, if_exists="append", index=False)
    df.to_sql("daily", engine, if_exists="append", index=False)
    if batch.ground_truth is not None:
        batch.ground_truth.to_sql("ground_truth", engine, if_exists="append", index=False)
    report_rows(batch, DEFAULT_RULES["recon_tolerance"]).to_sql("reports", engine, if_exists="append", index=False)

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with SessionLocal() as db:
        db.add(ConfigRow(key="sim_date", value=json.dumps(settings.SIM_DEFAULT_DATE)))
        for k, v in DEFAULT_RULES.items():
            db.add(ConfigRow(key=k, value=json.dumps(v)))
        db.add(User(username="admin", password_hash=hash_password(admin_password()), role="admin",
                    agent_id=None, display_name="Distribution Office"))
        for aid in sorted(agents["agent_id"]):
            db.add(User(username=aid.lower(), password_hash=hash_password(agent_password(aid)), role="agent",
                        agent_id=aid, display_name=f"Agent {aid}"))
        db.commit()
        from .models import AuditLog
        db.add(AuditLog(ts=now, actor="system", action="seed", entity="database", entity_id=None,
                        detail=json.dumps({"rows": int(len(df)), "agents": int(len(agents))})))
        db.commit()
    return {"seeded": True, "rows": int(len(df)), "agents": int(len(agents))}
