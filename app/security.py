"""Security helpers: API key verification and SSRF protection."""

from __future__ import annotations

import ipaddress
import secrets
import socket
from urllib.parse import urlparse

from fastapi import Header, HTTPException, status

from app.config import get_settings

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost"}


class UnsafeURLError(ValueError):
    """Raised when a URL fails scheme, syntax, or SSRF IP checks."""


def require_api_key(
    x_api_key: str | None = Header(default=None, alias="x-api-key"),
) -> None:
    """FastAPI dependency protecting mutating endpoints with x-api-key."""
    configured_key = get_settings().api_key
    if not configured_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server API_KEY is not configured.",
        )
    if not x_api_key or not secrets.compare_digest(x_api_key, configured_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing x-api-key header.",
        )


def _effective_port(scheme: str, port: int | None) -> int:
    if port is not None:
        return port
    return 443 if scheme == "https" else 80


def is_self_flaky_url(url: str, self_base_url: str | None = None) -> bool:
    """Return True only if url points to this app's own /flaky endpoint."""
    try:
        target = urlparse(url)
        base_str = (self_base_url or get_settings().self_base_url).rstrip("/")
        base = urlparse(base_str)
    except ValueError:
        return False

    if target.scheme not in {"http", "https"} or base.scheme not in {"http", "https"}:
        return False
    if target.username or target.password:
        return False
    if target.path.rstrip("/") != "/flaky":
        return False
    if not target.hostname or not base.hostname:
        return False

    target_port = _effective_port(target.scheme, target.port)
    base_port = _effective_port(base.scheme, base.port)
    if target.scheme != base.scheme or target_port != base_port:
        return False

    target_host = target.hostname.lower()
    base_host = base.hostname.lower()
    if target_host == base_host:
        return True

    # Convenience for local demos: allow localhost <-> 127.0.0.1 when self is loopback.
    if base_host in LOOPBACK_HOSTS and target_host in LOOPBACK_HOSTS:
        return True

    return False


def is_blocked_ip(ip: IPAddress) -> bool:
    """Return True for private, loopback, link-local, multicast, reserved, or CGNAT IPs."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True

    if isinstance(ip, ipaddress.IPv4Address) and ip in CGNAT_NETWORK:
        return True

    return False


def resolve_host_ips(hostname: str, port: int) -> list[IPAddress]:
    """Resolve hostname to IPv4/IPv6 addresses using the system resolver."""
    try:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve hostname '{hostname}'.") from exc

    ips: list[IPAddress] = []
    seen: set[str] = set()
    for entry in addr_info:
        raw_ip = entry[4][0]
        if raw_ip in seen:
            continue
        seen.add(raw_ip)
        try:
            ips.append(ipaddress.ip_address(raw_ip))
        except ValueError as exc:
            raise UnsafeURLError(f"Invalid resolved IP address: {raw_ip}") from exc

    if not ips:
        raise UnsafeURLError(f"Hostname '{hostname}' did not resolve to any IP address.")
    return ips


def validate_target_url(
    url: str,
    *,
    allow_self_flaky: bool = True,
    self_base_url: str | None = None,
) -> str:
    """Validate scheme, syntax, and resolved IP addresses for SSRF safety."""
    cleaned = url.strip()
    if not cleaned:
        raise UnsafeURLError("URL cannot be empty.")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise UnsafeURLError("URL contains invalid whitespace or control characters.")

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeURLError("Only http and https URLs are allowed.")
    if not parsed.hostname:
        raise UnsafeURLError("URL must include a hostname.")
    if parsed.username or parsed.password:
        raise UnsafeURLError("URLs with embedded credentials are not allowed.")

    if allow_self_flaky and is_self_flaky_url(cleaned, self_base_url=self_base_url):
        return cleaned

    port = _effective_port(parsed.scheme, parsed.port)
    hostname = parsed.hostname

    # Check literal IPs directly; otherwise resolve DNS and inspect every returned IP.
    try:
        literal_ip = ipaddress.ip_address(hostname)
        ips: list[IPAddress] = [literal_ip]
    except ValueError:
        ips = resolve_host_ips(hostname, port)

    for ip in ips:
        if is_blocked_ip(ip):
            raise UnsafeURLError(f"Blocked disallowed target IP address ({ip}).")

    return cleaned
