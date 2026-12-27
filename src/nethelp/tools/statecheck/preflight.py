"""Is it safe to reboot *this* node, right now?

`nh health` answers whether the fabric is sound. That is not the same question
as whether a particular switch can be taken down, and the difference is where
upgrade nights go wrong: a fabric in perfect health will still lose a service
when you reboot the only node carrying it.

So every rule here is about redundancy rather than correctness, and each one
asks the same thing in a different place - if this switch stopped forwarding in
the next minute, what has no second path?

    software      a reboot now lands on the release the box would boot, which
                  is not always the one you think
    vist / smlt   an SMLT whose peer is not there is a single leg wearing two
                  names, and rebooting takes the service, not half of it
    isis          a node with one adjacency is a cut point: everything behind
                  it goes with it
    service       an I-SID this node advertises and no other node in the run
                  does is a service that exists only here
    ports         an access port that is not in an MLT has no second path by
                  definition. They are counted rather than listed one by one,
                  because the number is the decision and the list is the
                  appendix

Nothing here is a reason not to proceed. It is the list of what you accept when
you do, which is what a change board actually asks for.
"""

from __future__ import annotations

from typing import Any

from nethelp.core.facts import Facts
from nethelp.core.model import Finding, Status

#: Below this many IS-IS adjacencies a node is a cut point for anything behind
#: it. Two is the smallest number that survives losing one.
MIN_ADJACENCIES = 2

#: How many single-homed ports to name before the list stops being useful.
NAME_AT_MOST = 12

#: At and above this, an I-SID is the platform's own (the fabric allocates one
#: per node). Exactly one node advertising it is correct, not a finding.
PLATFORM_ISID = 15999999


#: How much free flash this check asks for, in MiB.
#:
#: TODO(verify) - this is a floor chosen to be obviously-enough, NOT a vendor
#: figure and not measured against a real image. A Fabric Engine image is a few
#: hundred MB and an upgrade holds the running release and the new one at the
#: same time, so 800 MiB is meant to clear that with room for config, logs and
#: the archive. Confirm it against the actual size of the release being deployed
#: and against the smallest filesystem in the estate, then either pin it here
#: with the evidence or drop it in favour of a per-release figure.
#:
#: It is deliberately one named constant and a flag rather than a number buried
#: in the check: the finding always prints the real free figure next to it, so
#: a wrong threshold is visible rather than silently deciding an upgrade.
MIN_FREE_MIB = 800.0


def _mk(
    device: str,
    group: str,
    subject: str,
    check: str,
    status: Status,
    detail: str,
    command: str = "",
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
        command=command,
        expected=expected,
        actual=actual,
    )


def _skip(device: str, group: str, subject: str, check: str, why: str) -> Finding:
    return _mk(device, group, subject, check, Status.SKIP, why)


def _why(facts: Facts, command: str) -> str:
    """Why a command's facts are not here. `gaps` is filled by reading the
    fact, so the caller must have touched it before asking."""
    return (
        f"not checked: {command} {facts.gaps[command]}"
        if facts.gaps.get(command)
        else (f"not checked: {command} was not read")
    )


