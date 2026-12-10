# Network as Code: NetBox → OpenTofu / reconciler → DHCP / NAC

[![ci](https://github.com/fawzybasily/netbox-network-as-code/actions/workflows/ci.yml/badge.svg)](https://github.com/fawzybasily/netbox-network-as-code/actions/workflows/ci.yml)
[![drift](https://github.com/fawzybasily/netbox-network-as-code/actions/workflows/drift.yml/badge.svg)](https://github.com/fawzybasily/netbox-network-as-code/actions/workflows/drift.yml)

A small, runnable sample of how I automate a campus/plant network: **NetBox is the source
of truth**, zones are code, devices are data, and every downstream system (DHCP, NAC) is
*generated* from NetBox and checked for drift on a schedule.

> Part of my platform portfolio:
> [ansible-edge-fleet](https://github.com/fawzybasily/ansible-edge-fleet) ·
> [gitops-platform-argocd](https://github.com/fawzybasily/gitops-platform-argocd) ·
> **netbox-network-as-code**

All names, addresses and devices are fictional ("Acme Plastics GmbH", `10.50.0.0/16`,
documentation MAC range). No real configuration is included.

## Problem

In a typical plant network the same fact ("PLC X with MAC Y belongs to the OT zone,
gets IP Z") is typed by hand into three systems: the DHCP server, the NAC and the switch
configuration. Over time these copies drift apart, and nobody can tell which one is right.

## Architecture

```mermaid
flowchart LR
    subgraph git["Git (reviewed in pull requests)"]
        Y["tofu/network.yaml<br/>zones · VLANs · prefixes"]
        ADR["docs/adr<br/>zone matrix"]
    end

    subgraph ci["GitHub Actions"]
        P["tofu.yml<br/>plan on PR · apply on merge"]
        D["drift.yml<br/>nightly"]
    end

    NB[("NetBox<br/>desired state")]
    R["reconciler<br/>(Python)"]
    K["Kea DHCPv4<br/>subnets + reservations"]
    N["NAC API<br/>(mock, ISE-style)"]
    I["GitHub issue<br/>label: drift"]

    Y --> P -->|OpenTofu NetBox provider| NB
    OPS(["admins edit devices"]) --> NB
    NB -->|read-only token| R
    R -->|render JSON| K
    R -->|create / move endpoints<br/>never delete| N
    D --> R
    R -.->|report| I
```

**Two levels of change** (see [ADR 0001](docs/adr/0001-zone-model-default-deny.md)):

| Level | What | Where | How it changes |
|---|---|---|---|
| Zones as code | sites, zones, VLANs, prefixes, tags | `tofu/network.yaml` | PR → `tofu plan` comment → merge → `tofu apply` |
| Devices as data | devices, MAC, IP, zone, addressing mode | NetBox | edited in NetBox, pushed by the reconciler |

**Rules the tooling follows**

* Dry run by default; writing needs `--apply` (scripts) or a merge (OpenTofu).
* Idempotent: a second run shows only `=` / no changes.
* Never deletes. Unknown objects in a target are reported as `?` for a human decision.
* Ownership marker: the reconciler only modifies NAC objects it created itself.
* Separate credentials: read-only token for plan/drift, write token only for apply.
* Data quality checks before rendering (reservation inside pool, outside subnet,
  duplicate MAC/IP, DHCP reservation in a static-only zone).

## Repository layout

```
docker-compose.yml          NetBox (netbox-docker images) + mock NAC
.env.example                placeholders only
tofu/                       OpenTofu: zones, VLANs, prefixes from network.yaml
scripts/load_sample_data.py seeds NetBox with 2 sites, 5 zones, 10 prefixes, 20 devices
sample-data/                devices.yaml, drifted NAC seed
reconciler/                 NetBox -> Kea JSON + NAC sync + drift report (with tests)
mock-nac-api/               FastAPI mock of an endpoint / endpoint-group API (with tests)
.github/workflows/          tofu.yml (plan/apply), drift.yml (nightly issue)
docs/adr/                   ADR 0001 zone model and default deny
examples/                   optional read-only calls to the public Meraki DevNet sandbox
```

## How to run

Requirements: Docker with Compose, Python 3.11+, optionally OpenTofu ≥ 1.8.

```bash
cp .env.example .env            # then replace the CHANGE_ME values (see comments)
docker compose up -d            # NetBox needs 1-3 min on first start
python -m venv .venv && . .venv/bin/activate
pip install -r scripts/requirements.txt
set -a; . ./.env; set +a
```

**1. Structure into NetBox** – either with OpenTofu (the intended way) …

```bash
export NETBOX_SERVER_URL=$NETBOX_URL NETBOX_API_TOKEN=$NETBOX_TOKEN
tofu -chdir=tofu init && tofu -chdir=tofu plan && tofu -chdir=tofu apply
python scripts/load_sample_data.py --devices-only            # dry run
python scripts/load_sample_data.py --devices-only --apply
```

… or everything with the loader (no OpenTofu needed, same slugs):

```bash
python scripts/load_sample_data.py --apply
python scripts/load_sample_data.py          # second run: only "=" (idempotent)
```

**2. Render DHCP and sync the NAC**

```bash
cd reconciler
python -m reconciler kea                     # -> out/kea-dhcp4.json (8 subnets, 10 reservations)
python -m reconciler nac                     # dry run against the drifted mock NAC
python -m reconciler nac --apply
python -m reconciler drift                   # exit 2 while drift remains
```

No NetBox running? Add `--source file` to read the YAML files instead – that is also how
the tests and the drift workflow run.

Expected first NAC dry run (the mock starts with deliberate drift):

```
  + create_group     acme-office      group missing
  + create_endpoint  lbl-n-01         00:00:5E:00:53:05 -> acme-production
  ~ move_endpoint    press-s-01       00:00:5E:00:53:13: acme-legacy -> acme-production
  + create_endpoint  prt-n-01         00:00:5E:00:53:06 -> acme-office
  + create_endpoint  prt-s-01         00:00:5E:00:53:15 -> acme-office
  ? unknown          unknown-laptop   00:00:5E:00:53:99 in acme-production is not in NetBox (reported only, never deleted)
dry run: 5 change(s). Re-run with --apply to write.
```

**3. Tests**

```bash
pip install pytest httpx "fastapi>=0.115,<1.0"
(cd reconciler && pytest -q)
(cd mock-nac-api && pytest -q)
```

**4. CI** – three workflows in `.github/workflows/`:

* `ci.yml` runs on every push: unit tests for the reconciler and the mock NAC, plus
  `tofu fmt -check` and `tofu validate`. No secrets needed.
* `drift.yml` runs weekly (and on demand) in demo mode against the deliberately drifted mock
  NAC, so it opens or updates an issue labelled `drift`. That issue is the demo.
* `tofu.yml` is plan-on-PR / apply-on-merge against a real NetBox. It stays off until you set
  the repository variable `NETBOX_LIVE=true`, the secrets `NETBOX_SERVER_URL`,
  `NETBOX_READ_TOKEN`, `NETBOX_WRITE_TOKEN` and a protected environment `netbox-production`.

**Optional:** `examples/meraki_sandbox_readonly.py` lists organizations, networks and
device models from the public Cisco DevNet Meraki sandbox (GET only). Put the public
sandbox key from the DevNet documentation into `MERAKI_API_KEY`.

## What this shows

* **Source-of-truth design** – one authoritative system per data domain; targets are
  generated, hand edits show up as drift.
* **Infrastructure as code for the network** – OpenTofu with the NetBox provider, with
  plan-on-PR / apply-on-merge and a protected environment as second approval.
* **Safe automation** – dry run first, idempotent, never delete, ownership markers,
  least-privilege tokens, data quality gates before anything is rendered.
* **Security architecture** – zone model with default deny and a documented flow matrix
  (ADR), OT isolated from office and internet.
* **Testable tooling** – a mock of the NAC API so the reconciler can be developed and
  tested without production systems; unit tests for rendering, planning and drift.

## Limits of this sample

* The firewall/ACL rendering from the zone matrix is not included.
* The mock NAC is in-memory and imitates only the shape of an endpoint/group API.
* Kea is rendered as a file; pushing it to a running Kea (control agent) is left out.
