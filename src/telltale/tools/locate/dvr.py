"""Resolving an address through DvR, which is a search of nodes, not a lookup.

In a DvR estate the Controllers hold the routing interfaces, so an edge switch
has no ARP table to ask and `tt where`'s usual first step - "resolve the IP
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

import re
from dataclasses import dataclass
from typing import Any

from telltale.core.facts import Facts

#: The command this module reads. `absent_ok`, because a switch with no DvR
#: domain answers `There is no DVR instance.`, which is an answer, not a fault.
COMMAND = "show dvr host-entries"

#: Read alongside it, because it is the only command that says how big the
#: domain is. A node lists only the members it has resolved - each Controller of
#: the lab pair names ONLY ITSELF - but every one of them prints the domain's own
#: total. Without it, asking one node of a two-node domain and finding nothing
#: looks exactly like asking the whole domain and finding nothing.
MEMBERS = "show dvr members"

#: Read with them. `show dvr host-entries` gives a NEXT HOP, which on an entry
#: that was relayed is the node the path goes THROUGH; this table gives the
#: ADV-CONTROLLER, which is the node that learned the host on its own UNI port
#: and advertised it. The two differ exactly when it matters - a domain with a
#: BCB between its Controllers - and following the next hop then sends someone
#: to a backbone node that has no host on it at all.
BACKBONE = "show dvr backbone-entries"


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
class BackboneSighting:
    """One `show dvr backbone-entries` row: the host, and who advertises it."""

    device: str
    """The node that answered - never where the host is."""

    address: str
    mac: str
    l2_isid: int | None
    adv_controller: str | None
    next_hop: str | None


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

    authoritative: tuple[str, ...] = ()
    """Nodes that have resolved the WHOLE domain, and so answer for all of it.

    This is what makes asking one switch enough. A node that has paired with
    every member holds the entries distributed from them - its host table is the
    domain's, not just its own - so one such answer settles the question and
    there is no reason to log in anywhere else.
    """

    islands: tuple[str, ...] = ()
    """Nodes that answered but have paired with nobody, so they know only their
    own ports. An island's silence about a host is not evidence about the host.
    """

    backbone: tuple[BackboneSighting, ...] = ()
    """`show dvr backbone-entries` rows for the address, from every node asked."""

    @property
    def owners(self) -> tuple[str, ...]:
        """The Controllers the backbone says advertise the address, de-duplicated.

        This is the one name in DvR that means "the host is on THAT node's
        port". Everything else - a next hop, a nickname - is a direction.
        """
        seen: dict[str, None] = {}
        for sighting in self.backbone:
            name = (sighting.adv_controller or "").strip()
            if name:
                seen.setdefault(name, None)
        return tuple(seen)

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
        # One node that can see the whole domain is a complete search: it holds
        # what the others distributed. Only when no such node answered does it
        # matter how many were asked.
        if self.authoritative:
            return not self.silent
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
        # The backbone table carries the MAC as well, and it is the only source
        # of one when none of the nodes asked holds a host entry of its own for
        # the address - which is the ordinary state anywhere but the Controller
        # whose port the host is on.
        for sighting in self.backbone:
            if sighting.mac:
                seen.setdefault(sighting.mac.lower(), None)
        return tuple(seen)

    def health_note(self) -> str | None:
        """A broken domain, which is true whether or not the search was partial.

        A node reporting `Remote: 0 out of 0` has paired with nobody, so it
        answers only for its own ports. Asking every such node still covers the
        estate - the union of their own ports is all the ports - so this is not
        a completeness problem and must not be reported as one. It is worth
        saying anyway: in production it means DvR distribution is down, which is
        a fault of its own and the reason one switch was not enough.
        """
        if not self.islands or self.authoritative:
            return None
        names = ", ".join(sorted(self.islands))
        has = "has" if len(self.islands) == 1 else "have"
        return (
            f"{names} {has} paired with no other DvR node (Remote: 0 out of 0), so each knows "
            f"only its own ports. In a working domain one node answers for all of them - this "
            f"one is not distributing"
        )

    def owner_note(self) -> str | None:
        """Whose port to go and look at, when the search itself found only a direction.

        Said only when no row named a port here: when one did, the answer is
        already a place and repeating the owner adds nothing.
        """
        if not self.owners or any(hit.is_location for hit in self.hits):
            return None
        names = ", ".join(sorted(self.owners))
        is_are = "is" if len(self.owners) == 1 else "are"
        return (
            f"the backbone says {names} {is_are} advertising it, which is the node that "
            f"learned it on its own port - ask it for the port"
        )

    def caveat(self) -> str | None:
        """The sentence that has to be printed when the search was partial.

        Silence from a node that could not be read always counts. The other two
        reasons do not apply once a node has answered for the whole domain: it
        holds what the rest distributed, so neither the number of nodes asked
        nor a name it points at leaves anything unsearched.
        """
        parts = []
        if self.silent:
            parts.append(
                f"{len(self.silent)} DvR node(s) could not be read "
                f"({', '.join(sorted(self.silent))})"
            )
        if not self.authoritative:
            if self.elsewhere:
                parts.append(
                    f"an answer names {', '.join(sorted(self.elsewhere))}, which was not asked"
                )
            if self.short_of_the_domain:
                parts.append(
                    f"only {len(self.asked)} of the domain's {self.domain_size} "
                    f"DvR node(s) were asked"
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


def _sighting(device: str, entry: Any) -> BackboneSighting:
    return BackboneSighting(
        device=device,
        address=getattr(entry, "address", "") or "",
        mac=(getattr(entry, "mac_address", "") or "").lower(),
        l2_isid=getattr(entry, "l2_isid", None),
        adv_controller=getattr(entry, "adv_controller", None),
        next_hop=getattr(entry, "next_hop", None),
    )


#: The whole answer of a switch that is in no DvR domain.
_NO_INSTANCE = re.compile(r"^\s*There is no DVR instance\.?\s*$", re.IGNORECASE | re.MULTILINE)


def answered(facts: Facts, command: str) -> bool:
    """Whether `command` came back from a switch that has a DvR instance.

    A switch in no domain answers `There is no DVR instance.` That is not an
    error, so the command comes back, and it parses to no records. Exactly the
    same as a Controller whose hosts are all on its peer. Counting it as asked
    was a bug: on a live `--site` run every non-DvR switch counted towards the
    domain's member total, and a search that had reached part of the domain
    could pass for one that had reached all of it.
    """
    text = facts.capture.text(command)
    return text is not None and not _NO_INSTANCE.search(text)


def carries_dvr(facts: Facts) -> bool:
    """Whether this node's own DvR host table was read.

    Not whether it produced rows: a Controller whose hosts are all on its peer
    is still a DvR node, and still has to be counted as asked.
    """
    return answered(facts, COMMAND)


def is_dvr_node(facts: Facts) -> bool:
    """Whether this node is in a DvR domain, from whatever DvR output was read.

    `show dvr members` is enough: a member always lists at least itself.
    """
    return bool(facts.records(MEMBERS)) or carries_dvr(facts)


def sources(facts_by_device: dict[str, Facts]) -> list[str]:
    """The DvR nodes whose host tables have to be read, and no more.

    A node that has resolved the whole domain holds what every member
    distributed, so ONE such node per domain answers for all of them. That is
    the difference between reading one Controller's host table and reading
    every Controller's. A domain is told apart by the members its authoritative
    node lists. A node that is not authoritative is read itself, unless an
    authoritative node already lists it.
    """
    nodes = [(d, f) for d, f in sorted(facts_by_device.items()) if is_dvr_node(f)]
    chosen: list[str] = []
    covered: set[str] = set()
    for device, facts in nodes:
        if not sees_whole_domain(facts):
            continue
        names = member_names({device: facts})
        if names and names <= covered:
            continue
        chosen.append(device)
        covered |= names
    for device, facts in nodes:
        if device in chosen or sees_whole_domain(facts):
            continue
        own = member_names({device: facts})
        if own and own <= covered:
            continue
        chosen.append(device)
    return chosen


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


def sees_whole_domain(facts: Facts) -> bool:
    """Whether this node has resolved every member, and so answers for them all.

    `show dvr members` prints `<resolved> out of <total>`. When they match, the
    node has paired with the domain and holds the host entries the others
    distributed - which is why one switch is normally enough and `tt where` does
    not need to log in to the rest.
    """
    for member in facts.records(MEMBERS):
        resolved = getattr(member, "resolved_here", None)
        total = getattr(member, "declared_total", None)
        if resolved is not None and total is not None:
            return bool(resolved >= total)
    return False


def is_island(facts: Facts) -> bool:
    """Whether this node holds nothing distributed from anywhere else.

    `Remote: 0 out of 0` in `show dvr host-entries`, which is the lab's state and
    a fault in production: the node answers only for its own ports, so its
    silence about a host says nothing about the host.
    """
    rows = facts.records(COMMAND)
    if not rows:
        return False
    remote = getattr(rows[0], "remote_total", None)
    return remote == 0 and not sees_whole_domain(facts)


def member_names(facts_by_device: dict[str, Facts]) -> set[str]:
    """Every DvR member name the asked nodes know, as the switches spell them."""
    return {
        name
        for facts in facts_by_device.values()
        for member in facts.records(MEMBERS)
        if (name := (getattr(member, "system_name", "") or "").strip())
    }


def search(
    facts_by_device: dict[str, Facts],
    address: str,
    unread: tuple[str, ...],
    *,
    by_mac: bool = False,
) -> DvrSearch:
    """Ask every DvR node that was read, and say what was left unasked.

    `by_mac` matches the rows on their MAC instead of their IP. A host table
    row carries both, so a MAC query gets the host's address, its owner and,
    from the owner, its port, the same way an IP query does.
    """

    def wanted(entry: Any) -> bool:
        if by_mac:
            return (getattr(entry, "mac_address", "") or "").lower() == address
        return (getattr(entry, "address", "") or "") == address

    hits: list[DvrHit] = []
    backbone: list[BackboneSighting] = []
    asked: list[str] = []
    whole: list[str] = []
    alone: list[str] = []
    for device, facts in sorted(facts_by_device.items()):
        if not carries_dvr(facts):
            continue
        asked.append(device)
        if sees_whole_domain(facts):
            whole.append(device)
        elif is_island(facts):
            alone.append(device)
        for entry in facts.records(COMMAND):
            if wanted(entry):
                hits.append(_hit(device, entry))
        for entry in facts.records(BACKBONE):
            if wanted(entry):
                backbone.append(_sighting(device, entry))

    # A node's `next_hop` is a system name as the SWITCH spells it, which is
    # not the name the inventory uses for it - here the captures are keyed
    # `fe-9.4-dojo-dvr4-fe-01` and the switch says `fe-01`. Comparing against
    # the inventory keys alone makes every node's own answer look like a
    # pointer to somewhere nobody asked. `show dvr members` is the translation:
    # each node names at least itself there, in the switch's own spelling.
    known = set(facts_by_device) | set(unread) | member_names(facts_by_device)
    pointers = [(hit.next_hop or "").strip() for hit in hits]
    # An advertising Controller counts the same way, and is the stronger
    # pointer of the two: a next hop may be a backbone node that merely passes
    # the entry on, while this is the node that holds the host.
    pointers += [(sighting.adv_controller or "").strip() for sighting in backbone]
    named = {
        hop
        for hop in pointers
        if hop and hop not in known and not hop.startswith("0.")  # a nickname, not a host name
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
        authoritative=tuple(whole),
        islands=tuple(alone),
        backbone=tuple(backbone),
    )
