# Zones, VLANs and prefixes as code.
# Everything is derived from network.yaml, so a new zone or site is a YAML change in a PR.

locals {
  net   = yamldecode(file("${path.module}/network.yaml"))
  sites = { for s in local.net.sites : s.slug => s }
  zones = local.net.zones

  # one entry per site x zone, key "site-north/ot"
  site_zones = {
    for pair in setproduct(keys(local.sites), keys(local.zones)) :
    "${pair[0]}/${pair[1]}" => {
      site = pair[0]
      zone = pair[1]
      vid  = local.zones[pair[1]].vid
      dhcp = local.zones[pair[1]].dhcp
      cidr = local.net.prefixes[pair[0]][pair[1]]
    }
  }
}

# --- tags: where an object comes from and which zone it belongs to -------------

resource "netbox_tag" "managed" {
  name      = "managed-by-tofu"
  slug      = "managed-by-tofu"
  color_hex = "607d8b"
}

resource "netbox_tag" "dhcp" {
  name      = "dhcp-enabled"
  slug      = "dhcp-enabled"
  color_hex = "4caf50"
}

resource "netbox_tag" "zone" {
  for_each  = local.zones
  name      = "zone-${each.key}"
  slug      = "zone-${each.key}"
  color_hex = each.value.color
}

# --- zones are IPAM roles: "what is this network for" --------------------------

resource "netbox_ipam_role" "zone" {
  for_each = local.zones
  name     = each.key
  slug     = each.key
}

# --- sites and one VLAN group per site -------------------------------------------

resource "netbox_site" "this" {
  for_each    = local.sites
  name        = each.value.name
  slug        = each.key
  status      = "active"
  timezone    = each.value.timezone
  description = each.value.description
  tags        = [netbox_tag.managed.name]
}

resource "netbox_vlan_group" "site" {
  for_each   = local.sites
  name       = "vlans-${each.key}"
  slug       = "vlans-${each.key}"
  scope_type = "dcim.site"
  scope_id   = netbox_site.this[each.key].id
  vid_ranges = [[1, 4094]]
}

# --- VLANs and prefixes, one per site x zone ------------------------------------

resource "netbox_vlan" "this" {
  for_each = local.site_zones
  name     = each.value.zone
  vid      = each.value.vid
  group_id = netbox_vlan_group.site[each.value.site].id
  site_id  = netbox_site.this[each.value.site].id
  role_id  = netbox_ipam_role.zone[each.value.zone].id
  status   = "active"
  tags     = [netbox_tag.managed.name, netbox_tag.zone[each.value.zone].name]
}

resource "netbox_prefix" "this" {
  for_each    = local.site_zones
  prefix      = each.value.cidr
  status      = "active"
  vlan_id     = netbox_vlan.this[each.key].id
  role_id     = netbox_ipam_role.zone[each.value.zone].id
  description = "${each.value.site} ${each.value.zone}"
  tags = concat(
    [netbox_tag.managed.name, netbox_tag.zone[each.value.zone].name],
    each.value.dhcp ? [netbox_tag.dhcp.name] : []
  )
}
