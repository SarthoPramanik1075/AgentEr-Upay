"""Auth, session, sim clock, health, impact."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import date as Date
from pathlib import Path

import jwt
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import settings
from ..auth import (create_token, current_user, issue_refresh, login_limiter, require_admin, revoke_refresh,
                    rotate_refresh, user_public, verify_password)
from ..db import SessionLocal, get_db
from ..errors import ApiError
from ..ml import model_store
from ..ml.model_store import bundle_info, challenger_available, effective_model
from ..observability import metrics
from ..models import PipelineRun, User
from ..seeding import demo_password
from ..worker import job_dict
from ..services import forecasts, sim
from ..services.bus import bus
from ..services.context import Ctx, audit, ledger

router = APIRouter()
_IMPACT = Path(__file__).resolve().parents[1] / "data" / "impact.json"


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class JumpIn(BaseModel):
    date: Date


def _set_refresh(resp: Response, raw: str) -> None:
    resp.set_cookie(settings.REFRESH_COOKIE, raw, max_age=settings.REFRESH_TTL_DAYS * 86400, httponly=True,
                    secure=settings.COOKIE_SECURE, samesite="lax", path="/auth")


def _session(resp: Response, db: Session, user: User) -> dict:
    _set_refresh(resp, issue_refresh(db, user.username))
    db.commit()
    return {"access_token": create_token(user), "token_type": "bearer", "expires_in": settings.ACCESS_TTL_MINUTES * 60,
            "user": user_public(user)}


@router.post("/auth/login", tags=["auth"])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    uname = body.username.strip().lower()
    if uname.startswith("agent"):                    # "Agent A01", "agent a01", "A01" and "a01" all identify the same agent
        uname = uname[5:].strip()
    key = (request.client.host if request.client else "?", uname)
    wait = login_limiter.retry_after(key)
    if wait:
        raise ApiError(429, "too_many_attempts", "Too many failed sign-ins; try again later", {"retry_after": wait})
    user = db.scalar(select(User).where(User.username == uname))
    if user is None or not verify_password(body.password, user.password_hash):
        login_limiter.fail(key)
        audit(db, body.username[:32], "login_failed", "user", None, {})
        db.commit()
        raise ApiError(401, "invalid_credentials", "Wrong username or password")
    if not settings.DEMO_MODE and body.password == demo_password(user.username):
        audit(db, user.username, "login_refused_demo", "user", None, {})
        db.commit()
        raise ApiError(403, "demo_login_disabled", "Demo passwords are disabled on this server")
    login_limiter.reset(key)
    return _session(response, db, user)


@router.post("/auth/refresh", tags=["auth"])
def refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    user, raw = rotate_refresh(db, request.cookies.get(settings.REFRESH_COOKIE))
    _set_refresh(response, raw)
    return {"access_token": create_token(user), "token_type": "bearer", "expires_in": settings.ACCESS_TTL_MINUTES * 60,
            "user": user_public(user)}


@router.post("/auth/logout", tags=["auth"])
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    revoke_refresh(db, request.cookies.get(settings.REFRESH_COOKIE))
    response.delete_cookie(settings.REFRESH_COOKIE, path="/auth")
    return {"ok": True}


@router.get("/me", tags=["auth"])
def me(user: User = Depends(current_user)):
    return user_public(user)


@router.get("/sim/state", tags=["sim"])
def sim_state(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return sim.state(Ctx(db))


@router.post("/sim/advance", tags=["sim"])
def sim_advance(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return sim.advance(db, user.username)


@router.post("/sim/jump", tags=["sim"])
def sim_jump(body: JumpIn, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return sim.jump(db, user.username, body.date)


def _stream_auth(request: Request) -> tuple[str, float]:
    """Bearer check for the stream, with a short-lived session (a dependency session would stay open for the whole
    stream). Returns (role, token expiry as a UNIX time)."""
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        raise ApiError(401, "unauthorized", "Authentication required")
    try:
        payload = jwt.decode(h[7:], settings.JWT_SECRET, algorithms=[settings.JWT_ALG])
    except jwt.PyJWTError:
        raise ApiError(401, "unauthorized", "Invalid or expired token")
    if payload.get("typ") != "access":
        raise ApiError(401, "unauthorized", "Invalid or expired token")
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.username == payload.get("sub"))) is None:
            raise ApiError(401, "unauthorized", "Unknown user")
    return payload.get("role", "agent"), float(payload["exp"])


def _clock_now() -> dict:
    with SessionLocal() as db:
        return sim.state(Ctx(db))


def _sse(kind: str, data: dict) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"


STREAM_DB_CHECK_S = 5.0
STREAM_HEARTBEAT_S = 15.0


@router.get("/sim/stream", tags=["sim"])
async def sim_stream(request: Request, max_events: int | None = Query(None, ge=1, le=100)):
    """Server-sent events replacing the 4-second /sim/state poll. Events: `sim` (clock state, sent on connect and on
    every move), `pipeline` (a nightly run finished or failed), `expired` (the access token ran out: reconnect with a
    new one). Comment lines keep proxies from closing an idle stream. `max_events` ends the stream early (for tools
    and tests)."""
    role, exp = await run_in_threadpool(_stream_auth, request)

    async def events():
        sent, seen = 0, bus.version
        st = await run_in_threadpool(_clock_now)
        last_date, last_db, last_beat = st["date"], time.monotonic(), time.monotonic()
        yield _sse("sim", st)
        sent += 1
        while not (max_events and sent >= max_events):
            if await request.is_disconnected():
                return
            if time.time() >= exp:
                yield _sse("expired", {})
                return
            for v, kind, data in bus.since(seen):
                seen = v
                if kind == "sim":
                    last_date = data["date"]
                elif kind == "pipeline" and role != "admin":
                    data = {k: data[k] for k in ("id", "date", "status")}
                yield _sse(kind, data)
                sent += 1
                if max_events and sent >= max_events:
                    return
            now = time.monotonic()
            if now - last_db >= STREAM_DB_CHECK_S:          # a move made by another API process
                last_db = now
                st = await run_in_threadpool(_clock_now)
                if st["date"] != last_date:
                    last_date = st["date"]
                    yield _sse("sim", st)
                    sent += 1
            if now - last_beat >= STREAM_HEARTBEAT_S:
                last_beat = now
                yield ": ping\n\n"
            await asyncio.sleep(0.25)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/sim/jobs", tags=["sim"])
def sim_jobs(limit: int = 20, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Recent nightly-pipeline runs, newest first, with status, attempts and errors."""
    rows = db.scalars(select(PipelineRun).order_by(PipelineRun.id.desc()).limit(max(1, min(limit, 200))))
    return [job_dict(j) for j in rows]


