"""Access control of a service."""

import hmac
import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass, field

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class Access:
    """Who may talk to a service.

    `networks`: client addresses accepted (empty: all). `hosts`: names accepted in the `Host` header (empty: all).
    `tokens`: bearer token → scopes it grants.
    """

    networks: tuple[Network, ...] = ()
    hosts: frozenset[str] = frozenset()
    tokens: dict[str, frozenset[str]] = field(default_factory=dict)

    def client_allowed(self, address: str) -> bool:
        """True if `address` belongs to one of the accepted networks."""
        if not self.networks:
            return True
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return False
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return any(ip in network for network in self.networks)

    def host_allowed(self, host: str) -> bool:
        """True if the `Host` header names this service."""
        if not self.hosts:
            return True
        name = host if host.endswith("]") else host.rsplit(":", 1)[0]
        return name in self.hosts

    def scopes(self, authorization: str) -> frozenset[str]:
        """Scopes of the bearer token in an `Authorization` header; empty for an unknown one."""
        given = authorization.encode()
        for token, scopes in self.tokens.items():
            if hmac.compare_digest(given, f"Bearer {token}".encode()):
                return scopes
        return frozenset()

    @staticmethod
    def parse_networks(specs: Iterable[str]) -> tuple[Network, ...]:
        """The networks of `--allow-from` values (`100.64.0.0/10`, `127.0.0.1`)."""
        return tuple(ipaddress.ip_network(spec, strict=False) for spec in specs)
