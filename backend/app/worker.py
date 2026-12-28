"""Background worker for the nightly pipeline (ingest -> adapt -> detect events -> forecasts -> alerts).

Jobs are rows in `pipeline_runs`, so they are visible (GET /sim/jobs), retried with backoff, and survive a restart.
One worker thread runs them in order inside the API process: no broker to operate, which suits one API process.
Several API processes would each run a worker; claiming uses SELECT ... FOR UPDATE SKIP LOCKED on Postgres so a job is
still taken once.

An optional schedule (UPAY_NIGHTLY_AT=HH:MM, server local time) ingests new ledger days from the LedgerSource and then
queues the pipeline for the clock date, which is how a real deployment would run every night.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta

from sqlalchemy import select

from .db import SessionLocal
from .models import PipelineRun
from .services.bus import bus
from .services.context import Ctx, now_iso

log = logging.getLogger("upay.worker")
MAX_ATTEMPTS = int(os.getenv("UPAY_PIPELINE_ATTEMPTS", "3"))
BACKOFF_S = (1.0, 4.0, 15.0)
POLL_S = 5.0                     # also looks for jobs queued by another process this often


def job_dict(j: PipelineRun) -> dict:
    return dict(id=j.id, date=j.date, trigger=j.trigger, actor=j.actor, status=j.status, attempts=j.attempts,
                result=json.loads(j.result) if j.result else None, error=j.error, created_at=j.created_at,
                started_at=j.started_at, finished_at=j.finished_at)


def run_job(db, job: PipelineRun) -> dict:
    from .services.sim import run_pipeline
    ctx = Ctx(db)
    ctx.sim_date = date.fromisoformat(job.date)
    return run_pipeline(ctx, ctx.sim_date)


class PipelineWorker:
    def __init__(self, session_factory=SessionLocal):
        self.sessions = session_factory
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sched: threading.Thread | None = None
        self.backoff = BACKOFF_S

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        with self.sessions() as db:          # jobs interrupted by a restart go back in the queue
            for j in db.scalars(select(PipelineRun).where(PipelineRun.status == "running")):
                j.status = "queued"
            db.commit()
        self._thread = threading.Thread(target=self._loop, name="pipeline-worker", daemon=True)
        self._thread.start()
        at = os.getenv("UPAY_NIGHTLY_AT")
        if at:
            self._sched = threading.Thread(target=self._schedule, args=(at,), name="pipeline-schedule", daemon=True)
            self._sched.start()

    def stop(self, timeout: float = 30) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread:
            self._thread.join(timeout)
        self._thread = None

    # ------------------------------------------------------------------ API
    def enqueue(self, db, d: date, trigger: str, actor: str) -> int:
        job = PipelineRun(date=d.isoformat(), trigger=trigger, actor=actor[:32], status="queued", attempts=0,
                          created_at=now_iso())
        db.add(job)
        db.commit()
        with self._cond:
            self._cond.notify_all()
        return job.id

    def get(self, job_id: int) -> dict | None:
        with self.sessions() as db:
            j = db.get(PipelineRun, job_id)
            return job_dict(j) if j else None

    def wait(self, job_id: int, timeout: float) -> dict | None:
        """The job once it is done or failed, or None if it is still queued or running after `timeout` seconds."""
        end = time.monotonic() + timeout
        while True:
            j = self.get(job_id)
            if j is None or j["status"] in ("done", "failed"):
                return j
            left = end - time.monotonic()
            if left <= 0:
                return None
            with self._cond:
                self._cond.wait(min(left, 0.25))

    def run_inline(self, db, job_id: int) -> dict:
        """Run a queued job in the caller's thread (used when the worker is not started, e.g. in scripts)."""
        job = db.get(PipelineRun, job_id)
        self._execute(db, job)
        return job_dict(job)

    # ------------------------------------------------------------------ internals
    def _claim(self, db) -> PipelineRun | None:
        q = (select(PipelineRun).where(PipelineRun.status == "queued").order_by(PipelineRun.id).limit(1)
             .with_for_update(skip_locked=True))
        job = db.scalar(q)
        if job is not None:
            job.status = "running"
            db.commit()
        return job

    def _execute(self, db, job: PipelineRun) -> None:
        while True:
            job.status, job.attempts, job.started_at = "running", job.attempts + 1, now_iso()
            db.commit()
            try:
                result = run_job(db, job)
                job.status, job.result, job.error, job.finished_at = "done", json.dumps(result), None, now_iso()
                db.commit()
                log.info("pipeline %s for %s done in %s ms", job.id, job.date, result.get("elapsed_ms"),
                         extra={"job_id": job.id, "date": job.date, "attempt": job.attempts})
                break
            except Exception as e:                      # noqa: BLE001 - every failure is recorded and retried
                db.rollback()
                job = db.get(PipelineRun, job.id)
                job.error = f"{type(e).__name__}: {e}"[:2000]
                if job.attempts >= MAX_ATTEMPTS:
                    job.status, job.finished_at = "failed", now_iso()
                    db.commit()
                    log.error("pipeline %s for %s failed after %d attempts", job.id, job.date, job.attempts, exc_info=e)
                    break
                db.commit()
                delay = self.backoff[min(job.attempts - 1, len(self.backoff) - 1)]
                log.warning("pipeline %s attempt %d failed (%s); retrying in %.0fs", job.id, job.attempts, job.error, delay)
                if self._stop.wait(delay):
                    job.status = "queued"           # shutting down: leave it for the next start
                    db.commit()
                    break
        if job.status in ("done", "failed"):
            bus.publish("pipeline", {k: getattr(job, k) for k in ("id", "date", "trigger", "status", "attempts", "error")}
                        | {"result": json.loads(job.result) if job.result else None})
        with self._cond:
            self._cond.notify_all()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                with self.sessions() as db:
                    job = self._claim(db)
                    if job is not None:
                        self._execute(db, job)
                        continue
            except Exception as e:                        # noqa: BLE001 - never let the worker thread die
                log.error("worker loop error", exc_info=e)
                self._stop.wait(1.0)
                continue
            with self._cond:
                self._cond.wait(POLL_S)

    def _schedule(self, at: str) -> None:
        hh, mm = (int(x) for x in at.split(":"))
        while not self._stop.is_set():
            now = datetime.now()
            nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
            if self._stop.wait((nxt - now).total_seconds()):
                return
            try:
                self.nightly()
            except Exception as e:                        # noqa: BLE001
                log.error("scheduled nightly run failed", exc_info=e)

    def nightly(self) -> int:
        """Ingest new ledger days from the configured source, reload the ledger, and queue tonight's pipeline."""
        from .db import engine
        from .ledger_source import get_source, ingest
        from .services.context import ledger
        with self.sessions() as db:
            ctx = Ctx(db)
            res = ingest(engine, get_source(), ctx.rules["recon_tolerance"])
            if res["rows"]:
                ledger.load()
            log.info("nightly ingest: %s", res)
            return self.enqueue(db, ctx.sim_date, "schedule", "system")


worker = PipelineWorker()
