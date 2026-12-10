"""
Load the fictional Acme Plastics sample data into a local NetBox.

Rules (same as for real imports):
  * DRY RUN by default: shows what would be created (+), changed (~) or is already fine (=).
    Nothing is written without --apply.
  * Idempotent: running it twice gives only "=" on the second run.
  * Never deletes anything.

Structure (sites, zones, VLANs, prefixes) normally comes from OpenTofu (tofu/).
Use --devices-only after `tofu apply`; without it, this script also creates the structure
with the same slugs, so the demo works without OpenTofu.

Usage:
    python scripts/load_sample_data.py                    # dry run
    python scripts/load_sample_data.py --apply
    python scripts/load_sample_data.py --apply --devices-only
Environment: NETBOX_URL, NETBOX_TOKEN (read from .env if present)
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import sys
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
NEW = 0  # placeholder id for objects that only exist in a dry run


def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


class NetBox:
    def __init__(self, url: str, token: str, apply: bool):
        self.base = url.rstrip("/") + "/api/"
        self.apply = apply
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Token {token}", "Accept": "application/json"})
        self.counts = {"+": 0, "~": 0, "=": 0}

    def _get(self, path: str, params: dict) -> list[dict]:
        r = self.s.get(self.base + path, params={**params, "limit": 1000}, timeout=30)
        r.raise_for_status()
        return r.json()["results"]

    def ensure(self, path: str, lookup: dict, payload: dict, label: str) -> int:
        """Create the object if missing, patch fields that differ, return its id."""
        found = self._get(path, lookup) if NEW not in lookup.values() else []
        if not found:
            self._log("+", path, label)
            if not self.apply:
                return NEW
            r = self.s.post(self.base + path, json=payload, timeout=30)
            if not r.ok:
                sys.exit(f"POST {path} failed ({r.status_code}): {r.text}")
            return r.json()["id"]

        obj = found[0]
        changed = {k: v for k, v in payload.items() if normalize(obj.get(k)) != normalize(v)}
        if changed:
            self._log("~", path, f"{label}  ({', '.join(sorted(changed))})")
            if self.apply:
                r = self.s.patch(f"{self.base}{path}{obj['id']}/", json=changed, timeout=30)
                if not r.ok:
                    sys.exit(f"PATCH {path} failed ({r.status_code}): {r.text}")
        else:
            self._log("=", path, label)
        return obj["id"]

    def _log(self, sign: str, path: str, label: str) -> None:
        self.counts[sign] += 1
        print(f"  {sign} {path:<26} {label}")


def normalize(value):
    """Bring API output and our payload into one comparable shape."""
    if isinstance(value, dict):
        if "id" in value:
            return value["id"]
        if "value" in value:
            return value["value"]
        return {k: normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted(normalize(v) for v in value)
    return value


def load_structure(nb: NetBox, net: dict) -> dict:
    ids: dict = {"site": {}, "role": {}, "group": {}, "vlan": {}, "tag": {}}
    print("Tags")
    for name, z in net["zones"].items():
        ids["tag"][f"zone-{name}"] = nb.ensure("extras/tags/", {"slug": f"zone-{name}"},
                                               {"name": f"zone-{name}", "slug": f"zone-{name}", "color": z["color"]},
                                               f"zone-{name}")
    for slug, color in (("dhcp-enabled", "4caf50"), ("managed-by-tofu", "607d8b")):
        ids["tag"][slug] = nb.ensure("extras/tags/", {"slug": slug},
                                     {"name": slug, "slug": slug, "color": color}, slug)

    print("Sites and VLAN groups")
    for site in net["sites"]:
        sid = nb.ensure("dcim/sites/", {"slug": site["slug"]},
                        {"name": site["name"], "slug": site["slug"], "status": "active",
                         "time_zone": site["timezone"], "description": site["description"]}, site["slug"])
        ids["site"][site["slug"]] = sid
        gslug = f"vlans-{site['slug']}"
        ids["group"][site["slug"]] = nb.ensure(
            "ipam/vlan-groups/", {"slug": gslug},
            {"name": gslug, "slug": gslug, "scope_type": "dcim.site", "scope_id": sid}, gslug)

    print("Zones (IPAM roles), VLANs, prefixes")
    for name, z in net["zones"].items():
        ids["role"][name] = nb.ensure("ipam/roles/", {"slug": name},
                                      {"name": name, "slug": name, "description": z["description"]}, name)
    for site in net["sites"]:
        s = site["slug"]
        for name, z in net["zones"].items():
            tags = [ids["tag"][f"zone-{name}"], ids["tag"]["managed-by-tofu"]]
            vid = nb.ensure("ipam/vlans/", {"group_id": ids["group"][s], "vid": z["vid"]},
                            {"name": f"{name}", "vid": z["vid"], "group": ids["group"][s], "site": ids["site"][s],
                             "role": ids["role"][name], "status": "active", "tags": tags}, f"{s} / {z['vid']} {name}")
            ids["vlan"][(s, name)] = vid
            cidr = net["prefixes"][s][name]
            if z["dhcp"]:
                tags = tags + [ids["tag"]["dhcp-enabled"]]
            nb.ensure("ipam/prefixes/", {"prefix": cidr},
                      {"prefix": cidr, "status": "active", "vlan": vid, "role": ids["role"][name],
                       "tags": tags, "description": f"{s} {name}"}, f"{cidr}  {s} {name}")
    return ids


def load_devices(nb: NetBox, net: dict, data: dict) -> None:
    print("Custom fields")
    for cf in ("zone", "addressing", "nac_group", "mac_address"):
        nb.ensure("extras/custom-fields/", {"name": cf},
                  {"name": cf, "type": "text", "object_types": ["dcim.device"], "group_name": "network-identity"}, cf)

    print("Manufacturer, device types, device roles")
    mfr = nb.ensure("dcim/manufacturers/", {"slug": "generic"}, {"name": "Generic", "slug": "generic"}, "generic")
    types, roles = {}, {}
    for role in data["roles"]:
        roles[role] = nb.ensure("dcim/device-roles/", {"slug": role}, {"name": role, "slug": role, "color": "9e9e9e"}, role)
        types[role] = nb.ensure("dcim/device-types/", {"slug": f"generic-{role}"},
                                {"manufacturer": mfr, "model": f"Generic {role}", "slug": f"generic-{role}",
                                 "u_height": 0}, f"generic-{role}")

    sites = {s["slug"]: nb.ensure("dcim/sites/", {"slug": s["slug"]}, {"slug": s["slug"]}, s["slug"]) for s in net["sites"]}
    tags = {f"zone-{z}": nb.ensure("extras/tags/", {"slug": f"zone-{z}"}, {"slug": f"zone-{z}"}, f"zone-{z}")
            for z in net["zones"]}

    print("Devices, interfaces, IP addresses")
    domain = net["conventions"]["dns_domain"]
    for d in data["devices"]:
        nac = data["roles"][d["role"]]["nac"]
        cf = {"zone": d["zone"], "addressing": d["addressing"],
              # None, not "": NetBox returns null for empty text fields, so "" would never compare equal
              "nac_group": f"acme-{d['zone']}" if nac else None, "mac_address": d.get("mac")}
        dev = nb.ensure("dcim/devices/", {"name": d["name"]},
                        {"name": d["name"], "site": sites[d["site"]], "role": roles[d["role"]],
                         "device_type": types[d["role"]], "status": "active", "custom_fields": cf,
                         "tags": [tags[f"zone-{d['zone']}"]]}, d["name"])
        iface = nb.ensure("dcim/interfaces/", {"device_id": dev, "name": "eth0"},
                          {"device": dev, "name": "eth0", "type": "1000base-t"}, f"{d['name']} eth0")
        length = ipaddress.ip_network(net["prefixes"][d["site"]][d["zone"]]).prefixlen
        address = f"{d['ip']}/{length}"
        ip = nb.ensure("ipam/ip-addresses/", {"address": address},
                       {"address": address, "status": "dhcp" if d["addressing"] == "dhcp_reservation" else "active",
                        "dns_name": f"{d['name']}.{d['site']}.{domain}",
                        "assigned_object_type": "dcim.interface", "assigned_object_id": iface}, address)
        if dev and ip:
            nb.ensure("dcim/devices/", {"name": d["name"]}, {"primary_ip4": ip}, f"{d['name']} primary_ip4")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--apply", action="store_true", help="write to NetBox (default: dry run)")
    parser.add_argument("--devices-only", action="store_true", help="structure already created by OpenTofu")
    parser.add_argument("--network", default=str(ROOT / "tofu" / "network.yaml"))
    parser.add_argument("--devices", default=str(ROOT / "sample-data" / "devices.yaml"))
    args = parser.parse_args()

    load_dotenv()
    url, token = os.environ.get("NETBOX_URL"), os.environ.get("NETBOX_TOKEN")
    if not url or not token:
        sys.exit("NETBOX_URL and NETBOX_TOKEN must be set (see .env.example)")

    net = yaml.safe_load(Path(args.network).read_text(encoding="utf-8"))
    data = yaml.safe_load(Path(args.devices).read_text(encoding="utf-8"))
    nb = NetBox(url, token, args.apply)
    print(f"{'APPLY' if args.apply else 'DRY RUN'} against {url}\n")
    if not args.devices_only:
        load_structure(nb, net)
    load_devices(nb, net, data)
    c = nb.counts
    print(f"\n{c['+']} to create, {c['~']} to change, {c['=']} unchanged.")
    if not args.apply and (c["+"] or c["~"]):
        print("Dry run only. Re-run with --apply to write.")


if __name__ == "__main__":
    main()
