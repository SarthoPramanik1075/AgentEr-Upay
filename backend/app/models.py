"""SQLite schema. Dates are stored as ISO text (YYYY-MM-DD).

`daily` holds ONLY the safe ledger columns. Ground-truth demand lives in the isolated `ground_truth`
table which is read by exactly one service (services/reveal.py). Generator internals are never loaded.
"""
from sqlalchemy import Boolean, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Agent(Base):
    __tablename__ = "agents"
    agent_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    division: Mapped[str] = mapped_column(String(32), nullable=False)
    location_type: Mapped[str] = mapped_column(String(32), nullable=False)
    urban: Mapped[int] = mapped_column(Integer, nullable=False)
    garment: Mapped[int] = mapped_column(Integer, nullable=False)
    remittance: Mapped[int] = mapped_column(Integer, nullable=False)
    agri: Mapped[int] = mapped_column(Integer, nullable=False)
    university: Mapped[int] = mapped_column(Integer, nullable=False)
    capacity_cash: Mapped[float] = mapped_column(Float, nullable=False)
    capacity_efloat: Mapped[float] = mapped_column(Float, nullable=False)


class Daily(Base):
    __tablename__ = "daily"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False)
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    observed_cashout: Mapped[float] = mapped_column(Float, nullable=False)
    observed_cashin: Mapped[float] = mapped_column(Float, nullable=False)
    opening_cash: Mapped[float] = mapped_column(Float, nullable=False)
    closing_cash: Mapped[float] = mapped_column(Float, nullable=False)
    opening_efloat: Mapped[float] = mapped_column(Float, nullable=False)
    closing_efloat: Mapped[float] = mapped_column(Float, nullable=False)
    cash_topup: Mapped[float] = mapped_column(Float, nullable=False)
    efloat_topup: Mapped[float] = mapped_column(Float, nullable=False)
    cash_stockout: Mapped[int] = mapped_column(Integer, nullable=False)
    efloat_stockout: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint("agent_id", "date"), Index("ix_daily_agent_date", "agent_id", "date"))


class GroundTruth(Base):
    """SYNTHETIC GROUND TRUTH. Never exposed outside the admin 'Demo reveal' endpoint."""
    __tablename__ = "ground_truth"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False)
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    true_cashout_demand: Mapped[float] = mapped_column(Float, nullable=False)
    true_cashin_demand: Mapped[float] = mapped_column(Float, nullable=False)
    unserved_cashout: Mapped[float] = mapped_column(Float, nullable=False)
    unserved_cashin: Mapped[float] = mapped_column(Float, nullable=False)
    __table_args__ = (UniqueConstraint("agent_id", "date"),)


class Report(Base):
    """Daily physical-cash self-report vs the ledger-implied cash."""
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False)
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    reported_cash: Mapped[float | None] = mapped_column(Float, nullable=True)       # null = no report
    ledger_cash: Mapped[float] = mapped_column(Float, nullable=False)
    gap: Mapped[float | None] = mapped_column(Float, nullable=True)
    gap_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)        # confirmed | needs_verification | missing
    source: Mapped[str] = mapped_column(String(12), nullable=False)        # replay | agent
    submitted_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    __table_args__ = (UniqueConstraint("agent_id", "date"),)


class Event(Base):
    """Human override: area event with a demand multiplier. NOT learned by the model."""
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(12), nullable=False)         # all | division | agent
    target: Mapped[str | None] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)          # fair | road_closure | flood | other
    flow: Mapped[str] = mapped_column(String(8), nullable=False, default="both")   # both | cashout | cashin
    multiplier: Mapped[float] = mapped_column(Float, nullable=False)
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)
    end_date: Mapped[str] = mapped_column(String(10), nullable=False)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False)
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    type: Mapped[str] = mapped_column(String(24), nullable=False)          # risk_high | risk_watch | report_missing | report_gap | capital
    severity: Mapped[str] = mapped_column(String(8), nullable=False)       # high | watch | info
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    params: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="open")   # open | acked
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    acked_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    acked_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    __table_args__ = (UniqueConstraint("agent_id", "date", "type"),)


