"""Following a direction to the switch it names, one switch at a time.

A sighting that is not `edge` is a direction, and most directions name the
next place to look: a `fabric` row names the BEB that learned the MAC, a
`behind-switch` row names the LLDP neighbour, an `ist-peer` row names the peer.
Telling the engineer "look there" and stopping leaves them to do by hand the
one step the tool could do for them.

What this module does not do is sweep. The fabric already knows where each MAC
was learned, so the next switch is named, and only that switch is read. Each
hop reads at most the switches the previous answers named, the number of hops
is capped, and so is the total number of extra switches. A forty-MAC paste
that points at forty BEBs stops at the limit and says so. It does not log in
to the datacenter.

The hard part is the name. A switch names its neighbour by **system name**, as
the switch spells it (`fe-02`). The inventory names it however the estate
chose (`dc1-core-2`). Those are the same string only when the estate keeps
them the same. So a pointer is matched against the inventory name and against
a `sysname` key under `data:`. A pointer that matches nothing is reported and
never followed, because a guessed login is a read of the wrong switch.
"""

from __future__ import annotations

import fnmatch
import ipaddress
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from fabric_weft.session import Platform

from telltale.core.collect import DeviceCapture
from telltale.core.facts import Facts, facts_for
from telltale.core.inventory import Node
from telltale.tools.locate.trace import RANK, Placement, Trace, sightings_for

#: The placements whose `behind` names a switch worth reading next.
FOLLOWED = frozenset({Placement.BEHIND_SWITCH, Placement.IST_PEER, Placement.FABRIC})

#: Defaults, cautious on purpose: these run against production.
MAX_HOPS = 3
FOLLOW_LIMIT = 10

#: What kinds of pointer there are, and how each reads in a sentence.
DVR_OWNER = "dvr-owner"
DVR_NEXT_HOP = "dvr-next-hop"
_WORDS = {
    str(Placement.FABRIC): "learned it over the fabric from",
    str(Placement.BEHIND_SWITCH): "sees it behind",
    str(Placement.IST_PEER): "sees it on the vIST peer's leg,",
    DVR_OWNER: "says in DvR it is advertised by",
    DVR_NEXT_HOP: "has a DvR entry for it with next hop",
}


@dataclass(frozen=True, slots=True)
class Hop:
    """One pointer a trace offered, and what was done with it."""

    by: str
    """The switch whose table named the pointer."""

    kind: str
    """A placement, or `DVR_OWNER` / `DVR_NEXT_HOP`."""

    pointer: str
    """The name as the switch spelled it."""

    node: str | None
    """The inventory name it was matched to, when it was."""

    read: bool
    """Whether this run read that switch because of this pointer."""

    why: str = ""
    """Why it was not followed, or why the read failed."""

    def line(self) -> str:
        said = f"{self.by} {_WORDS.get(self.kind, 'points at')} {self.pointer}"
        if self.read:
            return f"followed: {said} -> {self.why or f'read {self.node}'}"
        return f"not followed: {said} - {self.why}"


def _same_name(a: str, b: str) -> bool:
    """Equal, ignoring case and a domain one side carries and the other does not.

    LLDP often reports an FQDN, an inventory often keeps the short name, and
    the reverse. What follows the short name only counts as a domain when it
    looks like one - at least two labels, the last of them letters - so
    `fe-9.4-lab-fe-02` is one name and never `fe-9` in a domain called
    `4-lab-fe-02`.
    """
    a, b = a.strip().lower(), b.strip().lower()
    if not a or not b:
        return False
    if a == b:
        return True
    long, short = (a, b) if len(a) > len(b) else (b, a)
    if not long.startswith(short + "."):
        return False
    domain = long[len(short) + 1 :]
    return "." in domain and domain.rsplit(".", 1)[1].isalpha()


def find_node(
    name: str, inventory: Sequence[Node], *, near: Node | None = None
) -> tuple[Node | None, str]:
    """The inventory node a switch-spelled name means, or None and why not.

    Two inventory entries can carry the same system name when two separate
    fabrics reuse it, which labs do all the time. Then the one in the same site
    as the switch that named it is taken, because a forwarding table points
    within its own fabric. If that does not leave exactly one, nothing is
    chosen.
    """
    try:
        ipaddress.ip_address(name)
    except ValueError:
        hits = [
            n
            for n in inventory
            if _same_name(name, n.name) or _same_name(name, str(n.field("sysname") or ""))
        ]
    else:
        hits = [n for n in inventory if n.host == name]

    if len(hits) > 1 and near is not None and near.site:
        local = [n for n in hits if (n.site or "").lower() == near.site.lower()]
        if len(local) == 1:
            return local[0], ""
    if len(hits) == 1:
        return hits[0], ""
    if not hits:
        return None, (
            f"no inventory device is named {name!r} or has 'sysname: {name}' under data:. "
            f"If it is one of the switches already read, add that sysname to its entry"
        )
    return None, (
        f"{name!r} matches {', '.join(sorted(n.name for n in hits))} in the inventory, "
        f"and tt does not guess which one to log in to"
    )


