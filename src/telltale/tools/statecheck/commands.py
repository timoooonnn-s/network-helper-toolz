"""Which commands each check group needs.

Grouped rather than listed flat so a run can ask for part of the picture - a
port change does not need the unicast FIB - and so a skipped group names
itself in the report.

`absent_ok` carries the release spread. This estate runs 8.x through 9.4.2 and
"this command does not exist here" is the commonest single failure; a command
marked `absent_ok` that is refused produces a skip, and one that is not produces
a finding, because *that* absence is itself news.
"""

from __future__ import annotations

from fabric_weft.session import Platform

from telltale.core.collect import Ask

#: Check groups, in report order. The order is deliberate: physical first, then
#: aggregation, then the fabric that rides on it, then L3 - which is the order
#: an engineer troubleshoots in, and the order in which a failure explains the
#: failures below it.
GROUPS: dict[str, tuple[Ask, ...]] = {
    "system": (
        Ask("show sys-info", "system"),
        Ask("show software", "system", absent_ok=True),
        # Free space on flash, for the preflight free_space check. absent_ok
        # because a release that does not have `dir` should read as "not
        # checked", not as a failed read.
        Ask("dir", "system", absent_ok=True),
    ),
    "ports": (
        Ask("show interfaces gigabitEthernet state", "ports"),
        Ask("show interfaces gigabitEthernet name", "ports", absent_ok=True),
        Ask("show interfaces gigabitEthernet interface", "ports", absent_ok=True),
        # Error counters. A rising FCS count is the difference between "the
        # link is up" and "the link works", and it is the first thing to look
        # at when a change is blamed for packet loss that predates it. VOSS
        # prints CRC errors under ERROR FCS; there is no column called CRC.
        Ask("show interfaces gigabitEthernet error", "ports", absent_ok=True),
    ),
    "lacp": (
        Ask("show lacp interface", "lacp", absent_ok=True),
        # VLACP: the only detector on this platform for a link that is up at
        # the PHY and carries nothing end to end. Parsed since fabric-weft
        # landed `VlacpInterface`; before that this was captured and reported
        # as unparsed, and the note saying so outlived the parser by a day.
        Ask("show vlacp interface", "lacp", absent_ok=True),
        # The global switch. A port carrying `vlacp enable` while this is off
        # is configured and inert, and the per-port table reports it exactly as
        # it reports a port whose partner has gone silent. Without this command
        # the two cannot be told apart, and they call for opposite actions.
        Ask("show vlacp", "lacp", absent_ok=True),
    ),
    "mlt": (
        Ask("show mlt", "mlt"),
        Ask("show virtual-ist", "mlt", absent_ok=True),
        Ask("show smlt mlt", "mlt", absent_ok=True),
    ),
    "lldp": (
        Ask("show lldp neighbor", "lldp", absent_ok=True),
        # The summary carries the two fields a verifier actually asserts, so it
        # is worth having when the detailed command is refused or truncated.
        Ask("show lldp neighbor summary", "lldp", absent_ok=True),
    ),
    "isis": (
        Ask("show isis adjacencies", "isis"),
        Ask("show isis interface", "isis", absent_ok=True),
    ),
    "isid": (
        Ask("show i-sid", "isid", absent_ok=True),
        Ask("show interfaces gigabitEthernet i-sid", "isid", absent_ok=True),
        Ask("show vlan i-sid", "isid", absent_ok=True),
        Ask("show vlan basic", "isid", absent_ok=True),
    ),
    "l3": (
        Ask("show ip interface", "l3", absent_ok=True),
        Ask("show ip arp", "l3", absent_ok=True),
        Ask("show ip vrf", "l3", absent_ok=True),
    ),
    "fabric": (
        Ask("show isis spbm", "fabric", absent_ok=True),
        Ask("show isis spbm i-sid all", "fabric", absent_ok=True),
        Ask("show isis spbm nick-name", "fabric", absent_ok=True),
    ),
    # Only the global settings. The per-port readings - `basic`, `detail`,
    # `temperature`, `voltage` - have no parser, because every capture of them
    # is from the Digital Twin, which has no optics fitted: the headers are
    # known and the row shape is not. See docs/captures-wanted.md.
    "optics": (Ask("show pluggable-optical-modules config", "optics", absent_ok=True),),
    # DvR. `show dvr` answers on every switch - with `There is no DVR instance.`
    # on the many that have none - so it is the cheapest way to learn whether
    # any of the rest means anything here. The per-HOST tables (`host-entries`,
    # `database`, `backbone-entries`) are not asked for here: they carry a row
    # per host in the domain and are searched per address by `tt where`.
    "dvr": (
        Ask("show dvr", "dvr", absent_ok=True),
        # The domain's own membership count, and the authority on it. The
        # backbone table counts this node's AREA and the two disagree: on the
        # dvr4 captures `backbone-members` reports Home 1 of 1 while
        # `show dvr members` on the same node reports 1 out of 2. Judging
        # membership by the area count alone passes a node that has resolved
        # half its domain.
        Ask("show dvr members", "dvr", absent_ok=True),
        Ask("show dvr backbone-members", "dvr", absent_ok=True),
        # The configuration side and the advertised side of the same subnets.
        # Both are per-SUBNET and bounded - one row per DvR interface - unlike
        # `host-entries` and `database`, which carry a row per host and belong
        # to `tt where`. Together they answer the one question neither answers
        # alone: an interface that is enabled and not in the routes table is a
        # subnet the Leaves will not learn, while the interface itself is up,
        # has its gateway, and passes every other check in this sweep.
        Ask("show dvr interfaces", "dvr", absent_ok=True),
        Ask("show dvr routes", "dvr", absent_ok=True),
    ),
}

