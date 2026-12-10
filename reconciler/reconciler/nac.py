"""
Bring NAC endpoint groups in line with NetBox.

Ownership: the reconciler only changes objects whose description carries MANAGED.
Everything else is reported, never changed or deleted. The reconciler never deletes,
so a broken source of truth cannot wipe the NAC.
"""

from __future__ import annotations

from dataclasses import dataclass

import requests

from .model import Inventory, normalize_mac

MANAGED = "managed-by: netbox-reconciler"


@dataclass(frozen=True)
class Action:
    kind: str      # create_group | create_endpoint | move_endpoint | conflict | unknown
    target: str
    detail: str
    payload: dict | None = None

    @property
    def sign(self) -> str:
        return {"create_group": "+", "create_endpoint": "+", "move_endpoint": "~"}.get(self.kind, "?")

    @property
    def changes(self) -> bool:
        return self.sign in "+~"


class NacClient:
    def __init__(self, url: str, api_key: str):
        self.base = url.rstrip("/") + "/api/v1/"
        self.s = requests.Session()
        self.s.headers.update({"X-API-Key": api_key, "Accept": "application/json"})

    def _req(self, method: str, path: str, **kw):
        r = self.s.request(method, self.base + path, timeout=15, **kw)
        r.raise_for_status()
        return r.json() if r.content else None

    def groups(self) -> list[dict]:
        return self._req("GET", "endpoint-groups")

    def endpoints(self) -> list[dict]:
        return self._req("GET", "endpoints")

    def create_group(self, payload: dict) -> dict:
        return self._req("POST", "endpoint-groups", json=payload)

    def create_endpoint(self, payload: dict) -> dict:
        return self._req("POST", "endpoints", json=payload)

    def update_endpoint(self, endpoint_id: str, payload: dict) -> dict:
        return self._req("PUT", f"endpoints/{endpoint_id}", json=payload)


def plan(inv: Inventory, groups: list[dict], endpoints: list[dict]) -> list[Action]:
    actions: list[Action] = []
    group_name = {g["id"]: g["name"] for g in groups}
    existing_groups = set(group_name.values())
    by_mac = {normalize_mac(e["mac"]): e for e in endpoints}

    desired = {e.mac: e for e in inv.endpoints if e.nac_group and e.mac}

    for name in sorted({e.nac_group for e in desired.values()} - existing_groups):
        actions.append(Action("create_group", name, "group missing",
                              {"name": name, "description": MANAGED}))

    for mac, want in sorted(desired.items(), key=lambda kv: kv[1].name):
        have = by_mac.get(mac)
        if have is None:
            actions.append(Action("create_endpoint", want.name, f"{mac} -> {want.nac_group}",
                                  {"mac": mac, "name": want.name, "group": want.nac_group, "description": MANAGED}))
            continue
        have_group = group_name.get(have["group_id"], "?")
        if have_group == want.nac_group:
            continue
        if MANAGED not in (have.get("description") or ""):
            actions.append(Action("conflict", want.name,
                                  f"{mac} is in {have_group}, NetBox says {want.nac_group}, but the NAC "
                                  "entry is not managed by the reconciler - fix by hand"))
            continue
        actions.append(Action("move_endpoint", want.name, f"{mac}: {have_group} -> {want.nac_group}",
                              {"id": have["id"], "mac": mac, "name": want.name,
                               "group": want.nac_group, "description": MANAGED}))

    for mac, have in sorted(by_mac.items()):
        if mac not in desired:
            actions.append(Action("unknown", have.get("name") or mac,
                                  f"{mac} in {group_name.get(have['group_id'], '?')} is not in NetBox "
                                  "(reported only, never deleted)"))
    return actions


def apply(client: NacClient, actions: list[Action]) -> None:
    groups = {g["name"]: g["id"] for g in client.groups()}
    for a in actions:
        if a.kind == "create_group":
            groups[a.target] = client.create_group(a.payload)["id"]
    for a in actions:
        if a.kind in ("create_endpoint", "move_endpoint"):
            p = dict(a.payload)
            body = {"mac": p["mac"], "name": p["name"], "group_id": groups[p["group"]],
                    "description": p["description"]}
            if a.kind == "create_endpoint":
                client.create_endpoint(body)
            else:
                client.update_endpoint(p["id"], body)
