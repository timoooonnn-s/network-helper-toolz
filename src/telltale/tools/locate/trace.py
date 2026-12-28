"""Find where an endpoint actually is.

The question is "I have a MAC or an IP, which switch and which port is it on",
and on SPB it is harder than it sounds. A MAC shows up in the forwarding table
of nearly every switch in the service, and all but one of those sightings is
the switch telling you *which way it sent the frame*, not where the device is.
Reading a MAC table and believing the first hit is how an engineer ends up at
the wrong patch panel.

Two tables are read, because neither is complete on its own. fabric-weft's own
note on the I-SID FDB says it: on a flex-UNI port - an ELAN I-SID with a
customer VID or untagged traffic - the switch learns end-device MACs there and
*not* in `show vlan mac-address-entry`.

Every sighting is then placed, and the placement is the whole value of the
tool:

    edge            a front port with nothing switch-like behind it. This is
                    the answer: the device is on this port of this switch.
    behind-switch   a front port whose LLDP neighbour is a switch. The device
                    is further down, through that switch.
    uplink          an NNI, or a member of an MLT. The switch is telling you
                    the direction it forwards, nothing more.
    fabric          learned over SPB from another BEB, which the row names.
                    The device is at that BEB, not here.
    ist-peer        on the vIST peer's leg. This switch forwards for it and
                    does not own it.
    self / cpu      the switch's own address, or its CPU port.

Only `edge` means "here". Everything else is a direction, and the report says
so in those words, because the failure mode this tool exists to prevent is
reading a direction as a location.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from telltale.core.facts import Facts

_HEX = re.compile(r"[^0-9a-f]")


class MacFormat(ValueError):
    """The text given is not a MAC address."""


def normalise_mac(text: str) -> str:
    """`aabb.ccdd.eeff`, `AA-BB-CC-DD-EE-FF`, `aabbccddeeff` -> `aa:bb:cc:dd:ee:ff`.

    Everybody's copy-paste source spells it differently: the switch uses
    colons, Windows uses hyphens, a wiki table uses dots and a CMDB export
    uses nothing at all. Accepting one spelling would mean the tool works
    only when the MAC came from a switch, which is the one case where you
    already knew the answer.
    """
    digits = _HEX.sub("", text.strip().lower())
    if len(digits) != 12:
        raise MacFormat(f"{text!r} is not a MAC address: {len(digits)} hex digit(s), 12 expected")
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def looks_like_mac(text: str) -> bool:
    try:
        normalise_mac(text)
    except MacFormat:
        return False
    return True


class Placement(StrEnum):
    EDGE = "edge"
    BEHIND_SWITCH = "behind-switch"
    UPLINK = "uplink"
    FABRIC = "fabric"
    IST_PEER = "ist-peer"
    SELF = "self"
    CPU = "cpu"


#: Best first. A device is reported at the best placement found anywhere; the
#: rest are shown as directions, not locations.
RANK: tuple[Placement, ...] = (
    Placement.EDGE,
    Placement.BEHIND_SWITCH,
    Placement.UPLINK,
    Placement.IST_PEER,
    Placement.FABRIC,
    Placement.CPU,
    Placement.SELF,
)

HERE = frozenset({Placement.EDGE})
"""The placements that mean the device is on this switch's own port."""


