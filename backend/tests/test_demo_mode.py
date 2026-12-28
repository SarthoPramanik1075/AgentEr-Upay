"""Phase 3 public demo: read-only shared state, a self-moving clock, and a nightly reset."""
import pytest

from app import demo, settings


@pytest.fixture()
def public(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_DEMO", True)


def test_writes_refused_with_cors_headers(client, admin, public):
    origin = settings.CORS_ORIGINS[0]
    r = client.post("/sim/advance", headers=admin | {"Origin": origin})
    assert r.status_code == 403 and r.json()["error"]["code"] == "read_only_demo"
    assert r.headers["access-control-allow-origin"] == origin            # the browser can read the reason
    assert client.put("/admin/config", json={"buffer_frac": 0.2}, headers=admin).status_code == 403
    assert client.get("/sim/state", headers=admin).json()["date"] == "2025-09-01"


def test_reads_and_sign_in_still_work(client, public):
    r = client.post("/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    h = {"Authorization": "Bearer " + r.json()["access_token"]}
    st = client.get("/sim/state", headers=h).json()
    assert st["read_only"] is True
    assert client.get("/agents/A01/forecast?explain=false", headers=h).status_code == 200
    assert client.post("/auth/refresh").status_code == 200


def test_state_flags_off_by_default(client, admin):
    st = client.get("/sim/state", headers=admin).json()
    assert st["read_only"] is False and st["auto_tick_minutes"] is None


def test_tick_advances_and_wraps(client, admin, public, monkeypatch):
    r = demo.tick()
    assert r["state"]["date"] == "2025-09-02" and r["job"]["status"] == "done"
    monkeypatch.setattr(settings, "PUBLIC_DEMO", False)
    client.post("/sim/jump", json={"date": settings.SIM_MAX_DATE}, headers=admin)
    assert demo.tick()["state"]["date"] == settings.SIM_DEFAULT_DATE


def test_reset_restores_seeded_state(client, admin):
    client.post("/sim/advance", headers=admin)
    client.put("/admin/config", json={"buffer_frac": 0.2}, headers=admin)
    demo.reset()
    assert client.get("/sim/state", headers=admin).json()["date"] == settings.SIM_DEFAULT_DATE
    assert client.get("/admin/config", headers=admin).json()["rules"]["buffer_frac"] != 0.2