#: Groups a run asks for when it is not told. Everything but the two expensive
#: ones: the unicast FIB and the I-SID MAC table are big enough on a production
#: node to change how long a sweep takes, and neither is needed to answer "is
#: this healthy".
DEFAULT_GROUPS: tuple[str, ...] = (
    "system",
    "ports",
    "lacp",
    "mlt",
    "lldp",
    "isis",
    "isid",
    "l3",
    "fabric",
    "optics",
    "dvr",
)

#: Asked only when something needs them. `show i-sid mac-address-entry` is 3278
#: rows and 1.6 MB on one real production leaf.
HEAVY: dict[str, tuple[Ask, ...]] = {
    "macs": (Ask("show i-sid mac-address-entry", "isid", absent_ok=True),),
    "fib": (Ask("show isis spbm unicast-fib", "fabric", absent_ok=True),),
    "routes": (Ask("show ip route", "l3", absent_ok=True),),
}

#: Platforms this tool can check. ERS/BOSS is read by fabric-weft through
#: differently named parsers that are deliberately not in the command map, so
#: an ERS node needs its own command table and its own checks - not a silent
#: half-run under the Fabric Engine ones.
SUPPORTED: frozenset[Platform] = frozenset({Platform.VOSS})


#: Commands this tool sends and keeps, but cannot yet turn into findings,
#: because no parser exists for them. They are reported as skips naming the
#: raw file, never as passes. Remove an entry the moment a parser lands.
#:
#: An entry here costs a SKIP on every run, and a SKIP forces INCOMPLETE - so a
#: stale entry makes a complete run report as incomplete forever. `show vlacp
#: interface` sat here after its parser landed and did exactly that.
#: `test_unparsed_is_not_stale` fails on any entry that now has a parser.
UNPARSED: dict[str, str] = {}


class UnknownGroup(Exception):
    pass


def asks_for(groups: list[str], extras: list[str] | None = None) -> list[Ask]:
    """The commands for `groups`, de-duplicated, in group order."""
    unknown = [g for g in groups if g not in GROUPS]
    if unknown:
        raise UnknownGroup(
            f"unknown check group(s) {', '.join(unknown)}; known: {', '.join(GROUPS)}"
        )
    unknown_extras = [e for e in (extras or []) if e not in HEAVY]
    if unknown_extras:
        raise UnknownGroup(
            f"unknown extra(s) {', '.join(unknown_extras)}; known: {', '.join(HEAVY)}"
        )
    out: list[Ask] = []
    seen: set[str] = set()
    for name in list(GROUPS) + list(HEAVY):
        bucket = GROUPS.get(name) or HEAVY.get(name, ())
        if name not in groups and name not in (extras or []):
            continue
        for ask in bucket:
            if ask.command not in seen:
                seen.add(ask.command)
                out.append(ask)
    return out
