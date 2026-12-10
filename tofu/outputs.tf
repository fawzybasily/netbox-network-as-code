output "vlans" {
  description = "VLAN per site and zone"
  value       = { for k, v in netbox_vlan.this : k => v.vid }
}

output "prefixes" {
  description = "Prefix per site and zone"
  value       = { for k, v in netbox_prefix.this : k => v.prefix }
}
