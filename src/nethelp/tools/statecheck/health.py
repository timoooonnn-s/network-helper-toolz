"""Health rules: what is true of a healthy node whatever the ticket says.

`nh verify` needs an expectation. `nh health` needs nothing - it is the sweep
you run across a set of switches *before* a big change or a software upgrade, to
find what is already broken so the change does not get blamed for it.

Two kinds of rule live here:

* **Per device** - things one switch can be wrong about on its own.
* **Across the run** - things that are only visible with several switches in
  front of you: a split fabric, a duplicate nickname, a release spread about to
  meet an upgrade. These are the ones a per-device tool structurally cannot
  find, and they are the reason this function takes the whole run.

A `WARN` here means "a human should look", not "this is broken". Keeping that
line honest is what stops the sweep from being ignored: an access port that is
admin-up and unpatched is normal, and reporting it as a failure every run
teaches people to skip the report.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Any

from nethelp.core.conventions import check_isid
from nethelp.core.facts import Facts, index_by
from nethelp.core.findings import not_checked
from nethelp.core.model import Finding, Status

NO_PARTNER = "00:00:00:00:00:00"

#: A link that came up less than this long ago, on a box that has been up much
#: longer, means something reconverged recently.
#:
#: Applied to IS-IS adjacency uptime, which is a duration the switch reports.
#: It is deliberately *not* applied to a port's `changed_at`, which is a
#: wall-clock timestamp: a saved capture carries no reference clock, so port
#: flap detection would be a guess offline and a different answer live. That
#: belongs to a tool that watches, not to one that reads once.
RECENT_CHANGE_SECONDS = 15 * 60

#: Named once because two rules read it: the MLT members and the ports
#: themselves. An MLT rule that quietly treats "no port table" as "all members
#: up" is worse than one that says it could not look.
PORT_STATE_COMMAND = "show interfaces gigabitEthernet state"


def _f(
    device: str,
    group: str,
    subject: str,
    check: str,
    status: Status,
    detail: str,
    command: str,
    expected: str | None = None,
    actual: str | None = None,
) -> Finding:
    return Finding(
        device=device,
        group=group,
        subject=subject,
        check=check,
        status=status,
        detail=detail,
        expected=expected,
        actual=actual,
        command=command,
    )


def _ok(device: str, group: str, subject: str, check: str, detail: str, command: str) -> Finding:
    return _f(device, group, subject, check, Status.PASS, detail, command)


def _unread(facts: Facts, command: str, group: str, subject: str, check: str) -> list[Finding]:
    """A skip when `command` could not be read, and nothing when it simply said nothing.

    The difference matters and the two look identical from inside a rule: both
    arrive as an empty tuple. A refused or absent command means nobody looked; a
    command that answered with an empty table means there is nothing of that
    kind on this switch, which is not a gap.

    Without this a rule whose input is missing contributes no finding at all,
    and the sweep reports health it never established. That is how a switch with
    a pending software commit - which will reboot it onto the previous release
    when the timer expires - read as clean because `show software` was refused.
    """
    why = facts.gaps.get(command)
    if not why:
        return []
    return [
        _f(
            facts.device,
            group,
            subject,
            check,
            Status.SKIP,
            not_checked(command, why),
            command,
        )
    ]


def _dvr_subnet(interface: Any) -> tuple[str, str] | None:
    """The interface's subnet as `show dvr routes` spells it, or None.

    The two tables print the same subnet differently: `show dvr interfaces`
    carries the switch's OWN address in it (10.10.40.252 with mask
    255.255.255.0) and `show dvr routes` carries the network (10.10.40.0).
    Comparing the printed addresses would find nothing in common and report
    every interface as unadvertised - a confident, completely wrong FAIL on a
    healthy Controller.

    None when the mask is not a contiguous IPv4 mask, which is unjudgeable
    rather than wrong: the caller turns it into a skip.
    """
    mask = (getattr(interface, "mask", "") or "").strip()
    address = getattr(interface, "address", "") or ""
    try:
        network = ipaddress.IPv4Network(f"{address}/{mask}", strict=False)
    except ValueError:
        return None
    return (str(network.network_address), mask)


def _dvr_named(interface: Any, subnet: tuple[str, str] | None) -> str:
    """One unadvertised interface, as the finding names it."""
    where = f"{subnet[0]}/{subnet[1]}" if subnet else getattr(interface, "address", "?")
    isid = getattr(interface, "l2_isid", None)
    return f"{where} (I-SID {isid})" if isid is not None else str(where)


# --------------------------------------------------------------------------
# per device
# --------------------------------------------------------------------------


def health_device(facts: Facts) -> list[Finding]:
    """Every health rule that one switch can answer on its own."""
    device = facts.device
    out: list[Finding] = []

    # --- software state -----------------------------------------------------
    software = facts.software
    if software is None:
        # The most consequential rule in this function needs this command. A
        # switch with an uncommitted software commit will revert on a timer, and
        # it used to read as clean here when `show software` was refused.
        out += _unread(facts, "show software", "system", "software", "commit")
    else:
        pending = getattr(software, "commit_timeout_minutes", None)
        auto_commit = getattr(software, "auto_commit", None)
        if auto_commit is False and pending:
            # A software commit timer that has not been committed will reboot
            # the box onto the previous release when it expires. Starting
            # another change on top of that is how a maintenance window
            # becomes an incident.
            out.append(
                _f(
                    device,
                    "system",
                    "software",
                    "commit",
                    Status.FAIL,
                    f"a software commit is pending with {pending} minute(s) left: this switch "
                    "will revert to the previous release when the timer expires. Resolve it "
                    "before changing anything else.",
                    "show software",
                    "committed",
                    f"pending, {pending} min",
                )
            )

    # --- IS-IS --------------------------------------------------------------
    adjacencies = facts.isis_adjacencies
    command = "show isis adjacencies"
    if adjacencies:
        down = [a for a in adjacencies if a.state.upper() != "UP"]
        if down:
            out.append(
                _f(
                    device,
                    "isis",
                    "adjacencies",
                    "all_up",
                    Status.FAIL,
                    f"{len(down)} of {len(adjacencies)} IS-IS adjacencies are not UP: "
                    + ", ".join(f"{a.interface} {a.state} ({a.host_name})" for a in down),
                    command,
                    "all UP",
                    f"{len(down)} down",
                )
            )
        else:
            out.append(
                _ok(
                    device,
                    "isis",
                    "adjacencies",
                    "all_up",
                    f"all {len(adjacencies)} IS-IS adjacencies are UP",
                    command,
                )
            )
        # An adjacency that came up minutes ago on a box that has been up for
        # days means something reconverged recently.
        uptime = getattr(facts.sys_info, "uptime", None)
        if uptime is not None:
            box_seconds = int(uptime.total_seconds())
            fresh = [
                a
                for a in adjacencies
                if int(a.uptime.total_seconds()) < RECENT_CHANGE_SECONDS
                and box_seconds > RECENT_CHANGE_SECONDS * 2
            ]
            if fresh:
                out.append(
                    _f(
                        device,
                        "isis",
                        "adjacencies",
                        "stability",
                        Status.WARN,
                        f"{len(fresh)} adjacency(ies) came up in the last "
                        f"{RECENT_CHANGE_SECONDS // 60} minutes on a switch up for "
                        f"{box_seconds // 3600}h: "
                        + ", ".join(f"{a.interface} ({a.host_name})" for a in fresh)
                        + " - something reconverged recently",
                        command,
                    )
                )
    elif facts.gaps.get(command):
        out.append(
            _f(
                device,
                "isis",
                "adjacencies",
                "all_up",
                Status.SKIP,
                not_checked(command, facts.gaps[command]),
                command,
            )
        )
    else:
        out.append(
            _f(
                device,
                "isis",
                "adjacencies",
                "count",
                Status.WARN,
                "this switch has no IS-IS adjacencies - expected on a node outside the "
                "fabric, a finding on anything inside it",
                command,
                "at least one",
                "none",
            )
        )

    # --- LACP ---------------------------------------------------------------
    command = "show lacp interface"
    if not facts.lacp_ports:
        out += _unread(facts, command, "lacp", "interfaces", "partner")
    for port in facts.lacp_ports:
        partner = (port.partner_oper.system_id or "").lower()
        # Only ports the switch has actually selected into an aggregator. An
        # unused access port with no partner is not a finding.
        selected = port.selected_aggregator_id or port.attached_aggregator_id
        if selected and partner == NO_PARTNER:
            out.append(
                _f(
                    device,
                    "lacp",
                    port.port,
                    "partner",
                    Status.FAIL,
                    f"{port.port} is attached to aggregator {selected} but has no LACP "
                    "partner - the far end is down, not running LACP, or patched elsewhere",
                    command,
                    "a partner",
                    "none",
                )
            )
        elif selected and not port.aggregating:
            out.append(
                _f(
                    device,
                    "lacp",
                    port.port,
                    "aggregating",
                    Status.WARN,
                    f"{port.port} has a partner ({partner}) but is not aggregating - "
                    "usually a key or speed mismatch with the far end",
                    command,
                    "aggregating",
                    "not aggregating",
                )
            )

    # --- VLACP ---------------------------------------------------------------
    # The condition VLACP exists to report: configured on a port, and the far
    # end is not answering. That is a link which is up at the PHY and carries
    # nothing end to end - through a transport network or a media converter,
    # both ends see light from the box in front of them and neither notices the
    # middle has gone. Nothing else on this platform detects it.
    #
    # A port with VLACP disabled is not a finding. Most ports are.
    #
    # The global switch is read FIRST, because it changes what a per-port
    # reading means. VLACP has two switches, and a port carrying `vlacp enable`
    # while the global one is off runs no keepalive at all: `show vlacp
    # interface` prints it `true/false`, which is character for character what
    # it prints for a port whose partner has gone silent. The per-port table
    # cannot tell those apart. One is a cable or a far end to go and look at,
    # the other is one missing global command - so reporting the second as the
    # first sends somebody to the wrong building.
    vlacp_global = facts.vlacp_global
    globally_off = vlacp_global is not None and not vlacp_global.enabled
    configured = [vp.port for vp in facts.vlacp_ports if vp.admin_enabled]
    if globally_off and configured:
        out.append(
            _f(
                device,
                "lacp",
                "vlacp global",
                "enabled",
                Status.FAIL,
                f"{len(configured)} port(s) carry 'vlacp enable' while VLACP is disabled "
                f"for the switch: {', '.join(configured)}. They run no keepalive and detect "
                "nothing, and the per-port table reports them exactly as it reports a port "
                "whose partner has gone silent",
                "show vlacp",
                "enabled",
                "disabled",
            )
        )
    elif globally_off:
        out.append(
            _ok(device, "lacp", "vlacp global", "enabled", "VLACP is off and unused", "show vlacp")
        )
    out += _unread(facts, "show vlacp", "lacp", "vlacp global", "enabled")

    command = "show vlacp interface"
    for vp in facts.vlacp_ports:
        # Said once above, against the global setting, rather than once per port
        # with a reason that is not true.
        if globally_off:
            break
        if vp.enabled_but_down:
            out.append(
                _f(
                    device,
                    "lacp",
                    vp.port,
                    "vlacp",
                    Status.FAIL,
                    f"VLACP is configured on {vp.port} and the far end is not answering "
                    f"(port state {vp.port_state}) - the link is up but carries nothing "
                    "end to end, which no other check on this switch can see",
                    command,
                    "up",
                    vp.port_state,
                )
            )
        elif vp.admin_enabled and vp.total_flaps:
            out.append(
                _f(
                    device,
                    "lacp",
                    vp.port,
                    "vlacp_flaps",
                    Status.WARN,
                    f"VLACP on {vp.port} is up now but has flapped {vp.total_flaps} time(s)"
                    + (f", last at {vp.last_flap}" if vp.last_flap else "")
                    + " - the path has been intermittent",
                    command,
                    "no flaps",
                    f"{vp.total_flaps} flaps",
                )
            )

    # --- error counters ------------------------------------------------------
    # A port can be up, aggregating and still be corrupting frames. On VOSS the
    # CRC count is printed under ERROR FCS - there is no column called CRC - and
    # a rising FCS count is the difference between "the link is up" and "the
    # link works". This is the number somebody wants when a change is blamed for
    # loss that predates it.
    #
    # Discards and rate-limit drops are deliberately not counted as faults: a
    # rate-limit drop is policy working, and a discard can be a full buffer on a
    # healthy port. `PortErrors.errors` sums the physical counters only.
    command = "show interfaces gigabitEthernet error"
    dirty = [p for p in facts.port_errors if not p.clean]
    for p in dirty:
        parts = [
            f"{name.replace('_', ' ')} {value:,}"
            for name, value in (
                ("FCS/CRC", p.fcs),
                ("alignment", p.align),
                ("frames_too_long", p.frames_too_long),
                ("frames_too_short", p.frames_too_short),
                ("link_failures", p.link_failures),
                ("carrier_errors", p.carrier_errors),
            )
            if value
        ]
        out.append(
            _f(
                device,
                "ports",
                p.port,
                "errors",
                Status.WARN,
                f"{p.port} has counted {p.errors:,} physical error(s): {', '.join(parts)}"
                " - a counter is cumulative since it was last cleared, so compare two "
                "reads before blaming a change",
                command,
                "no errors",
                f"{p.errors:,}",
            )
        )

    # --- optics / DDM --------------------------------------------------------
    # Every switch leaves the factory with DDM traps *enabled* and DDM
    # monitoring *disabled*, which reads as "optical alerting is on" to anybody
    # who checks only `ddm-traps-send`. Nothing is watching the optics, so no
    # trap will ever be sent. It is the default state of the whole estate.
    command = "show pluggable-optical-modules config"
    optics = facts.optics
    if optics is not None:
        if optics.traps_send and not optics.monitoring:
            out.append(
                _f(
                    device,
                    "optics",
                    "ddm",
                    "monitoring",
                    Status.WARN,
                    "DDM traps are enabled but DDM monitoring is off, so no optical trap can "
                    "ever be sent - reading `ddm-traps-send` alone says alerting is on. This "
                    "is the factory default, not a mistake somebody made.",
                    command,
                    "monitoring on",
                    "monitoring off",
                )
            )
        elif optics.traps_will_arrive:
            out.append(
                _ok(
                    device,
                    "optics",
                    "ddm",
                    "monitoring",
                    "DDM is watching optics and can send a trap",
                    command,
                )
            )
    elif facts.gaps.get(command):
        out.append(
            _f(
                device,
                "optics",
                "ddm",
                "monitoring",
                Status.SKIP,
                not_checked(command, facts.gaps[command]),
                command,
            )
        )

    # --- MLT and vIST --------------------------------------------------------
    command = "show mlt"
    states = index_by(facts.port_states, "port")
    if facts.mlts and not states:
        # One finding, not one per MLT. Without the port table no member of any
        # MLT can be judged, and the reason is the same sentence every time -
        # eight copies of it on a leaf with eight MLTs buries everything else,
        # which is the argument the I-SID rule below already makes.
        #
        # This used to default a member with no row to `up`, so a run that could
        # not read the port table found every MLT healthy and said nothing.
        ids = ", ".join(str(m.mlt_id) for m in facts.mlts)
        out.append(
            _f(
                device,
                "mlt",
                "all MLTs",
                "members",
                Status.SKIP,
                f"not checked: the members of MLT {ids} cannot be judged without "
                f"{PORT_STATE_COMMAND} "
                + f"({facts.gaps.get(PORT_STATE_COMMAND) or 'it gave nothing'})",
                PORT_STATE_COMMAND,
            )
        )
    for mlt in facts.mlts:
        subject = f"MLT {mlt.mlt_id}"
        members = tuple(mlt.members or ())
        if not members:
            out.append(
                _f(
                    device,
                    "mlt",
                    subject,
                    "members",
                    Status.WARN,
                    f"{subject} ({mlt.name or 'unnamed'}) has no members - configured but "
                    "carrying nothing",
                    command,
                    "at least one member",
                    "none",
                )
            )
            continue
        if getattr(mlt, "lacp_enabled", False) and not mlt.lacp_oper_up:
            out.append(
                _f(
                    device,
                    "mlt",
                    subject,
                    "oper",
                    Status.FAIL,
                    f"{subject} ({mlt.name or 'unnamed'}) has LACP enabled but is not "
                    f"operationally up; members {', '.join(members)}",
                    command,
                    "up",
                    "down",
                )
            )
            continue
        if not states:
            continue  # reported once above, for every MLT at a time
        # A member the port table does not list at all is unknown, not up.
        unknown = [m for m in members if m not in states]
        down = [m for m in members if m in states and not states[m].oper_up]
        if unknown:
            out.append(
                _f(
                    device,
                    "mlt",
                    subject,
                    "members",
                    Status.SKIP,
                    f"not checked in full: {', '.join(unknown)} of {subject} "
                    f"{'is' if len(unknown) == 1 else 'are'} not in the port table, so "
                    f"{'its' if len(unknown) == 1 else 'their'} state is unknown",
                    PORT_STATE_COMMAND,
                )
            )
        if down and len(down) == len(members):
            out.append(
                _f(
                    device,
                    "mlt",
                    subject,
                    "members",
                    Status.FAIL,
                    f"{subject} has no member up ({', '.join(members)})",
                    command,
                    "up",
                    "all down",
                )
            )
        elif down:
            # A degraded aggregation still forwards, which is exactly why it
            # gets missed until the second link goes.
            out.append(
                _f(
                    device,
                    "mlt",
                    subject,
                    "members",
                    Status.WARN,
                    f"{subject} is degraded: {', '.join(down)} down of {', '.join(members)} - "
                    "still forwarding, so this will not show up as an outage",
                    command,
                    "all members up",
                    f"{len(down)} down",
                )
            )

    command = "show virtual-ist"
    vist = facts.virtual_ist
    if vist is not None:
        # `up` is the IST STATUS column - the operational one. `enabled` beside
        # it is the configuration flag, and the two disagree exactly when this
        # rule matters, so do not substitute one for the other.
        #
        # Read by name, not through `getattr(vist, ..., None)`: this line asked
        # for `oper_up`, which `VirtualIst` has never had, so it read None on
        # every switch and neither branch below could fire. A pair that was
        # genuinely split reported nothing at all. `tests/test_record_fields.py`
        # now pins the name.
        if not vist.up:
            out.append(
                _f(
                    device,
                    "mlt",
                    "vIST",
                    "state",
                    Status.FAIL,
                    f"the vIST to {vist.peer_ip} is down - the pair is split, and an SMLT "
                    "change on top of this is dangerous",
                    command,
                    "up",
                    vist.state or "down",
                )
            )
        else:
            out.append(
                _ok(device, "mlt", "vIST", "state", f"vIST to {vist.peer_ip} is up", command)
            )
    elif facts.gaps.get(command):
        # Refused or unreadable is not the same as "this switch is not in a
        # pair": one is unknown, the other is fine. An empty answer from a
        # switch that simply has no vIST stays silent.
        out.append(
            _f(
                device,
                "mlt",
                "vIST",
                "state",
                Status.SKIP,
                not_checked(command, facts.gaps[command]),
                command,
            )
        )

    # --- ports ---------------------------------------------------------------
    command = PORT_STATE_COMMAND
    port_states = facts.port_states
    if not port_states:
        out += _unread(facts, command, "ports", "interfaces", "oper")
    if port_states:
        # Only ports bound to something: an admin-up, unpatched access port is
        # normal and reporting all 40 of them buries the two that matter.
        bound = {r.port for r in facts.port_isids}
        for mlt in facts.mlts:
            bound |= set(mlt.members or ())
        down_bound = [r for r in port_states if r.admin_up and not r.oper_up and r.port in bound]
        for r in down_bound:
            why = f" (last changed by {r.reason})" if r.reason else ""
            out.append(
                _f(
                    device,
                    "ports",
                    r.port,
                    "oper",
                    Status.WARN,
                    f"{r.port} is admin-up and down, and it is bound to a service or an MLT{why}",
                    command,
                    "up",
                    "down",
                )
            )
    # --- I-SID convention -----------------------------------------------------
    # Aggregated deliberately. One finding per I-SID buries everything else in
    # the report on a switch with a dozen services, and the useful unit is
    # "these do not follow the scheme", not twelve copies of the same sentence.
    # A VLAN mismatch is reported per I-SID, because each one is its own fact.
    command = "show i-sid"
    if not facts.isids:
        out += _unread(facts, command, "isid", "numbering", "convention")
    off_scheme: list[str] = []
    for isid in facts.isids:
        if not isinstance(isid.isid, int) or isid.isid >= 15999999:
            continue  # platform I-SIDs are the fabric's own, not a service
        verdict = check_isid(isid.isid, isid.vlan_id)
        if verdict.conforms or verdict.waived:
            continue
        if verdict.vlan_from_isid is not None and isid.vlan_id is not None:
            out.append(
                _f(
                    device,
                    "isid",
                    f"I-SID {isid.isid}",
                    "convention",
                    Status.WARN,
                    f"{verdict.note}. Reported, not corrected - genuine exceptions exist and "
                    "are recorded in infra/conventions.yaml with a ticket.",
                    command,
                    "271+VLAN",
                    str(isid.isid),
                )
            )
        else:
            off_scheme.append(str(isid.isid))
    if off_scheme:
        out.append(
            _f(
                device,
                "isid",
                "numbering",
                "convention",
                Status.WARN,
                f"{len(off_scheme)} I-SID(s) do not follow the 7-digit prefix+VLAN scheme: "
                + ", ".join(off_scheme)
                + ". Reported, not corrected.",
                command,
                "prefix+VLAN",
                f"{len(off_scheme)} off-scheme",
            )
        )

    # --- service actually in the fabric ----------------------------------------
    spbm = facts.spbm_isids
    if facts.isids and not spbm:
        # "configured here but not in the IS-IS database" is one of the few
        # findings that explains a service nobody can reach, so its absence has
        # to be visible.
        out += _unread(facts, "show isis spbm i-sid all", "fabric", "services", "advertised")
    if spbm and facts.isids:
        advertised = {r.isid for r in spbm if str(r.origin).lower() == "config"}
        for isid in facts.isids:
            if not isinstance(isid.isid, int) or isid.isid >= 15999999:
                continue
            if isid.isid not in advertised:
                out.append(
                    _f(
                        device,
                        "fabric",
                        f"I-SID {isid.isid}",
                        "advertised",
                        Status.FAIL,
                        f"I-SID {isid.isid} is configured on this switch but is not in its "
                        "IS-IS database - the service exists locally and does not reach the "
                        "fabric",
                        "show isis spbm i-sid all",
                        "advertised",
                        "not advertised",
                    )
                )

    # --- L3 ---------------------------------------------------------------------
    command = "show ip interface"
    if not facts.ip_interfaces:
        out += _unread(facts, command, "l3", "interfaces", "oper")
    for iface in facts.ip_interfaces:
        # Direct attribute access, not `getattr(iface, "oper_up", True)`: that
        # default made a wrong or renamed field read as a healthy interface,
        # which is the shape of defect this module has already been bitten by.
        if iface.admin_enabled and not iface.oper_up:
            out.append(
                _f(
                    device,
                    "l3",
                    iface.interface,
                    "oper",
                    Status.FAIL,
                    f"{iface.interface} ({iface.ip_address}) is enabled but down - the gateway "
                    "is not serving",
                    command,
                    "up",
                    "down",
                )
            )

    # --- DvR ---------------------------------------------------------------------
    # Most switches in this estate are not DvR nodes, and `show dvr` says so in
    # one line. That is an answer, so it produces no finding at all: a PASS
    # reading "not a DvR node" on every switch of a sweep is noise, and a SKIP
    # would be a lie - the switch was asked and it answered.
    #
    # A gap is different, and `_unread` covers it: a release without the command,
    # or a refused read, leaves the DvR state of that switch unknown.
    command = "show dvr"
    dvr = facts.dvr_summary
    if dvr is None:
        out += _unread(facts, command, "dvr", "instance", "state")
    elif dvr.up is False:
        out.append(
            _f(
                device,
                "dvr",
                "instance",
                "state",
                Status.FAIL,
                f"the DvR instance is down - this node is a {dvr.role or 'member'} of domain "
                f"{dvr.domain_id}, and while it is down the domain's hosts are not being "
                "served from here",
                command,
                "up",
                dvr.operational_state or "down",
            )
        )
    elif dvr.up is None:
        # The instance exists and the switch printed no operational state. Not
        # down - unknown, which is a skip and not a pass.
        out.append(
            _f(
                device,
                "dvr",
                "instance",
                "state",
                Status.SKIP,
                not_checked(command, "printed a DvR instance and no operational state for it"),
                command,
            )
        )
    else:
        out.append(
            _ok(
                device,
                "dvr",
                "instance",
                "state",
                f"DvR {dvr.role or 'member'} in domain {dvr.domain_id}, up",
                command,
            )
        )

    # How much of its own DOMAIN this node has actually resolved, which is the
    # question "can I trust what it says about DvR hosts". Every row repeats
    # the footer, so the first row carries the answer; the row count does not,
    # which is the trap. A node that has resolved part of its domain still
    # answers host queries - for the part it can see - and sounds exactly as
    # certain about the rest.
    command = "show dvr members"
    domain = facts.dvr_members
    if dvr is not None and not domain:
        out += _unread(facts, command, "dvr", "domain", "resolved")
    elif domain:
        resolved, total = domain[0].resolved_here, domain[0].declared_total
        if resolved is not None and total is not None and resolved != total:
            out.append(
                _f(
                    device,
                    "dvr",
                    "domain",
                    "resolved",
                    Status.FAIL,
                    f"this node has resolved {resolved} of the {total} member(s) its DvR domain "
                    "declares - it has not paired with the rest, so anything it reports about "
                    "DvR hosts or routes covers only its own ports",
                    command,
                    f"{total} resolved",
                    f"{resolved} resolved",
                )
            )
        elif resolved is None or total is None:
            out.append(
                _f(
                    device,
                    "dvr",
                    "domain",
                    "resolved",
                    Status.SKIP,
                    not_checked(command, "listed DvR members and no count to judge them by"),
                    command,
                )
            )
        else:
            out.append(
                _ok(
                    device,
                    "dvr",
                    "domain",
                    "resolved",
                    f"all {total} member(s) of this DvR domain are resolved",
                    command,
                )
            )

    # The same question asked of the backbone, which counts this node's AREA and
    # not its domain. The two genuinely differ - a node can have resolved its
    # whole area and still be missing a domain member - so this is reported
    # beside the domain count rather than instead of it.
    command = "show dvr backbone-members"
    members = facts.dvr_backbone_members
    if dvr is not None and not members:
        out += _unread(facts, command, "dvr", "backbone", "resolved")
    elif members:
        first = members[0]
        resolved, total = first.home_resolved, first.home_total
        if resolved is not None and total is not None and resolved != total:
            out.append(
                _f(
                    device,
                    "dvr",
                    "backbone",
                    "resolved",
                    Status.FAIL,
                    f"this node has resolved {resolved} of the {total} DvR node(s) its own area "
                    "advertises - anything it reports about DvR hosts or routes covers only the "
                    "part of the domain it can see",
                    command,
                    f"{total} resolved",
                    f"{resolved} resolved",
                )
            )
        elif resolved is None or total is None:
            out.append(
                _f(
                    device,
                    "dvr",
                    "backbone",
                    "resolved",
                    Status.SKIP,
                    not_checked(command, "listed DvR members and no Home count to judge them by"),
                    command,
                )
            )
        else:
            out.append(
                _ok(
                    device,
                    "dvr",
                    "backbone",
                    "resolved",
                    f"all {total} DvR node(s) of this area are resolved",
                    command,
                )
            )

    # The subnets this node is CONFIGURED to route for, against the ones it
    # actually ADVERTISES. Two commands, and neither answers this alone: an
    # enabled DvR interface that is missing from `show dvr routes` is a subnet
    # no Leaf in the domain will learn, while the interface itself is up, has
    # its gateway address, and reads as healthy in every other rule here. It is
    # the DvR equivalent of a VLAN configured on a port and not in the I-SID.
    command = "show dvr routes"
    configured = [i for i in facts.dvr_interfaces if i.admin_enabled]
    # Read before the guard rather than inside it. `Facts.records` is what puts
    # a missing command into `gaps`, so a routes table that no rule ever asked
    # for is one `_unread` below cannot report: the check would vanish instead
    # of becoming a skip, which is the exact failure this branch is about.
    advertised = {(r.destination, r.mask) for r in facts.dvr_routes}
    if configured and command not in facts.gaps:
        subnets = [(i, _dvr_subnet(i)) for i in configured]
        unjudgeable = [i for i, subnet in subnets if subnet is None]
        missing = [
            (i, subnet) for i, subnet in subnets if subnet is not None and subnet not in advertised
        ]
        if missing:
            named = ", ".join(_dvr_named(i, subnet) for i, subnet in missing)
            out.append(
                _f(
                    device,
                    "dvr",
                    "interfaces",
                    "advertised",
                    Status.FAIL,
                    f"{len(missing)} of {len(configured)} enabled DvR interface(s) are not "
                    f"advertised to the domain - {named}. The Leaves will not learn the "
                    "subnet, however healthy the interface itself looks",
                    command,
                    f"{len(configured)} advertised",
                    f"{len(configured) - len(missing)} advertised",
                )
            )
        elif unjudgeable:
            out.append(
                _f(
                    device,
                    "dvr",
                    "interfaces",
                    "advertised",
                    Status.SKIP,
                    not_checked(
                        command,
                        f"{len(unjudgeable)} DvR interface(s) printed a mask that is not a "
                        "contiguous IPv4 mask, so their subnet could not be worked out",
                    ),
                    command,
                )
            )
        else:
            out.append(
                _ok(
                    device,
                    "dvr",
                    "interfaces",
                    "advertised",
                    f"all {len(configured)} DvR interface(s) are advertised to the domain",
                    command,
                )
            )
    if dvr is not None:
        out += _unread(facts, "show dvr interfaces", "dvr", "interfaces", "listed")
        out += _unread(facts, command, "dvr", "interfaces", "advertised")
    return out


# --------------------------------------------------------------------------
# across the run
# --------------------------------------------------------------------------


def health_fabric(facts_by_device: Mapping[str, Facts]) -> list[Finding]:
    """Rules that need more than one switch in front of them.

    This is the part a per-device check structurally cannot do, and it is where
    the sweep earns its place before a big change.
    """
    out: list[Finding] = []
    if len(facts_by_device) < 2:
        return out
    scope = "run"

    # --- release spread --------------------------------------------------------
    releases: dict[str, list[str]] = {}
    for name, facts in facts_by_device.items():
        release = getattr(facts.software, "primary_release", None) or getattr(
            facts.sys_info, "release", None
        )
        if release:
            releases.setdefault(str(release), []).append(name)
    if len(releases) > 1:
        spread = "; ".join(
            f"{rel}: {', '.join(sorted(names))}" for rel, names in sorted(releases.items())
        )
        out.append(
            Finding(
                scope,
                "system",
                "releases",
                "consistency",
                Status.WARN,
                f"{len(releases)} different releases across {len(facts_by_device)} switches "
                f"({spread}). Command availability and syntax differ between them, so a "
                "single change artefact may not apply uniformly.",
                "one release",
                f"{len(releases)} releases",
                "show software",
            )
        )
    elif releases:
        out.append(
            Finding(
                scope,
                "system",
                "releases",
                "consistency",
                Status.PASS,
                f"all {len(facts_by_device)} switches run {next(iter(releases))}",
                command="show software",
            )
        )

    # --- duplicate SPBM nicknames ------------------------------------------------
    # A duplicate nickname breaks the fabric and is close to invisible from one
    # node, because each node shows a consistent-looking table of its own.
    nick_owners: dict[str, set[str]] = {}
    for facts in facts_by_device.values():
        for row in facts.spbm_nicknames:
            if row.nickname and row.host_name:
                nick_owners.setdefault(str(row.nickname), set()).add(str(row.host_name))
    for nickname, owners in sorted(nick_owners.items()):
        if len(owners) > 1:
            out.append(
                Finding(
                    scope,
                    "fabric",
                    f"nickname {nickname}",
                    "unique",
                    Status.FAIL,
                    f"nickname {nickname} is claimed by {', '.join(sorted(owners))} - a "
                    "duplicate nickname breaks SPBM forwarding and is hard to see from a "
                    "single node",
                    "one owner",
                    f"{len(owners)} owners",
                    "show isis spbm nick-name",
                )
            )

    # --- a service that does not reach the far end ---------------------------------
    # Node A advertises I-SID X (origin config). Every other node in the run that
    # is in the same fabric should have discovered it. If none has, the service
    # is configured and not propagating - which is exactly the failure a
    # post-change read is for and which no single node reports.
    advertised: dict[int, str] = {}
    discovered: dict[int, set[str]] = {}
    for name, facts in facts_by_device.items():
        for row in facts.spbm_isids:
            if not isinstance(row.isid, int) or row.isid >= 15999999:
                continue
            origin = str(row.origin).lower()
            if origin == "config":
                advertised[row.isid] = name
            elif origin == "discover":
                discovered.setdefault(row.isid, set()).add(name)
    others = len(facts_by_device) - 1
    for isid, owner in sorted(advertised.items()):
        seen_by = discovered.get(isid, set()) - {owner}
        if others and not seen_by:
            out.append(
                Finding(
                    scope,
                    "fabric",
                    f"I-SID {isid}",
                    "reaches_fabric",
                    Status.FAIL,
                    f"I-SID {isid} is advertised by {owner} but no other switch in this run "
                    "has discovered it - the service is not reaching the rest of the fabric",
                    "discovered elsewhere",
                    "seen nowhere else",
                    "show isis spbm i-sid all",
                )
            )

    # --- LLDP and IS-IS disagreeing about the same port -----------------------------
    # Two independent views of the same cable. When they disagree, one of them is
    # stale, and that is worth knowing before anybody trusts either.
    for name, facts in facts_by_device.items():
        lldp = {n.local_port: n.system_name for n in facts.lldp_neighbors if n.system_name}
        for adj in facts.isis_adjacencies:
            port = adj.port
            if not port or port not in lldp:
                continue
            if lldp[port] != adj.host_name:
                out.append(
                    Finding(
                        name,
                        "lldp",
                        port,
                        "agreement",
                        Status.WARN,
                        f"{port}: LLDP says {lldp[port]}, IS-IS says {adj.host_name}. One view "
                        "is stale - LLDP ages out slowly, so check which.",
                        adj.host_name,
                        lldp[port],
                        "show lldp neighbor",
                    )
                )
    return out
