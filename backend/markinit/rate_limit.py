"""Bounded, proxy-aware request admission for one application worker."""

from collections import deque
from ipaddress import ip_address, ip_network
from time import monotonic

from fastapi import HTTPException, Request


class RunLimiter:
    """Trust a visitor IP header only on an explicitly trusted transport peer.

    Run the ASGI server with proxy-header rewriting disabled. A trusted
    Cloudflare tunnel must be the sole ingress to its origin listener.
    """

    def __init__(self, trusted_proxies: str = "", *, per_client: int = 12, global_limit: int = 120):
        self.trusted_proxies = tuple(
            ip_network(value.strip(), strict=True)
            for value in trusted_proxies.split(",") if value.strip()
        )
        if any(network.prefixlen == 0 for network in self.trusted_proxies):
            raise ValueError("Wildcard trusted proxy networks are not permitted")
        self.per_client = per_client
        self.global_limit = global_limit
        self.clients: dict[str, deque[float]] = {}
        self.total: deque[float] = deque()

    def identity(self, request: Request) -> str:
        peer = request.client.host if request.client else "unknown"
        try:
            address = ip_address(peer)
        except ValueError:
            return peer
        if any(address in network for network in self.trusted_proxies):
            # Reject ambiguous or malformed input rather than interpreting a chain.
            values = request.headers.getlist("cf-connecting-ip")
            if len(values) == 1:
                try:
                    return str(ip_address(values[0]))
                except ValueError:
                    pass
        return str(address)

    def admit(self, request: Request) -> None:
        now = monotonic()
        while self.total and now - self.total[0] >= 60:
            self.total.popleft()
        for key in list(self.clients):
            if now - self.clients[key][-1] >= 60:
                del self.clients[key]
        if len(self.total) >= self.global_limit:
            raise HTTPException(429, "Service run quota reached. Try again in a minute.",
                                headers={"Retry-After": "60"})
        key = self.identity(request)
        hits = self.clients.setdefault(key, deque())
        while hits and now - hits[0] >= 60:
            hits.popleft()
        if len(hits) >= self.per_client:
            raise HTTPException(429, "Run quota reached. Try again in a minute.",
                                headers={"Retry-After": "60"})
        hits.append(now)
        self.total.append(now)
