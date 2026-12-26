"""Resolving an address through DvR, which is a search of nodes, not a lookup.

In a DvR estate the Controllers hold the routing interfaces, so an edge switch
has no ARP table to ask and `nh where`'s usual first step - "resolve the IP
through ARP" - finds nothing anywhere. `show dvr host-entries` is where the
mapping lives instead.

The trap, measured on a live 9.4 Controller pair on 2026-12-26 rather than read
anywhere: **a node answers only for the hosts on its own UNI ports.** fe-01 held
10.10.40.1, fe-02 held 10.10.40.2, and `show dvr host-entries ipv4 10.10.40.2`
asked on fe-01 answered `0 out of 2` - not a pointer to fe-02, not an error, an
empty table that reads exactly like "that host does not exist". The 9.4 guide
says why: a Controller "only distributes ARP entries that are locally learned on
its own UNI ports".

So one node's silence is not an answer, and the whole design of this module is
to stop a partial search from being reported as absence. Every DvR node in the
selection is asked, the answers are merged, and `DvrSearch.complete` is false
whenever a node that should have been asked was not - including a node that
another node's answer named and that was never in the selection at all. The
caller may only print NOT FOUND when it is true.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nethelp.core.facts import Facts

#: The command this module reads. `absent_ok`, because a switch with no DvR
#: domain answers `There is no DVR instance.`, which is an answer, not a fault.
COMMAND = "show dvr host-entries"

#: Read alongside it, because it is the only command that says how big the
#: domain is. A node lists only the members it has resolved - each Controller of
#: the lab pair names ONLY ITSELF - but every one of them prints the domain's own
#: total. Without it, asking one node of a two-node domain and finding nothing
#: looks exactly like asking the whole domain and finding nothing.
MEMBERS = "show dvr members"


@dataclass(frozen=True, slots=True)
class DvrHit:
    """One DvR host-entry row, and what it is worth as an answer."""

    device: str
    """The node that answered - not necessarily the node the host is on."""

    address: str
    mac: str
    port: str | None
    next_hop: str | None
    l2_isid: int | None
    domain_id: int | None
    entry_type: str
    owned_here: bool

    @property
    def is_location(self) -> bool:
        """True only when this row names a port you can go and look at.

        A node learns a host on its own UNI port and nowhere else, so only on
        its own entry does `port` mean the access port. On any other row the
        port is the local path towards `next_hop`.
        """
        return self.owned_here and bool(self.port) and self.port != "cpp"

    @property
    def is_switch_address(self) -> bool:
        """A `LOCAL` row: one of the switch's own interface addresses.

        It sits on `cpp` and is not a host, so it answers "that is the gateway",
        never "the device is here".
        """
        return self.entry_type == "LOCAL"

    @property
    def points_at(self) -> str | None:
        """The node to ask next, when this row is a direction and not a place."""
        if self.is_location:
            return None
        hop = (self.next_hop or "").strip()
        return hop or None

    @property
    def where(self) -> str:
        if self.is_switch_address:
            return f"{self.device} itself (its own gateway address)"
        return f"{self.device} {self.port}" if self.is_location else self.device


@dataclass(frozen=True, slots=True)
class DvrSearch:
    """What DvR knows about one address, and how much of the estate was asked."""

    address: str
    hits: tuple[DvrHit, ...]
    asked: tuple[str, ...]
    """The nodes that carry DvR and answered."""

    silent: tuple[str, ...]
    """Nodes that carry DvR, were selected, and could not be read."""

    elsewhere: tuple[str, ...]
    """Nodes another node's answer named, that were never asked at all."""

    domain_size: int | None = None
    """How many members the domain says it has, from `show dvr members`."""

    @property
    def in_a_dvr_estate(self) -> bool:
        return bool(self.asked or self.silent)

    @property
    def complete(self) -> bool:
        """Whether a NOT FOUND from this search would mean anything.

        False while any DvR node went unread, while an answer named a node that
        was not in the selection, or while fewer nodes were asked than the
        domain says it has. In each case the host may sit on a node nobody
        asked, and the empty result is about the question, not the host.

        The last of those is the one that matters most and the one a reachability
        check alone would miss: select a single Controller of a pair, ask it for
        the other one's host, and everything succeeds - one node, reachable,
        answering `0 out of 2`. Only the domain's own member count shows that
        half the estate was never asked.
        """
        return not (self.silent or self.elsewhere or self.short_of_the_domain)

    @property
    def short_of_the_domain(self) -> bool:
        """Fewer nodes asked than the domain says it has."""
        return self.domain_size is not None and len(self.asked) < self.domain_size

    @property
    def best(self) -> DvrHit | None:
        """The hit that is a real location, else the best direction."""
        return next(
            (h for h in self.hits if h.is_location),
            next((h for h in self.hits if not h.is_switch_address), None),
        )

    @property
    def macs(self) -> tuple[str, ...]:
        """Every MAC DvR gave for the address, de-duplicated, best first."""
        seen: dict[str, None] = {}
        for hit in sorted(self.hits, key=lambda h: not h.is_location):
            if hit.mac:
                seen.setdefault(hit.mac.lower(), None)
        return tuple(seen)

    def caveat(self) -> str | None:
        """The sentence that has to be printed when the search was partial."""
        parts = []
        if self.silent:
            parts.append(
                f"{len(self.silent)} DvR node(s) could not be read "
                f"({', '.join(sorted(self.silent))})"
            )
        if self.elsewhere:
            parts.append(
                f"an answer names {', '.join(sorted(self.elsewhere))}, which was not asked"
            )
        if self.short_of_the_domain:
            parts.append(
                f"only {len(self.asked)} of the domain's {self.domain_size} DvR node(s) were asked"
            )
        if not parts:
            return None
        return (
            "this DvR search was partial - "
            + "; ".join(parts)
            + ". A node answers only for hosts on its own ports, so this is not absence"
        )


