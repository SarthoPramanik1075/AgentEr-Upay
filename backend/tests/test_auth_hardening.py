"""Phase 3 auth: short access tokens, rotating refresh cookie, login rate limit, demo-mode and secret checks."""
from datetime import datetime, timedelta, timezone

import jwt

from app import settings
from app.routers import core

COOKIE = settings.REFRESH_COOKIE


def _login(c, u="admin", p="admin123"):
    return c.post("/auth/login", json={"username": u, "password": p})


def test_login_sets_httponly_refresh_cookie_and_short_token(client):
    r = _login(client)
    assert r.status_code == 200
    body = r.json()
    assert body["expires_in"] == settings.ACCESS_TTL_MINUTES * 60
    claims = jwt.decode(body["access_token"], settings.JWT_SECRET, algorithms=[settings.JWT_ALG])
    assert claims["typ"] == "access"
    life = claims["exp"] - datetime.now(timezone.utc).timestamp()
    assert 0 < life <= settings.ACCESS_TTL_MINUTES * 60 + 5
    sc = r.headers["set-cookie"].lower()
    assert COOKIE in sc and "httponly" in sc and "path=/auth" in sc and "samesite=lax" in sc


def test_refresh_rotates_and_reuse_revokes_everything(client):
    _login(client)
    first = client.cookies.get(COOKIE)
    r = client.post("/auth/refresh")
    assert r.status_code == 200 and r.json()["user"]["username"] == "admin"
    second = client.cookies.get(COOKIE)
    assert second and second != first
    assert client.get("/me", headers={"Authorization": "Bearer " + r.json()["access_token"]}).status_code == 200

    client.cookies.set(COOKIE, first, path="/auth")          # replay the old cookie: treated as theft
    assert client.post("/auth/refresh").status_code == 401
    client.cookies.set(COOKIE, second, path="/auth")         # ...and the current session is revoked too
    assert client.post("/auth/refresh").status_code == 401


def test_logout_revokes_refresh(client):
    _login(client)
    raw = client.cookies.get(COOKIE)
    assert client.post("/auth/logout").status_code == 200
    client.cookies.set(COOKIE, raw, path="/auth")
    assert client.post("/auth/refresh").status_code == 401


def test_refresh_without_cookie_is_401(client):
    client.cookies.clear()
    assert client.post("/auth/refresh").status_code == 401


def test_refresh_token_cannot_be_used_as_bearer(client):
    old = jwt.encode({"sub": "admin", "role": "admin", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                     settings.JWT_SECRET, algorithm=settings.JWT_ALG)          # untyped token, as issued before v2
    assert client.get("/me", headers={"Authorization": "Bearer " + old}).status_code == 401


def test_login_rate_limit(client):
    for _ in range(settings.LOGIN_MAX_FAILURES):
        assert _login(client, p="wrong").status_code == 401
    r = _login(client)                                   # even the right password waits out the window
    assert r.status_code == 429 and r.json()["error"]["details"]["retry_after"] > 0
    assert _login(client, "a01", "agenta01").status_code == 200   # other usernames are unaffected


def test_demo_passwords_refused_outside_demo_mode(client, monkeypatch):
    monkeypatch.setattr(core.settings, "DEMO_MODE", False)
    r = _login(client)
    assert r.status_code == 403 and r.json()["error"]["code"] == "demo_login_disabled"
    assert _login(client, "Agent A01", "agenta01").status_code == 403


def test_secret_check(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET", settings.DEFAULT_JWT_SECRET)
    assert settings.check_secrets()
    monkeypatch.setattr(settings, "JWT_SECRET", "short")
    assert settings.check_secrets()
    monkeypatch.setattr(settings, "JWT_SECRET", "x" * 40)
    assert settings.check_secrets() == []
