"""Tests for incident rules and Isolation Forest anomaly detection."""

from __future__ import annotations

from app.detector import detect_latency_anomaly, evaluate_incident_state


def test_incident_does_not_open_before_three_failures() -> None:
    checks = [{"ok": False, "error": "500"}, {"ok": False, "error": "500"}]
    assert evaluate_incident_state(checks, has_open_incident=False) == (None, None)


def test_incident_opens_on_three_consecutive_failures() -> None:
    checks = [
        {"ok": False, "error": "timeout"},
        {"ok": False, "error": "500"},
        {"ok": False, "error": "500"},
    ]
    action, reason = evaluate_incident_state(checks, has_open_incident=False)
    assert action == "open"
    assert reason is not None
    assert "timeout" in reason


def test_incident_does_not_open_duplicate() -> None:
    checks = [{"ok": False, "error": "500"}] * 5
    assert evaluate_incident_state(checks, has_open_incident=True) == (None, None)


def test_incident_does_not_close_after_one_success() -> None:
    checks = [{"ok": True, "error": None}, {"ok": False, "error": "500"}]
    assert evaluate_incident_state(checks, has_open_incident=True) == (None, None)


def test_incident_closes_after_two_consecutive_successes() -> None:
    checks = [{"ok": True, "error": None}, {"ok": True, "error": None}]
    assert evaluate_incident_state(checks, has_open_incident=True) == ("close", None)


def test_anomaly_requires_30_past_samples_excluding_latest() -> None:
    # 30 total readings => 1 latest + 29 past samples => still "not enough data"
    latencies = [100.0] * 30
    res = detect_latency_anomaly(latencies, min_samples=30)
    assert res["status"] == "not enough data"
    assert res["sample_count"] == 29
    assert res["is_anomaly"] is False


def test_anomaly_normal_latency() -> None:
    # 35 normal past readings around 100ms, latest is 102ms
    past = [98.0 + (i % 6) for i in range(35)]
    res = detect_latency_anomaly([102.0] + past, min_samples=30)
    assert res["status"] == "normal"
    assert res["is_anomaly"] is False
    assert res["sample_count"] == 35


def test_anomaly_detects_extreme_spike_excluding_latest() -> None:
    # 35 normal past readings around 100ms, latest is an extreme 1800ms spike
    past = [95.0 + (i % 10) for i in range(35)]
    res = detect_latency_anomaly([1800.0] + past, min_samples=30)
    assert res["status"] == "anomaly"
    assert res["is_anomaly"] is True
    assert res["sample_count"] == 35
    assert res["latest_latency_ms"] == 1800.0


def test_anomaly_handles_constant_baseline_spike_and_normal() -> None:
    past = [50.0] * 35
    assert detect_latency_anomaly([50.0] + past, min_samples=30)["status"] == "normal"
    assert detect_latency_anomaly([1500.0] + past, min_samples=30)["status"] == "anomaly"
