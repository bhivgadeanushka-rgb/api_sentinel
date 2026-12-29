"""Fault-isolated background scheduler for running API checks."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app import db, detector
from app.checker import check_endpoint
from app.config import get_settings

logger = logging.getLogger("api_sentinel.scheduler")


class MonitorScheduler:
    """Schedules periodic checks while isolating failures per monitor."""

    def __init__(self) -> None:
        self._last_run: dict[int, float] = {}
        self._in_flight: set[int] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._stop_event = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._loop_task is not None and not self._loop_task.done():
            return
        self._stop_event = asyncio.Event()
        self._loop_task = asyncio.create_task(self._run_loop(), name="sentinel-scheduler")
        logger.info("Monitor scheduler started.")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._loop_task is not None:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        if self._tasks:
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
        logger.info("Monitor scheduler stopped.")

    async def run_monitor_once(self, monitor: dict[str, Any]) -> None:
        """Check one monitor, save result, and evaluate incidents without throwing."""
        monitor_id = int(monitor["id"])
        try:
            result = await check_endpoint(
                monitor["url"],
                expected_status=int(monitor["expected_status"]),
                timeout_s=float(monitor["timeout_s"]),
                max_latency_ms=(
                    float(monitor["max_latency_ms"])
                    if monitor.get("max_latency_ms") is not None
                    else None
                ),
            )
            await asyncio.to_thread(
                db.record_check,
                monitor_id=monitor_id,
                status_code=result["status_code"],
                latency_ms=result["latency_ms"],
                ok=bool(result["ok"]),
                error=result["error"],
            )
            await asyncio.to_thread(detector.update_incident_for_monitor, monitor_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unhandled error while checking monitor id=%s", monitor_id)
        finally:
            self._in_flight.discard(monitor_id)

    async def tick(self) -> None:
        """Inspect all monitors and launch checks for any that are due."""
        try:
            monitors = await asyncio.to_thread(db.list_all_monitors)
        except Exception:
            logger.exception("Failed to load monitors from database during scheduler tick.")
            return

        active_ids = {int(m["id"]) for m in monitors}
        # Clean up tracking entries for deleted monitors.
        for known_id in list(self._last_run):
            if known_id not in active_ids:
                self._last_run.pop(known_id, None)

        now = time.monotonic()
        for monitor in monitors:
            monitor_id = int(monitor["id"])
            if monitor_id in self._in_flight:
                continue
            interval_s = max(10, int(monitor["interval_s"]))
            last = self._last_run.get(monitor_id)
            if last is not None and (now - last) < interval_s:
                continue

            self._last_run[monitor_id] = now
            self._in_flight.add(monitor_id)
            task = asyncio.create_task(self.run_monitor_once(monitor))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _run_loop(self) -> None:
        tick_seconds = get_settings().scheduler_tick_seconds
        while not self._stop_event.is_set():
            await self.tick()
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=tick_seconds)
            except asyncio.TimeoutError:
                continue


scheduler = MonitorScheduler()
