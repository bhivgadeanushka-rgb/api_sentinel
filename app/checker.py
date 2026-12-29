"""Async HTTP API checker with manual SSRF-safe redirect handling."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import urljoin

import httpx

from app.config import get_settings
from app.security import UnsafeURLError, validate_target_url

REDIRECT_STATUSES = {301, 302, 303, 307, 308}


async def check_endpoint(
    url: str,
    *,
    expected_status: int = 200,
    timeout_s: float = 5.0,
    max_latency_ms: float | None = 2000.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Perform a single async HTTP GET check with SSRF validation on every hop."""
    settings = get_settings()
    current_url = url
    max_redirects = settings.max_redirects
    start = time.perf_counter()

    client_timeout = httpx.Timeout(timeout_s)

    try:
        async with httpx.AsyncClient(
            follow_redirects=False,
            timeout=client_timeout,
            transport=transport,
            headers={"User-Agent": "API-Sentinel/1.0"},
        ) as client:
            for hop in range(max_redirects + 1):
                # Allow this app's own /flaky only on the initial request, never via redirect.
                await asyncio.to_thread(
                    validate_target_url,
                    current_url,
                    allow_self_flaky=(hop == 0),
                )

                response = await client.get(current_url)

                if response.status_code in REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        break
                    if hop >= max_redirects:
                        latency_ms = round((time.perf_counter() - start) * 1000, 2)
                        return {
                            "status_code": response.status_code,
                            "latency_ms": latency_ms,
                            "ok": False,
                            "error": f"Too many redirects (exceeded {max_redirects}).",
                        }
                    current_url = urljoin(current_url, location)
                    continue

                latency_ms = round((time.perf_counter() - start) * 1000, 2)
                code = response.status_code

                if code != expected_status:
                    return {
                        "status_code": code,
                        "latency_ms": latency_ms,
                        "ok": False,
                        "error": f"Unexpected status code: expected {expected_status}, got {code}.",
                    }

                if max_latency_ms is not None and latency_ms > max_latency_ms:
                    return {
                        "status_code": code,
                        "latency_ms": latency_ms,
                        "ok": False,
                        "error": f"High latency: {latency_ms:.1f} ms > {max_latency_ms:.1f} ms.",
                    }

                return {
                    "status_code": code,
                    "latency_ms": latency_ms,
                    "ok": True,
                    "error": None,
                }

    except UnsafeURLError as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "status_code": None,
            "latency_ms": latency_ms,
            "ok": False,
            "error": f"Blocked unsafe URL: {exc}",
        }
    except httpx.TimeoutException:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "status_code": None,
            "latency_ms": latency_ms,
            "ok": False,
            "error": f"Request timed out after {timeout_s}s.",
        }
    except httpx.RequestError as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "status_code": None,
            "latency_ms": latency_ms,
            "ok": False,
            "error": f"Connection error: {exc.__class__.__name__}",
        }
    except Exception as exc:  # Safety net so one weird monitor cannot crash the scheduler.
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "status_code": None,
            "latency_ms": latency_ms,
            "ok": False,
            "error": f"Check error: {exc.__class__.__name__}",
        }

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    return {
        "status_code": None,
        "latency_ms": latency_ms,
        "ok": False,
        "error": f"Too many redirects (exceeded {max_redirects}).",
    }
