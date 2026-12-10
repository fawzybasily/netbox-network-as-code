import json
from pathlib import Path

from reconciler import drift, kea, nac, sources
from reconciler.model import Endpoint

ROOT = Path(__file__).resolve().parents[2]


def inventory():
    return sources.from_files(ROOT / "tofu" / "network.yaml", ROOT / "sample-data" / "devices.yaml")


def test_files_source():
    inv = inventory()
    assert len(inv.subnets) == 10            # 2 sites x 5 zones
    assert len(inv.endpoints) == 20
    assert {e.nac_group for e in inv.endpoints if e.nac_group} == {"acme-ot", "acme-production", "acme-office"}


def test_kea_render_is_clean_for_sample_data():
    config, problems = kea.build(inventory())
    assert problems == []
    subnets = config["Dhcp4"]["subnet4"]
    assert len(subnets) == 8                 # mgmt has no DHCP
    assert len({s["id"] for s in subnets}) == 8
    reservations = [r for s in subnets for r in s["reservations"]]
    assert len(reservations) == 10           # hmi-s-01 is static
    north_ot = next(s for s in subnets if s["id"] == 1210)
    assert north_ot["pools"] == [{"pool": "10.50.21.100 - 10.50.21.199"}]


def test_kea_reports_bad_data():
    inv = inventory()
    inv.endpoints += [
        Endpoint("in-pool", "site-north", "ot", "10.50.21.160", "dhcp_reservation", "00:00:5E:00:53:A1"),
        Endpoint("wrong-net", "site-north", "ot", "10.50.12.5", "dhcp_reservation", "00:00:5E:00:53:A2"),
        Endpoint("dup-mac", "site-north", "ot", "10.50.21.60", "dhcp_reservation", "00:00:5E:00:53:01"),
        Endpoint("no-dhcp", "site-north", "mgmt", "10.50.31.60", "dhcp_reservation", "00:00:5E:00:53:A3"),
    ]
    _, problems = kea.build(inv)
    text = "\n".join(problems)
    assert "inside the dynamic pool" in text
    assert "outside" in text
    assert "also used by" in text
    assert "no DHCP-enabled prefix" in text


def seeded_state():
    seed = json.loads((ROOT / "sample-data" / "nac-seed-drifted.json").read_text())
    groups = [{"id": f"g{i}", **g} for i, g in enumerate(seed["groups"])]
    ids = {g["name"]: g["id"] for g in groups}
    endpoints = [{"id": f"e{i}", "group_id": ids[e["group"]], **e} for i, e in enumerate(seed["endpoints"])]
    return groups, endpoints


def test_nac_plan_against_drifted_seed():
    groups, endpoints = seeded_state()
    actions = nac.plan(inventory(), groups, endpoints)
    kinds = {(a.kind, a.target) for a in actions}
    assert ("create_group", "acme-office") in kinds
    assert ("create_endpoint", "lbl-n-01") in kinds
    assert ("move_endpoint", "press-s-01") in kinds
    assert ("unknown", "unknown-laptop") in kinds
    assert not any(a.kind == "delete" for a in actions)   # never deletes


def test_nac_does_not_touch_unmanaged_entries():
    groups, endpoints = seeded_state()
    for e in endpoints:
        if e["name"] == "press-s-01":
            e["description"] = "added by hand"
    actions = nac.plan(inventory(), groups, endpoints)
    press = next(a for a in actions if a.target == "press-s-01")
    assert press.kind == "conflict" and not press.changes


def test_drift_report():
    groups, endpoints = seeded_state()
    text, found = drift.report(nac.plan(inventory(), groups, endpoints), [], [])
    assert found and "| `~` | press-s-01 |" in text
    text, found = drift.report([], [], [])
    assert not found and "No drift" in text
