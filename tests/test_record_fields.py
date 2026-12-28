"""The attribute names these checks read, against the records fabric-weft returns.

Every check in this package reads parser records by attribute name, and a wrong
name does not raise. `getattr(record, "oper_up", None)` answers `None`, the
check concludes it has no data, and it skips or emits nothing at all. The run
then reports health it never established - which is the one failure mode this
whole tool is built to prevent.

That is not hypothetical. `VirtualIst` has never had a field called `oper_up`,
and three separate checks asked it for one:

* `tt health` could not report a split pair at all - both branches needed a
  bool and got `None`, so the FAIL was unreachable code.
* `tt verify` skipped every vIST state with "printed no state", about output
  that prints `IST STATUS up` in column four.
* `tt preflight` fell through to `enabled`, the configuration flag, and so
  passed a vIST that was configured and down.

The suite did not notice because every vIST test ran against fe-01, which has
no vIST, so they all exercised the `None` path and nothing else.

This file pins the names. It asserts nothing about behaviour - the check tests
do that - only that the attribute each check depends on is really there, so a
rename in fabric-weft or a typo here fails a test here instead of quietly
producing a shorter report somewhere else.

Add a name when a check starts reading one. The cost of an entry is one line;
the cost of a missing entry is a check that cannot fire.
"""

from __future__ import annotations

import dataclasses

import pytest
from fabric_weft.parsers.dvr import (
    DvrBackboneEntry,
    DvrBackboneMember,
    DvrHostEntry,
    DvrInterface,
    DvrMember,
    DvrRoute,
    DvrSummary,
)
from fabric_weft.parsers.interfaces import PortErrors, PortIsid, PortName, PortState
from fabric_weft.parsers.ip import ArpEntry, IpInterface
from fabric_weft.parsers.isid import SpbmIsid
from fabric_weft.parsers.isis import IsisAdjacency, SpbmNickname
from fabric_weft.parsers.lldp import LldpNeighbor, LldpNeighborSummary
from fabric_weft.parsers.mlt import LacpParticipant, LacpPort, Mlt, SmltMlt, VirtualIst
from fabric_weft.parsers.optics import OpticsConfig
from fabric_weft.parsers.storage import FlashUsage
from fabric_weft.parsers.system import Software, SysInfo
from fabric_weft.parsers.vlacp import VlacpGlobal, VlacpInterface

