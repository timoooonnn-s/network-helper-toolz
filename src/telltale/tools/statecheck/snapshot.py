"""A snapshot: what these switches looked like at one moment, written down.

Two jobs, and the second is the reason the first is worth the disk:

1. **Evidence.** Fabric Engine has no configuration rollback, so the pre-change
   capture *is* the rollback. A snapshot is the artefact a change record carries
   and the thing somebody reads at 03:00 to find out what a port used to be.
2. **The expectation's seed.** Nobody hand-writes the expected state of a
   48-port switch. `tt expect` turns a snapshot into a draft expectation file
   that already says what is true, so the engineer edits the handful of lines
   the ticket actually changes.

The JSON holds parsed facts, not raw text. Raw text goes next to it in the run
directory, because that is the evidence and a parser that improves next month
must not retroactively change what the switch said.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from telltale.core.collect import DeviceCapture
from telltale.core.facts import Facts, facts_for, to_jsonable

SCHEMA = 1

#: What gets written per device, and the `Facts` attribute each comes from.
#: Adding a group here puts it in the snapshot, the seeder and the diff at once.
FACT_GROUPS: dict[str, str] = {
    "sys_info": "sys_info",
    "software": "software",
    "port_states": "port_states",
    "port_names": "port_names",
    "port_isids": "port_isids",
    # A counter is only worth reading twice: "FCS went from 0 to 4,821 across
    # the window" is a verdict, where one absolute number is a question.
    "port_errors": "port_errors",
    "lacp_ports": "lacp_ports",
    "lacp_aggregators": "lacp_aggregators",
    "vlacp_ports": "vlacp_ports",
    "lldp_neighbors": "lldp_neighbors",
    "isis_adjacencies": "isis_adjacencies",
    "isis_interfaces": "isis_interfaces",
    "mlts": "mlts",
    "virtual_ist": "virtual_ist",
    "smlt_mlts": "smlt_mlts",
    "isids": "isids",
    "vlans": "vlans",
    "vlan_isids": "vlan_isids",
    "isid_macs": "isid_macs",
    "spbm_isids": "spbm_isids",
    "spbm_nicknames": "spbm_nicknames",
    "ip_interfaces": "ip_interfaces",
    "arp_entries": "arp_entries",
    "vrfs": "vrfs",
    "optics": "optics",
    # DvR. The summary is one record per switch; the two member tables are the
    # fabric's own statement of who is in the domain, which is exactly what a
    # change to a DvR node can alter without anyone noticing - a node that
    # stops being resolved by its peers goes on answering for its own ports.
    "dvr_summary": "dvr_summary",
    "dvr_members": "dvr_members",
    "dvr_backbone_members": "dvr_backbone_members",
    "dvr_interfaces": "dvr_interfaces",
    "dvr_routes": "dvr_routes",
    "vlacp_global": "vlacp_global",
    # Free space before and after an upgrade is the number the window turns on,
    # and `dir` is already collected for preflight.
    "flash": "flash",
}


@dataclass(slots=True)
class DeviceSnapshot:
    """One device's state at one moment, and every gap in it."""

    name: str
    platform: str
    reachable: bool
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    commands: dict[str, str] = field(default_factory=dict)  # command -> status
    gaps: dict[str, str] = field(default_factory=dict)  # command -> why it is missing
    facts: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "reachable": self.reachable,
            "error": self.error,
            "warnings": self.warnings,
            "commands": self.commands,
            "gaps": self.gaps,
            "facts": self.facts,
        }

    @classmethod
    def from_dict(cls, name: str, raw: dict[str, Any]) -> DeviceSnapshot:
        return cls(
            name=name,
            platform=str(raw.get("platform", "voss")),
            reachable=bool(raw.get("reachable", False)),
            error=raw.get("error"),
            warnings=list(raw.get("warnings") or []),
            commands=dict(raw.get("commands") or {}),
            gaps=dict(raw.get("gaps") or {}),
            facts=dict(raw.get("facts") or {}),
        )


@dataclass(slots=True)
class Snapshot:
    """A set of device snapshots taken together, and why."""

    label: str
    taken_at: str
    change: str | None = None
    mode: str = "live"  # how it was read: live / offline / dry-run
    devices: dict[str, DeviceSnapshot] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "label": self.label,
            "taken_at": self.taken_at,
            "change": self.change,
            "mode": self.mode,
            "devices": {name: d.as_dict() for name, d in self.devices.items()},
        }

    def write(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.as_dict(), indent=2, sort_keys=False) + "\n", encoding="utf-8")
        return p

    @classmethod
    def read(cls, path: str | Path) -> Snapshot:
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"no snapshot at {p}")
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{p}: not valid JSON: {exc}") from exc
        schema = raw.get("schema")
        if schema != SCHEMA:
            # Refuse rather than guess. A snapshot is evidence; reading an
            # unknown shape leniently is how a verify run silently compares
            # against the wrong field.
            raise ValueError(
                f"{p}: snapshot schema {schema!r}, this build reads {SCHEMA}. "
                "Take a new snapshot rather than converting this one."
            )
        return cls(
            label=str(raw.get("label", "")),
            taken_at=str(raw.get("taken_at", "")),
            change=raw.get("change"),
            mode=str(raw.get("mode", "live")),
            devices={
                name: DeviceSnapshot.from_dict(name, d)
                for name, d in (raw.get("devices") or {}).items()
            },
        )

    @property
    def reachable(self) -> list[DeviceSnapshot]:
        return [d for d in self.devices.values() if d.reachable]


def snapshot_device(capture: DeviceCapture, facts: Facts | None = None) -> DeviceSnapshot:
    """One capture, parsed and serialised."""
    f = facts or facts_for(capture)
    snap = DeviceSnapshot(
        name=capture.name,
        platform=capture.platform.value,
        reachable=capture.reachable,
        error=capture.error,
        warnings=list(capture.warnings),
        commands={cmd: out.status for cmd, out in capture.outcomes.items()},
    )
    for key, attr in FACT_GROUPS.items():
        value = getattr(f, attr)
        if value is None or (isinstance(value, tuple) and not value):
            continue  # absent; `gaps` below says whether that is a gap or a fact
        snap.facts[key] = to_jsonable(value)
    # Only a command this run actually sent can have a gap. A group that was
    # never asked for is not missing data, and calling it a gap would put a
    # permanent "unknown" in every report that did not ask for the MAC table.
    snap.gaps = {cmd: why for cmd, why in f.gaps.items() if cmd in capture.outcomes}
    # A parse that skipped lines is a gap of its own kind, and it has to travel
    # with the snapshot: a short parse and a short device look identical later.
    for warning in f.parse_warnings:
        snap.warnings.append(warning)
    return snap


def build_snapshot(
    captures: list[DeviceCapture],
    *,
    label: str,
    change: str | None = None,
    mode: str = "live",
    facts_by_device: dict[str, Facts] | None = None,
) -> Snapshot:
    """A snapshot from a collection run."""
    taken_at = datetime.now(UTC).replace(microsecond=0).isoformat()
    snap = Snapshot(label=label, taken_at=taken_at, change=change, mode=mode)
    for capture in captures:
        facts = (facts_by_device or {}).get(capture.name)
        snap.devices[capture.name] = snapshot_device(capture, facts)
    return snap