class Order(Base):
    """A planned top-up. `cash` = convert e-float to cash; `efloat` = buy e-float with cash."""
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False)
    plan_date: Mapped[str] = mapped_column(String(10), nullable=False)     # sim date the order was raised on
    due_date: Mapped[str] = mapped_column(String(10), nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)           # cash | efloat
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    order_type: Mapped[str] = mapped_column(String(10), nullable=False)    # planned | emergency
    status: Mapped[str] = mapped_column(String(12), nullable=False)        # proposed | acknowledged | scheduled | done | cancelled
    scheduled_for: Mapped[str | None] = mapped_column(String(10), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)


class ConfigRow(Base):
    __tablename__ = "config"
    key: Mapped[str] = mapped_column(String(48), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)               # JSON


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    entity: Mapped[str] = mapped_column(String(24), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class User(Base):
    """Mock users only: 1 admin + 16 agents. No PII."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    role: Mapped[str] = mapped_column(String(8), nullable=False)           # admin | agent
    agent_id: Mapped[str | None] = mapped_column(String(8), nullable=True)
    display_name: Mapped[str] = mapped_column(String(40), nullable=False)


class AdaptiveChange(Base):
    """A proposed (or auto-applied) per-agent adaptation of coverage / buffer / alert thresholds, with the evidence that justifies it."""
    __tablename__ = "adaptive_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(8), nullable=False)
    created_date: Mapped[str] = mapped_column(String(10), nullable=False)  # sim date the evidence was cut at
    params: Mapped[str] = mapped_column(Text, nullable=False)              # JSON {param: {from, to, prev, new}}
    reasons: Mapped[str] = mapped_column(Text, nullable=False)             # JSON [{code, params, text}]
    profile: Mapped[str] = mapped_column(Text, nullable=False)             # JSON snapshot of the behaviour profile
    status: Mapped[str] = mapped_column(String(12), nullable=False)        # proposed | applied | dismissed | reverted | superseded
    mode: Mapped[str] = mapped_column(String(8), nullable=False)           # suggest | auto
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    __table_args__ = (Index("ix_adaptive_agent", "agent_id", "status"),)


class DetectedEvent(Base):
    """An unusual-demand episode found by the detector (jump or sustained shift, agent or area). It only becomes a live demand
    multiplier (an `events` row) when an admin accepts it, or automatically in auto mode for small, bounded adjustments."""
    __tablename__ = "detected_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(12), nullable=False)         # agent | division
    target: Mapped[str] = mapped_column(String(32), nullable=False)
    flow: Mapped[str] = mapped_column(String(8), nullable=False)           # both | cashout | cashin
    kind: Mapped[str] = mapped_column(String(8), nullable=False)           # jump | shift
    direction: Mapped[str] = mapped_column(String(5), nullable=False)      # up | down
    multiplier: Mapped[float] = mapped_column(Float, nullable=False)
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)    # first forecast day the multiplier would apply to
    end_date: Mapped[str] = mapped_column(String(10), nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)            # JSON: per-agent detections, z-scores, CUSUM, ratios
    status: Mapped[str] = mapped_column(String(12), nullable=False)        # proposed | accepted | dismissed | expired | revoked
    event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_date: Mapped[str] = mapped_column(String(10), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


class RefreshToken(Base):
    """One long-lived login session. Only the SHA-256 of the cookie value is stored; each refresh rotates it, and
    presenting a token that was already rotated revokes every session of that user (a stolen cookie gets one use)."""
    __tablename__ = "refresh_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    username: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[str] = mapped_column(String(32), nullable=False)
    revoked_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    __table_args__ = (Index("ix_refresh_user", "username"),)


class PipelineRun(Base):
    """One run of the nightly pipeline, executed by the background worker (app/worker.py). Jobs survive a restart:
    queued or interrupted runs are picked up again at startup."""
    __tablename__ = "pipeline_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[str] = mapped_column(String(10), nullable=False)          # the clock date the pipeline runs for
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)       # advance | jump | schedule | manual
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)        # queued | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)               # JSON pipeline summary
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    __table_args__ = (Index("ix_pipeline_status", "status", "id"),)
