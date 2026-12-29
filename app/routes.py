"""FastAPI route definitions for API Sentinel."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app import db, detector
from app.config import get_settings
from app.security import UnsafeURLError, require_api_key, validate_target_url

router = APIRouter()

FlakyMode = Literal["auto", "ok", "fail", "slow"]


class FlakyController:
    """In-memory controller for the built-in /flaky demo target."""

    def __init__(self) -> None:
        self.mode: FlakyMode = "auto"
        self._counter = 0

    def next_auto_outcome(self) -> str:
        # Predictable cycle: ok, ok, fail, slow -> guarantees both up and down checks.
        sequence = ("ok", "ok", "fail", "slow")
        outcome = sequence[self._counter % len(sequence)]
        self._counter += 1
        return outcome


flaky_controller = FlakyController()


class MonitorCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    url: str = Field(..., min_length=1, max_length=2000)
    interval_s: int = Field(default=30, ge=10, le=86400)
    expected_status: int = Field(default=200, ge=100, le=599)
    timeout_s: float = Field(default=5.0, gt=0, le=60)
    max_latency_ms: float | None = Field(default=2000.0, gt=0, le=60000)


class FlakyModeUpdate(BaseModel):
    mode: FlakyMode


def _serialize_monitor(row: dict[str, Any]) -> dict[str, Any]:
    last_ok = row.get("last_ok")
    if last_ok is True:
        monitor_status = "up"
    elif last_ok is False:
        monitor_status = "down"
    else:
        monitor_status = "pending"

    return {
        "id": row["id"],
        "name": row["name"],
        "url": row["url"],
        "interval_s": row["interval_s"],
        "expected_status": row["expected_status"],
        "timeout_s": row["timeout_s"],
        "max_latency_ms": row["max_latency_ms"],
        "created_at": row["created_at"],
        "status": monitor_status,
        "last_checked_at": row.get("last_checked_at"),
        "last_status_code": row.get("last_status_code"),
        "last_latency_ms": row.get("last_latency_ms"),
        "last_ok": last_ok,
        "last_error": row.get("last_error"),
        "has_open_incident": bool(row.get("has_open_incident", False)),
    }


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness check independent of the database."""
    return {"status": "ok"}


@router.get("/flaky")
async def flaky_endpoint(response: Response) -> dict[str, Any]:
    """Built-in demo endpoint that alternates or obeys the protected mode switch."""
    mode = flaky_controller.mode
    outcome = flaky_controller.next_auto_outcome() if mode == "auto" else mode

    if outcome == "fail":
        response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        return {"ok": False, "mode": mode, "outcome": "fail", "detail": "Simulated failure"}

    if outcome == "slow":
        await asyncio.sleep(get_settings().flaky_slow_seconds)
        return {"ok": True, "mode": mode, "outcome": "slow"}

    return {"ok": True, "mode": mode, "outcome": "ok"}


@router.get("/flaky/mode")
def get_flaky_mode() -> dict[str, str]:
    """Return the current /flaky demo switch mode."""
    return {"mode": flaky_controller.mode}


@router.post("/flaky/mode", dependencies=[Depends(require_api_key)])
def set_flaky_mode(payload: FlakyModeUpdate) -> dict[str, str]:
    """Protected switch to force /flaky to succeed, fail, respond slowly, or cycle."""
    flaky_controller.mode = payload.mode
    return {"mode": flaky_controller.mode}


@router.get("/monitors")
async def list_monitors() -> list[dict[str, Any]]:
    rows = await asyncio.to_thread(db.list_monitors_with_status)
    return [_serialize_monitor(row) for row in rows]


@router.post(
    "/monitors",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
)
async def create_monitor(payload: MonitorCreate) -> dict[str, Any]:
    name = payload.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Monitor name cannot be blank.",
        )

    try:
        safe_url = await asyncio.to_thread(validate_target_url, payload.url)
    except UnsafeURLError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    row = await asyncio.to_thread(
        db.create_monitor,
        name=name,
        url=safe_url,
        interval_s=payload.interval_s,
        expected_status=payload.expected_status,
        timeout_s=payload.timeout_s,
        max_latency_ms=payload.max_latency_ms,
    )
    return _serialize_monitor(row)


@router.delete(
    "/monitors/{monitor_id}",
    dependencies=[Depends(require_api_key)],
)
async def delete_monitor(monitor_id: int) -> dict[str, Any]:
    deleted = await asyncio.to_thread(db.delete_monitor, monitor_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found.",
        )
    return {"deleted": True, "id": monitor_id}


@router.get("/monitors/{monitor_id}/checks")
async def get_monitor_checks(
    monitor_id: int,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    monitor = await asyncio.to_thread(db.get_monitor, monitor_id)
    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found.",
        )
    return await asyncio.to_thread(db.get_checks, monitor_id, limit=limit)


@router.get("/monitors/{monitor_id}/anomaly")
async def get_monitor_anomaly(monitor_id: int) -> dict[str, Any]:
    monitor = await asyncio.to_thread(db.get_monitor, monitor_id)
    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found.",
        )
    return await asyncio.to_thread(detector.analyze_monitor_anomaly, monitor_id)


@router.get("/incidents")
async def list_incidents(
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return await asyncio.to_thread(db.list_incidents, limit=limit)
