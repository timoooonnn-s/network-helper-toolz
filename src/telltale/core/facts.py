"""Captured text into typed records, and typed records into JSON.

The parsing itself is fabric-weft's; this module is the thin layer that decides
what to do when a parse is incomplete, and gives the checks one place to ask
"what did this device say about its ports" without each of them knowing a
command string.

**A skipped line is reported, never ignored.** `ParseResult.skipped` means the
parser met a line it did not understand, which on a release this estate has not
captured yet is exactly the thing a check must not quietly pass over: a port
missing from a parse looks identical to a port that is down unless somebody
says so.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, TypeVar

from fabric_weft import parse
from fabric_weft.errors import WeftError

from telltale.core.collect import DeviceCapture

T = TypeVar("T")


def to_jsonable(value: Any) -> Any:
    """Any record fabric-weft returns, as something `json.dumps` accepts.

    `timedelta` becomes whole seconds and `datetime` an ISO string, both of
    which survive a round trip; a tuple becomes a list. Keeping the shape stable
    matters because a snapshot written today is read by a verify run next week.
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dt.timedelta):
        return int(value.total_seconds())
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    return value


@dataclass(slots=True)
class Facts:
    """One device's parsed state, and every reason a piece of it is missing.

    `gaps` is the honest half of this object. A check asks for records and gets
    an empty tuple whether the command was refused, the output was empty or the
    parse failed - so it must be able to find out which, and the report has to
    say so rather than counting a pass.
    """

    device: str
    capture: DeviceCapture
    _parsed: dict[str, tuple[Any, ...]] = field(default_factory=dict, repr=False)
    gaps: dict[str, str] = field(default_factory=dict)
    parse_warnings: list[str] = field(default_factory=list)

    def records(self, command: str) -> tuple[Any, ...]:
        """Every record `command` produced, or `()` with a reason in `gaps`."""
        if command in self._parsed:
            return self._parsed[command]
        text = self.capture.text(command)
        if text is None:
            self.gaps[command] = self.capture.why_missing(command)
            self._parsed[command] = ()
            return ()
        try:
            result = parse(command, text)
        except WeftError as exc:
            self.gaps[command] = f"could not be parsed: {exc}"
            self._parsed[command] = ()
            return ()
        if result.skipped:
            # Not fatal - the records that did parse are still true - but it has
            # to reach the report, because a short parse and a short device look
            # the same to every check downstream.
            self.parse_warnings.append(
                f"{command}: {len(result.skipped)} line(s) not understood by the parser "
                f"(first: {result.skipped[0].line.strip()[:80]!r}"
                f" - {result.skipped[0].reason})"
            )
        self._parsed[command] = tuple(result.records)
        return self._parsed[command]

    def one(self, command: str) -> Any | None:
        """The single record of a command that produces exactly one, or None."""
        records = self.records(command)
        return records[0] if records else None

    def has(self, command: str) -> bool:
        return self.capture.text(command) is not None

    # --- the groups a check asks for, by name rather than by command string ---

    @property
    def sys_info(self) -> Any | None:
        return self.one("show sys-info")

    @property
    def software(self) -> Any | None:
        return self.one("show software")

    @property
    def flash(self) -> Any | None:
        """`dir` -> one FlashUsage, or None where the command was not read."""
        return self.one("dir")

    @property
    def port_states(self) -> tuple[Any, ...]:
        return self.records("show interfaces gigabitEthernet state")

    @property
    def port_names(self) -> tuple[Any, ...]:
        return self.records("show interfaces gigabitEthernet name")

    @property
    def port_interfaces(self) -> tuple[Any, ...]:
        return self.records("show interfaces gigabitEthernet interface")

    @property
    def port_isids(self) -> tuple[Any, ...]:
        return self.records("show interfaces gigabitEthernet i-sid")

    @property
    def lacp_ports(self) -> tuple[Any, ...]:
        return self.records("show lacp interface")

    @property
    def vlacp_ports(self) -> tuple[Any, ...]:
        """`show vlacp interface` -> one record per port, both tables merged.

        VLACP is the only thing on a Fabric Engine switch that detects a link
        which is up at the PHY and carries nothing end to end - a path through a
        transport network or a media converter, where both ends see light from
        the box in front of them. LACP says the bundle negotiated; VLACP says
        the path is really there.
        """
        return self.records("show vlacp interface")

    @property
    def dvr_summary(self) -> Any | None:
        """`show dvr` -> this switch's own DvR instance, or None.

        None has two meanings here and the caller has to separate them. A
        switch with no DvR instance prints one line saying so: the command was
        read, the answer is "none", and `gaps` holds nothing. A switch whose
        `show dvr` could not be read leaves a gap behind. "This is not a DvR
        node" and "nobody asked it" are not the same statement.
        """
        return self.one("show dvr")

    @property
    def dvr_members(self) -> tuple[Any, ...]:
        """`show dvr members` -> the members of this node's own DvR domain.

        Every row repeats `declared_total`, the domain's own count, which is
        the number to compare against - never `len(records)`. A node lists only
        the members it has resolved, so a Controller that has paired with
        nobody prints `1 out of 2` and names only itself.
        """
        return self.records("show dvr members")

    @property
    def dvr_backbone_members(self) -> tuple[Any, ...]:
        """`show dvr backbone-members` -> the DvR nodes the backbone carries.

        Each row is one node of some DvR domain reachable over the fabric, and
        every row repeats the two footers: how many of its own area this node
        has resolved, and how many it believes there are. The row count is not
        the membership.
        """
        return self.records("show dvr backbone-members")

    @property
    def dvr_interfaces(self) -> tuple[Any, ...]:
        """`show dvr interfaces` -> the subnets this node routes for.

        A Controller's own statement of which L2 I-SID carries which VLAN, and
        the configuration side of the pair with `dvr_routes`: this says what is
        configured, that says what the Leaves will learn.
        """
        return self.records("show dvr interfaces")

    @property
    def dvr_routes(self) -> tuple[Any, ...]:
        """`show dvr routes` -> the subnet routes this node ADVERTISES.

        Not what it holds - that is `show dvr database`, which carries a /32 per
        host and is asked for per address by `tt where`, not in a sweep. A DvR
        interface that is enabled and absent from here is a subnet no Leaf will
        learn, and nothing on the interface itself says so.
        """
        return self.records("show dvr routes")

    @property
    def dvr_backbone_entries(self) -> tuple[Any, ...]:
        """`show dvr backbone-entries` -> host entries carried over the backbone.

        Each row names the Controller that advertised the host, which is the one
        command that answers "which switch has it" without asking every node.
        Per-host, so `tt where` asks for it and a health sweep does not.
        """
        return self.records("show dvr backbone-entries")

    @property
    def vlacp_global(self) -> Any | None:
        """`show vlacp` -> the switch-wide VLACP settings, or None."""
        return self.one("show vlacp")

    @property
    def port_errors(self) -> tuple[Any, ...]:
        """`show interfaces gigabitEthernet error` -> one record per port."""
        return self.records("show interfaces gigabitEthernet error")

    @property
    def optics(self) -> Any | None:
        """`show pluggable-optical-modules config` -> the DDM settings, or None.

        One record for the switch, not per port: these are global settings.
        """
        return self.one("show pluggable-optical-modules config")

    @property
    def lacp_aggregators(self) -> tuple[Any, ...]:
        """The aggregator tables of `show lacp interface`.

        Not reachable through `parse()`: one command's text holds two tables, so
        the aggregator parser is called directly on the same output.
        """
        text = self.capture.text("show lacp interface")
        if text is None:
            self.gaps["show lacp interface"] = self.capture.why_missing("show lacp interface")
            return ()
        key = "show lacp interface::aggregators"
        if key not in self._parsed:
            from fabric_weft.parsers.mlt import parse_lacp_aggregators

            try:
                self._parsed[key] = tuple(parse_lacp_aggregators(text).records)
            except WeftError as exc:
                self.gaps[key] = f"could not be parsed: {exc}"
                self._parsed[key] = ()
        return self._parsed[key]

    @property
    def lldp_neighbors(self) -> tuple[Any, ...]:
        """LLDP neighbours, from the detailed command or the summary.

        The summary carries the two fields a change verifier actually asserts -
        who is on the port and which of their ports it is - so a release or an
        account that will only give the summary still verifies, rather than
        reporting a skip.
        """
        detailed = self.records("show lldp neighbor")
        if detailed:
            return detailed
        return self.records("show lldp neighbor summary")

    @property
    def isis_adjacencies(self) -> tuple[Any, ...]:
        return self.records("show isis adjacencies")

    @property
    def isis_interfaces(self) -> tuple[Any, ...]:
        return self.records("show isis interface")

    @property
    def mlts(self) -> tuple[Any, ...]:
        return self.records("show mlt")

    @property
    def virtual_ist(self) -> Any | None:
        return self.one("show virtual-ist")

    @property
    def smlt_mlts(self) -> tuple[Any, ...]:
        return self.records("show smlt mlt")

    @property
    def isids(self) -> tuple[Any, ...]:
        return self.records("show i-sid")

    @property
    def isid_macs(self) -> tuple[Any, ...]:
        return self.records("show i-sid mac-address-entry")

    @property
    def vlans(self) -> tuple[Any, ...]:
        return self.records("show vlan basic")

    @property
    def vlan_isids(self) -> tuple[Any, ...]:
        return self.records("show vlan i-sid")

    @property
    def vlan_macs(self) -> tuple[Any, ...]:
        return self.records("show vlan mac-address-entry")

    @property
    def spbm_isids(self) -> tuple[Any, ...]:
        return self.records("show isis spbm i-sid all")

    @property
    def spbm_unicast_fib(self) -> tuple[Any, ...]:
        return self.records("show isis spbm unicast-fib")

    @property
    def spbm_nicknames(self) -> tuple[Any, ...]:
        """Every node's nickname as this one sees it - the whole fabric, not self."""
        return self.records("show isis spbm nick-name")

    @property
    def spbm_instance(self) -> Any | None:
        """`show isis spbm` -> this switch's own SPBM instance.

        The authority for "what is *my* nickname". The I-SID table also prints a
        nickname per row, but only for nodes that advertise a service, so
        deriving the local nickname from it fails on a switch that has none -
        and attributes the answer to the wrong command.
        """
        return self.one("show isis spbm")

    @property
    def ip_interfaces(self) -> tuple[Any, ...]:
        return self.records("show ip interface")

    @property
    def arp_entries(self) -> tuple[Any, ...]:
        return self.records("show ip arp")

    @property
    def ip_routes(self) -> tuple[Any, ...]:
        return self.records("show ip route")

    @property
    def vrfs(self) -> tuple[Any, ...]:
        return self.records("show ip vrf")


def facts_for(capture: DeviceCapture) -> Facts:
    return Facts(capture.name, capture)


def index_by(records: tuple[Any, ...], attr: str) -> dict[Any, Any]:
    """`records` keyed by one attribute, last one winning."""
    return {getattr(r, attr): r for r in records if hasattr(r, attr)}


def group_by(records: tuple[Any, ...], attr: str) -> dict[Any, list[Any]]:
    out: dict[Any, list[Any]] = {}
    for r in records:
        if hasattr(r, attr):
            out.setdefault(getattr(r, attr), []).append(r)
    return out


def iter_fields(record: Any) -> Iterator[tuple[str, Any]]:
    for f in dataclasses.fields(record):
        yield f.name, getattr(record, f.name)
