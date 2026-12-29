"""Tests for async HTTP checking and redirect SSRF validation."""

from __future__ import annotations

import ipaddress

import httpx
import pytest

from app import checker, security


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security,
        "resolve_host_ips",
        lambda host, port: [ipaddress.ip_address("93.184.216.34")],
    )


@pytest.mark.asyncio
async def test_check_success(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))
    result = await checker.check_endpoint(
        "https://example.com/ok",
        expected_status=200,
        max_latency_ms=5000,
        transport=transport,
    )
    assert result["ok"] is True
    assert result["status_code"] == 200
    assert result["error"] is None
    assert result["latency_ms"] is not None


@pytest.mark.asyncio
async def test_check_fails_on_wrong_status(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)
    transport = httpx.MockTransport(lambda req: httpx.Response(503))
    result = await checker.check_endpoint(
        "https://example.com/down",
        expected_status=200,
        transport=transport,
    )
    assert result["ok"] is False
    assert result["status_code"] == 503
    assert "503" in result["error"]


@pytest.mark.asyncio
async def test_check_fails_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)

    def raise_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    transport = httpx.MockTransport(raise_timeout)
    result = await checker.check_endpoint(
        "https://example.com/slow",
        timeout_s=1.0,
        transport=transport,
    )
    assert result["ok"] is False
    assert result["status_code"] is None
    assert "timed out" in result["error"].lower()


@pytest.mark.asyncio
async def test_check_fails_on_connection_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)

    def raise_conn(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    transport = httpx.MockTransport(raise_conn)
    result = await checker.check_endpoint("https://example.com/err", transport=transport)
    assert result["ok"] is False
    assert result["status_code"] is None
    assert "connection error" in result["error"].lower()


@pytest.mark.asyncio
async def test_check_fails_on_high_latency(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)
    transport = httpx.MockTransport(lambda req: httpx.Response(200))
    result = await checker.check_endpoint(
        "https://example.com/fast",
        max_latency_ms=0.0001,
        transport=transport,
    )
    assert result["ok"] is False
    assert "latency" in result["error"].lower()


@pytest.mark.asyncio
async def test_blocks_redirect_to_private_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    transport = httpx.MockTransport(handler)
    result = await checker.check_endpoint("https://example.com/redir", transport=transport)
    assert result["ok"] is False
    assert "blocked unsafe url" in result["error"].lower()


@pytest.mark.asyncio
async def test_blocks_redirect_to_self_flaky(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/flaky"})

    transport = httpx.MockTransport(handler)
    result = await checker.check_endpoint("https://example.com/bounce", transport=transport)
    assert result["ok"] is False
    assert "blocked unsafe url" in result["error"].lower()


@pytest.mark.asyncio
async def test_follows_safe_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/start":
            return httpx.Response(302, headers={"Location": "https://example.com/final"})
        return httpx.Response(200)

    transport = httpx.MockTransport(handler)
    result = await checker.check_endpoint("https://example.com/start", transport=transport)
    assert result["ok"] is True
    assert result["status_code"] == 200
