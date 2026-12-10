"""Render Kea DHCPv4 subnets and reservations from the inventory, with sanity checks."""

from __future__ import annotations

import ipaddress

from .model import Inventory


def build(inv: Inventory) -> tuple[dict, list[str]]:
    """Return (kea config, list of problems). Problems are reported, never silently fixed."""
    problems: list[str] = []
    gw_host = inv.conventions.get("gateway_host", 1)
    pool_lo, pool_hi = inv.conventions.get("dhcp_pool", [100, 199])
    domain = inv.conventions.get("dns_domain", "example")

    subnets, by_key = [], {}
    for s in sorted(inv.subnets, key=lambda s: (inv.site_index[s.site], s.vid)):
        if not s.dhcp:
            continue
        net = ipaddress.ip_network(s.cidr)
        entry = {
            # stable id: site index * 1000 + VID  (site-north/120 -> 1120)
            "id": inv.site_index[s.site] * 1000 + s.vid,
            "subnet": s.cidr,
            "user-context": {"site": s.site, "zone": s.zone, "vlan": s.vid},
            "pools": [{"pool": f"{net[pool_lo]} - {net[pool_hi]}"}],
            "option-data": [{"name": "routers", "data": str(net[gw_host])},
                            {"name": "domain-name", "data": f"{s.site}.{domain}"}],
            "reservations": [],
        }
        subnets.append(entry)
        by_key[(s.site, s.zone)] = (net, entry)

    seen_mac, seen_ip = {}, {}
    for e in sorted(inv.endpoints, key=lambda e: e.name):
        if e.addressing != "dhcp_reservation":
            continue
        if not e.mac:
            problems.append(f"{e.name}: dhcp_reservation without MAC address")
            continue
        if (e.site, e.zone) not in by_key:
            problems.append(f"{e.name}: zone {e.zone} at {e.site} has no DHCP-enabled prefix")
            continue
        net, entry = by_key[(e.site, e.zone)]
        ip = ipaddress.ip_address(e.ip)
        if ip not in net:
            problems.append(f"{e.name}: {ip} is outside {net}")
            continue
        if net[pool_lo] <= ip <= net[pool_hi]:
            problems.append(f"{e.name}: {ip} is inside the dynamic pool of {net}")
            continue
        if e.mac in seen_mac:
            problems.append(f"{e.name}: MAC {e.mac} also used by {seen_mac[e.mac]}")
            continue
        if e.ip in seen_ip:
            problems.append(f"{e.name}: IP {e.ip} also used by {seen_ip[e.ip]}")
            continue
        seen_mac[e.mac], seen_ip[e.ip] = e.name, e.name
        entry["reservations"].append({"hw-address": e.mac.lower(), "ip-address": e.ip, "hostname": e.name})

    config = {
        "Dhcp4": {
            "interfaces-config": {"interfaces": ["*"]},
            "lease-database": {"type": "memfile", "lfc-interval": 3600},
            "valid-lifetime": 86400,
            "reservations-out-of-pool": True,
            "subnet4": subnets,
        }
    }
    return config, problems
