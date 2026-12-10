"""
reconciler - push NetBox (desired state) to DHCP and NAC (actual state), and report drift.

    python -m reconciler kea   [--out out/kea-dhcp4.json]
    python -m reconciler nac   [--apply]                    # dry run by default
    python -m reconciler drift [--report drift-report.md] [--kea-deployed path]

Source: --source netbox (NETBOX_URL / NETBOX_TOKEN) or --source file (YAML in this repo).
Target: NAC_URL / NAC_API_KEY.
Exit codes: 0 ok, 1 error, 2 drift found (drift) or problems in the data (kea).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import drift, kea, nac, sources

ROOT = Path(__file__).resolve().parents[2]


def env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        sys.exit(f"environment variable {name} is not set (see .env.example)")
    return value


def load(args) -> sources.Inventory:
    network = Path(args.network)
    if args.source == "file":
        return sources.from_files(network, Path(args.devices))
    return sources.from_netbox(env("NETBOX_URL"), env("NETBOX_TOKEN"), network)


def cmd_kea(args) -> int:
    config, problems = kea.build(load(args))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    n = sum(len(s["reservations"]) for s in config["Dhcp4"]["subnet4"])
    print(f"wrote {out}: {len(config['Dhcp4']['subnet4'])} subnets, {n} reservations")
    for p in problems:
        print(f"  ! {p}")
    return 2 if problems else 0


def cmd_nac(args) -> int:
    client = nac.NacClient(env("NAC_URL"), env("NAC_API_KEY"))
    actions = nac.plan(load(args), client.groups(), client.endpoints())
    for a in actions:
        print(f"  {a.sign} {a.kind:<16} {a.target:<16} {a.detail}")
    todo = [a for a in actions if a.changes]
    if not actions:
        print("  = NAC matches NetBox")
    elif args.apply and todo:
        nac.apply(client, todo)
        print(f"applied {len(todo)} change(s); '?' entries need a human decision")
    elif todo:
        print(f"dry run: {len(todo)} change(s). Re-run with --apply to write.")
    return 0


def cmd_drift(args) -> int:
    inv = load(args)
    client = nac.NacClient(env("NAC_URL"), env("NAC_API_KEY"))
    actions = nac.plan(inv, client.groups(), client.endpoints())
    config, problems = kea.build(inv)
    kea_drift = drift.kea_diff(config, Path(args.kea_deployed) if args.kea_deployed else None)
    text, found = drift.report(actions, problems, kea_drift)
    Path(args.report).write_text(text, encoding="utf-8")
    print(text)
    return 2 if found else 0


def main() -> None:
    p = argparse.ArgumentParser(prog="reconciler", description=__doc__.splitlines()[1])
    p.add_argument("--source", choices=["netbox", "file"], default="netbox")
    p.add_argument("--network", default=str(ROOT / "tofu" / "network.yaml"))
    p.add_argument("--devices", default=str(ROOT / "sample-data" / "devices.yaml"))
    sub = p.add_subparsers(dest="cmd", required=True)

    k = sub.add_parser("kea", help="render Kea DHCPv4 config")
    k.add_argument("--out", default="out/kea-dhcp4.json")
    k.set_defaults(func=cmd_kea)

    n = sub.add_parser("nac", help="sync endpoint groups to the NAC")
    n.add_argument("--apply", action="store_true", help="write (default: dry run)")
    n.set_defaults(func=cmd_nac)

    d = sub.add_parser("drift", help="report differences, exit 2 on drift")
    d.add_argument("--report", default="drift-report.md")
    d.add_argument("--kea-deployed", help="Kea config currently on the DHCP server")
    d.set_defaults(func=cmd_drift)

    args = p.parse_args()
    try:
        sys.exit(args.func(args))
    except Exception as exc:  # one clear line instead of a stack trace in CI logs
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
