"""Phase 3 observability: request ids, readiness, Prometheus metrics with bounded route labels."""
import json
import logging

from app.observability import JsonFormatter, metrics, request_id


def test_request_id_generated_and_echoed(client):
    r = client.get("/health")
    assert len(r.headers["x-request-id"]) == 16
    assert client.get("/health", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"] == "abc-123"
    bad = client.get("/health", headers={"X-Request-ID": "no spaces\\n{}"}).headers["x-request-id"]
    assert bad != "no spaces\\n{}" and len(bad) == 16


def test_ready_reports_checks(client):
    r = client.get("/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["ready"] is True and all(body["checks"].values())
    assert body["model"]["active"] in ("reference", "challenger")


def test_ready_is_503_without_ledger(client, monkeypatch):
    from app.services.context import ledger
    monkeypatch.setattr(ledger, "frames", {})
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"]["ledger"] is False


def test_metrics_use_route_templates(client, admin):
    metrics.reset()
    client.get("/agents/A01/forecast", headers=admin)
    client.get("/agents/A02/forecast", headers=admin)
    client.get("/no/such/path")
    text = client.get("/metrics").text
    assert 'upay_http_requests_total{method="GET",route="/agents/{agent_id}/forecast",status="200"} 2' in text
    assert 'route="unmatched"' in text
    assert "/agents/A01" not in text                     # raw paths never become labels
    assert 'upay_http_request_duration_seconds_bucket{method="GET",route="/agents/{agent_id}/forecast",le="+Inf"} 2' in text
    assert "upay_forecast_cache_total" in text


def test_json_log_line_carries_request_id():
    token = request_id.set("rid-1")
    try:
        rec = logging.makeLogRecord({"name": "upay.http", "levelname": "INFO", "msg": "GET /x 200", "status": 200})
        line = json.loads(JsonFormatter().format(rec))
    finally:
        request_id.reset(token)
    assert line["request_id"] == "rid-1" and line["status"] == 200 and line["msg"] == "GET /x 200"
