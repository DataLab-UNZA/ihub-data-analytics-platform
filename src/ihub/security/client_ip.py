"""The client's real address, read through proxies the app trusts (ADR-030).

Browsers reach the API through Nginx and the Next.js server, so the API's peer is always
the web container. Nginx appends the address it saw to ``X-Forwarded-For`` and the web
server passes that header on. Anyone can send their own ``X-Forwarded-For``, so the header
is read from the right: addresses of trusted proxies are skipped, and the first address
that is not one of them is the client. A client that forges the header only adds entries
to its left, which are never reached.

Design: Information Expert. :class:`TrustedProxies` is the one place that knows which hops
are trusted, so the rate limits and the logs agree on who the client is.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

UNKNOWN = "unknown"
"""The address used when the request carries none that can be read."""

DEFAULT_TRUSTED = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"
"""Loopback and private ranges: the Docker networks the web server and Nginx are on."""


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    value = text.strip().strip('"')
    if value.startswith("[") and "]" in value:  # "[2001:db8::1]:443"
        value = value[1 : value.index("]")]
    elif value.count(":") == 1:  # "203.0.113.7:51000"
        value = value.split(":", 1)[0]
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class TrustedProxies:
    """The networks whose ``X-Forwarded-For`` entries the app believes."""

    networks: tuple[IPNetwork, ...]

    @classmethod
    def parse(cls, setting: str) -> TrustedProxies:
        """Read a comma-separated list of networks, such as ``IHUB_TRUSTED_PROXIES``.

        Raises:
            ValueError: an entry is not a network or an address.
        """
        entries = [entry.strip() for entry in setting.split(",") if entry.strip()]
        return cls(tuple(ipaddress.ip_network(entry, strict=False) for entry in entries))

    def trusts(self, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        """True when ``address`` is one of the trusted proxies."""
        return any(address in network for network in self.networks)

    def client_address(self, peer: str | None, forwarded_for: str | None) -> str:
        """The client's address, given the connection's peer and its ``X-Forwarded-For``.

        Returns:
            The address as text, or :data:`UNKNOWN` when no readable address is left.
        """
        peer_address = _address(peer) if peer else None
        if peer_address is None:
            return UNKNOWN
        if not self.trusts(peer_address) or not forwarded_for:
            return str(peer_address)
        for entry in reversed(forwarded_for.split(",")):
            hop = _address(entry)
            if hop is None:
                return UNKNOWN  # a garbled entry left of a trusted hop: do not guess
            if not self.trusts(hop):
                return str(hop)
        return str(peer_address)  # every hop is trusted: a request from inside
