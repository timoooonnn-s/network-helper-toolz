"""`tt where` - which switch and which port is this MAC, IP or name on."""

from __future__ import annotations

import argparse
import fnmatch
import ipaddress
import sys
from pathlib import Path

from fabric_weft.session import Platform

from telltale.core import table
from telltale.core.cliargs import (
    add_output,
    add_run_mode,
    add_selection,
    resolve_factory,
    resolve_nodes,
)
from telltale.core.collect import Ask, DeviceCapture, collect
from telltale.core.facts import facts_for
from telltale.core.inventory import InventoryError, Node, load_inventory
from telltale.core.runlog import RunLog
from telltale.tools.dns.resolve import forward
from telltale.tools.locate import dvr, follow
from telltale.tools.locate.trace import (
    MacFormat,
    Sighting,
    Trace,
    looks_like_mac,
    macs_for_ip,
    normalise_mac,
)

DESCRIPTION = """\
Take a MAC, an IP or a hostname and say which switch and which port it is on.

A MAC appears in the forwarding table of nearly every switch in its service,
and all but one of those rows is the switch saying which way it forwards, not
where the device is. Every sighting is placed, and only 'edge' - a front port
with nothing switch-like behind it - means the device is there. Everything
else is reported as a direction and names the next place to look.

Both MAC tables are read: on a flex-UNI port the switch learns end devices in
the I-SID table and not in the VLAN one, so either alone would miss endpoints.
"""

EPILOG = """\
examples:
  tt where --site dc1 00:50:56:a3:e8:39        one MAC, any spelling
  tt where --site dc1 10.7.35.10              IP: resolved through ARP first
  tt where --site dc1 printer-3.example.net   name: resolved, then as above
  tt where --site dc1 -f macs.txt             a pasted column, one per line
  cat macs.txt | tt where --site dc1 -f -     from a pipe
  tt where --site dc1 aa:bb:.. --all          every sighting, not just the answer
  tt where -d dc1-leaf-7 aa:bb:..             one switch to start from: tt follows the rest

When the answer is a direction - "learned over the fabric from X", "behind
switch X" - tt reads X next, and only X: the fabric has already named the
switch, so nothing is swept. Up to --max-hops rounds and --follow-limit extra
switches, taken from the whole inventory (--exclude still applies). X is
matched by inventory name, or by a 'sysname:' key under data: when the estate
names switches differently from how they name themselves. A name that matches
nothing is reported, never guessed.

A hostname is resolved on this machine. An IP is resolved on the switches: DvR
host-entries first, then ARP. In a DvR estate only the Controllers route, so an
edge switch has no ARP table and ARP alone would answer nothing anywhere.

A DvR node that has paired with its domain ('show dvr members' reads N out of
N) holds every member's hosts, so its host table answers for all of them and
only that one is read. A node that has not answers only for the hosts on its
OWN ports - asked about any other it returns an empty table, which reads
exactly like "no such host" - so then every DvR node selected is read and the
answers merged, and when one could not be read, or the domain has more members
than were asked, the result is INCOMPLETE and never NOT FOUND.

A MAC is looked up in DvR too, unless the forwarding tables already put it on a
port. With no DvR node in the selection, ONE inventory switch with role
--dvr-role is asked. The Controller DvR names as the host's owner is followed
for the port, never a relayed entry's next hop.
"""

