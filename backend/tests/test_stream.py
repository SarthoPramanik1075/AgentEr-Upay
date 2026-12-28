"""Phase 3 SSE: /sim/stream pushes the clock on connect, on every move, and when the nightly pipeline finishes."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import jwt

from app import settings


def _read(resp, n):
    out, kind = [], None
    for line in resp.iter_lines():
        if line.startswith("event: "):
            kind = line[7:]
        elif line.startswith("data: "):
            out.append((kind, json.loads(line[6:])))
            if len(out) == n:
                break
    return out


def test_requires_token(client):
    assert client.get("/sim/stream").status_code == 401
    assert client.get("/sim/stream", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_initial_state(client, agent_a01):
    with client.stream("GET", "/sim/stream?max_events=1", headers=agent_a01) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-cache"
        [(kind, data)] = _read(r, 1)
    assert kind == "sim" and data["date"] == "2025-09-01"


def test_move_and_pipeline_are_pushed(client, admin, agent_a01):
    def later():
        time.sleep(0.5)
        client.post("/sim/advance", headers=admin)

    t = threading.Thread(target=later)
    t.start()
    with client.stream("GET", "/sim/stream?max_events=3", headers=agent_a01) as r:
        events = _read(r, 3)
    t.join()
    assert [k for k, _ in events] == ["sim", "sim", "pipeline"]
    assert events[1][1]["date"] == "2025-09-02"
    assert events[2][1] == {"id": events[2][1]["id"], "date": "2025-09-02", "status": "done"}   # agents get no details


def test_admin_sees_pipeline_details(client, admin):
    def later():
        time.sleep(0.5)
        client.post("/sim/advance", headers=admin)

    t = threading.Thread(target=later)
    t.start()
    with client.stream("GET", "/sim/stream?max_events=3", headers=admin) as r:
        events = _read(r, 3)
    t.join()
    assert events[2][0] == "pipeline" and events[2][1]["result"]["forecasts_recomputed"] == 16


def test_expired_token_ends_stream(client):
    tok = jwt.encode({"sub": "admin", "role": "admin", "typ": "access",
                      "exp": datetime.now(timezone.utc) + timedelta(seconds=1)}, settings.JWT_SECRET, algorithm=settings.JWT_ALG)
    with client.stream("GET", "/sim/stream", headers={"Authorization": "Bearer " + tok}) as r:
        events = _read(r, 2)
    assert [k for k, _ in events] == ["sim", "expired"]
