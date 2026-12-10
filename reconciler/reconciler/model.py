"""Normalized model. Every source (NetBox API, YAML files) is turned into these objects first."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Subnet:
    site: str
    zone: str
    vid: int
    cidr: str
    dhcp: bool


@dataclass(frozen=True)
class Endpoint:
    name: str
    site: str
    zone: str
    ip: str
    addressing: str            # "static" | "dhcp_reservation"
    mac: str | None = None
    nac_group: str | None = None


@dataclass
class Inventory:
    subnets: list[Subnet] = field(default_factory=list)
    endpoints: list[Endpoint] = field(default_factory=list)
    site_index: dict[str, int] = field(default_factory=dict)
    conventions: dict = field(default_factory=dict)


def normalize_mac(mac: str | None) -> str | None:
    if not mac:
        return None
    return mac.strip().upper().replace("-", ":")
