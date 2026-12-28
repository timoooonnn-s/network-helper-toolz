"""Compare two snapshots: what the switches say differently now.

`tt verify` asks whether reality matches a *declared intent*. This asks the
other question - what changed between two reads, with nothing declared at all.
It is the drift check ("what moved since Monday that nobody ticketed") and the
quickest post-change check, because it needs no expectation file written.

Two rules it does not bend, both for the same reason as the verdict in
`telltale.core.model`:

* **A group read on one side and not the other is not comparable.** If the
  first snapshot read the MAC table and the second did not, every MAC would
  look deleted. That is the single most dangerous output a diff can produce -
  a page of removals that are really an unasked question - so the group is
  reported as not comparable and counted apart from the changes.
* **A device in one snapshot only is not a change.** It is a gap in the
  comparison, named as such, because "this switch vanished" almost always
  means the selection differed, not that anything happened.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

#: How rows of a group are paired up between the two snapshots. Without a key a
#: diff can only say "these lists differ", which is true and useless.
KEYS: dict[str, tuple[str, ...]] = {
    "port_states": ("port",),
    "port_names": ("port",),
    "port_isids": ("port", "isid"),
    "port_errors": ("port",),
    "lacp_ports": ("port",),
    "vlacp_ports": ("port",),
    # Both DvR member tables are keyed by the node they describe. A row
    # appearing or disappearing is the change worth seeing: it means a peer
    # started or stopped being resolved.
    "dvr_members": ("system_name",),
    "dvr_backbone_members": ("system_name",),
    "dvr_interfaces": ("address",),
    # A route is identified by its prefix, both halves: two routes to the same
    # destination with different masks are two routes, and keying on the
    # destination alone would report one of them as a change to the other.
    "dvr_routes": ("destination", "mask"),
    "lacp_aggregators": ("mlt_id",),
    "lldp_neighbors": ("local_port", "port_id"),
    "isis_adjacencies": ("interface",),
    "isis_interfaces": ("interface",),
    "mlts": ("mlt_id",),
    "smlt_mlts": ("mlt_id",),
    "isids": ("isid",),
    "vlans": ("vlan_id",),
    "vlan_isids": ("vlan_id", "isid"),
    "isid_macs": ("isid", "mac"),
    "spbm_isids": ("isid", "host_name", "origin"),
    "spbm_nicknames": ("system_id",),
    "ip_interfaces": ("interface",),
    "arp_entries": ("vrf", "ip_address"),
    "vrfs": ("vrf_id",),
}

#: Groups the snapshot stores as one record rather than a list.
SINGLE: frozenset[str] = frozenset(
    {"sys_info", "software", "virtual_ist", "optics", "flash", "dvr_summary", "vlacp_global"}
)

#: Fields that differ on every read because they are clocks or counters. They
#: are not drift, and reporting them would bury what is.
#:
#: `changed_at` is deliberately NOT here: a port whose state is the same but
#: whose timestamp moved is a port that flapped between the two reads, and that
#: is one of the most useful things this tool can tell anybody.
NOISE: dict[str, frozenset[str]] = {
    "sys_info": frozenset({"uptime", "time_of_day", "current_time"}),
    "isis_adjacencies": frozenset({"uptime", "hold_time_seconds"}),
    "lldp_neighbors": frozenset({"age", "index"}),
    "arp_entries": frozenset({"ttl_seconds"}),
    "lacp_aggregators": frozenset({"last_change_ago", "last_change_uptime"}),
    "spbm_nicknames": frozenset({"lifetime_seconds", "lsp_id"}),
    "vrfs": frozenset({"arp_count", "ipv6_neighbor_count", "vlan_count"}),
    # Not here on purpose, and worth saying why:
    #
    # * `port_errors` - every field is a counter, and a counter that moved
    #   between two reads of a change window is the whole point of reading it
    #   twice. Calling these noise would delete the finding.
    # * `vlacp_ports` - `total_flaps` and the flap timestamps likewise: a path
    #   that flapped during the window is exactly what nobody else can see.
    # * `flash.free_bytes` - it moves on its own, but it is also what an
    #   upgrade consumes, which is the reason the group is stored at all.
}

#: Read on request only: one row per MAC per service is tens of thousands of
#: rows on a real fabric, and a MAC moving is normal.
HEAVY: frozenset[str] = frozenset({"isid_macs"})


class Kind(StrEnum):
    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"


SIGN = {Kind.ADDED: "+", Kind.REMOVED: "-", Kind.CHANGED: "~"}


@dataclass(frozen=True, slots=True)
class FieldChange:
    name: str
    before: Any
    after: Any

    def __str__(self) -> str:
        return f"{self.name}: {_show(self.before)} -> {_show(self.after)}"


def _show(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value) or "-"
    return str(value)


@dataclass(frozen=True, slots=True)
class Change:
    device: str
    group: str
    key: str
    kind: Kind
    fields: tuple[FieldChange, ...] = ()
    summary: str = ""

    @property
    def line(self) -> str:
        if self.kind is Kind.CHANGED:
            return f"{SIGN[self.kind]} {self.key}  " + "; ".join(str(f) for f in self.fields)
        return f"{SIGN[self.kind]} {self.key}" + (f"  {self.summary}" if self.summary else "")

    def as_dict(self) -> dict[str, Any]:
        return {
            "device": self.device,
            "group": self.group,
            "key": self.key,
            "kind": str(self.kind),
            "fields": [{"name": f.name, "before": f.before, "after": f.after} for f in self.fields],
            "summary": self.summary,
        }


@dataclass
class Diff:
    """Everything the two snapshots say differently, and what could not be asked."""

    before_label: str
    after_label: str
    before_taken: str = ""
    after_taken: str = ""
    changes: list[Change] = field(default_factory=list)
    devices_compared: list[str] = field(default_factory=list)
    only_before: list[str] = field(default_factory=list)
    only_after: list[str] = field(default_factory=list)
    incomparable: list[tuple[str, str, str]] = field(default_factory=list)
    """(device, group, why) - read on one side only, so not compared."""

    @property
    def changed_devices(self) -> list[str]:
        return sorted({c.device for c in self.changes})

    @property
    def verdict(self) -> str:
        if self.only_before or self.only_after or self.incomparable:
            return "INCOMPLETE" if not self.changes else "CHANGED"
        return "CHANGED" if self.changes else "IDENTICAL"

    @property
    def exit_code(self) -> int:
        return {"IDENTICAL": 0, "CHANGED": 1, "INCOMPLETE": 2}[self.verdict]


def _key_of(group: str, row: dict[str, Any]) -> str:
    parts = KEYS.get(group, ())
    if not parts:
        # No key defined: fall back to the whole row, so it can still be
        # reported as added or removed rather than silently dropped.
        return repr(sorted(row.items()))
    return " ".join(_show(row.get(p)) for p in parts)


def _index(group: str, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        out.setdefault(_key_of(group, row), row)
    return out


def _describe(group: str, row: dict[str, Any]) -> str:
    """A few words about a row that was added or removed, so the line reads."""
    for name in ("name", "system_name", "host_name", "isid_name", "mac", "ip_address", "state"):
        value = row.get(name)
        if value:
            return f"({name} {value})"
    return ""


def _compare_rows(
    device: str, group: str, before: dict[str, Any], after: dict[str, Any], key: str
) -> Change | None:
    noise = NOISE.get(group, frozenset())
    fields = [
        FieldChange(name, before.get(name), after.get(name))
        for name in sorted(set(before) | set(after))
        if name not in noise and before.get(name) != after.get(name)
    ]
    if not fields:
        return None
    return Change(device, group, key, Kind.CHANGED, tuple(fields))


def compare_device(
    device: str,
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    groups: frozenset[str] | None = None,
) -> tuple[list[Change], list[tuple[str, str, str]]]:
    """(changes, incomparable) for one device's two fact sets."""
    changes: list[Change] = []
    incomparable: list[tuple[str, str, str]] = []

    for group in sorted(set(before) | set(after)):
        if groups is not None and group not in groups:
            continue
        in_before, in_after = group in before, group in after
        if in_before != in_after:
            side = "only the before snapshot" if in_before else "only the after snapshot"
            incomparable.append(
                (
                    device,
                    group,
                    f"read in {side}, so it is not compared - every row would otherwise "
                    f"look {'removed' if in_before else 'added'}",
                )
            )
            continue

        if group in SINGLE:
            change = _compare_rows(device, group, before[group], after[group], group)
            if change is not None:
                changes.append(change)
            continue

        old = _index(group, before[group])
        new = _index(group, after[group])
        for key in sorted(set(old) | set(new)):
            if key in old and key not in new:
                changes.append(
                    Change(device, group, key, Kind.REMOVED, summary=_describe(group, old[key]))
                )
            elif key in new and key not in old:
                changes.append(
                    Change(device, group, key, Kind.ADDED, summary=_describe(group, new[key]))
                )
            else:
                change = _compare_rows(device, group, old[key], new[key], key)
                if change is not None:
                    changes.append(change)
    return changes, incomparable


def compare(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    groups: frozenset[str] | None = None,
) -> Diff:
    """Compare two snapshot documents, as `Snapshot.read` returns them."""
    diff = Diff(
        before_label=before.get("label") or "before",
        after_label=after.get("label") or "after",
        before_taken=before.get("taken_at", ""),
        after_taken=after.get("taken_at", ""),
    )
    old_devices = before.get("devices", {})
    new_devices = after.get("devices", {})
    diff.only_before = sorted(set(old_devices) - set(new_devices))
    diff.only_after = sorted(set(new_devices) - set(old_devices))

    for device in sorted(set(old_devices) & set(new_devices)):
        old, new = old_devices[device], new_devices[device]
        if not old.get("reachable", True) or not new.get("reachable", True):
            which = "before" if not old.get("reachable", True) else "after"
            diff.incomparable.append(
                (device, "(whole device)", f"not reachable in the {which} snapshot")
            )
            continue
        diff.devices_compared.append(device)
        changes, incomparable = compare_device(
            device, old.get("facts", {}), new.get("facts", {}), groups=groups
        )
        diff.changes.extend(changes)
        diff.incomparable.extend(incomparable)
    return diff
