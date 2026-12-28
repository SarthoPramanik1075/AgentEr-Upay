"""Auth: short-lived JWT access tokens (bearer) plus a rotating refresh token in an httpOnly cookie.
Role isolation is enforced here (API level), not only in the UI."""
import hashlib
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import settings
from .db import get_db
from .errors import ApiError
from .models import RefreshToken, User

_bearer = HTTPBearer(auto_error=False)


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def create_token(user: User) -> str:
    exp = _now() + timedelta(minutes=settings.ACCESS_TTL_MINUTES)
    return jwt.encode({"sub": user.username, "role": user.role, "agent_id": user.agent_id, "typ": "access", "exp": exp},
                      settings.JWT_SECRET, algorithm=settings.JWT_ALG)


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_refresh(db: Session, username: str) -> str:
    """New refresh token for a user; the raw value goes into the cookie, only its hash into the database."""
    raw = secrets.token_urlsafe(32)
    now = _now()
    db.add(RefreshToken(token_hash=_digest(raw), username=username, created_at=_iso(now),
                        expires_at=_iso(now + timedelta(days=settings.REFRESH_TTL_DAYS))))
    return raw


def _revoke_all(db: Session, username: str) -> None:
    now = _iso(_now())
    for row in db.scalars(select(RefreshToken).where(RefreshToken.username == username, RefreshToken.revoked_at.is_(None))):
        row.revoked_at = now


def rotate_refresh(db: Session, raw: str | None) -> tuple[User, str]:
    """Swap a valid refresh token for a new one. A token that was already used revokes all of the user's sessions."""
    if not raw:
        raise ApiError(401, "unauthorized", "No session")
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == _digest(raw)))
    if row is None or row.expires_at <= _iso(_now()):
        raise ApiError(401, "unauthorized", "Session expired")
    if row.revoked_at is not None:
        _revoke_all(db, row.username)
        db.commit()
        raise ApiError(401, "unauthorized", "Session reused; please sign in again")
    user = db.scalar(select(User).where(User.username == row.username))
    if user is None:
        raise ApiError(401, "unauthorized", "Unknown user")
    row.revoked_at = _iso(_now())
    new = issue_refresh(db, user.username)
    db.commit()
    return user, new


def revoke_refresh(db: Session, raw: str | None) -> None:
    if not raw:
        return
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == _digest(raw)))
    if row is not None and row.revoked_at is None:
        row.revoked_at = _iso(_now())
        db.commit()


class LoginLimiter:
    """Failed logins per (client, username) in a sliding window, in memory. Enough for one API process; a shared
    store (Redis) would be needed behind several workers."""

    def __init__(self, max_failures: int, window_s: int):
        self.max, self.window = max_failures, window_s
        self._fails: dict[tuple[str, str], deque] = {}
        self._lock = threading.Lock()

    def _trim(self, key, now):
        q = self._fails.get(key)
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def retry_after(self, key) -> int:
        """Seconds until another attempt is allowed; 0 when allowed now."""
        now = time.monotonic()
        with self._lock:
            q = self._trim(key, now)
            if not q or len(q) < self.max:
                return 0
            return max(1, int(self.window - (now - q[0])) + 1)

    def fail(self, key) -> None:
        with self._lock:
            self._fails.setdefault(key, deque()).append(time.monotonic())

    def reset(self, key=None) -> None:
        with self._lock:
            if key is None:
                self._fails.clear()
            else:
                self._fails.pop(key, None)


login_limiter = LoginLimiter(settings.LOGIN_MAX_FAILURES, settings.LOGIN_WINDOW_SECONDS)


def user_public(u: User) -> dict:
    return {"username": u.username, "role": u.role, "agent_id": u.agent_id, "display_name": u.display_name}


def current_user(cred: HTTPAuthorizationCredentials | None = Depends(_bearer), db: Session = Depends(get_db)) -> User:
    if cred is None:
        raise ApiError(401, "unauthorized", "Authentication required")
    try:
        payload = jwt.decode(cred.credentials, settings.JWT_SECRET, algorithms=[settings.JWT_ALG])
    except jwt.PyJWTError:
        raise ApiError(401, "unauthorized", "Invalid or expired token")
    if payload.get("typ") != "access":
        raise ApiError(401, "unauthorized", "Invalid or expired token")
    user = db.scalar(select(User).where(User.username == payload.get("sub")))
    if user is None:
        raise ApiError(401, "unauthorized", "Unknown user")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise ApiError(403, "forbidden", "Admin access required")
    return user


def authorize_agent(user: User, agent_id: str) -> str:
    """Agents may only touch their own agent_id; admins may touch any."""
    agent_id = agent_id.upper()
    if user.role == "agent" and user.agent_id != agent_id:
        raise ApiError(403, "forbidden", "You can only access your own data")
    return agent_id
