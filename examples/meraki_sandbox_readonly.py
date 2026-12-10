"""
Optional: read-only calls against the public Cisco DevNet Meraki sandbox.

Shows how the same "read the actual state" step looks against a real controller API.
GET requests only - this script never changes anything.

The API key is NOT stored here. Take the public read-only sandbox key from the
Cisco DevNet Meraki documentation / sandbox page and put it into MERAKI_API_KEY.

    pip install requests
    MERAKI_API_KEY=... python examples/meraki_sandbox_readonly.py
"""

import os
import sys

import requests

BASE = "https://api.meraki.com/api/v1"


def get(session: requests.Session, path: str):
    r = session.get(BASE + path, timeout=20)
    r.raise_for_status()
    return r.json()


def main() -> None:
    key = os.environ.get("MERAKI_API_KEY")
    if not key or key == "CHANGE_ME":
        sys.exit("set MERAKI_API_KEY to the public DevNet sandbox key")
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {key}", "Accept": "application/json"})

    orgs = get(s, "/organizations")
    print(f"{len(orgs)} organization(s) visible to this key")
    org = orgs[0]
    networks = get(s, f"/organizations/{org['id']}/networks")
    print(f"org '{org['name']}': {len(networks)} network(s)")
    devices = get(s, f"/organizations/{org['id']}/devices")
    by_model: dict[str, int] = {}
    for d in devices:
        by_model[d.get("model", "?")] = by_model.get(d.get("model", "?"), 0) + 1
    for model, n in sorted(by_model.items()):
        print(f"  {model:<14} {n}")


if __name__ == "__main__":
    main()
