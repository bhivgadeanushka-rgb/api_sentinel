"""PostgreSQL database layer using psycopg 3."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS monitors (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    interval_s INTEGER NOT NULL DEFAULT 30 CHECK (interval_s >= 10),
    expected_status INTEGER NOT NULL DEFAULT 200 CHECK (expected_status BETWEEN 100 AND 599),
    timeout_s DOUBLE PRECISION NOT NULL DEFAULT 5.0 CHECK (timeout_s > 0 AND timeout_s <= 60),
    max_latency_ms DOUBLE PRECISION CHECK (max_latency_ms IS NULL OR max_latency_ms > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS checks (
    id BIGSERIAL PRIMARY KEY,
    monitor_id BIGINT NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status_code INTEGER,
    latency_ms DOUBLE PRECISION,
    ok BOOLEAN NOT NULL,
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_checks_monitor_checked_at
    ON checks (monitor_id, checked_at DESC);

CREATE TABLE IF NOT EXISTS incidents (
    id BIGSERIAL PRIMARY KEY,
    monitor_id BIGINT NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at TIMESTAMPTZ,
    reason TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_incidents_one_open_per_monitor
    ON incidents (monitor_id)
    WHERE ended_at IS NULL;
"""


@contextmanager
def get_connection() -> Iterator[psycopg.Connection[dict[str, Any]]]:
    """Open a short-lived PostgreSQL connection with dict rows."""
    database_url = get_settings().database_url
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is not set.")
    with psycopg.connect(database_url, row_factory=dict_row, connect_timeout=10) as conn:
        yield conn


def init_db() -> None:
    """Create tables and indexes if they do not exist."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
        conn.commit()


def list_monitors_with_status() -> list[dict[str, Any]]:
    """Return all monitors along with their latest check and open incident flag."""
    sql = """
    SELECT
        m.id,
        m.name,
        m.url,
        m.interval_s,
        m.expected_status,
        m.timeout_s,
        m.max_latency_ms,
        m.created_at,
        c.checked_at AS last_checked_at,
        c.status_code AS last_status_code,
        c.latency_ms AS last_latency_ms,
        c.ok AS last_ok,
        c.error AS last_error,
        EXISTS (
            SELECT 1 FROM incidents i
            WHERE i.monitor_id = m.id AND i.ended_at IS NULL
        ) AS has_open_incident
    FROM monitors m
    LEFT JOIN LATERAL (
        SELECT checked_at, status_code, latency_ms, ok, error
        FROM checks
        WHERE monitor_id = m.id
        ORDER BY checked_at DESC, id DESC
        LIMIT 1
    ) c ON TRUE
    ORDER BY m.id ASC
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return list(cur.fetchall())


def list_all_monitors() -> list[dict[str, Any]]:
    """Return raw monitor rows for the scheduler."""
    sql = """
    SELECT id, name, url, interval_s, expected_status, timeout_s, max_latency_ms, created_at
    FROM monitors
    ORDER BY id ASC
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return list(cur.fetchall())


def get_monitor(monitor_id: int) -> dict[str, Any] | None:
    """Fetch a single monitor by ID."""
    sql = """
    SELECT id, name, url, interval_s, expected_status, timeout_s, max_latency_ms, created_at
    FROM monitors
    WHERE id = %s
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (monitor_id,))
            return cur.fetchone()


def create_monitor(
    *,
    name: str,
    url: str,
    interval_s: int,
    expected_status: int,
    timeout_s: float,
    max_latency_ms: float | None,
) -> dict[str, Any]:
    """Insert a new monitor and return the created row."""
    sql = """
    INSERT INTO monitors (name, url, interval_s, expected_status, timeout_s, max_latency_ms)
    VALUES (%s, %s, %s, %s, %s, %s)
    RETURNING id, name, url, interval_s, expected_status, timeout_s, max_latency_ms, created_at
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (name, url, interval_s, expected_status, timeout_s, max_latency_ms),
            )
            row = cur.fetchone()
        conn.commit()
    assert row is not None
    return row


def delete_monitor(monitor_id: int) -> bool:
    """Delete a monitor and cascade its checks and incidents. Returns True if deleted."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM monitors WHERE id = %s", (monitor_id,))
            deleted = cur.rowcount > 0
        conn.commit()
    return deleted


