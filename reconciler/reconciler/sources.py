"""Read the desired state: from NetBox (normal case) or from the YAML files (offline / CI)."""

from __future__ import annotations

from pathlib import Path

import requests
import yaml

from .model import Endpoint, Inventory, Subnet, normalize_mac


def _base(net: dict) -> Inventory:
    return Inventory(site_index={s["slug"]: s["index"] for s in net["sites"]},
                     conventions=net["conventions"])


def from_files(network_yaml: Path, devices_yaml: Path) -> Inventory:
    net = yaml.safe_load(network_yaml.read_text(encoding="utf-8"))
    data = yaml.safe_load(devices_yaml.read_text(encoding="utf-8"))
    inv = _base(net)
    for site, zones in net["prefixes"].items():
        for zone, cidr in zones.items():
            z = net["zones"][zone]
            inv.subnets.append(Subnet(site, zone, z["vid"], cidr, z["dhcp"]))
    for d in data["devices"]:
        nac = data["roles"][d["role"]]["nac"]
        inv.endpoints.append(Endpoint(
            name=d["name"], site=d["site"], zone=d["zone"], ip=d["ip"], addressing=d["addressing"],
            mac=normalize_mac(d.get("mac")), nac_group=f"acme-{d['zone']}" if nac else None))
    return inv


class NetBoxReader:
    """Read-only. A token without write permission is enough."""

    def __init__(self, url: str, token: str):
        self.base = url.rstrip("/") + "/api/"
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Token {token}", "Accept": "application/json"})

    def all(self, path: str, **params) -> list[dict]:
        out, url, params = [], self.base + path, {**params, "limit": 500}
        while url:
            r = self.s.get(url, params=params, timeout=30)
            r.raise_for_status()
            body = r.json()
            out += body["results"]
            url, params = body.get("next"), None  # "next" already carries the query
        return out


def from_netbox(url: str, token: str, network_yaml: Path) -> Inventory:
    # Site index and conventions are part of the zone model in git, not NetBox data.
    net = yaml.safe_load(network_yaml.read_text(encoding="utf-8"))
    inv = _base(net)
    nb = NetBoxReader(url, token)

    vlans = {v["id"]: v for v in nb.all("ipam/vlans/")}
    for p in nb.all("ipam/prefixes/", tag="managed-by-tofu"):
        vlan = vlans.get((p.get("vlan") or {}).get("id"))
        if not vlan or not vlan.get("site") or not p.get("role"):
            continue
        tags = {t["slug"] for t in p.get("tags", [])}
        inv.subnets.append(Subnet(vlan["site"]["slug"], p["role"]["slug"], vlan["vid"],
                                  p["prefix"], "dhcp-enabled" in tags))

    for d in nb.all("dcim/devices/", status="active"):
        cf = d.get("custom_fields") or {}
        ip = (d.get("primary_ip4") or {}).get("address")
        if not ip or not cf.get("zone"):
            continue
        inv.endpoints.append(Endpoint(
            name=d["name"], site=d["site"]["slug"], zone=cf["zone"], ip=ip.split("/")[0],
            addressing=cf.get("addressing") or "static", mac=normalize_mac(cf.get("mac_address")),
            nac_group=cf.get("nac_group") or None))
    return inv
