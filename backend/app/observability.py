"""Request ids, structured logs and Prometheus metrics, with no extra dependencies.

The middleware is plain ASGI (not BaseHTTPMiddleware) so streamed responses such as server-sent events pass through
unbuffered. Route labels use the route template (/agents/{agent_id}/forecast), never the raw path, so the number of
metric series stays bounded.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import defaultdict

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
log = logging.getLogger("upay.http")


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts, level, logger, msg, request_id, plus any `extra={...}` fields."""
    _STD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}

    def format(self, r: logging.LogRecord) -> str:
        out = {"ts": self.formatTime(r, "%Y-%m-%dT%H:%M:%S") + f".{int(r.msecs):03d}", "level": r.levelname,
               "logger": r.name, "msg": r.getMessage(), "request_id": request_id.get()}
        out.update({k: v for k, v in vars(r).items() if k not in self._STD and not k.startswith("_")})
        if r.exc_info:
            out["exc"] = self.formatException(r.exc_info)
        return json.dumps(out, default=str)


def configure_logging() -> None:
    """UPAY_LOG_FORMAT=json gives one JSON line per record (for log shippers); the default is readable text."""
    root = logging.getLogger("upay")
    if any(getattr(h, "_upay", False) for h in root.handlers):
        return
    h = logging.StreamHandler()
    if os.getenv("UPAY_LOG_FORMAT", "text").lower() == "json":
        h.setFormatter(JsonFormatter())
    else:
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"))
        h.addFilter(_RequestIdFilter())
    h._upay = True  # type: ignore[attr-defined]
    root.addHandler(h)
    root.setLevel(os.getenv("UPAY_LOG_LEVEL", "INFO").upper())
    root.propagate = False


class _RequestIdFilter(logging.Filter):
    def filter(self, r):
        r.request_id = request_id.get()
        return True


class Metrics:
    """Counters and a latency histogram per (method, route); thread-safe; rendered in Prometheus text format."""

    def __init__(self):
        self._lock = threading.Lock()
        self.requests: dict[tuple, int] = defaultdict(int)
        self.buckets: dict[tuple, list[int]] = defaultdict(lambda: [0] * len(BUCKETS))
        self.sums: dict[tuple, float] = defaultdict(float)
        self.counts: dict[tuple, int] = defaultdict(int)
        self.in_flight = 0

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        key = (method, route)
        with self._lock:
            self.requests[(method, route, str(status))] += 1
            b = self.buckets[key]
            for i, le in enumerate(BUCKETS):
                if seconds <= le:
                    b[i] += 1
            self.sums[key] += seconds
            self.counts[key] += 1

    def reset(self) -> None:
        with self._lock:
            for d in (self.requests, self.buckets, self.sums, self.counts):
                d.clear()

    def render(self, extra: list[str] | None = None) -> str:
        lab = lambda **kv: "{" + ",".join(f'{k}="{_esc(v)}"' for k, v in kv.items()) + "}"
        out = ["# HELP upay_http_requests_total HTTP requests by method, route template and status.",
               "# TYPE upay_http_requests_total counter"]
        with self._lock:
            for (m, r, s), n in sorted(self.requests.items()):
                out.append(f"upay_http_requests_total{lab(method=m, route=r, status=s)} {n}")
            out += ["# HELP upay_http_request_duration_seconds Request latency by method and route template.",
                    "# TYPE upay_http_request_duration_seconds histogram"]
            for (m, r), b in sorted(self.buckets.items()):
                for le, n in zip(BUCKETS, b):
                    out.append(f"upay_http_request_duration_seconds_bucket{lab(method=m, route=r, le=le)} {n}")
                out.append(f"upay_http_request_duration_seconds_bucket{lab(method=m, route=r, le='+Inf')} {self.counts[(m, r)]}")
                out.append(f"upay_http_request_duration_seconds_sum{lab(method=m, route=r)} {self.sums[(m, r)]:.6f}")
                out.append(f"upay_http_request_duration_seconds_count{lab(method=m, route=r)} {self.counts[(m, r)]}")
            out += ["# HELP upay_http_in_flight Requests being served now.", "# TYPE upay_http_in_flight gauge",
                    f"upay_http_in_flight {self.in_flight}"]
        return "\n".join(out + (extra or [])) + "\n"


def _esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


metrics = Metrics()


class ObservabilityMiddleware:
    """Assigns a request id (or keeps a safe incoming X-Request-ID), echoes it on the response, records metrics and
    writes one log line per request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        rid = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex[:16]
        request_id.set(rid)        # not reset: uvicorn runs each request in its own task, and the 500 handler (outside us) logs it
        status = {"code": 500}
        start = time.perf_counter()

        async def _send(msg):
            if msg["type"] == "http.response.start":
                status["code"] = msg["status"]
                msg.setdefault("headers", [])
                msg["headers"] = list(msg["headers"]) + [(b"x-request-id", rid.encode())]
            await send(msg)

        with metrics._lock:
            metrics.in_flight += 1
        try:
            await self.app(scope, receive, _send)
        finally:
            dt = time.perf_counter() - start
            with metrics._lock:
                metrics.in_flight -= 1
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            method = scope.get("method", "?")
            if route not in ("/metrics", "/health", "/ready"):
                metrics.observe(method, route, status["code"], dt)
            lvl = logging.WARNING if status["code"] >= 500 else logging.INFO
            log.log(lvl, "%s %s %s %.1fms", method, scope.get("path"), status["code"], dt * 1000,
                    extra={"method": method, "route": route, "status": status["code"], "duration_ms": round(dt * 1000, 1)})