def record_check(
    *,
    monitor_id: int,
    status_code: int | None,
    latency_ms: float | None,
    ok: bool,
    error: str | None,
    checked_at: datetime | None = None,
) -> dict[str, Any]:
    """Insert a check result row."""
    ts = checked_at or datetime.now(timezone.utc)
    sql = """
    INSERT INTO checks (monitor_id, checked_at, status_code, latency_ms, ok, error)
    VALUES (%s, %s, %s, %s, %s, %s)
    RETURNING id, monitor_id, checked_at, status_code, latency_ms, ok, error
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (monitor_id, ts, status_code, latency_ms, ok, error))
            row = cur.fetchone()
        conn.commit()
    assert row is not None
    return row


def get_checks(monitor_id: int, limit: int = 100) -> list[dict[str, Any]]:
    """Return checks for a monitor, newest first."""
    safe_limit = max(1, min(limit, 500))
    sql = """
    SELECT id, monitor_id, checked_at, status_code, latency_ms, ok, error
    FROM checks
    WHERE monitor_id = %s
    ORDER BY checked_at DESC, id DESC
    LIMIT %s
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (monitor_id, safe_limit))
            return list(cur.fetchall())


def get_successful_checks(monitor_id: int, limit: int = 200) -> list[dict[str, Any]]:
    """Return recent successful checks with latency values, newest first."""
    safe_limit = max(1, min(limit, 500))
    sql = """
    SELECT id, monitor_id, checked_at, status_code, latency_ms, ok, error
    FROM checks
    WHERE monitor_id = %s AND ok = TRUE AND latency_ms IS NOT NULL
    ORDER BY checked_at DESC, id DESC
    LIMIT %s
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (monitor_id, safe_limit))
            return list(cur.fetchall())


def get_open_incident(monitor_id: int) -> dict[str, Any] | None:
    """Return the active (unclosed) incident for a monitor, if any."""
    sql = """
    SELECT id, monitor_id, started_at, ended_at, reason
    FROM incidents
    WHERE monitor_id = %s AND ended_at IS NULL
    ORDER BY started_at DESC, id DESC
    LIMIT 1
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (monitor_id,))
            return cur.fetchone()


def open_incident(
    *,
    monitor_id: int,
    reason: str,
    started_at: datetime | None = None,
) -> dict[str, Any] | None:
    """Open an incident only if none is currently open for this monitor."""
    ts = started_at or datetime.now(timezone.utc)
    sql = """
    INSERT INTO incidents (monitor_id, started_at, reason)
    VALUES (%s, %s, %s)
    ON CONFLICT (monitor_id) WHERE ended_at IS NULL DO NOTHING
    RETURNING id, monitor_id, started_at, ended_at, reason
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (monitor_id, ts, reason))
            row = cur.fetchone()
        conn.commit()
    return row


def close_incident(
    *,
    monitor_id: int,
    ended_at: datetime | None = None,
) -> dict[str, Any] | None:
    """Close the active incident for a monitor, if one exists."""
    ts = ended_at or datetime.now(timezone.utc)
    sql = """
    UPDATE incidents
    SET ended_at = %s
    WHERE monitor_id = %s AND ended_at IS NULL
    RETURNING id, monitor_id, started_at, ended_at, reason
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (ts, monitor_id))
            row = cur.fetchone()
        conn.commit()
    return row


def list_incidents(limit: int = 100) -> list[dict[str, Any]]:
    """List incidents joined with monitor name and URL, newest first."""
    safe_limit = max(1, min(limit, 500))
    sql = """
    SELECT
        i.id,
        i.monitor_id,
        m.name AS monitor_name,
        m.url AS monitor_url,
        i.started_at,
        i.ended_at,
        i.reason
    FROM incidents i
    JOIN monitors m ON m.id = i.monitor_id
    ORDER BY i.started_at DESC, i.id DESC
    LIMIT %s
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (safe_limit,))
            return list(cur.fetchall())
