"""API route tests, lifecycle tests, and scheduler fault-isolation tests."""

from __future__ import annotations

import ipaddress
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import checker, db, detector, scheduler, security
from app.main import app
from app.routes import flaky_controller

HEADERS = {"x-api-key": "test-secret-key-123"}


class FakeStore:
    """Tiny in-memory replacement for db.* functions used in API lifecycle tests."""

    def __init__(self) -> None:
        self.monitors: dict[int, dict[str, Any]] = {}
        self.checks: list[dict[str, Any]] = []
        self.incidents: list[dict[str, Any]] = []
        self._m_id = 1
        self._c_id = 1
        self._i_id = 1

    def create_monitor(self, **kwargs: Any) -> dict[str, Any]:
        mid = self._m_id
        self._m_id += 1
        row = {"id": mid, "created_at": datetime.now(timezone.utc), **kwargs}
        self.monitors[mid] = row
        return row

    def get_monitor(self, monitor_id: int) -> dict[str, Any] | None:
        return self.monitors.get(monitor_id)

    def delete_monitor(self, monitor_id: int) -> bool:
        existed = self.monitors.pop(monitor_id, None) is not None
        self.checks = [c for c in self.checks if c["monitor_id"] != monitor_id]
        self.incidents = [i for i in self.incidents if i["monitor_id"] != monitor_id]
        return existed

    def list_monitors_with_status(self) -> list[dict[str, Any]]:
        out = []
        for m in self.monitors.values():
            m_checks = [c for c in self.checks if c["monitor_id"] == m["id"]]
            latest = m_checks[-1] if m_checks else {}
            has_open = any(i["monitor_id"] == m["id"] and i["ended_at"] is None for i in self.incidents)
            out.append(
                {
                    **m,
                    "last_checked_at": latest.get("checked_at"),
                    "last_status_code": latest.get("status_code"),
                    "last_latency_ms": latest.get("latency_ms"),
                    "last_ok": latest.get("ok"),
                    "last_error": latest.get("error"),
                    "has_open_incident": has_open,
                }
            )
        return out

    def list_all_monitors(self) -> list[dict[str, Any]]:
        return list(self.monitors.values())

    def record_check(self, **kwargs: Any) -> dict[str, Any]:
        row = {
            "id": self._c_id,
            "checked_at": kwargs.pop("checked_at", None) or datetime.now(timezone.utc),
            **kwargs,
        }
        self._c_id += 1
        self.checks.append(row)
        return row

    def get_checks(self, monitor_id: int, limit: int = 100) -> list[dict[str, Any]]:
        rows = [c for c in self.checks if c["monitor_id"] == monitor_id]
        return list(reversed(rows))[:limit]

    def get_successful_checks(self, monitor_id: int, limit: int = 200) -> list[dict[str, Any]]:
        rows = [
            c
            for c in self.checks
            if c["monitor_id"] == monitor_id and c["ok"] and c["latency_ms"] is not None
        ]
        return list(reversed(rows))[:limit]

    def get_open_incident(self, monitor_id: int) -> dict[str, Any] | None:
        for inc in reversed(self.incidents):
            if inc["monitor_id"] == monitor_id and inc["ended_at"] is None:
                return inc
        return None

    def open_incident(self, *, monitor_id: int, reason: str, started_at: Any = None) -> dict[str, Any] | None:
        if self.get_open_incident(monitor_id) is not None:
            return None
        row = {
            "id": self._i_id,
            "monitor_id": monitor_id,
            "started_at": started_at or datetime.now(timezone.utc),
            "ended_at": None,
            "reason": reason,
        }
        self._i_id += 1
        self.incidents.append(row)
        return row

    def close_incident(self, *, monitor_id: int, ended_at: Any = None) -> dict[str, Any] | None:
        inc = self.get_open_incident(monitor_id)
        if inc is None:
            return None
        inc["ended_at"] = ended_at or datetime.now(timezone.utc)
        return inc

    def list_incidents(self, limit: int = 100) -> list[dict[str, Any]]:
        out = []
        for inc in reversed(self.incidents):
            m = self.monitors.get(inc["monitor_id"])
            if not m:
                continue
            out.append({**inc, "monitor_name": m["name"], "monitor_url": m["url"]})
        return out[:limit]


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    store = FakeStore()
    monkeypatch.setattr(db, "create_monitor", store.create_monitor)
    monkeypatch.setattr(db, "get_monitor", store.get_monitor)
    monkeypatch.setattr(db, "delete_monitor", store.delete_monitor)
    monkeypatch.setattr(db, "list_monitors_with_status", store.list_monitors_with_status)
    monkeypatch.setattr(db, "list_all_monitors", store.list_all_monitors)
    monkeypatch.setattr(db, "record_check", store.record_check)
    monkeypatch.setattr(db, "get_checks", store.get_checks)
    monkeypatch.setattr(db, "get_successful_checks", store.get_successful_checks)
    monkeypatch.setattr(db, "get_open_incident", store.get_open_incident)
    monkeypatch.setattr(db, "open_incident", store.open_incident)
    monkeypatch.setattr(db, "close_incident", store.close_incident)
    monkeypatch.setattr(db, "list_incidents", store.list_incidents)
    return store


