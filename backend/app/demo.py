"""Public demo mode: one shared clock that visitors cannot move.

A per-visitor clock would mean partitioning every date-keyed table (alerts, orders, reports, events) by session; for
a public demo a read-only shared state is enough and cannot be broken by one visitor for the others:

- UPAY_PUBLIC_DEMO=true refuses every write (anything but GET/HEAD/OPTIONS) except sign-in, refresh and sign-out.
- UPAY_DEMO_TICK_MINUTES=N moves the clock one simulated day every N minutes (through the normal pipeline), and wraps
  back to the default date at the end of the data, so the demo keeps moving on its own.
- UPAY_DEMO_RESET_AT=HH:MM reseeds the database every night, which clears anything a presenter changed.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, timedelta

from . import settings

log = logging.getLogger("upay.demo")
_WRITE_OK = ("/auth/login", "/auth/refresh", "/auth/logout")


class ReadOnlyDemoMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and settings.PUBLIC_DEMO and scope["method"] not in ("GET", "HEAD", "OPTIONS")
                and scope["path"] not in _WRITE_OK):
            body = json.dumps({"error": {"code": "read_only_demo", "details": None,
                                         "message": "This public demo is read-only; the clock moves on its own"}}).encode()
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def clear_caches() -> None:
    from .services import adaptive, forecasts
    for c in (forecasts._cache, forecasts._expl_cache, adaptive._origins, adaptive._risks, adaptive._profiles):
        c.clear()


def tick(actor: str = "demo-clock") -> dict:
    """Advance one simulated day; at the end of the data go back to the default date."""
    from .db import SessionLocal
    from .services import sim
    from .services.context import load_sim_date
    with SessionLocal() as db:
        if load_sim_date(db) >= date.fromisoformat(settings.SIM_MAX_DATE):
            return sim.jump(db, actor, date.fromisoformat(settings.SIM_DEFAULT_DATE))
        return sim.advance(db, actor)


def reset() -> dict:
    """Nightly reset: reseed, reload the ledger, drop caches, tell every open screen."""
    from .seeding import seed
    from .services.bus import bus
    from .services.context import Ctx, ledger
    from .services import sim
    from .db import SessionLocal
    res = seed(force=True)
    ledger.load()
    clear_caches()
    with SessionLocal() as db:
        bus.publish("sim", sim.state(Ctx(db)))
    log.info("demo reset: %s", res)
    return res


class DemoClock:
    def __init__(self):
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        self._stop.clear()
        if settings.DEMO_TICK_MINUTES > 0:
            self._spawn(self._ticker, "demo-tick")
        if settings.DEMO_RESET_AT:
            self._spawn(self._resetter, "demo-reset")

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(10)
        self._threads = []

    def _spawn(self, fn, name):
        t = threading.Thread(target=fn, name=name, daemon=True)
        t.start()
        self._threads.append(t)

    def _ticker(self) -> None:
        while not self._stop.wait(settings.DEMO_TICK_MINUTES * 60):
            try:
                tick()
            except Exception as e:                      # noqa: BLE001 - the demo must keep ticking
                log.error("demo tick failed", exc_info=e)

    def _resetter(self) -> None:
        hh, mm = (int(x) for x in settings.DEMO_RESET_AT.split(":"))
        while True:
            now = datetime.now()
            nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
            if self._stop.wait((nxt - now).total_seconds()):
                return
            try:
                reset()
            except Exception as e:                      # noqa: BLE001
                log.error("demo reset failed", exc_info=e)


demo_clock = DemoClock()
