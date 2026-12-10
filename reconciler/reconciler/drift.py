"""Compare desired state (NetBox) with actual state (NAC, deployed DHCP config) as a Markdown report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .nac import Action


def kea_diff(generated: dict, deployed_path: Path | None) -> list[str]:
    if deployed_path is None:
        return []
    if not deployed_path.exists():
        return [f"deployed DHCP config {deployed_path.name} not found"]
    deployed = json.loads(deployed_path.read_text(encoding="utf-8"))

    def reservations(cfg: dict) -> set[tuple]:
        return {(s["subnet"], r["hw-address"], r["ip-address"])
                for s in cfg["Dhcp4"]["subnet4"] for r in s.get("reservations", [])}

    want, have = reservations(generated), reservations(deployed)
    return ([f"missing on DHCP server: {m} -> {ip} ({net})" for net, m, ip in sorted(want - have)] +
            [f"only on DHCP server:    {m} -> {ip} ({net})" for net, m, ip in sorted(have - want)])


def report(nac_actions: list[Action], kea_problems: list[str], kea_drift: list[str]) -> tuple[str, bool]:
    drift = list(nac_actions)  # every NAC action, including "?" entries, is drift
    has_drift = bool(drift or kea_problems or kea_drift)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# Drift report ({now})", ""]
    if not has_drift:
        lines.append("No drift: NAC and DHCP match NetBox.")
        return "\n".join(lines) + "\n", False

    lines += ["Legend: `+` missing in target, `~` differs, `?` needs a human decision.", ""]
    if drift:
        lines += ["## NAC", "", "| | Object | Detail |", "|---|---|---|"]
        lines += [f"| `{a.sign}` | {a.target} | {a.detail} |" for a in drift]
        lines.append("")
    if kea_problems:
        lines += ["## Data quality in NetBox", ""] + [f"- {p}" for p in kea_problems] + [""]
    if kea_drift:
        lines += ["## DHCP", ""] + [f"- {d}" for d in kea_drift] + [""]
    lines += ["Fix: run `python -m reconciler nac --apply` for `+`/`~`; decide `?` entries by hand."]
    return "\n".join(lines) + "\n", True
