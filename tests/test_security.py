"""Tests for API key verification and SSRF URL/IP protection."""

from __future__ import annotations

import ipaddress

import pytest

from app import security


def test_allows_public_https_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security,
        "resolve_host_ips",
        lambda host, port: [ipaddress.ip_address("93.184.216.34")],
    )
    assert security.validate_target_url("https://example.com/health") == "https://example.com/health"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "ftp://example.com/file",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://user:pass@example.com/",
        "http://127.0.0.1:9000/secret",
        "http://10.0.0.1/internal",
        "http://172.16.0.5/internal",
        "http://192.168.1.1/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://100.64.0.1/",
        "http://127.0.0.1:8000/monitors",
        "http://127.0.0.1:9999/flaky",
    ],
)
def test_blocks_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(security.UnsafeURLError):
        security.validate_target_url(bad_url)


def test_blocks_hostname_resolving_to_private_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security,
        "resolve_host_ips",
        lambda host, port: [
            ipaddress.ip_address("93.184.216.34"),
            ipaddress.ip_address("10.0.0.8"),
        ],
    )
    with pytest.raises(security.UnsafeURLError):
        security.validate_target_url("https://dual.example.com/")


def test_allows_self_flaky_exception() -> None:
    assert security.validate_target_url("http://127.0.0.1:8000/flaky") == "http://127.0.0.1:8000/flaky"
    assert security.validate_target_url("http://localhost:8000/flaky") == "http://localhost:8000/flaky"


def test_disallows_self_flaky_when_disabled() -> None:
    with pytest.raises(security.UnsafeURLError):
        security.validate_target_url("http://127.0.0.1:8000/flaky", allow_self_flaky=False)


def test_allows_render_external_flaky_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SELF_BASE_URL", "https://api-sentinel.onrender.com")
    assert (
        security.validate_target_url("https://api-sentinel.onrender.com/flaky")
        == "https://api-sentinel.onrender.com/flaky"
    )
    with pytest.raises(security.UnsafeURLError):
        security.validate_target_url("https://api-sentinel.onrender.com/incidents")