def test_health_is_independent_of_database(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> None:
        raise RuntimeError("DB is down")

    monkeypatch.setattr(db, "get_connection", boom)
    with TestClient(app) as client:
        res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_dashboard_serves_html_with_pinned_chartjs() -> None:
    with TestClient(app) as client:
        res = client.get("/")
    assert res.status_code == 200
    assert "API Sentinel" in res.text
    assert "chart.js@4.4.7" in res.text


def test_protected_routes_reject_missing_or_wrong_api_key(fake_db: FakeStore) -> None:
    with TestClient(app) as client:
        assert client.post("/monitors", json={"name": "X", "url": "https://example.com"}).status_code == 401
        assert client.delete("/monitors/1").status_code == 401
        assert client.post("/flaky/mode", json={"mode": "fail"}).status_code == 401
        assert (
            client.post(
                "/flaky/mode",
                json={"mode": "fail"},
                headers={"x-api-key": "wrong"},
            ).status_code
            == 401
        )


def test_create_monitor_validates_ssrf_and_interval(
    fake_db: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        security,
        "resolve_host_ips",
        lambda host, port: [ipaddress.ip_address("93.184.216.34")],
    )
    with TestClient(app) as client:
        # Interval below minimum 10s
        bad_interval = client.post(
            "/monitors",
            json={"name": "Too fast", "url": "https://example.com", "interval_s": 5},
            headers=HEADERS,
        )
        assert bad_interval.status_code == 422

        # Blocked private/metadata IP
        ssrf = client.post(
            "/monitors",
            json={"name": "Bad", "url": "http://169.254.169.254/latest/meta-data/"},
            headers=HEADERS,
        )
        assert ssrf.status_code == 400

        # Valid creation
        ok = client.post(
            "/monitors",
            json={"name": "Example", "url": "https://example.com/health", "interval_s": 10},
            headers=HEADERS,
        )
        assert ok.status_code == 201
        monitor_id = ok.json()["id"]

        listed = client.get("/monitors")
        assert listed.status_code == 200
        assert len(listed.json()) == 1

        deleted = client.delete(f"/monitors/{monitor_id}", headers=HEADERS)
        assert deleted.status_code == 200
        assert client.get("/monitors").json() == []


def test_flaky_auto_and_protected_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLAKY_SLOW_SECONDS", "0.01")
    flaky_controller.mode = "auto"
    flaky_controller._counter = 0

    with TestClient(app) as client:
        # Auto mode produces both successes and failures (cycle: ok, ok, fail, slow)
        statuses = [client.get("/flaky").status_code for _ in range(4)]
        assert 200 in statuses
        assert 500 in statuses

        # Force fail
        assert client.post("/flaky/mode", json={"mode": "fail"}, headers=HEADERS).status_code == 200
        assert client.get("/flaky").status_code == 500
        assert client.get("/flaky/mode").json() == {"mode": "fail"}

        # Force ok
        assert client.post("/flaky/mode", json={"mode": "ok"}, headers=HEADERS).status_code == 200
        assert client.get("/flaky").status_code == 200

        # Reset to auto
        client.post("/flaky/mode", json={"mode": "auto"}, headers=HEADERS)


def test_incident_lifecycle_single_open_then_close(fake_db: FakeStore) -> None:
    monitor = fake_db.create_monitor(
        name="Failing API",
        url="https://example.com/fail",
        interval_s=10,
        expected_status=200,
        timeout_s=5.0,
        max_latency_ms=2000.0,
    )
    mid = monitor["id"]

    # 5 consecutive failures => must open exactly ONE incident
    for _ in range(5):
        fake_db.record_check(
            monitor_id=mid,
            status_code=500,
            latency_ms=120.0,
            ok=False,
            error="Unexpected status code: expected 200, got 500.",
        )
        detector.update_incident_for_monitor(mid)

    assert len(fake_db.incidents) == 1
    assert fake_db.incidents[0]["ended_at"] is None

    # 1 success => still open
    fake_db.record_check(monitor_id=mid, status_code=200, latency_ms=100.0, ok=True, error=None)
    detector.update_incident_for_monitor(mid)
    assert fake_db.incidents[0]["ended_at"] is None

    # 2nd consecutive success => closes the incident
    fake_db.record_check(monitor_id=mid, status_code=200, latency_ms=95.0, ok=True, error=None)
    detector.update_incident_for_monitor(mid)
    assert fake_db.incidents[0]["ended_at"] is not None


@pytest.mark.asyncio
async def test_scheduler_isolates_bad_monitor(
    fake_db: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    m_bad = fake_db.create_monitor(
        name="Bad",
        url="https://bad.example.com",
        interval_s=10,
        expected_status=200,
        timeout_s=2.0,
        max_latency_ms=1000.0,
    )
    m_good = fake_db.create_monitor(
        name="Good",
        url="https://good.example.com",
        interval_s=10,
        expected_status=200,
        timeout_s=2.0,
        max_latency_ms=1000.0,
    )

    async def fake_check(url: str, **kwargs: Any) -> dict[str, Any]:
        if "bad" in url:
            raise RuntimeError("Unexpected crash in check")
        return {"status_code": 200, "latency_ms": 42.0, "ok": True, "error": None}

    monkeypatch.setattr(scheduler, "check_endpoint", fake_check)

    sched = scheduler.MonitorScheduler()
    await sched.run_monitor_once(m_bad)
    await sched.run_monitor_once(m_good)

    assert len(fake_db.get_checks(m_good["id"])) == 1
    assert fake_db.get_checks(m_good["id"])[0]["ok"] is True
