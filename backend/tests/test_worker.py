"""Phase 3 worker: the nightly pipeline runs as a recorded background job with retries, timeouts and restart recovery."""
import time

import pytest

from app import settings, worker as worker_mod
from app.db import SessionLocal
from app.models import PipelineRun
from app.services.context import now_iso
from app.worker import worker


@pytest.fixture()
def fast_backoff(monkeypatch):
    monkeypatch.setattr(worker, "backoff", (0.01,))


def _poll(client, admin, job_id, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/sim/jobs/{job_id}", headers=admin).json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_advance_runs_pipeline_in_worker(client, admin):
    assert worker.running
    r = client.post("/sim/advance", headers=admin).json()
    assert r["state"]["date"] == "2025-09-02"
    assert r["job"]["status"] == "done" and r["job"]["trigger"] == "advance" and r["job"]["attempts"] == 1
    assert r["pipeline"]["date"] == "2025-09-02" and r["pipeline"]["forecasts_recomputed"] == 16
    jobs = client.get("/sim/jobs", headers=admin).json()
    assert jobs[0]["id"] == r["job"]["id"] and jobs[0]["result"]["alerts_created"] == r["pipeline"]["alerts_created"]


def test_failed_attempt_is_retried(client, admin, monkeypatch, fast_backoff):
    real, calls = worker_mod.run_job, []

    def flaky(db, job):
        calls.append(job.id)
        if len(calls) == 1:
            raise RuntimeError("ledger feed timed out")
        return real(db, job)

    monkeypatch.setattr(worker_mod, "run_job", flaky)
    r = client.post("/sim/advance", headers=admin).json()
    assert r["job"]["status"] == "done" and r["job"]["attempts"] == 2 and r["pipeline"] is not None


def test_gives_up_after_max_attempts(client, admin, monkeypatch, fast_backoff):
    def broken(db, job):
        raise RuntimeError("model bundle unreadable")

    monkeypatch.setattr(worker_mod, "run_job", broken)
    r = client.post("/sim/advance", headers=admin).json()
    assert r["pipeline"] is None and r["job"]["status"] == "failed"
    assert r["job"]["attempts"] == worker_mod.MAX_ATTEMPTS and "model bundle unreadable" in r["job"]["error"]
    assert r["state"]["date"] == "2025-09-02"          # the clock moved; the failed run is visible, not hidden


def test_slow_pipeline_returns_job_to_follow(client, admin, monkeypatch):
    real = worker_mod.run_job

    def slow(db, job):
        time.sleep(0.6)
        return real(db, job)

    monkeypatch.setattr(worker_mod, "run_job", slow)
    monkeypatch.setattr(settings, "PIPELINE_WAIT_S", 0.05)
    r = client.post("/sim/advance", headers=admin).json()
    assert r["pipeline"] is None and r["job"]["status"] in ("queued", "running")
    assert _poll(client, admin, r["job"]["id"])["status"] == "done"


def test_interrupted_job_resumes_after_restart(client, admin):
    with SessionLocal() as db:
        job = PipelineRun(date="2025-09-01", trigger="manual", actor="test", status="running", attempts=1,
                          created_at=now_iso())
        db.add(job)
        db.commit()
        jid = job.id
    worker.stop()
    worker.start()                                       # startup puts "running" jobs back in the queue
    j = _poll(client, admin, jid)
    assert j["status"] == "done" and j["attempts"] == 2


def test_inline_when_worker_not_running(client, admin):
    worker.stop()
    try:
        r = client.post("/sim/advance", headers=admin).json()
        assert r["job"]["status"] == "done" and r["pipeline"]["date"] == "2025-09-02"
    finally:
        worker.start()


def test_jobs_are_admin_only(client, admin, agent_a01):
    assert client.get("/sim/jobs", headers=agent_a01).status_code == 403
    assert client.get("/sim/jobs/999999", headers=admin).status_code == 404
