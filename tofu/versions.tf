terraform {
  required_version = ">= 1.8.0"

  required_providers {
    netbox = {
      source  = "e-breuninger/netbox"
      version = "~> 3.10"
    }
  }

  # Lab: local state. In a team, use a remote backend with locking, e.g.
  #   backend "pg" { conn_str = "postgres://..." }   or an S3-compatible bucket.
}

provider "netbox" {
  # Set via environment, never in code:
  #   NETBOX_SERVER_URL  e.g. http://localhost:8000
  #   NETBOX_API_TOKEN   token of a dedicated service user (write) for apply,
  #                      a read-only token is enough for plan
}