#: record -> the attributes telltale's checks read off it, and who reads them.
READS: dict[type, dict[str, str]] = {
    VirtualIst: {
        "peer_ip": "health, verify, preflight - named in the finding",
        "up": "health, verify, preflight - THE operational state (IST STATUS)",
        "state": "preflight - the switch's own word, for the detail line",
        "enabled": "preflight - config flag; deliberately NOT evidence of health",
    },
    Mlt: {
        "mlt_id": "health, verify, preflight, where",
        "name": "health, verify",
        "members": "health, verify, where",
        "admin_type": "preflight - the SMLT fallback when show smlt mlt is absent",
        "current_type": "preflight - admin smlt but not current smlt is degraded",
        "lacp_enabled": "health, verify - picks which oper rule applies",
        "lacp_oper_up": "health, verify",
    },
    SmltMlt: {
        "mlt_id": "preflight",
        "admin_type": "preflight",
        "current_type": "preflight",
    },
    PortState: {
        "port": "health, verify, where",
        "admin_up": "health, verify",
        "oper_up": "health, verify, where",
        "reason": "health, verify - who last changed it; 'SSH' means a person",
        "changed_at": "verify",
    },
    PortName: {"port": "verify", "name": "verify"},
    PortIsid: {"port": "health, where", "isid": "health, where"},
    PortErrors: {
        "port": "health",
        "errors": "health - the physical counters only, as a property",
        "clean": "health",
        "fcs": "health - VOSS reports CRC here, under ERROR FCS",
        "in_discards": "health - reported, never counted as a fault",
        "rate_limit_drops": "health - policy working, not a fault",
    },
    OpticsConfig: {
        "monitoring": "health - DDM monitoring, off from the factory",
        "traps_send": "health - on from the factory, which is the trap",
        "traps_will_arrive": "health - both of the above, as a property",
    },
    VlacpGlobal: {
        "enabled": "health - the switch-wide setting that silences every port",
    },
    # DvR. None of these was pinned until 2026-12-28, including the reads the
    # DvR checks were built on: this file was written for the vIST names and
    # stopped there. Every one is read through `getattr` with a default, so a
    # rename in fabric-weft takes a check out without failing anything.
    DvrSummary: {
        "up": "health - True / False / None, and None is not False",
        "is_controller": "health - only a Controller is expected to advertise anything",
        "role": "health, where - Controller or Leaf, named in the finding",
        "domain_id": "health",
        "operational_state": "health - the switch's own word, for the detail line",
    },
    DvrMember: {
        "system_name": "where - the switch's own spelling of a node's name",
        "resolved_here": "health, where - how many this node has paired with",
        "declared_total": "health, where - the domain's own count; NEVER len(records)",
    },
    DvrBackboneMember: {
        "home_resolved": "health - this node's own AREA, not its domain",
        "home_total": "health",
    },
    DvrHostEntry: {
        "address": "where",
        "mac_address": "where",
        "port": "where - real only on the node's own entry; see owned_here",
        "next_hop": "where - a direction, and the name of the node to ask next",
        "l2_isid": "where",
        "domain_id": "where",
        "entry_type": "where - LOCAL is the switch's own gateway address",
        "owned_here": "where - THE test for whether `port` is an access port",
    },
    DvrInterface: {
        "address": "health - the switch's own address IN the subnet, not the network",
        "mask": "health - with the address, the subnet to look for in the routes",
        "l2_isid": "health - named in the finding",
        "admin_enabled": "health - a disabled interface is not expected to be advertised",
    },
    DvrRoute: {
        "destination": "health - the NETWORK, which is why the interface is converted",
        "mask": "health",
    },
    DvrBackboneEntry: {
        "address": "where",
        "mac_address": "where - the only MAC when no node asked holds a host entry",
        "l2_isid": "where",
        "adv_controller": "where - the node that LEARNED the host, not the path to it",
        "next_hop": "where - deliberately not treated as a node to ask",
    },
    VlacpInterface: {
        "port": "health",
        "admin_enabled": "health",
        "oper_enabled": "health",
        "port_state": "health - the switch's own UP/DOWN word",
        "enabled_but_down": "health - the condition VLACP exists to report",
    },
    SysInfo: {"release": "health, verify", "uptime": "health, verify", "sys_name": "where"},
    Software: {
        "primary_release": "health, verify, preflight",
        "auto_commit": "health - with commit_timeout_minutes, a pending revert",
        "commit_timeout_minutes": "health",
    },
    LacpPort: {
        "port": "verify",
        "aggregating": "health, verify",
        "partner_oper": "health, verify - a LacpParticipant",
    },
    LacpParticipant: {"system_id": "health, verify", "key": "verify"},
    IsisAdjacency: {
        "interface": "health, verify, where",
        "state": "health, verify",
        "host_name": "health, verify",
        "uptime": "health - a recent adjacency means something reconverged",
    },
    LldpNeighbor: {
        "local_port": "verify, where",
        "system_name": "verify, where",
        "port_id": "verify - the remote port on the detailed command",
        "system_description": "where - is the neighbour a switch or an endpoint",
    },
    LldpNeighborSummary: {
        "local_port": "verify, where",
        "system_name": "verify, where",
        "remote_port": "verify - the summary spells it differently",
    },
    SpbmIsid: {"isid": "verify", "origin": "verify - config is mine, discover is theirs"},
    SpbmNickname: {
        "nickname": "health, verify, seed",
        "system_id": "health - duplicate nickname across the run",
        "host_name": "health",
    },
    IpInterface: {
        "interface": "verify",
        "ip_address": "verify",
        "admin_enabled": "health",
        "oper_up": "health, verify",
        "vrf": "verify",
    },
    ArpEntry: {"ip_address": "verify, where", "mac": "where"},
    FlashUsage: {
        "free_mib": "preflight",
        "total_mib": "preflight",
        "free_ratio": "preflight",
        "accounts_for_itself": "preflight - the arithmetic warning",
        "used_bytes": "preflight",
        "free_bytes": "preflight",
        "total_bytes": "preflight",
    },
}


def _names(record: type) -> set[str]:
    fields = {f.name for f in dataclasses.fields(record)}
    properties = {k for k, v in vars(record).items() if isinstance(v, property)}
    return fields | properties


@pytest.mark.parametrize(
    ("record", "attribute", "who"),
    [(r, a, w) for r, reads in READS.items() for a, w in reads.items()],
    ids=[f"{r.__name__}.{a}" for r, reads in READS.items() for a in reads],
)
def test_the_attribute_a_check_reads_exists(record: type, attribute: str, who: str) -> None:
    assert attribute in _names(record), (
        f"{record.__name__} has no {attribute!r}, but {who} reads it. "
        f"A wrong name here does not raise - it reads as None and the check "
        f"goes quiet. Fields: {sorted(_names(record))}"
    )


def test_virtual_ist_still_has_no_oper_up() -> None:
    """The specific wrong name, pinned, so the fix cannot be reverted quietly.

    If fabric-weft ever does add `oper_up` to `VirtualIst`, this test fails and
    somebody has to decide which of the two means what - rather than having
    three checks silently start reading a different column.
    """
    assert "oper_up" not in _names(VirtualIst)
    assert "ist_status" not in _names(VirtualIst), "preflight asked for this one"
