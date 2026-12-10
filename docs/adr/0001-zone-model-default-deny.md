# ADR 0001: Zone model with default deny

* Status: accepted
* Context: fictional Acme Plastics GmbH, two plants (site-north, site-south)

## Context

The plants grew a flat network: office PCs, shop-floor IT, machine controllers and
management interfaces could all reach each other. Rules existed, but in three places
(switch ACLs, NAC groups, DHCP reservations) that were edited by hand and slowly drifted
apart. Nobody could answer "which device may talk to which?" from one place.

## Decision

1. **Security zones, not VLANs, are the unit of policy.** A zone is a trust level
   (office, production, ot, mgmt, guest). A VLAN is only how a zone is carried at one site.
   Today each zone has one VLAN per site; a zone may get more VLANs later without new rules.

2. **Default deny between zones.** Traffic between zones is blocked unless the matrix
   below allows it. Inside a zone, traffic is allowed (micro-segmentation is a later step).

3. **Two levels of change:**
   * *Zones as code* (`tofu/network.yaml`): rare changes, reviewed in a pull request,
     applied by OpenTofu on merge.
   * *Devices as data* (NetBox): frequent changes. A device gets a zone; DHCP
     reservations and NAC groups are generated from that by the reconciler.

4. **One source of truth per data domain.** NetBox holds the desired state. DHCP and NAC
   are targets. Changes made directly on a target are drift and are reported nightly.

5. **The automation never deletes.** Unknown objects in a target are reported (`?`)
   and decided by a human. A broken source of truth must not be able to wipe a target.

## Zone matrix

Rows = source, columns = destination. `-` = denied (default).

| from \ to      | office | production | ot | mgmt | guest | internet |
|----------------|:------:|:----------:|:--:|:----:|:-----:|:--------:|
| **office**     | ✔ | (1) | - | - | - | ✔ via proxy |
| **production** | (2) | ✔ | (3) | - | - | (4) |
| **ot**         | - | (5) | ✔ | - | - | - |
| **mgmt**       | ✔ | ✔ | ✔ | ✔ | ✔ | (4) |
| **guest**      | - | - | - | - | ✔ isolated | ✔ |

1. office → production: only named services (e.g. print queue, MES web UI) on fixed ports.
2. production → office: only file/print services the shop floor really needs.
3. production → ot: only from the machine PCs that program or read the controllers,
   only the controller protocols, ideally through a jump host.
4. Updates only, to a short allow-list of vendor/update hosts.
5. ot → production: only to a data collector (pull model preferred, so this stays narrow).

`mgmt` reaches everything, but only admin endpoints are placed in `mgmt`, access needs
MFA, and no user workstation lives there.

## Reasoning

* **OT is the crown jewel and the weakest link.** Controllers often run old firmware and
  cannot be patched quickly. They must not be reachable from office or guest at all, and
  they must not initiate connections to the internet.
* **Default deny makes the matrix the documentation.** If a flow is not in the table, it
  does not exist. A new flow is a pull request with a reason, which gives an audit trail.
* **Zones change rarely, devices change daily.** Putting both into the same workflow
  would make every new printer a code review. Splitting them keeps the review effort where
  the risk is.
* **Generated, not hand-written, targets.** DHCP and NAC drifted because both were edited
  by hand. Generating both from the same NetBox record removes that class of error.
* **Report, don't delete.** False positives in an automated delete on a production NAC
  would lock machines out. A human decides about unknown objects.

## Consequences

* Every device in NetBox needs a zone and an addressing mode; data quality checks in the
  reconciler block bad records (reservation inside the pool, duplicate MAC, ...).
* New flows between zones take a pull request and a second approval.
* The firewall/ACL rendering from this matrix is out of scope for this sample; the matrix
  is the input for it.