#: Classification needs LLDP, MLT and the IS-IS interfaces: without them every
#: sighting would read as 'edge' and an uplink would be reported as a location.
ASKS: tuple[Ask, ...] = (
    Ask("show vlan mac-address-entry", "mac", absent_ok=True),
    Ask("show i-sid mac-address-entry", "mac", absent_ok=True),
    Ask("show lldp neighbor", "topology", absent_ok=True),
    Ask("show mlt", "topology", absent_ok=True),
    Ask("show isis interface", "topology", absent_ok=True),
)
#: Asked only when there is an IP to resolve. DvR first: in a DvR estate the
#: Controllers hold the routing interfaces, so an edge switch has no ARP table
#: and ARP alone would find nothing anywhere.
ARP_ASK = Ask("show ip arp", "arp", absent_ok=True)
DVR_ASK = Ask(dvr.COMMAND, "dvr", absent_ok=True)
#: Asked with it: without the domain's own member count, asking one node of a
#: two-node domain is indistinguishable from asking all of it.
DVR_MEMBERS_ASK = Ask(dvr.MEMBERS, "dvr", absent_ok=True)
#: And the backbone's own host table, which names the Controller that learned
#: the host rather than the direction towards it.
DVR_BACKBONE_ASK = Ask(dvr.BACKBONE, "dvr", absent_ok=True)


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "where",
        help="which switch and port is this MAC, IP or name on",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("items", nargs="*", help="MACs, IPs or hostnames")
    parser.add_argument(
        "-f",
        "--file",
        action="append",
        default=[],
        metavar="PATH",
        help="read them from a file, one per line ('-' for stdin); repeatable. "
        "'#' comments and all but the first field of a line are ignored",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="show every sighting, not only the one that answers the question",
    )
    chase = parser.add_argument_group("following a direction")
    chase.add_argument(
        "--no-follow",
        action="store_true",
        help="read only the selection, even when it points at a switch outside it",
    )
    chase.add_argument(
        "--max-hops",
        type=int,
        default=follow.MAX_HOPS,
        metavar="N",
        help=f"rounds of following, each reading only the switches the last named "
        f"(default: {follow.MAX_HOPS})",
    )
    chase.add_argument(
        "--follow-limit",
        type=int,
        default=follow.FOLLOW_LIMIT,
        metavar="N",
        help=f"extra switches read in all, beyond the selection (default: {follow.FOLLOW_LIMIT})",
    )
    chase.add_argument(
        "--dvr-role",
        default="controller",
        metavar="ROLE",
        help="when nothing selected is in a DvR domain, ask ONE inventory switch with this "
        "role (globs allowed) for DvR, preferring the selection's site (default: controller)",
    )
    parser.add_argument("--csv", type=Path, metavar="PATH", help="also write the sightings as CSV")
    parser.add_argument("--json", action="store_true", help="print the sightings as JSON")
    add_selection(parser)
    add_run_mode(parser)
    add_output(parser)
    parser.set_defaults(handler=run_where)


def _nothing_resolved(found: dvr.DvrSearch) -> str:
    """Why an IP resolved to nothing - which is not the same as "not there"."""
    if not found.in_a_dvr_estate:
        return (
            "no ARP entry for it on any switch that was read, and none of them is in a "
            "DvR domain - either nothing has talked to its gateway recently, or its "
            "gateway is not one of these switches"
        )
    caveat = found.caveat()
    if caveat:
        return f"not in ARP, and not in DvR on the {len(found.asked)} node(s) asked - {caveat}"
    return (
        f"not in ARP, and not in DvR on any of the {len(found.asked)} DvR node(s) asked - "
        f"which covers the domain, so the host has not spoken to its gateway"
    )


def _items(args: argparse.Namespace) -> list[str]:
    out: list[str] = []
    for name in args.file:
        if name == "-":
            text = sys.stdin.read()
        else:
            path = Path(name)
            if not path.is_file():
                sys.exit(f"no such file: {path}")
            text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                out.append(line.replace(",", " ").split()[0])
    out.extend(args.items)
    seen: dict[str, None] = {}
    for item in out:
        seen.setdefault(item, None)
    return list(seen)


def _dvr_seed(inventory: list[Node], args: argparse.Namespace, near: list[Node]) -> Node | None:
    """The one switch to ask for DvR when nothing selected is in a domain.

    Taken by the inventory's role, never by name: the naming convention's
    function segment is not trusted, and where Controllers sit per site is not
    written down anywhere. The selection's own site first, then by name, so
    the same run asks the same switch.
    """
    role = args.dvr_role.strip().lower()
    taken = {n.name for n in near}
    sites = {n.site for n in near if n.site}
    found = [
        n
        for n in inventory
        if n.role
        and fnmatch.fnmatch(n.role.lower(), role)
        and n.platform is Platform.VOSS
        and n.name not in taken
        and not any(fnmatch.fnmatch(n.name, pat) for pat in args.exclude)
    ]
    found.sort(key=lambda n: (n.site not in sites, n.name))
    return found[0] if found else None


def _row_sort(sighting: Sighting) -> tuple[int, str, str]:
    from telltale.tools.locate.trace import RANK

    return (RANK.index(sighting.placement), sighting.device, sighting.port or "")


