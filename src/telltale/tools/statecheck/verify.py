"""Expected against actual, one finding per assertion.

Three rules hold everywhere in this module, and they are the difference between
a verification and a rubber stamp:

1. **An assertion that could not be evaluated is a SKIP, never a PASS.** If the
   release does not have the command, or the account was refused it, nothing
   was proved. A report that counts those as passes is actively misleading at
   03:00.
2. **A missing subject is a FAIL, not a skip.** A port in the expectation that
   the switch does not list at all is news: wrong device, wrong slot, or a card
   that did not come back.
3. **Every finding carries the command it came from**, so a disputed line in a
   change record can be traced to the output that produced it.
"""

from __future__ import annotations

from typing import Any

from telltale.core.conventions import check_isid as isid_verdict
from telltale.core.facts import Facts, group_by, index_by
from telltale.core.findings import not_checked
from telltale.core.model import Finding, Status
from telltale.tools.statecheck.expectation import DeviceExpect

NO_PARTNER = "00:00:00:00:00:00"


def _state(value: bool | None) -> str:
    """`True` -> up, `False` -> down, and `None` is neither of those.

    Rendering a missing value as "down" produced a finding that read
    "1/3 oper is down, expected down" with a FAIL beside it, because `None` is
    not `False` to the comparison but looked like it in the text. A reader given
    that cannot tell whether the port is down or the switch never said.

    Every caller is expected to turn a `None` into a skip before reaching here -
    a value nobody reported proves nothing either way - so this spelling is the
    backstop that makes a missed guard visible instead of plausible.
    """
    if value is None:
        return "not reported"
    return "up" if value else "down"


def _mk(
    device: str,
    group: str,
    subject: str,
    check: str,
    status: Status,
    detail: str,
    expected: Any = None,
    actual: Any = None,
    command: str | None = None,
) -> Finding:
    return Finding(
        device=device,
        group=group,
        subject=subject,
        check=check,
        status=status,
        detail=detail,
        expected=None if expected is None else str(expected),
        actual=None if actual is None else str(actual),
        command=command,
    )


def _compare(
    device: str,
    group: str,
    subject: str,
    check: str,
    expected: Any,
    actual: Any,
    command: str,
    *,
    as_state: bool = False,
) -> Finding:
    """One equality, as a finding. `as_state` renders booleans as up/down."""
    show = _state if as_state else (lambda v: "absent" if v is None else str(v))
    ok = expected == actual
    return _mk(
        device,
        group,
        subject,
        check,
        Status.PASS if ok else Status.FAIL,
        (
            f"{subject} {check} is {show(actual)}, as expected"
            if ok
            else f"{subject} {check} is {show(actual)}, expected {show(expected)}"
        ),
        show(expected),
        show(actual),
        command,
    )


def _skip(device: str, group: str, subject: str, check: str, command: str, why: str) -> Finding:
    return _mk(
        device,
        group,
        subject,
        check,
        Status.SKIP,
        not_checked(command, why),
        command=command,
    )


# --------------------------------------------------------------------------
# per-group checks
# --------------------------------------------------------------------------