def _pointers(trace: Trace) -> list[tuple[str, str, str]]:
    """(pointer, the switch that named it, kind), from the best evidence.

    From the forwarding tables, only the best level is followed. When a switch
    says the device is behind its LLDP neighbour, the fabric rows on other
    switches only point back towards that switch, so following them too would
    just add reads.

    From DvR, the advertising Controller is followed: it is the node that
    learned the host on its own port, and its own host entry names that port.
    A next hop only when no Controller is named. On a relayed entry it is a
    backbone node with no host on it.
    """
    seen: dict[str, tuple[str, str, str]] = {}
    offered = [s for s in trace.sightings if s.placement in FOLLOWED and s.behind]
    if offered:
        level = min(RANK.index(s.placement) for s in offered)
        for s in sorted(offered, key=lambda s: (s.device, s.port or "")):
            if RANK.index(s.placement) == level and s.behind:
                seen.setdefault(
                    s.behind.strip().lower(), (s.behind.strip(), s.device, str(s.placement))
                )
    found = trace.dvr
    if found is not None and trace.dvr_location is None:
        owners = [(b.adv_controller or "").strip() for b in found.backbone]
        owners_by = {(b.adv_controller or "").strip(): b.device for b in found.backbone}
        for name in [o for o in owners if o]:
            seen.setdefault(name.lower(), (name, owners_by[name], DVR_OWNER))
        if not any(owners):
            for hit in found.hits:
                hop = hit.points_at
                if hop and not hit.is_switch_address and not hop.startswith("0."):
                    seen.setdefault(hop.lower(), (hop, hit.device, DVR_NEXT_HOP))
    return list(seen.values())


def place(traces: Iterable[Trace], facts_by_device: dict[str, Facts]) -> None:
    """Fill every trace's sightings from every switch read so far."""
    traces = list(traces)
    for trace in traces:
        trace.sightings = []
    wanted = frozenset(m for t in traces for m in t.macs)
    if not wanted:
        return
    for facts in facts_by_device.values():
        for sighting in sightings_for(facts, wanted):
            for trace in traces:
                if sighting.mac in trace.macs:
                    trace.sightings.append(sighting)


def chase(
    traces: Sequence[Trace],
    facts_by_device: dict[str, Facts],
    attempted: Iterable[str],
    inventory: Sequence[Node],
    read: Callable[[list[Node]], list[DeviceCapture]],
    *,
    refresh: Callable[[], None] | None = None,
    max_hops: int = MAX_HOPS,
    limit: int = FOLLOW_LIMIT,
    exclude: Sequence[str] = (),
) -> list[DeviceCapture]:
    """Read the switches the traces point at, hop by hop, until they settle.

    `facts_by_device` gains every switch read and each trace's sightings and
    hops are brought up to date. `refresh` re-derives the traces from it after
    each round; by default only the sightings are re-placed, and a caller with
    DvR searches to redo passes its own. The return value is the extra captures, so
    the caller can log them and count the ones that could not be read.

    A trace stops when it is located, when it has no new pointer, or when every
    pointer it has is not in the inventory, excluded, not VOSS, or over the
    limit. The whole run stops after `max_hops` rounds.
    """
    by_name = {n.name: n for n in inventory}
    done = set(attempted)
    extra: list[DeviceCapture] = []
    handled: dict[int, set[str]] = {id(t): set() for t in traces}

    for _ in range(max_hops):
        want: dict[str, Node] = {}
        planned: list[tuple[Trace, str, str, str, Node]] = []
        for trace in traces:
            if trace.located or not trace.macs:
                continue
            for pointer, by, kind in _pointers(trace):
                key = pointer.lower()
                if key in handled[id(trace)]:
                    continue
                handled[id(trace)].add(key)
                node, why = find_node(pointer, inventory, near=by_name.get(by))
                if node is None:
                    trace.hops.append(Hop(by, kind, pointer, None, False, why))
                    continue
                if node.name in done:
                    # Already read, by the selection or an earlier hop: what it
                    # said is already in the sightings, so there is nothing to add.
                    continue
                if any(fnmatch.fnmatch(node.name, pat) for pat in exclude):
                    why = f"{node.name} is excluded by --exclude"
                    trace.hops.append(Hop(by, kind, pointer, node.name, False, why))
                    continue
                if node.platform is not Platform.VOSS:
                    why = (
                        f"{node.name} is {node.platform.value}, and tt cannot read an "
                        f"{node.platform.value.upper()} forwarding table yet"
                    )
                    trace.hops.append(Hop(by, kind, pointer, node.name, False, why))
                    continue
                if node.name not in want and len(extra) + len(want) >= limit:
                    why = (
                        f"not read: the follow limit of {limit} extra switch(es) was reached. "
                        f"Raise --follow-limit, or select {node.name} with -d"
                    )
                    trace.hops.append(Hop(by, kind, pointer, node.name, False, why))
                    continue
                want[node.name] = node
                planned.append((trace, by, pointer, kind, node))
        if not want:
            break

        captures = read(list(want.values()))
        failed: dict[str, str] = {}
        for capture in captures:
            done.add(capture.name)
            extra.append(capture)
            if capture.reachable:
                facts_by_device[capture.name] = facts_for(capture)
            else:
                failed[capture.name] = capture.error or "could not be read"
        for trace, by, pointer, kind, node in planned:
            error = failed.get(node.name)
            why = f"{node.name} could not be read: {error}" if error else ""
            trace.hops.append(Hop(by, kind, pointer, node.name, True, why))
        if refresh is not None:
            refresh()
        else:
            place(traces, facts_by_device)

    return extra