def preflight_device(
    facts: Facts,
    *,
    target_release: str | None = None,
    min_free_mib: float = MIN_FREE_MIB,
) -> list[Finding]:
    """Everything one switch can answer about its own redundancy."""
    device = facts.device
    out: list[Finding] = []

    # --- what a reboot would actually boot ---------------------------------
    software = facts.software
    if software is None:
        out.append(_skip(device, "software", device, "release", _why(facts, "show software")))
    else:
        primary = getattr(software, "primary_release", None)
        auto_commit = getattr(software, "auto_commit", None)
        pending = getattr(software, "commit_timeout_minutes", None)
        if auto_commit is False and pending:
            out.append(
                _mk(
                    device,
                    "software",
                    device,
                    "commit",
                    Status.FAIL,
                    f"a software commit is pending ({pending} min): a reboot now reverts to "
                    f"the previous release. Commit it first",
                    "show software",
                )
            )
        else:
            out.append(
                _mk(
                    device,
                    "software",
                    device,
                    "commit",
                    Status.PASS,
                    f"no pending commit; a reboot comes back on {primary}",
                    "show software",
                )
            )
        if target_release:
            names = [str(getattr(r, "name", "")) for r in (getattr(software, "releases", ()) or ())]
            present = any(target_release in name for name in names)
            out.append(
                _mk(
                    device,
                    "software",
                    device,
                    "image",
                    Status.PASS if present else Status.FAIL,
                    f"{target_release} is on the box"
                    if present
                    else f"{target_release} is not among the releases on this switch "
                    f"({', '.join(names) or 'none reported'}) - copy it before the window",
                    "show software",
                )
            )

    # --- free space on flash ------------------------------------------------
    flash = facts.flash
    if flash is None:
        out.append(
            _skip(
                device,
                "software",
                device,
                "free_space",
                f"free space on flash: {_why(facts, 'dir')}",
            )
        )
    else:
        free_mib = flash.free_mib
        ratio = flash.free_ratio
        share = f", {ratio:.0%} of the filesystem" if ratio is not None else ""
        headroom = f"{free_mib:,.0f} MiB free{share}"
        if free_mib >= min_free_mib:
            out.append(
                _mk(
                    device,
                    "software",
                    device,
                    "free_space",
                    Status.PASS,
                    f"{headroom} - room for an image",
                    "dir",
                    expected=f">= {min_free_mib:,.0f} MiB",
                    actual=f"{free_mib:,.0f} MiB",
                )
            )
        else:
            out.append(
                _mk(
                    device,
                    "software",
                    device,
                    "free_space",
                    Status.FAIL,
                    f"only {headroom}, under the {min_free_mib:,.0f} MiB this check asks for - "
                    f"free space up before copying an image, or a half-written image is "
                    f"what you find at 22:40",
                    "dir",
                    expected=f">= {min_free_mib:,.0f} MiB",
                    actual=f"{free_mib:,.0f} MiB",
                )
            )
        if not flash.accounts_for_itself:
            out.append(
                _mk(
                    device,
                    "software",
                    device,
                    "flash_arithmetic",
                    Status.WARN,
                    f"flash reports {flash.used_bytes:,} used + {flash.free_bytes:,} free, which "
                    f"is not the {flash.total_bytes:,} total it also reports - reserved blocks "
                    f"explain a small gap, a large one means the figures are worth distrusting",
                    "dir",
                )
            )

    # --- the vIST pair ------------------------------------------------------
    smlts: tuple[Any, ...] = facts.smlt_mlts
    if not smlts:
        # `show smlt mlt` is absent_ok; `show mlt` is not, and its MLT ADMIN
        # column carries the same fact. Without this fallback a switch whose
        # `show smlt mlt` was refused got no pair check at all - on a real 8.10
        # leaf that meant seven SMLT MLTs and an up vIST, and silence.
        #
        # `SmltMlt` and `Mlt` agree on the three fields this block reads
        # (mlt_id, admin_type, current_type), so the rows are interchangeable
        # here; `test_the_pair_check_falls_back_to_show_mlt` pins that.
        smlts = tuple(m for m in facts.mlts if str(m.admin_type).lower() == "smlt")
    vist = facts.virtual_ist
    smlt_ids = [getattr(s, "mlt_id", None) for s in smlts]
    if smlts:
        if vist is None:
            out.append(
                _mk(
                    device,
                    "vist",
                    device,
                    "peer",
                    Status.FAIL,
                    f"{len(smlts)} MLT(s) are configured as SMLT ("
                    f"{', '.join(str(i) for i in smlt_ids if i is not None)}) but this switch "
                    f"has no vIST: there is no peer to carry them while it reboots",
                    "show virtual-ist",
                )
            )
        else:
            # `up` is IST STATUS, the operational column. `enabled` is the
            # configuration flag beside it, and this line used to accept it as
            # evidence of health: `... or vist.enabled is True` made a
            # configured-but-down vIST pass, which is precisely the state the
            # FAIL below exists to catch. The two disagree exactly when it
            # matters. `ist_status` was asked for first and is not a field of
            # `VirtualIst` at all, so the real reading came from the fallback.
            state = vist.state or ("up" if vist.up else "down")
            peer_up = vist.up
            out.append(
                _mk(
                    device,
                    "vist",
                    device,
                    "peer",
                    Status.PASS if peer_up else Status.FAIL,
                    f"vIST to {getattr(vist, 'peer_ip', None) or 'its peer'} is {state or 'down'}"
                    + ("" if peer_up else " - the SMLT legs have nowhere to fail over to"),
                    "show virtual-ist",
                )
            )
        # An MLT configured as SMLT but not currently running as one is a single
        # leg wearing two names.
        degraded = [
            s
            for s in smlts
            if str(getattr(s, "admin_type", "")).lower() == "smlt"
            and str(getattr(s, "current_type", "")).lower() != "smlt"
        ]
        if degraded:
            degraded_ids = ", ".join(str(getattr(s, "mlt_id", "?")) for s in degraded)
            out.append(
                _mk(
                    device,
                    "vist",
                    device,
                    "smlt_active",
                    Status.FAIL,
                    f"MLT {degraded_ids} are configured as SMLT but are running as "
                    f"'norm' - they have no peer leg right now, so rebooting takes the "
                    f"whole service and not half of it",
                    "show smlt mlt",
                )
            )
    elif vist is None:
        out.append(
            _mk(
                device,
                "vist",
                device,
                "peer",
                Status.PASS,
                "no SMLT and no vIST on this switch: nothing is paired here",
                "show virtual-ist",
            )
        )

    # --- is this node a cut point -------------------------------------------
    adjacencies = facts.isis_adjacencies
    if not facts.has("show isis adjacencies"):
        out.append(
            _skip(device, "isis", device, "redundancy", _why(facts, "show isis adjacencies"))
        )
    else:
        adjacencies_up = [a for a in adjacencies if str(getattr(a, "state", "")).upper() == "UP"]
        if len(adjacencies_up) < MIN_ADJACENCIES:
            out.append(
                _mk(
                    device,
                    "isis",
                    device,
                    "redundancy",
                    Status.WARN if adjacencies_up else Status.FAIL,
                    f"{len(adjacencies_up)} IS-IS adjacency(ies) up: this node is a cut point, and "
                    f"anything reachable only through it goes down with it",
                    "show isis adjacencies",
                )
            )
        else:
            out.append(
                _mk(
                    device,
                    "isis",
                    device,
                    "redundancy",
                    Status.PASS,
                    f"{len(adjacencies_up)} adjacencies up: the fabric has another way "
                    f"round this node",
                    "show isis adjacencies",
                )
            )

    # --- what loses its only path -------------------------------------------
    bindings = facts.port_isids
    if not bindings:
        out.append(
            _skip(
                device,
                "ports",
                device,
                "single_homed",
                _why(facts, "show interfaces gigabitEthernet i-sid"),
            )
        )
    else:
        in_mlt: set[str] = set()
        for mlt in facts.mlts:
            in_mlt.update(getattr(mlt, "members", ()) or ())
        states = {getattr(p, "port", None): p for p in facts.port_states}
        single = sorted(
            {
                port
                for row in bindings
                if (port := getattr(row, "port", None))
                and port not in in_mlt
                and getattr(states.get(port), "oper_up", True)
            }
        )
        if single:
            shown = ", ".join(single[:NAME_AT_MOST])
            more = f" and {len(single) - NAME_AT_MOST} more" if len(single) > NAME_AT_MOST else ""
            out.append(
                _mk(
                    device,
                    "ports",
                    device,
                    "single_homed",
                    Status.WARN,
                    f"{len(single)} service port(s) are not in an MLT, so they have no second "
                    f"path and go down with the switch: {shown}{more}",
                    "show interfaces gigabitEthernet i-sid",
                )
            )
        else:
            out.append(
                _mk(
                    device,
                    "ports",
                    device,
                    "single_homed",
                    Status.PASS,
                    "every up service port is in an MLT",
                    "show interfaces gigabitEthernet i-sid",
                )
            )
    return out