def check_system(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    want = expect.system
    if want is None:
        return out
    command = "show sys-info"
    info = facts.sys_info
    software = facts.software
    if want.release is not None:
        release = (getattr(software, "primary_release", None)) or getattr(info, "release", None)
        if release is None:
            out.append(_skip(expect.name, "system", "software", "release", command, "gave nothing"))
        else:
            out.append(
                _compare(
                    expect.name, "system", "software", "release", want.release, release, command
                )
            )
    if want.min_uptime is not None:
        uptime = getattr(info, "uptime", None)
        seconds = int(uptime.total_seconds()) if uptime is not None else None
        if seconds is None:
            out.append(_skip(expect.name, "system", "switch", "uptime", command, "gave no uptime"))
        elif seconds >= want.min_uptime:
            out.append(
                _mk(
                    expect.name,
                    "system",
                    "switch",
                    "uptime",
                    Status.PASS,
                    f"up {seconds}s, no reboot since the snapshot",
                    f">= {want.min_uptime}s",
                    f"{seconds}s",
                    command,
                )
            )
        else:
            out.append(
                _mk(
                    expect.name,
                    "system",
                    "switch",
                    "uptime",
                    Status.FAIL,
                    f"up only {seconds}s, so it rebooted since the snapshot "
                    f"(expected at least {want.min_uptime}s)",
                    f">= {want.min_uptime}s",
                    f"{seconds}s",
                    command,
                )
            )
    return out


def check_ports(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    if not expect.ports:
        return out
    command = "show interfaces gigabitEthernet state"
    states = index_by(facts.port_states, "port")
    names = index_by(facts.port_names, "port")
    if not states:
        why = facts.gaps.get(command, "returned nothing")
        return [_skip(expect.name, "ports", port, "state", command, why) for port in expect.ports]
    for port, want in expect.ports.items():
        actual = states.get(port)
        if actual is None:
            out.append(
                _mk(
                    expect.name,
                    "ports",
                    port,
                    "exists",
                    Status.FAIL,
                    f"{port} is not in the switch's port list at all",
                    "present",
                    "absent",
                    command,
                )
            )
            continue
        if want.admin is not None:
            out.append(
                _compare(
                    expect.name,
                    "ports",
                    port,
                    "admin",
                    want.admin,
                    actual.admin_up,
                    command,
                    as_state=True,
                )
            )
        if want.oper is not None:
            finding = _compare(
                expect.name,
                "ports",
                port,
                "oper",
                want.oper,
                actual.oper_up,
                command,
                as_state=True,
            )
            # A down port's reason and last change are the first thing anybody
            # asks for, so put them in the finding rather than make them go and
            # look. The switch names who last changed it: 'SSH' means a person.
            if finding.status is Status.FAIL and not actual.oper_up:
                extra = []
                if actual.reason:
                    extra.append(f"last changed by {actual.reason}")
                if actual.changed_at:
                    extra.append(f"at {actual.changed_at.isoformat(sep=' ')}")
                if extra:
                    finding = _mk(
                        expect.name,
                        "ports",
                        port,
                        "oper",
                        Status.FAIL,
                        f"{finding.detail} ({', '.join(extra)})",
                        finding.expected,
                        finding.actual,
                        command,
                    )
            out.append(finding)
        if want.name is not None:
            named = names.get(port)
            if named is None:
                out.append(
                    _skip(
                        expect.name,
                        "ports",
                        port,
                        "name",
                        "show interfaces gigabitEthernet name",
                        facts.gaps.get("show interfaces gigabitEthernet name", "gave nothing"),
                    )
                )
            else:
                out.append(
                    _compare(
                        expect.name,
                        "ports",
                        port,
                        "name",
                        want.name,
                        named.name,
                        "show interfaces gigabitEthernet name",
                    )
                )
    return out


def check_lacp(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    if not expect.lacp:
        return out
    command = "show lacp interface"
    ports = index_by(facts.lacp_ports, "port")
    if not ports:
        why = facts.gaps.get(command, "returned nothing")
        return [_skip(expect.name, "lacp", p, "partner", command, why) for p in expect.lacp]
    for port, want in expect.lacp.items():
        actual = ports.get(port)
        if actual is None:
            out.append(
                _mk(
                    expect.name,
                    "lacp",
                    port,
                    "exists",
                    Status.FAIL,
                    f"{port} has no LACP row",
                    "present",
                    "absent",
                    command,
                )
            )
            continue
        if want.aggregating is not None:
            out.append(
                _compare(
                    expect.name,
                    "lacp",
                    port,
                    "aggregating",
                    want.aggregating,
                    actual.aggregating,
                    command,
                )
            )
        if want.partner_system_id is not None:
            got = (actual.partner_oper.system_id or "").lower()
            if got == NO_PARTNER:
                out.append(
                    _mk(
                        expect.name,
                        "lacp",
                        port,
                        "partner_system_id",
                        Status.FAIL,
                        f"{port} has no LACP partner at all "
                        f"(expected {want.partner_system_id}) - the link is down, "
                        "patched elsewhere, or the far end is not running LACP",
                        want.partner_system_id,
                        "none",
                        command,
                    )
                )
            else:
                out.append(
                    _compare(
                        expect.name,
                        "lacp",
                        port,
                        "partner_system_id",
                        want.partner_system_id.lower(),
                        got,
                        command,
                    )
                )
        if want.partner_key is not None:
            out.append(
                _compare(
                    expect.name,
                    "lacp",
                    port,
                    "partner_key",
                    want.partner_key,
                    actual.partner_oper.key,
                    command,
                )
            )
    return out


def mlt_oper(mlt: Any, port_states: dict[str, Any]) -> tuple[bool | None, str]:
    """Whether an MLT is actually up, and how that was decided.

    A LACP MLT has an operational state of its own. A static one does not, so
    the honest answer there is "at least one member is up" - and the report says
    which rule it used, because the two are not the same guarantee.
    """
    if getattr(mlt, "lacp_enabled", False):
        if mlt.lacp_oper_up is None:
            # Returning (None, "LACP operational state") here reached `_skip`,
            # which renders "not checked: {command} {why}" - so the report said
            # "not checked: show mlt LACP operational state". The second half of
            # this tuple is a reason on the skip path and a label on the pass
            # path; it has to read as a reason.
            return None, "has LACP enabled but printed no operational state for it"
        return mlt.lacp_oper_up, "LACP operational state"
    members = getattr(mlt, "members", ()) or ()
    if not members:
        return None, "no members configured"
    if not port_states:
        return None, "needs port states"
    up = [m for m in members if getattr(port_states.get(m), "oper_up", False)]
    return bool(up), f"{len(up)} of {len(members)} member(s) up (static MLT)"


def check_mlt(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    if not expect.mlt:
        return out
    command = "show mlt"
    mlts = index_by(facts.mlts, "mlt_id")
    aggregators = index_by(facts.lacp_aggregators, "mlt_id")
    states = index_by(facts.port_states, "port")
    if not mlts:
        why = facts.gaps.get(command, "returned nothing")
        return [_skip(expect.name, "mlt", f"MLT {i}", "state", command, why) for i in expect.mlt]
    for mlt_id, want in expect.mlt.items():
        subject = f"MLT {mlt_id}"
        actual = mlts.get(mlt_id)
        if actual is None:
            out.append(
                _mk(
                    expect.name,
                    "mlt",
                    subject,
                    "exists",
                    Status.FAIL,
                    f"{subject} does not exist on this switch",
                    "present",
                    "absent",
                    command,
                )
            )
            continue
        if want.name is not None:
            out.append(
                _compare(expect.name, "mlt", subject, "name", want.name, actual.name, command)
            )
        if want.members is not None:
            got = tuple(actual.members or ())
            ok = set(want.members) == set(got)
            missing = sorted(set(want.members) - set(got))
            extra = sorted(set(got) - set(want.members))
            parts = []
            if missing:
                parts.append(f"missing {', '.join(missing)}")
            if extra:
                parts.append(f"unexpected {', '.join(extra)}")
            out.append(
                _mk(
                    expect.name,
                    "mlt",
                    subject,
                    "members",
                    Status.PASS if ok else Status.FAIL,
                    f"{subject} members are {', '.join(got) or 'none'}"
                    + ("" if ok else f" - {'; '.join(parts)}"),
                    ", ".join(want.members),
                    ", ".join(got) or "none",
                    command,
                )
            )
        if want.oper is not None:
            oper, how = mlt_oper(actual, states)
            if oper is None:
                out.append(_skip(expect.name, "mlt", subject, "oper", command, how))
            else:
                finding = _compare(
                    expect.name, "mlt", subject, "oper", want.oper, oper, command, as_state=True
                )
                out.append(
                    _mk(
                        expect.name,
                        "mlt",
                        subject,
                        "oper",
                        finding.status,
                        f"{finding.detail} [{how}]",
                        finding.expected,
                        finding.actual,
                        command,
                    )
                )
        if want.aggregated is not None:
            aggr = aggregators.get(mlt_id)
            if aggr is None:
                out.append(
                    _skip(
                        expect.name,
                        "mlt",
                        subject,
                        "aggregated",
                        "show lacp interface",
                        "has no aggregator table for it",
                    )
                )
            else:
                out.append(
                    _compare(
                        expect.name,
                        "mlt",
                        subject,
                        "aggregated",
                        want.aggregated,
                        aggr.aggregate_or_individual == "aggr",
                        "show lacp interface",
                    )
                )
    return out


def check_vist(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    want = expect.vist
    if want is None:
        return []
    command = "show virtual-ist"
    actual = facts.virtual_ist
    if want.absent:
        if actual is None:
            # Rule 1 of this module: an assertion that could not be evaluated is
            # a SKIP, never a PASS. A refused or unreadable `show virtual-ist`
            # also returns None, and asserting absence on no answer proved
            # nothing - this branch used to call it a pass.
            why = facts.gaps.get(command)
            if why:
                return [_skip(expect.name, "mlt", "vIST", "absent", command, why)]
            return [
                _mk(
                    expect.name,
                    "mlt",
                    "vIST",
                    "absent",
                    Status.PASS,
                    "no vIST, as expected",
                    "absent",
                    "absent",
                    command,
                )
            ]
        return [
            _mk(
                expect.name,
                "mlt",
                "vIST",
                "absent",
                Status.FAIL,
                "a vIST exists but the expectation says there should be none",
                "absent",
                "present",
                command,
            )
        ]
    if actual is None:
        why = facts.gaps.get(command)
        if why:
            return [_skip(expect.name, "mlt", "vIST", "state", command, why)]
        return [
            _mk(
                expect.name,
                "mlt",
                "vIST",
                "exists",
                Status.FAIL,
                "no vIST on this switch",
                "present",
                "absent",
                command,
            )
        ]
    out: list[Finding] = []
    if want.state is not None:
        # `VirtualIst.up` is the IST STATUS column. This asked for `oper_up`,
        # which the record has never had, so every run skipped with "printed no
        # state" about a switch that printed `IST STATUS up` plainly.
        out.append(
            _compare(
                expect.name, "mlt", "vIST", "state", want.state, actual.up, command, as_state=True
            )
        )
    if want.peer is not None:
        out.append(_compare(expect.name, "mlt", "vIST", "peer", want.peer, actual.peer_ip, command))
    return out


def check_lldp(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    if not expect.lldp:
        return out
    command = "show lldp neighbor"
    by_port = group_by(facts.lldp_neighbors, "local_port")
    if not by_port:
        why = facts.gaps.get(command) or facts.gaps.get(
            "show lldp neighbor summary", "returned nothing"
        )
        return [_skip(expect.name, "lldp", p, "neighbour", command, why) for p in expect.lldp]
    for port, want in expect.lldp.items():
        neighbours = by_port.get(port) or []
        if not neighbours:
            out.append(
                _mk(
                    expect.name,
                    "lldp",
                    port,
                    "neighbour",
                    Status.FAIL,
                    f"{port} has no LLDP neighbour"
                    + (f", expected {want.system_name}" if want.system_name else ""),
                    want.system_name or "a neighbour",
                    "none",
                    command,
                )
            )
            continue
        if want.system_name is not None:
            got = [n.system_name for n in neighbours if n.system_name]
            if want.system_name in got:
                out.append(
                    _mk(
                        expect.name,
                        "lldp",
                        port,
                        "system_name",
                        Status.PASS,
                        f"{port} sees {want.system_name}, as expected",
                        want.system_name,
                        ", ".join(got),
                        command,
                    )
                )
            else:
                out.append(
                    _mk(
                        expect.name,
                        "lldp",
                        port,
                        "system_name",
                        Status.FAIL,
                        f"{port} sees {', '.join(got) or 'an unnamed neighbour'}, "
                        f"expected {want.system_name} - check the patching",
                        want.system_name,
                        ", ".join(got) or "unnamed",
                        command,
                    )
                )
        if want.remote_port is not None:
            got_ports = [
                str(getattr(n, "remote_port", None) or getattr(n, "port_id", None) or "")
                for n in neighbours
            ]
            got_ports = [p for p in got_ports if p]
            if want.remote_port in got_ports:
                out.append(
                    _mk(
                        expect.name,
                        "lldp",
                        port,
                        "remote_port",
                        Status.PASS,
                        f"{port} lands on {want.remote_port}, as expected",
                        want.remote_port,
                        ", ".join(got_ports),
                        command,
                    )
                )
            else:
                out.append(
                    _mk(
                        expect.name,
                        "lldp",
                        port,
                        "remote_port",
                        Status.FAIL,
                        f"{port} lands on {', '.join(got_ports) or 'an unknown port'}, "
                        f"expected {want.remote_port}",
                        want.remote_port,
                        ", ".join(got_ports) or "unknown",
                        command,
                    )
                )
    return out


def check_isis(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    want = expect.isis
    if want is None:
        return out
    command = "show isis adjacencies"
    adjacencies = facts.isis_adjacencies
    if not adjacencies:
        why = facts.gaps.get(command)
        if why:
            subjects = list(want.adjacencies) or ["adjacencies"]
            return [_skip(expect.name, "isis", s, "state", command, why) for s in subjects]
        # The command answered and there are none. That is a fact, and a bad one
        # if anything was expected.
        if want.adjacencies or want.all_up:
            return [
                _mk(
                    expect.name,
                    "isis",
                    "adjacencies",
                    "count",
                    Status.FAIL,
                    "the switch has no IS-IS adjacencies at all",
                    "at least one",
                    "none",
                    command,
                )
            ]
        return out

    by_port = {}
    for a in adjacencies:
        by_port[a.port or a.interface] = a
        if a.interface:  # so 'Port1/1' and '1/1' both match what a person typed
            by_port[a.interface] = a

    if want.all_up:
        down = [a for a in adjacencies if a.state.upper() != "UP"]
        if down:
            out.append(
                _mk(
                    expect.name,
                    "isis",
                    "adjacencies",
                    "all_up",
                    Status.FAIL,
                    f"{len(down)} of {len(adjacencies)} adjacencies are not UP: "
                    + ", ".join(f"{a.interface} {a.state} ({a.host_name})" for a in down),
                    "all UP",
                    f"{len(down)} not UP",
                    command,
                )
            )
        else:
            out.append(
                _mk(
                    expect.name,
                    "isis",
                    "adjacencies",
                    "all_up",
                    Status.PASS,
                    f"all {len(adjacencies)} adjacencies are UP",
                    "all UP",
                    f"{len(adjacencies)} UP",
                    command,
                )
            )

    for port, adj_want in want.adjacencies.items():
        actual = by_port.get(port) or by_port.get(f"Port{port}")
        if actual is None:
            out.append(
                _mk(
                    expect.name,
                    "isis",
                    port,
                    "adjacency",
                    Status.FAIL,
                    f"no IS-IS adjacency on {port}"
                    + (f", expected {adj_want.host_name}" if adj_want.host_name else ""),
                    adj_want.host_name or "an adjacency",
                    "none",
                    command,
                )
            )
            continue
        if adj_want.host_name is not None:
            out.append(
                _compare(
                    expect.name,
                    "isis",
                    port,
                    "neighbour",
                    adj_want.host_name,
                    actual.host_name,
                    command,
                )
            )
        if adj_want.state is not None:
            out.append(
                _compare(
                    expect.name,
                    "isis",
                    port,
                    "state",
                    adj_want.state.upper(),
                    actual.state.upper(),
                    command,
                )
            )
    return out


def check_isid(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    if not expect.isid:
        return out
    command = "show i-sid"
    isids = index_by(facts.isids, "isid")
    port_isids = group_by(facts.port_isids, "isid")
    macs = group_by(facts.isid_macs, "isid") if facts.has("show i-sid mac-address-entry") else {}
    if not isids:
        why = facts.gaps.get(command, "returned nothing")
        return [
            _skip(expect.name, "isid", f"I-SID {i}", "exists", command, why) for i in expect.isid
        ]

    for isid, want in expect.isid.items():
        subject = f"I-SID {isid}"
        actual = isids.get(isid)
        if actual is None:
            out.append(
                _mk(
                    expect.name,
                    "isid",
                    subject,
                    "exists",
                    Status.FAIL,
                    f"{subject} is not configured on this switch",
                    "present",
                    "absent",
                    command,
                )
            )
            continue
        if want.vlan is not None:
            out.append(
                _compare(expect.name, "isid", subject, "vlan", want.vlan, actual.vlan_id, command)
            )
            # The numbering scheme is reported, never enforced: real exceptions
            # exist and a tool must not teach its reader to distrust it.
            verdict = isid_verdict(isid, want.vlan)
            if not verdict.conforms:
                out.append(
                    _mk(
                        expect.name,
                        "isid",
                        subject,
                        "convention",
                        Status.WARN,
                        f"{subject}: {verdict.note}. Recorded, not corrected - "
                        "genuine exceptions exist.",
                        f"{want.vlan} by the 271+VLAN scheme",
                        str(isid),
                        command,
                    )
                )
        if want.ports is not None:
            bound = {str(r.port) for r in port_isids.get(isid, [])}
            bound |= {str(p) for p in (getattr(actual, "vlan_member_ports", None) or ())}
            for binding in getattr(actual, "port_bindings", None) or ():
                port = getattr(binding, "port", None)
                if port:
                    bound.add(str(port))
            missing = sorted(set(want.ports) - bound)
            extra = sorted(bound - set(want.ports))
            if missing:
                out.append(
                    _mk(
                        expect.name,
                        "isid",
                        subject,
                        "ports",
                        Status.FAIL,
                        f"{subject} is not bound to {', '.join(missing)} "
                        f"(bound to {', '.join(sorted(bound)) or 'nothing'})",
                        ", ".join(want.ports),
                        ", ".join(sorted(bound)) or "none",
                        command,
                    )
                )
            else:
                detail = f"{subject} is bound to {', '.join(sorted(bound))}, as expected"
                if extra:
                    detail += f"; also on {', '.join(extra)}, which the ticket did not mention"
                out.append(
                    _mk(
                        expect.name,
                        "isid",
                        subject,
                        "ports",
                        Status.WARN if extra else Status.PASS,
                        detail,
                        ", ".join(want.ports),
                        ", ".join(sorted(bound)),
                        command,
                    )
                )
        if want.min_macs is not None:
            if not macs:
                out.append(
                    _skip(
                        expect.name,
                        "isid",
                        subject,
                        "macs",
                        "show i-sid mac-address-entry",
                        "was not read - add --with macs",
                    )
                )
            else:
                count = len(macs.get(isid, []))
                out.append(
                    _mk(
                        expect.name,
                        "isid",
                        subject,
                        "macs",
                        Status.PASS if count >= want.min_macs else Status.FAIL,
                        f"{subject} has {count} MAC(s) learned"
                        + (
                            "" if count >= want.min_macs else f", expected at least {want.min_macs}"
                        ),
                        f">= {want.min_macs}",
                        str(count),
                        "show i-sid mac-address-entry",
                    )
                )
    return out


def check_l3(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    want = expect.l3
    if want is None:
        return out
    command = "show ip interface"
    interfaces = index_by(facts.ip_interfaces, "interface")
    if want.interfaces and not interfaces:
        why = facts.gaps.get(command, "returned nothing")
        out += [
            _skip(expect.name, "l3", name, "interface", command, why) for name in want.interfaces
        ]
    else:
        for name, iface_want in want.interfaces.items():
            actual = interfaces.get(name)
            if actual is None:
                out.append(
                    _mk(
                        expect.name,
                        "l3",
                        name,
                        "exists",
                        Status.FAIL,
                        f"{name} has no IP interface - the gateway is gone",
                        "present",
                        "absent",
                        command,
                    )
                )
                continue
            if iface_want.ip is not None:
                out.append(
                    _compare(
                        expect.name, "l3", name, "ip", iface_want.ip, actual.ip_address, command
                    )
                )
            if iface_want.oper is not None:
                out.append(
                    _compare(
                        expect.name,
                        "l3",
                        name,
                        "oper",
                        iface_want.oper,
                        actual.oper_up,
                        command,
                        as_state=True,
                    )
                )
            if iface_want.vrf is not None:
                out.append(
                    _compare(expect.name, "l3", name, "vrf", iface_want.vrf, actual.vrf, command)
                )

    if want.arp:
        arp_command = "show ip arp"
        known = {str(r.ip_address) for r in facts.arp_entries}
        if not known:
            why = facts.gaps.get(arp_command, "returned nothing")
            out += [_skip(expect.name, "l3", ip, "arp", arp_command, why) for ip in want.arp]
        else:
            for ip in want.arp:
                present = ip in known
                out.append(
                    _mk(
                        expect.name,
                        "l3",
                        ip,
                        "arp",
                        Status.PASS if present else Status.FAIL,
                        f"{ip} is in the ARP table"
                        if present
                        else f"{ip} is not in the ARP table - not reachable from this switch, "
                        "or simply not talking",
                        "resolved",
                        "resolved" if present else "absent",
                        arp_command,
                    )
                )
    return out


def check_fabric(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    out: list[Finding] = []
    want = expect.fabric
    if want is None:
        return out
    command = "show isis spbm i-sid all"
    rows = facts.spbm_isids
    if want.advertised_isids:
        if not rows:
            why = facts.gaps.get(command, "returned nothing")
            out += [
                _skip(expect.name, "fabric", f"I-SID {i}", "advertised", command, why)
                for i in want.advertised_isids
            ]
        else:
            # `config` is this node's own entry in the IS-IS database; `discover`
            # is another node's. Only the former proves *this* switch put the
            # service into the fabric rather than merely into its own config.
            mine = {r.isid for r in rows if str(r.origin).lower() == "config"}
            for isid in want.advertised_isids:
                present = isid in mine
                out.append(
                    _mk(
                        expect.name,
                        "fabric",
                        f"I-SID {isid}",
                        "advertised",
                        Status.PASS if present else Status.FAIL,
                        f"I-SID {isid} is advertised into the fabric by this node"
                        if present
                        else f"I-SID {isid} is NOT advertised by this node - it may be "
                        "configured locally but is not in the IS-IS database, so the "
                        "service does not reach the fabric",
                        "advertised",
                        "advertised" if present else "not advertised",
                        command,
                    )
                )
    if want.nickname is not None:
        # `show isis spbm` is this switch's own SPBM instance, and the authority
        # for its nickname. This used to derive it from the I-SID table instead
        # - `{r.nickname for r in rows if r.origin == "config"}` - which is the
        # nickname of whichever node advertised each service. That is the same
        # answer on a switch with services and *no* answer on one without, so a
        # node with a nickname and no I-SIDs reported its nickname as
        # unverifiable. The skip even blamed `show isis spbm nick-name`, a
        # command this check never read, while the pass blamed the I-SID table.
        # Rule 3 of this module: a finding names the output it came from.
        nick_command = "show isis spbm"
        instance = facts.spbm_instance
        got = getattr(instance, "nickname", None) if instance is not None else None
        if not got:
            why = facts.gaps.get(nick_command) or (
                "has no nickname on this switch" if instance is not None else "gave nothing"
            )
            out.append(_skip(expect.name, "fabric", "nickname", "value", nick_command, why))
        else:
            present = want.nickname == got
            out.append(
                _mk(
                    expect.name,
                    "fabric",
                    "nickname",
                    "value",
                    Status.PASS if present else Status.FAIL,
                    f"nickname is {got}" + ("" if present else f", expected {want.nickname}"),
                    want.nickname,
                    got,
                    nick_command,
                )
            )
    return out


CHECKS = (
    check_system,
    check_ports,
    check_lacp,
    check_mlt,
    check_vist,
    check_lldp,
    check_isis,
    check_isid,
    check_l3,
    check_fabric,
)


def verify_device(expect: DeviceExpect, facts: Facts) -> list[Finding]:
    """Every assertion in `expect`, checked against `facts`."""
    out: list[Finding] = []
    for check in CHECKS:
        out.extend(check(expect, facts))
    return out


def unparsed_findings(device: str, facts: Facts) -> list[Finding]:
    """A skip for every command that was captured but has no parser.

    Without this the output would simply be absent from the report, which reads
    as "nothing to say" rather than "nobody looked". A verification tool must
    never let those two look alike.
    """
    from telltale.tools.statecheck.commands import UNPARSED

    out: list[Finding] = []
    for command, why in UNPARSED.items():
        if facts.has(command):
            out.append(
                _mk(
                    device,
                    "lacp",
                    command.replace("show ", ""),
                    "parser",
                    Status.SKIP,
                    why,
                    command=command,
                )
            )
    return out