@router.get("/sim/jobs/{job_id}", tags=["sim"])
def sim_job(job_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    j = db.get(PipelineRun, job_id)
    if j is None:
        raise ApiError(404, "not_found", f"No pipeline run {job_id}")
    return job_dict(j)


@router.get("/health", tags=["system"])
def health(db: Session = Depends(get_db)):
    ctx = Ctx(db)
    chosen = ctx.rules["model_choice"]
    active = effective_model(chosen)
    return dict(status="ok", model=bundle_info(), sim_date=ctx.sim_date.isoformat(), cache=dict(forecasts.STATS),
                models=dict(chosen=chosen, active=active, challenger_available=challenger_available(),
                            fallback=chosen != active),
                synthetic_data=True)


@router.get("/ready", tags=["system"])
def ready(db: Session = Depends(get_db)):
    """Readiness for a load balancer: 200 only when the database answers and the model and ledger are loaded."""
    checks = {}
    try:
        db.execute(text("select 1"))
        checks["database"] = True
    except Exception:
        checks["database"] = False
    checks["model"] = model_store._bundle is not None
    checks["ledger"] = bool(ledger.frames)
    ok = all(checks.values())
    body = dict(ready=ok, checks=checks)
    if ok:
        chosen = Ctx(db).rules["model_choice"]
        body["model"] = dict(chosen=chosen, active=effective_model(chosen), version=bundle_info().get("version"))
    return JSONResponse(body, status_code=200 if ok else 503)


@router.get("/metrics", tags=["system"], response_class=PlainTextResponse)
def prometheus_metrics():
    """Prometheus text format: request counts and latency per route template, forecast cache, in-flight requests."""
    extra = ["# HELP upay_forecast_cache_total Forecast cache lookups by result.", "# TYPE upay_forecast_cache_total counter",
             f'upay_forecast_cache_total{{result="hit"}} {forecasts.STATS["hits"]}',
             f'upay_forecast_cache_total{{result="miss"}} {forecasts.STATS["misses"]}',
             "# HELP upay_forecast_cache_entries Forecasts held in the cache.", "# TYPE upay_forecast_cache_entries gauge",
             f"upay_forecast_cache_entries {len(forecasts._cache)}"]
    return PlainTextResponse(metrics.render(extra), media_type="text/plain; version=0.0.4")


@router.get("/impact", tags=["impact"])
def impact(_: User = Depends(current_user)):
    data = json.loads(_IMPACT.read_text(encoding="utf-8"))
    pol = {p["key"]: p for p in data["policy_replay"]["policies"]}
    h, y, m = pol["habit"], pol["hybrid"], pol["model_only"]
    pct = lambda a, b: round(100 * (a - b) / b, 1)
    data["policy_replay"]["deltas"] = dict(
        hybrid_vs_habit=dict(stockout_days_pct=pct(y["stockout_days"], h["stockout_days"]), unserved_pct=pct(y["unserved_bdt"], h["unserved_bdt"]),
                             orders_pct=pct(y["orders"], h["orders"])),
        model_only_vs_habit=dict(stockout_days_pct=pct(m["stockout_days"], h["stockout_days"]), unserved_pct=pct(m["unserved_bdt"], h["unserved_bdt"]),
                                 orders_pct=pct(m["orders"], h["orders"])))
    return data