def run_where(args: argparse.Namespace) -> int:
    items = _items(args)
    if not items:
        sys.exit("nothing to look for: give a MAC, an IP or a name, or -f FILE (or -f -)")
    if args.max_hops < 0 or args.follow_limit < 0:
        sys.exit("--max-hops and --follow-limit cannot be negative")
    following = not args.no_follow and args.max_hops > 0 and args.follow_limit > 0

    # Sort the input into the three kinds before anything is read, so the ARP
    # table is only asked for when an IP actually needs resolving.
    macs: dict[str, str] = {}  # query -> normalised mac
    ips: list[str] = []
    names: list[str] = []
    for item in items:
        if looks_like_mac(item):
            try:
                macs[item] = normalise_mac(item)
            except MacFormat as exc:  # pragma: no cover - looks_like_mac just passed
                sys.exit(str(exc))
            continue
        try:
            ipaddress.ip_address(item)
        except ValueError:
            names.append(item)
        else:
            ips.append(item)

    traces: list[Trace] = []

    # A name is resolved here, on this machine: the switches have no DNS for us.
    for name in names:
        answer = forward(name)
        if not answer.ok:
            traces.append(Trace(query=name, note=f"does not resolve: {answer.error}"))
            continue
        for address in answer.results:
            try:
                ipaddress.ip_address(address)
            except ValueError:  # pragma: no cover
                continue
            ips.append(address)
            traces.append(Trace(query=f"{name} -> {address}", note="", macs=[]))
            traces[-1].query = f"{name} ({address})"

    nodes = resolve_nodes(args)
    supported = [n for n in nodes if n.platform is Platform.VOSS]
    for node in nodes:
        if node.platform is not Platform.VOSS:
            print(
                f"note: {node.name} is {node.platform.value}, not VOSS - skipped. "
                f"tt cannot read an ERS forwarding table yet.",
                file=sys.stderr,
            )
    if not supported:
        sys.exit("no VOSS switches in the selection; nothing can be read")

    # Read in phases, so the big DvR tables come from as few nodes as possible:
    # the selection answers the MAC tables and `show dvr members`, which is
    # small and says which nodes are in a domain and which of them can answer
    # for all of it. Only then are host tables read, and only from those.
    first = [*ASKS, DVR_MEMBERS_ASK] + ([ARP_ASK] if ips else [])
    host_tables = [DVR_ASK, DVR_BACKBONE_ASK]
    factory = resolve_factory(args)

    log = None if args.no_log else RunLog(args.runs_dir, "where", items[0])
    raw_dir = None
    if log is not None:
        log.ensure()
        raw_dir = log.raw_dir
        log.log(f"where · {len(supported)} device(s) · {len(items)} target(s)")

    if factory.mode == "dry-run":
        for node in supported:
            runner = factory.for_node(node)
            for ask in first:
                runner.run(ask.command)
            print(f"{node.name} would be sent:")
            for command in runner.commands:  # type: ignore[attr-defined]
                print(f"    {command}")
        # Which ones cannot be known before the selection has answered.
        print(
            f"\nthen, when an IP is asked or a MAC is not on a port yet: "
            f"{dvr.COMMAND} and {dvr.BACKBONE} on one DvR node per domain that sees "
            f"all of it, or on each DvR node when none does"
            + (
                f". With no DvR node in the selection, one switch with role "
                f"{args.dvr_role!r} from the inventory is asked instead"
                if following
                else ""
            )
        )
        if following:
            print(
                f"and then, if those answers point elsewhere, the same MAC-table and "
                f"topology commands to at most {args.follow_limit} more switch(es) they "
                f"name, over at most {args.max_hops} round(s)"
            )
        return 0

    def read(more: list[Node], asks: list[Ask]) -> list[DeviceCapture]:
        got = collect(list(more), asks, factory, workers=args.workers, raw_dir=raw_dir)
        if log is not None:
            for capture in got:
                log.log_capture(capture)
                if factory.mode == "live":
                    log.write_raw(capture, verbatim=args.raw_verbatim)
        return got

    captures = read(supported, first)
    answered = [c for c in captures if c.reachable]
    facts_by_device = {c.name: facts_for(c) for c in answered}
    known: dict[str, Node] = {n.name: n for n in supported}
    extra: list[DeviceCapture] = []  # read beyond the selection: the DvR seed
    failed_later: dict[str, str] = {}  # read, then lost on a second command round

    _inventory: list[Node] = []

    def inventory() -> list[Node]:
        if not _inventory:
            try:
                _inventory.extend(load_inventory(args.inventory))
            except InventoryError as exc:  # pragma: no cover - resolve_nodes read it already
                sys.exit(f"inventory: {exc}")
        return _inventory

    def read_host_tables(names: list[str]) -> None:
        """A second command round on switches already read: one capture each."""
        if not names:
            return
        by_device = {c.name: c for c in [*captures, *extra]}
        for capture in read([known[d] for d in names], host_tables):
            if not capture.reachable:
                failed_later[capture.name] = capture.error or "could not be read"
                continue
            kept = by_device[capture.name]
            kept.outcomes.update(capture.outcomes)
            kept.commands_sent.extend(capture.commands_sent)
            facts_by_device[capture.name] = facts_for(kept)

    for query, mac in macs.items():
        # Echo the canonical spelling when the query used another one: the
        # switch prints colons, so that is the form to match against its output.
        label = query if query.lower() == mac else f"{query} = {mac}"
        traces.append(Trace(query=label, macs=[mac]))
    mac_traces = [(t, t.macs[0]) for t in traces if t.macs]
    ip_traces: dict[str, Trace] = {}
    for ip in dict.fromkeys(ips):
        trace = next((t for t in traces if t.query.endswith(f"({ip})")), None)
        if trace is None:
            trace = Trace(query=ip)
            traces.append(trace)
        ip_traces[ip] = trace
    bases = {id(t): t.query for t in traces}
    follow.place(traces, facts_by_device)

    seed_note = ""
    if ips or any(not t.located for t, _ in mac_traces):
        if following and not any(dvr.is_dvr_node(f) for f in facts_by_device.values()):
            # Nothing selected is in a DvR domain, so ask one switch that should
            # be. ONE: if it has paired with the domain it answers for all of it,
            # and if it has not, the search says it was partial.
            seed = _dvr_seed(inventory(), args, supported)
            if seed is None:
                seed_note = (
                    f"no DvR node in the selection, and no VOSS switch with role "
                    f"{args.dvr_role!r} in the inventory - DvR was not searched"
                )
            else:
                got = read([seed], [DVR_MEMBERS_ASK, *host_tables] + ([ARP_ASK] if ips else []))
                extra.extend(got)
                known[seed.name] = seed
                for capture in got:
                    if capture.reachable:
                        facts_by_device[capture.name] = facts_for(capture)
                seed_note = (
                    f"no DvR node in the selection, so {seed.name} (role {seed.role}) "
                    f"was asked for DvR"
                )
        read_host_tables(
            [d for d in dvr.sources(facts_by_device) if not dvr.carries_dvr(facts_by_device[d])]
        )

    def resolve() -> None:
        """Every target from everything read so far. Run again after each hop."""
        unread = tuple(
            sorted({c.name for c in [*captures, *extra] if not c.reachable} | set(failed_later))
        )
        # An IP is resolved through the switches themselves, because that mapping
        # exists nowhere else at the moment the question is asked. DvR host-entries
        # first, then ARP: in a DvR estate only the Controllers route, so an edge
        # switch has no ARP table and ARP alone would answer nothing anywhere.
        for ip, trace in ip_traces.items():
            found = dvr.search(facts_by_device, ip, unread)
            trace.dvr = found
            trace.macs = []
            sources: list[str] = []
            for mac in found.macs:
                if mac not in trace.macs:
                    trace.macs.append(mac)
            if found.macs:
                who = ", ".join(sorted({h.device for h in found.hits} or found.owners))
                sources.append(f"DvR: {who}")

            # ARP is still read and still merged: a node can hold an ARP entry for
            # a host DvR has not distributed yet, and on a non-DvR estate it is the
            # only answer there is.
            by_arp = macs_for_ip(facts_by_device, ip)
            for mac in by_arp.values():
                if mac not in trace.macs:
                    trace.macs.append(mac)
            if by_arp:
                sources.append(f"ARP: {', '.join(sorted(by_arp))}")

            if not trace.macs:
                trace.note = _nothing_resolved(found)
                trace.query = bases[id(trace)]
                continue
            trace.note = ""
            # Name the switches that answered: if two disagree that is itself the
            # finding, and if one is wrong you want to know which to go and clear.
            trace.query = f"{bases[id(trace)]} = {', '.join(trace.macs)} ({'; '.join(sources)})"

        # A MAC is placed by the forwarding tables, and DvR adds what they cannot:
        # the host's address, the Controller that owns it and, from that node,
        # the port. Attached only when DvR knows the MAC: a DvR search that found
        # nothing says nothing about a MAC the forwarding tables already placed.
        for trace, mac in mac_traces:
            found = dvr.search(facts_by_device, mac, unread, by_mac=True)
            if not (found.hits or found.backbone):
                trace.dvr = None
                trace.query = bases[id(trace)]
                continue
            trace.dvr = found
            hosts = sorted(
                {h.address for h in found.hits if not h.is_switch_address}
                | {b.address for b in found.backbone}
            )
            who = ", ".join(sorted({h.device for h in found.hits} or found.owners))
            trace.query = f"{bases[id(trace)]} = {', '.join(hosts) or '?'} (DvR: {who})"

        follow.place(traces, facts_by_device)

    resolve()

    # The owner DvR names may be a switch already read whose host tables were
    # skipped because another node answered for the domain. Its own host table
    # is the one that names the port, so read it, from that switch only.
    owners: list[str] = []
    for trace in traces:
        if trace.dvr is None or trace.dvr_location is not None:
            continue
        for owner in trace.dvr.owners:
            match, _ = follow.find_node(owner, list(known.values()))
            if (
                match is not None
                and match.name in facts_by_device
                and match.name not in failed_later
                and not dvr.carries_dvr(facts_by_device[match.name])
                and match.name not in owners
            ):
                owners.append(match.name)
    if owners:
        read_host_tables(owners)
        resolve()

    followed: list[DeviceCapture] = []
    budget = args.follow_limit - len(extra)
    if following and budget > 0 and any(not t.located and t.macs for t in traces):
        # A followed switch gets the DvR tables too once DvR is in play: the
        # Controller that owns a host names its port only in its own host table.
        in_dvr = any(dvr.is_dvr_node(f) for f in facts_by_device.values())
        then = [*ASKS] + ([DVR_MEMBERS_ASK, *host_tables] if in_dvr else [])
        followed = follow.chase(
            traces,
            facts_by_device,
            [*known, *(c.name for c in captures)],
            inventory(),
            lambda more: read(more, then),
            refresh=resolve,
            max_hops=args.max_hops,
            limit=budget,
            exclude=args.exclude,
        )

    unreachable = [c for c in [*captures, *extra] if not c.reachable]
    more = sum(1 for c in [*extra, *followed] if c.reachable)
    tail = f", {more} more followed" if more or followed or extra else ""
    print(f"tt where · {len(answered)} switch(es) read{tail} · {len(traces)} target(s)\n")
    if seed_note:
        print(f"  note: {seed_note}\n")
    for capture in unreachable:
        print(f"  NOT READ  {capture.name}: {capture.error}")
    for name, error in sorted(failed_later.items()):
        print(f"  NOT READ  {name}: its DvR host tables: {error}")
    if unreachable or failed_later:
        print()

    rows: list[dict[str, object]] = []
    for trace in traces:
        verdict = trace.verdict.upper()
        print(f"{verdict:<16}{trace.query}")
        print(f"                {trace.summary()}")
        # Printed even when the answer looks confident: the host was found, but
        # a node nobody asked may hold a second, staler entry for the same
        # address, and that is worth knowing. Not repeated when there is no
        # answer at all - `_nothing_resolved` has already said it.
        caveat = trace.dvr.caveat() if trace.dvr is not None else None
        if caveat and trace.macs:
            print(f"                note: {caveat}")
        # Printed whether or not the search was partial, and more actionable
        # than the caveat when both apply: "ask more switches" is the wrong
        # advice when the real problem is that the domain is not distributing.
        health = trace.dvr.health_note() if trace.dvr is not None else None
        if health:
            print(f"                note: {health}")
        # Whose port to go and look at, when what was found is a direction. Not
        # printed when a row already named a port: then the answer is a place.
        owner = trace.dvr.owner_note() if trace.dvr is not None else None
        if owner:
            print(f"                note: {owner}")
        for hop in trace.hops:
            print(f"                {hop.line()}")
        shown = (
            sorted(trace.sightings, key=_row_sort)
            if args.all
            else [s for s in trace.sightings if s is trace.best]
        )
        for sighting in shown:
            rows.append(sighting.as_row())
        if args.all and trace.sightings:
            others = len(trace.sightings) - 1
            if others > 0:
                print(f"                {others} further sighting(s) below")
        print()

    if rows and (args.all or args.json or args.csv):
        print(table.text(rows))
        print()
    if args.csv:
        args.csv.write_text(table.as_csv(rows), encoding="utf-8")
        print(f"CSV: {args.csv}")
    if args.json:
        print(table.as_json(rows))

    if log is not None:
        log.write(
            "report.txt", "\n".join(f"{t.verdict}: {t.query} - {t.summary()}" for t in traces)
        )
        log.finish()
        print(f"run directory: {log.dir}")

    if failed_later or any(not c.reachable for c in [*captures, *extra, *followed]):
        return 2
    # A DvR search that did not cover the estate cannot report absence, so it
    # exits INCOMPLETE and not FAIL - a SKIP must never roll up into a verdict.
    if any(t.verdict == "incomplete" for t in traces):
        return 2
    located = sum(1 for t in traces if t.located)
    if located == len(traces):
        return 0
    return 1 if located else 2