def _hit(device: str, entry: Any) -> DvrHit:
    return DvrHit(
        device=device,
        address=getattr(entry, "address", "") or "",
        mac=(getattr(entry, "mac_address", "") or "").lower(),
        port=getattr(entry, "port", None),
        next_hop=getattr(entry, "next_hop", None),
        l2_isid=getattr(entry, "l2_isid", None),
        domain_id=getattr(entry, "domain_id", None),
        entry_type=(getattr(entry, "entry_type", "") or "").upper(),
        owned_here=bool(getattr(entry, "owned_here", False)),
    )


def carries_dvr(facts: Facts) -> bool:
    """Whether this node is in a DvR domain at all.

    A node with no domain answers `There is no DVR instance.`, which parses to
    no records - indistinguishable from a domain that simply holds no hosts.
    So the test is whether the command was answered without error, not whether
    it produced rows: a Controller whose hosts are all on its peer is still a
    DvR node, and still has to be counted as asked.
    """
    return facts.has(COMMAND)


def domain_size(facts_by_device: dict[str, Facts]) -> int | None:
    """The domain's own member count, as the nodes report it.

    Every member prints the same total, so the largest seen is taken: a node
    whose view is stale reports fewer, never more, and under-counting is the
    failure that lets a partial search pass for a complete one.
    """
    totals = [
        total
        for facts in facts_by_device.values()
        for member in facts.records(MEMBERS)
        if (total := getattr(member, "declared_total", None)) is not None
    ]
    return max(totals) if totals else None


def member_names(facts_by_device: dict[str, Facts]) -> set[str]:
    """Every DvR member name the asked nodes know, as the switches spell them."""
    return {
        name
        for facts in facts_by_device.values()
        for member in facts.records(MEMBERS)
        if (name := (getattr(member, "system_name", "") or "").strip())
    }


def search(facts_by_device: dict[str, Facts], address: str, unread: tuple[str, ...]) -> DvrSearch:
    """Ask every DvR node that was read, and say what was left unasked."""
    hits: list[DvrHit] = []
    asked: list[str] = []
    for device, facts in sorted(facts_by_device.items()):
        if not carries_dvr(facts):
            continue
        asked.append(device)
        for entry in facts.records(COMMAND):
            if (getattr(entry, "address", "") or "") == address:
                hits.append(_hit(device, entry))

    # A node's `next_hop` is a system name as the SWITCH spells it, which is
    # not the name the inventory uses for it - here the captures are keyed
    # `fe-9.4-dojo-dvr4-fe-01` and the switch says `fe-01`. Comparing against
    # the inventory keys alone makes every node's own answer look like a
    # pointer to somewhere nobody asked. `show dvr members` is the translation:
    # each node names at least itself there, in the switch's own spelling.
    known = set(facts_by_device) | set(unread) | member_names(facts_by_device)
    named = {
        hop
        for hit in hits
        if (hop := (hit.next_hop or "").strip())
        and hop not in known
        and not hop.startswith("0.")  # a nickname, not a host name
    }
    return DvrSearch(
        address=address,
        hits=tuple(hits),
        asked=tuple(asked),
        # A node that was selected but unreadable only matters if it might have
        # had DvR; nothing was read from it, so it has to be assumed it might.
        silent=unread,
        elsewhere=tuple(sorted(named)),
        domain_size=domain_size(facts_by_device),
    )
