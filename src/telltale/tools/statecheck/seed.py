"""A snapshot into a draft expectation file, with comments.

Written by hand rather than by `yaml.dump` for one reason: **comments**. The
whole value of a seeded file is that somebody edits it, and an editor needs to
know which lines came from the switch, when, and which ones the ticket is
supposed to change. `yaml.dump` cannot write a comment, so it would produce a
file that is correct and unreviewable.

The emitter is deliberately dumb - it knows the shapes this one schema uses and
nothing else - and every value it writes goes through `_scalar`, so a port name
with a space or a colon in it cannot break the file it is seeded into.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from telltale.tools.statecheck.expectation import SCHEMA
from telltale.tools.statecheck.snapshot import DeviceSnapshot, Snapshot

PORT_POLICIES = ("up", "all", "none")

# A bare YAML scalar: safe to write without quotes. Anything else gets quoted,
# including the ones that look safe and are not - `1/1`, `on`, `no`, `9.4.0.0`.
_BARE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]*$")
_RESERVED = {"y", "yes", "n", "no", "true", "false", "on", "off", "null", "none", "~"}


#: Keys whose boolean is a link state and reads as up/down. Everything else
#: reads as true/false - `aggregating: up` is not English.
_LINK_KEYS = frozenset({"admin", "oper", "state"})


def _scalar(value: Any, key: str = "") -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        if key in _LINK_KEYS:
            return "up" if value else "down"
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if not text:
        return '""'
    if _BARE.match(text) and text.lower() not in _RESERVED and not text[0].isdigit():
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _key(value: Any) -> str:
    """A mapping key. Ports and releases must be quoted or YAML eats them."""
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if _BARE.match(text) and text.lower() not in _RESERVED:
        return text
    return '"' + text.replace('"', '\\"') + '"'


def _inline(pairs: Iterable[tuple[str, Any]]) -> str:
    body = ", ".join(f"{k}: {_scalar(v, k)}" for k, v in pairs if v is not None)
    return "{" + body + "}"


def _list(values: Iterable[Any]) -> str:
    return "[" + ", ".join(_scalar(v) for v in values) + "]"


def _get(records: Any, *keys: str) -> list[dict[str, Any]]:
    return [r for r in (records or []) if isinstance(r, dict)]


def seed_device(
    snap: DeviceSnapshot,
    *,
    ports: str = "up",
    indent: str = "  ",
) -> list[str]:
    """The expectation block for one device, as lines."""
    i1, i2, i3 = indent, indent * 2, indent * 3
    out: list[str] = [f"{i1}{_key(snap.name)}:"]
    facts = snap.facts

    if not snap.reachable:
        out += [
            f"{i2}# NOT READ in the seed snapshot: {snap.error or 'unknown'}",
            f"{i2}# Nothing was seeded for it. Write the assertions by hand, or re-snapshot.",
            f"{i2}{{}}",
        ]
        return out

    # --- system -----------------------------------------------------------
    sys_info = facts.get("sys_info") or {}
    software = facts.get("software") or {}
    release = software.get("primary_release") or sys_info.get("release")
    if release:
        out += [
            f"{i2}# A software upgrade changes this line; anything else must not.",
            f"{i2}# min_uptime catches an unplanned reboot: the switch must have been up",
            f"{i2}# at least this many seconds. Drop it when the change reboots on purpose.",
            f"{i2}system:",
            f"{i3}release: {_scalar(release)}",
        ]
        if isinstance(sys_info.get("uptime"), int):
            out.append(f"{i3}min_uptime: {sys_info['uptime']}")

    # --- ports ------------------------------------------------------------
    states = _get(facts.get("port_states"))
    names = {r["port"]: r.get("name") for r in _get(facts.get("port_names")) if r.get("port")}
    if states and ports != "none":
        chosen = [r for r in states if ports == "all" or r.get("admin_up")]
        if chosen:
            label = "every port" if ports == "all" else "the admin-up ports"
            out += [
                f"{i2}# Ports: {label} as the snapshot found them "
                f"({len(chosen)} of {len(states)}).",
                f"{i2}# A port the change is supposed to bring up is 'oper: down' here - edit it.",
                f"{i2}ports:",
            ]
            for r in chosen:
                pairs: list[tuple[str, Any]] = [
                    ("admin", r.get("admin_up")),
                    ("oper", r.get("oper_up")),
                ]
                name = names.get(r["port"])
                if name:
                    pairs.append(("name", name))
                out.append(f"{i3}{_key(r['port'])}: {_inline(pairs)}")

    # --- lacp ---------------------------------------------------------------
    # Only ports that actually have a partner. Seeding all 48 with
    # 00:00:00:00:00:00 would assert "no partner" on every unused port, which is
    # noise that hides the one port whose partner really matters.
    lacp_rows = [
        r
        for r in _get(facts.get("lacp_ports"))
        if (r.get("partner_oper") or {}).get("system_id", "00:00:00:00:00:00")
        != "00:00:00:00:00:00"
    ]
    if lacp_rows:
        out += [
            f"{i2}# LACP: only the ports with a real partner in the snapshot.",
            f"{i2}# partner_system_id is the neighbour's system MAC - it changes if the port",
            f"{i2}# is patched to a different switch, which is exactly what this catches.",
            f"{i2}lacp:",
        ]
        for r in lacp_rows:
            partner = r.get("partner_oper") or {}
            out.append(
                f"{i3}{_key(r['port'])}: "
                + _inline(
                    [
                        ("aggregating", r.get("aggregating")),
                        ("partner_system_id", partner.get("system_id")),
                        ("partner_key", partner.get("key")),
                    ]
                )
            )

    # --- mlt ----------------------------------------------------------------
    mlts = _get(facts.get("mlts"))
    aggregators = {r["mlt_id"]: r for r in _get(facts.get("lacp_aggregators")) if "mlt_id" in r}
    if mlts:
        out += [
            f"{i2}# MLTs. 'members' is the configured member list; 'oper' is whether the",
            f"{i2}# aggregation is actually up (LACP operational state, or any member up",
            f"{i2}# on a static MLT).",
            f"{i2}mlt:",
        ]
        for r in mlts:
            aggr = aggregators.get(r.get("mlt_id"))
            oper = r.get("lacp_oper_up")
            if oper is None and aggr is not None:
                oper = aggr.get("oper_up")
            pairs = [("oper", oper), ("name", r.get("name"))]
            line = f"{i3}{_key(r['mlt_id'])}: {{"
            body = ", ".join(f"{k}: {_scalar(v, k)}" for k, v in pairs if v is not None)
            members = r.get("members") or []
            if members:
                body += (", " if body else "") + f"members: {_list(members)}"
            out.append(line + body + "}")

    # --- vist ---------------------------------------------------------------
    vist = facts.get("virtual_ist")
    if vist:
        out += [
            f"{i2}# vIST. A change that touches the cluster links must leave this up.",
            f"{i2}vist: " + _inline([("state", vist.get("oper_up") or vist.get("state"))]),
        ]
    elif "virtual-ist" not in str(snap.gaps):
        out += [
            f"{i2}# No vIST on this switch in the snapshot. Uncomment to assert it stays absent:",
            f"{i2}# vist: {{absent: true}}",
        ]

    # --- lldp ---------------------------------------------------------------
    lldp = _get(facts.get("lldp_neighbors"))
    if lldp:
        out += [
            f"{i2}# LLDP: who is on each port. This is the re-patch check - if a cable",
            f"{i2}# came back in the wrong socket, this is the line that says so.",
            f"{i2}lldp:",
        ]
        for r in lldp:
            remote = r.get("remote_port") or r.get("port_id")
            out.append(
                f"{i3}{_key(r['local_port'])}: "
                + _inline([("system_name", r.get("system_name")), ("remote_port", remote)])
            )

    # --- isis ---------------------------------------------------------------
    adjacencies = _get(facts.get("isis_adjacencies"))
    if adjacencies:
        out += [
            f"{i2}# IS-IS adjacencies. all_up asserts that every adjacency the switch has",
            f"{i2}# is UP, including any that appears after the change - which a per-port",
            f"{i2}# list cannot do on its own.",
            f"{i2}isis:",
            f"{i3}all_up: true",
            f"{i3}adjacencies:",
        ]
        for r in adjacencies:
            port = r.get("port") or r.get("interface")
            out.append(
                f"{indent * 4}{_key(port)}: "
                + _inline([("host_name", r.get("host_name")), ("state", r.get("state"))])
            )

    # --- i-sid ---------------------------------------------------------------
    isids = _get(facts.get("isids"))
    port_isids: dict[int, list[str]] = {}
    for r in _get(facts.get("port_isids")):
        if r.get("isid") is not None and r.get("port"):
            port_isids.setdefault(int(r["isid"]), []).append(str(r["port"]))
    # Platform I-SIDs (onboarding, and the per-node ones above 15999999) are the
    # fabric's own, not a service this ticket is about.
    service_isids = [r for r in isids if isinstance(r.get("isid"), int) and r["isid"] < 15999999]
    if service_isids:
        out += [
            f"{i2}# I-SIDs, platform ones left out. 'ports' is where the service is bound;",
            f"{i2}# 'min_macs' needs --with macs to verify and asserts the service is not",
            f"{i2}# just configured but actually carrying an end device.",
            f"{i2}isid:",
        ]
        for r in service_isids:
            bound = port_isids.get(r["isid"]) or [
                str(p) for p in (r.get("vlan_member_ports") or [])
            ]
            body = ", ".join(
                f"{k}: {_scalar(v, k)}" for k, v in [("vlan", r.get("vlan_id"))] if v is not None
            )
            if bound:
                body += (", " if body else "") + f"ports: {_list(sorted(bound))}"
            out.append(f"{i3}{_key(r['isid'])}: {{{body}}}")

    # --- l3 -------------------------------------------------------------------
    ip_ifaces = _get(facts.get("ip_interfaces"))
    if ip_ifaces:
        out += [
            f"{i2}# L3. The gateway check: the interface exists, is up, and is in the",
            f"{i2}# right VRF. 'arp' lists addresses that must still resolve - put the",
            f"{i2}# gateway's own neighbours or a known server here.",
            f"{i2}l3:",
            f"{i3}interfaces:",
        ]
        for r in ip_ifaces:
            out.append(
                f"{indent * 4}{_key(r['interface'])}: "
                + _inline(
                    [
                        ("ip", r.get("ip_address")),
                        ("oper", r.get("oper_up")),
                        ("vrf", r.get("vrf")),
                    ]
                )
            )
        arp = [
            r["ip_address"]
            for r in _get(facts.get("arp_entries"))
            if r.get("entry_type") not in {"LOCAL", None} and r.get("ip_address")
        ]
        if arp:
            out += [
                f"{i3}# Learned ARP entries in the snapshot. Keep the ones that matter and",
                f"{i3}# delete the rest - a host that is legitimately off will fail this.",
                f"{i3}arp: {_list(sorted(arp))}",
            ]

    # --- fabric ----------------------------------------------------------------
    spbm = _get(facts.get("spbm_isids"))
    nickname = None
    own = sys_info.get("sys_name")
    for r in _get(facts.get("spbm_nicknames")):
        if own and r.get("host_name") == own:
            nickname = r.get("nickname")
    mine = sorted(
        {
            r["isid"]
            for r in spbm
            if isinstance(r.get("isid"), int)
            and r["isid"] < 15999999
            and (not own or r.get("host_name") == own)
        }
    )
    if mine or nickname:
        out += [
            f"{i2}# Fabric. advertised_isids asserts this node's services are visible in",
            f"{i2}# IS-IS, not merely configured locally - the difference between 'the",
            f"{i2}# paste took' and 'the service actually works'.",
            f"{i2}fabric:",
        ]
        if mine:
            out.append(f"{i3}advertised_isids: {_list(mine)}")
        if nickname:
            out.append(f"{i3}nickname: {_scalar(nickname)}")

    if len(out) == 1:  # only the device name
        out += [
            f"{i2}# Nothing could be seeded: the snapshot holds no facts for this device.",
            f"{i2}{{}}",
        ]
    return out


def seed_expectation(
    snapshot: Snapshot,
    *,
    source: str,
    change: str | None = None,
    label: str = "",
    ports: str = "up",
    devices: list[str] | None = None,
) -> str:
    """A whole draft expectation file as text, ready to be edited."""
    if ports not in PORT_POLICIES:
        raise ValueError(f"ports must be one of {', '.join(PORT_POLICIES)}, not {ports!r}")
    wanted = devices or list(snapshot.devices)
    missing = [d for d in wanted if d not in snapshot.devices]
    if missing:
        raise ValueError(f"not in the snapshot: {', '.join(missing)}")

    lines = [
        "# Expected state, seeded from a snapshot. EDIT THIS FILE.",
        "#",
        "# Every line below says what was ALREADY TRUE when the snapshot was taken.",
        "# As it stands it asserts 'nothing changed', which is the right check for a",
        "# change that is not supposed to change these things, and the wrong one for",
        "# the ports, I-SIDs or neighbours the ticket is actually about. Edit those,",
        "# delete what the ticket does not care about, and the diff against this seed",
        "# is a precise statement of intent for the reviewer.",
        "#",
        "# A key this file does not know is an error, not a silent pass - so a typo",
        "# fails the run instead of quietly asserting nothing.",
        "#",
        f"# Seeded from: {source}",
        f"# Snapshot taken: {snapshot.taken_at} ({snapshot.mode})",
        "",
        f"schema: {SCHEMA}",
    ]
    if change or snapshot.change:
        lines.append(f"change: {_scalar(change or snapshot.change)}")
    lines.append(f"label: {_scalar(label or 'read-back after the change')}")
    lines.append(f"seeded_from: {_scalar(source)}")
    lines.append("")
    lines.append("devices:")
    for name in wanted:
        lines += seed_device(snapshot.devices[name], ports=ports)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