@dataclass(frozen=True, slots=True)
class Sighting:
    """One row of one switch's forwarding table, placed."""

    device: str
    mac: str
    placement: Placement
    interface: str
    port: str | None
    vlan_id: int | None = None
    isid: int | None = None
    status: str = ""
    behind: str | None = None
    """What is on the far side: the BEB for `fabric`, the LLDP neighbour for
    `behind-switch`. The next place to look."""
    neighbour_descr: str | None = None
    command: str = ""

    members: tuple[str, ...] = ()
    """When the interface is an MLT: its member ports, so the report names
    something you can actually go and look at."""

    @property
    def at(self) -> str:
        if self.port:
            return f"{self.device} {self.port}"
        if self.members:
            return f"{self.device} {self.interface} ({', '.join(self.members)})"
        return f"{self.device} {self.interface}"

    def as_row(self) -> dict[str, Any]:
        return {
            "mac": self.mac,
            "device": self.device,
            "port": self.port or self.interface,
            "members": ", ".join(self.members),
            "placement": str(self.placement),
            "vlan": self.vlan_id,
            "isid": self.isid,
            "behind": self.behind or "",
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class Topology:
    """What one switch says about its own ports, used to place a sighting."""

    nni: frozenset[str]
    mlt_members: frozenset[str]
    neighbours: dict[str, tuple[str | None, str | None]]
    """port -> (system name, description) from LLDP."""
    mlts: dict[str, tuple[str, ...]]
    """Every way an MLT is named -> its member ports. The I-SID table spells it
    `MLT-408`, the VLAN table spells it with the MLT's configured name
    (`MLT035.s.1/2/23/24`), and `show mlt` has both, so both are keys."""

    @classmethod
    def of(cls, facts: Facts) -> Topology:
        nni = {
            _port(getattr(i, "interface", "") or getattr(i, "port", ""))
            for i in facts.isis_interfaces
        }
        members: set[str] = set()
        mlts: dict[str, tuple[str, ...]] = {}
        for mlt in facts.mlts:
            own = tuple(getattr(mlt, "members", ()) or ())
            members.update(own)
            mlt_id = getattr(mlt, "mlt_id", None)
            if mlt_id is not None:
                mlts[f"mlt-{mlt_id}"] = own
                mlts[str(mlt_id)] = own
            name = getattr(mlt, "name", None)
            if name:
                mlts[name.strip().lower()] = own
        neighbours = {
            getattr(n, "local_port", ""): (
                getattr(n, "system_name", None),
                getattr(n, "system_description", None) or getattr(n, "sys_descr", None),
            )
            for n in facts.lldp_neighbors
        }
        return cls(frozenset(nni - {""}), frozenset(members), neighbours, mlts)

    def members_of(self, interface: str) -> tuple[str, ...]:
        """The front ports behind an interface named as an MLT, if it is one."""
        return self.mlts.get(interface.strip().lower(), ())


def _port(text: str) -> str:
    """`Port-1/1`, `Port1/1`, `1/1` -> `1/1`. Everything else unchanged."""
    return re.sub(r"^Port-?", "", text or "", flags=re.IGNORECASE)


_SWITCH_HINT = re.compile(
    r"VSP|VOSS|Fabric Engine|Ethernet Routing Switch|ERS\b|Switch Engine|EXOS|BOSS",
    re.IGNORECASE,
)


def _is_switch(name: str | None, descr: str | None) -> bool:
    """Is the thing LLDP reports on this port a switch rather than an endpoint?

    Judged on the description the neighbour sends, not on its name: a naming
    convention is a local habit and this has to work for whatever is plugged
    in. A server's LLDP agent reports its model ('ProLiant DL380 Gen10'); a
    switch reports a switch.
    """
    return bool(descr and _SWITCH_HINT.search(descr)) or bool(
        name and descr is None and _SWITCH_HINT.search(name)
    )


def _classify_ports(
    ports: tuple[str, ...], topology: Topology
) -> tuple[Placement, str | None, str | None]:
    """Place a set of front ports: what is on the far side of them, as a group.

    Used for a single port and for every member of an MLT alike. An MLT is not
    automatically an uplink - a dual-homed server is an MLT too, and it is
    precisely the thing somebody is looking for.
    """
    if not ports:
        return Placement.UPLINK, None, None
    if all(p in topology.nni for p in ports):
        return Placement.UPLINK, None, None
    for port in ports:
        name, descr = topology.neighbours.get(port, (None, None))
        if _is_switch(name, descr):
            return Placement.BEHIND_SWITCH, name, descr
    name, descr = next(
        ((n, d) for p in ports for n, d in [topology.neighbours.get(p, (None, None))] if n or d),
        (None, None),
    )
    return Placement.EDGE, name, descr


def _place(
    *,
    port: str | None,
    interface: str,
    status: str,
    entry_type: str | None,
    tunnel: str | None,
    smlt_remote: bool,
    topology: Topology,
) -> tuple[Placement, str | None, str | None]:
    """(placement, what is behind it, the neighbour's description)."""
    kind = (entry_type or "").upper()
    if status.lower() == "self":
        return Placement.SELF, None, None
    if kind == "IST_PEER" or smlt_remote:
        return Placement.IST_PEER, tunnel, None
    if kind == "NON-LOCAL" or tunnel:
        return Placement.FABRIC, tunnel, None

    ports = (port,) if port else topology.members_of(interface)
    ports = tuple(p for p in ports if p)

    if kind == "LOCAL":
        # The switch has said outright that this MAC is on its own UNI. That
        # settles the direction question, so the only thing left to say is
        # whether something switch-like is on the far end of the cable - and
        # when `show mlt` or LLDP were not read, nothing can be said about that
        # and the switch's own word stands.
        if not ports:
            return Placement.EDGE, None, None
        placement, behind, descr = _classify_ports(ports, topology)
        if placement is Placement.UPLINK:
            # A LOCAL entry cannot be behind an NNI; trust the switch, not the
            # port's role, and report it as what it is.
            return Placement.EDGE, behind, descr
        return placement, behind, descr

    if not ports:
        if interface.upper().startswith("MLT"):
            # An MLT this switch did not list in `show mlt`: it exists, but
            # nothing here can say what is behind it.
            return Placement.UPLINK, None, None
        return Placement.CPU, None, None

    return _classify_ports(ports, topology)


def sightings_for(facts: Facts, macs: frozenset[str]) -> list[Sighting]:
    """Every row of this switch's two forwarding tables matching `macs`."""
    topology = Topology.of(facts)
    found: list[Sighting] = []

    for row in facts.vlan_macs:
        mac = (getattr(row, "mac", "") or "").lower()
        if mac not in macs:
            continue
        placement, behind, descr = _place(
            port=getattr(row, "port", None),
            interface=getattr(row, "interface", ""),
            status=getattr(row, "status", ""),
            entry_type=None,
            tunnel=getattr(row, "tunnel", None),
            smlt_remote=bool(getattr(row, "smlt_remote", False)),
            topology=topology,
        )
        found.append(
            Sighting(
                device=facts.device,
                mac=mac,
                placement=placement,
                interface=getattr(row, "interface", ""),
                port=getattr(row, "port", None),
                vlan_id=getattr(row, "vlan_id", None),
                status=getattr(row, "status", ""),
                behind=behind,
                neighbour_descr=descr,
                members=topology.members_of(getattr(row, "interface", "")),
                command="show vlan mac-address-entry",
            )
        )

    for row in facts.isid_macs:
        mac = (getattr(row, "mac", "") or "").lower()
        if mac not in macs:
            continue
        placement, behind, descr = _place(
            port=getattr(row, "port", None),
            # `endpoint`, not `interface`: the prefix on a flex-UNI row is what
            # the MAC arrived tagged as, not where it is.
            interface=getattr(row, "endpoint", "") or getattr(row, "interface", ""),
            status=getattr(row, "status", ""),
            entry_type=getattr(row, "entry_type", None),
            tunnel=getattr(row, "dest_sysname", None),
            smlt_remote=False,
            topology=topology,
        )
        found.append(
            Sighting(
                device=facts.device,
                mac=mac,
                placement=placement,
                interface=getattr(row, "endpoint", "") or getattr(row, "interface", ""),
                port=getattr(row, "port", None),
                isid=getattr(row, "isid", None),
                vlan_id=getattr(row, "customer_vid", None),
                status=getattr(row, "status", ""),
                behind=behind,
                neighbour_descr=descr,
                members=topology.members_of(
                    getattr(row, "endpoint", "") or getattr(row, "interface", "")
                ),
                command="show i-sid mac-address-entry",
            )
        )
    return found


def macs_for_ip(facts_by_device: dict[str, Facts], ip: str) -> dict[str, str]:
    """ip -> {device that answered: mac}. ARP only exists on the L3 nodes."""
    out: dict[str, str] = {}
    for device, facts in facts_by_device.items():
        for entry in facts.arp_entries:
            if getattr(entry, "ip_address", None) == ip:
                mac = (getattr(entry, "mac", "") or "").lower()
                if mac:
                    out[device] = mac
    return out


@dataclass
class Trace:
    """What was asked, and everything found for it."""

    query: str
    macs: list[str] = field(default_factory=list)
    sightings: list[Sighting] = field(default_factory=list)
    note: str = ""
    """Why there is no answer, when there is none."""

    hops: list[Any] = field(default_factory=list)
    """The `follow.Hop`s: each pointer offered, and whether it was followed."""

    dvr: Any = None
    """The `DvrSearch` for an IP target, when there was one.

    It carries two things the forwarding tables cannot: a port learned from the
    node that owns the host, and - more importantly - whether the search was
    complete. A DvR node answers only for hosts on its own UNI ports, so a
    search that skipped a node proves nothing, and `not found` must not be
    printed from it.
    """

    @property
    def dvr_location(self) -> Any | None:
        """The DvR hit that names a real access port, if any."""
        found = self.dvr
        if found is None:
            return None
        return next((h for h in found.hits if h.is_location), None)

    @property
    def dvr_incomplete(self) -> bool:
        """Whether an empty result here is about the question, not the host."""
        return self.dvr is not None and not self.dvr.complete

    @property
    def best(self) -> Sighting | None:
        if not self.sightings:
            return None
        return min(self.sightings, key=lambda s: RANK.index(s.placement))

    @property
    def located(self) -> bool:
        best = self.best
        if best is not None and best.placement in HERE:
            return True
        # DvR can place a host the forwarding tables cannot: the owning node
        # names the access port itself, and that is a location by any measure.
        return self.dvr_location is not None

    @property
    def verdict(self) -> str:
        best = self.best
        if best is not None and best.placement is Placement.EDGE:
            return "found"
        if self.dvr_location is not None:
            return "found"
        if best is None:
            # DvR knows the host and names who has it: that is a direction,
            # and "not found" would contradict the note printed under it.
            if self.dvr is not None and (self.dvr.owners or self.dvr.hits):
                return "direction only"
            # Never "not found" from a search that did not cover the estate.
            return "incomplete" if self.dvr_incomplete else "not found"
        return "direction only"

    def _reached(self, sighting: Sighting) -> str | None:
        """The inventory switch this sighting's pointer led to, if it was read."""
        name = (sighting.behind or "").strip().lower()
        for hop in self.hops:
            if hop.read and not hop.why and hop.pointer.strip().lower() == name:
                return str(hop.node)
        return None

    def summary(self) -> str:
        """One sentence a human can act on."""
        best = self.best
        placed = self.dvr_location
        if placed is not None and (best is None or best.placement is not Placement.EDGE):
            service = f" (I-SID {placed.l2_isid})" if placed.l2_isid else ""
            return (
                f"on {placed.device} port {placed.port}{service}, from that node's own DvR "
                f"host-entries - it learned the host on its own UNI port, so the port is real"
            )
        if best is None:
            pointers = sorted(
                {h.points_at for h in (self.dvr.hits if self.dvr else ()) if h.points_at}
            )
            if self.dvr is not None and self.dvr.owners:
                # The note under it names the owner; this says why it matters.
                return (
                    "known to DvR, but on no switch that was read - the node that owns it "
                    "names the port in its own host table"
                )
            if pointers:
                return (
                    f"not on any switch that was read. DvR points at {', '.join(pointers)} - "
                    f"ask there; a node names only hosts on its own ports"
                )
            return self.note or "not seen in any forwarding table that was read"
        if best.placement is Placement.EDGE:
            where = (
                f"{best.device} port {best.port}"
                if best.port
                else f"{best.device} {best.interface}"
                + (f", ports {', '.join(best.members)}" if best.members else "")
            )
            service = (
                f"I-SID {best.isid}"
                if best.isid
                else f"VLAN {best.vlan_id}"
                if best.vlan_id
                else ""
            )
            tail = f" ({service})" if service else ""
            if best.neighbour_descr:
                tail += f", LLDP there says {best.neighbour_descr!r}"
            return f"on {where}{tail}"
        reached = self._reached(best)
        if reached is not None:
            # The switch the direction named was followed and read, so "look
            # there" would send someone to a switch that has already answered.
            # Say what it answered.
            own = [s for s in self.sightings if s.device == reached]
            if any(s.placement in (Placement.SELF, Placement.CPU) for s in own):
                return (
                    f"{reached}'s own address: {best.device} learned it over the fabric from "
                    f"{best.behind}, and {reached} holds it as its own"
                )
            if not own:
                return (
                    f"{best.device} points at {best.behind}, but {reached} was read and has "
                    f"no entry for it - aged out there, or {best.device}'s entry is stale"
                )
        if best.placement is Placement.BEHIND_SWITCH:
            return (
                f"behind {best.behind or 'a switch'}, through {best.device} port {best.port}"
                f" - that switch has the port, and tt cannot read it from here"
            )
        if best.placement is Placement.FABRIC:
            return (
                f"not on any switch that was read: {best.device} learned it over the "
                f"fabric from {best.behind or 'another BEB'}. Look there"
            )
        if best.placement is Placement.IST_PEER:
            return f"on the vIST peer's leg, as {best.device} sees it - ask the peer"
        if best.placement is Placement.UPLINK:
            return (
                f"only ever seen towards an uplink ({best.at}), which is a direction, "
                f"not a location. The switch that owns the port was not read"
            )
        return f"only the switch's own address ({best.at})"