def preflight_fabric(facts_by_device: dict[str, Facts]) -> list[Finding]:
    """Redundancy questions that need every selected node in front of them.

    The one that matters: a service advertised by exactly one node exists only
    on that node. No single switch can know that about itself.
    """
    out: list[Finding] = []
    if len(facts_by_device) < 2:
        return out

    advertisers: dict[int, set[str]] = {}
    read: list[str] = []
    for device, facts in facts_by_device.items():
        rows = facts.spbm_isids
        if not facts.has("show isis spbm i-sid all"):
            continue
        read.append(device)
        for row in rows:
            if str(getattr(row, "origin", "")).lower() != "config":
                continue
            isid = getattr(row, "isid", None)
            if isid is not None and int(isid) < PLATFORM_ISID:
                advertisers.setdefault(int(isid), set()).add(device)

    if len(read) < 2:
        return out

    for isid, nodes in sorted(advertisers.items()):
        if len(nodes) == 1:
            only = next(iter(nodes))
            out.append(
                _mk(
                    only,
                    "service",
                    f"I-SID {isid}",
                    "redundancy",
                    Status.WARN,
                    f"only {only} advertises this service among the switches read: rebooting "
                    f"it takes the service down entirely. If a node outside this selection "
                    f"also carries it, widen the selection and run again",
                    "show isis spbm i-sid all",
                )
            )
    return out


def targets_of(facts_by_device: dict[str, Facts]) -> dict[str, Any]:
    """A short machine-readable summary, for the run directory."""
    return {
        "devices": sorted(facts_by_device),
        "min_adjacencies": MIN_ADJACENCIES,
    }
