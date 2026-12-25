"""Strict Web Push endpoint validation, SSRF defense, and redacted fingerprinting."""

from __future__ import annotations

import hashlib
import ipaddress
import socket
from urllib.parse import urlsplit

# Browser-vendor push service host suffixes (standards-based Web Push only, no arbitrary URLs).
ALLOWED_PUSH_HOST_SUFFIXES: tuple[str, ...] = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "updates.push.services.mozilla.com",
    ".push.apple.com",
    ".notify.windows.com",
    ".push.services.mozilla.com",
)

MAX_ENDPOINT_LEN = 2048
MAX_KEY_LEN = 256


class InvalidPushEndpoint(ValueError):
    """Raised when a push subscription endpoint violates security or format policy."""


def endpoint_hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def redact_endpoint(endpoint: str) -> str:
    return f"sha256:{endpoint_hash(endpoint)[:12]}"


def _host_allowed(hostname: str) -> bool:
    host = hostname.rstrip(".").lower()
    if not host:
        return False
    for suffix in ALLOWED_PUSH_HOST_SUFFIXES:
        if suffix.startswith("."):
            if host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == suffix:
            return True
    return False


def _is_forbidden_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_push_endpoint(
    endpoint: str,
    *,
    resolve_dns: bool = False,
) -> str:
    """Validate a Web Push subscription URL against scheme, host allowlist, and SSRF rules.

    Raises `InvalidPushEndpoint` for malformed URLs, credentials in URLs, non-HTTPS schemes,
    non-standard ports, unknown hosts, or private/loopback/link-local/metadata IP addresses.
    """
    clean = endpoint.strip()
    if not clean or len(clean) > MAX_ENDPOINT_LEN:
        raise InvalidPushEndpoint("Push endpoint length is invalid")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in clean):
        raise InvalidPushEndpoint("Push endpoint contains control characters")

    parsed = urlsplit(clean)
    if parsed.scheme.lower() != "https":
        raise InvalidPushEndpoint("Push endpoint must use HTTPS")
    if parsed.username or parsed.password:
        raise InvalidPushEndpoint("Push endpoint must not include credentials")
    if parsed.port not in (None, 443):
        raise InvalidPushEndpoint("Push endpoint must use standard HTTPS port 443")
    hostname = (parsed.hostname or "").rstrip(".").lower()
    if not hostname:
        raise InvalidPushEndpoint("Push endpoint missing hostname")

    # Reject raw IP literals unconditionally (metadata endpoints, loopback, RFC1918, etc.).
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise InvalidPushEndpoint("Push endpoint must use a supported push service hostname")

    if not _host_allowed(hostname):
        raise InvalidPushEndpoint("Push service hostname is not allowlisted")

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise InvalidPushEndpoint("Push endpoint hostname could not be resolved") from exc
        if not infos:
            raise InvalidPushEndpoint("Push endpoint hostname did not resolve")
        for info in infos:
            ip_str = info[4][0]
            try:
                addr = ipaddress.ip_address(ip_str)
            except ValueError as exc:
                raise InvalidPushEndpoint("Push endpoint resolved to invalid address") from exc
            if _is_forbidden_ip(addr):
                raise InvalidPushEndpoint("Push endpoint resolves to a forbidden address")

    return clean
