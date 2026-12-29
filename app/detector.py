"""Incident state machine and Isolation Forest latency anomaly detection."""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.ensemble import IsolationForest

from app import db
from app.config import get_settings


def evaluate_incident_state(
    recent_checks: list[dict[str, Any]],
    *,
    has_open_incident: bool,
    failures_to_open: int = 3,
    successes_to_close: int = 2,
) -> tuple[str | None, str | None]:
    """Decide whether to open, close, or leave a monitor's incident state unchanged.

    Expects `recent_checks` ordered newest-first.
    Returns (action, reason) where action is "open", "close", or None.
    """
    if not has_open_incident:
        if len(recent_checks) >= failures_to_open:
            window = recent_checks[:failures_to_open]
            if all(not bool(item["ok"]) for item in window):
                latest_error = window[0].get("error") or "check failed"
                reason = f"{failures_to_open} consecutive failures (latest: {latest_error})"
                return ("open", reason)
        return (None, None)

    if len(recent_checks) >= successes_to_close:
        window = recent_checks[:successes_to_close]
        if all(bool(item["ok"]) for item in window):
            return ("close", None)

    return (None, None)


def update_incident_for_monitor(monitor_id: int) -> dict[str, Any] | None:
    """Inspect a monitor's recent checks and open or close an incident if rules match."""
    settings = get_settings()
    lookback = max(settings.failures_to_open_incident, settings.successes_to_close_incident)
    recent_checks = db.get_checks(monitor_id, limit=lookback)
    open_inc = db.get_open_incident(monitor_id)

    action, reason = evaluate_incident_state(
        recent_checks,
        has_open_incident=open_inc is not None,
        failures_to_open=settings.failures_to_open_incident,
        successes_to_close=settings.successes_to_close_incident,
    )

    if action == "open" and reason:
        return db.open_incident(monitor_id=monitor_id, reason=reason)
    if action == "close":
        return db.close_incident(monitor_id=monitor_id)
    return None


def detect_latency_anomaly(
    successful_latencies_newest_first: list[float],
    *,
    min_samples: int = 30,
) -> dict[str, Any]:
    """Run Isolation Forest on past successful latencies, excluding the latest reading."""
    if not successful_latencies_newest_first:
        return {
            "status": "not enough data",
            "is_anomaly": False,
            "sample_count": 0,
            "min_samples": min_samples,
            "latest_latency_ms": None,
            "score": None,
            "baseline_mean_ms": None,
            "baseline_std_ms": None,
            "message": f"No successful checks yet. Need at least {min_samples} past successful checks.",
        }

    latest_latency = float(successful_latencies_newest_first[0])
    # Strictly exclude the value being tested from the training set.
    history = [float(v) for v in successful_latencies_newest_first[1:]]

    if len(history) < min_samples:
        return {
            "status": "not enough data",
            "is_anomaly": False,
            "sample_count": len(history),
            "min_samples": min_samples,
            "latest_latency_ms": round(latest_latency, 2),
            "score": None,
            "baseline_mean_ms": None,
            "baseline_std_ms": None,
            "message": (
                f"Not enough data: have {len(history)} past successful checks, "
                f"need at least {min_samples}."
            ),
        }

    train_arr = np.array(history, dtype=float).reshape(-1, 1)
    baseline_mean = float(np.mean(train_arr))
    baseline_std = float(np.std(train_arr))

    model = IsolationForest(
        n_estimators=100,
        contamination=0.05,
        random_state=42,
    )
    model.fit(train_arr)

    point = np.array([[latest_latency]], dtype=float)
    prediction = int(model.predict(point)[0])  # -1 = anomaly, 1 = normal
    score = float(model.decision_function(point)[0])
    is_anomaly = prediction == -1

    # On flat or tied-edge 1D baselines, Isolation Forest can score an extreme
    # out-of-range spike at the boundary (0.0). Guard against that false negative.
    if not is_anomaly and score <= 0.0:
        high_threshold = max(baseline_mean + 4.0 * baseline_std, baseline_mean * 2.0)
        if latest_latency > high_threshold:
            is_anomaly = True

    if is_anomaly:
        message = (
            f"Unusual latency detected: {latest_latency:.1f} ms "
            f"(baseline mean {baseline_mean:.1f} ms)."
        )
    else:
        message = (
            f"Latency looks normal: {latest_latency:.1f} ms "
            f"(baseline mean {baseline_mean:.1f} ms)."
        )

    return {
        "status": "anomaly" if is_anomaly else "normal",
        "is_anomaly": is_anomaly,
        "sample_count": len(history),
        "min_samples": min_samples,
        "latest_latency_ms": round(latest_latency, 2),
        "score": round(score, 4),
        "baseline_mean_ms": round(baseline_mean, 2),
        "baseline_std_ms": round(baseline_std, 2),
        "message": message,
    }


def analyze_monitor_anomaly(monitor_id: int) -> dict[str, Any]:
    """Load successful check latencies for a monitor and run anomaly detection."""
    settings = get_settings()
    rows = db.get_successful_checks(monitor_id, limit=200)
    latencies = [float(row["latency_ms"]) for row in rows if row.get("latency_ms") is not None]
    result = detect_latency_anomaly(latencies, min_samples=settings.anomaly_min_samples)
    result["monitor_id"] = monitor_id
    return result
