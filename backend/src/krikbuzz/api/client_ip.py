"""Work out the real client address without believing spoofable headers."""

import ipaddress
from collections.abc import Sequence

from starlette.requests import Request

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(entries: Sequence[str]) -> tuple[Network, ...]:
    return tuple(ipaddress.ip_network(entry, strict=False) for entry in entries)


def _inside(address: str, networks: Sequence[Network]) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in network for network in networks)


def client_ip(request: Request, trusted: Sequence[Network]) -> str:
    """The TCP peer, unless that peer is a trusted proxy; then the nearest address in
    X-Forwarded-For that is not itself a trusted proxy (read right to left, because only
    the proxies we trust append the entries on the right)."""
    peer = request.client.host if request.client else "unknown"
    if not trusted or not _inside(peer, trusted):
        return peer
    header = request.headers.get("x-forwarded-for", "")
    for candidate in reversed([part.strip() for part in header.split(",") if part.strip()]):
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            return peer  # malformed header: do not guess
        if not _inside(candidate, trusted):
            return candidate
    return peer
