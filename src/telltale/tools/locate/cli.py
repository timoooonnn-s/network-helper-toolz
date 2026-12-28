"""`tt where` - which switch and which port is this MAC, IP or name on."""

from __future__ import annotations

import argparse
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
from telltale.core.collect import Ask, collect
from telltale.core.facts import facts_for
from telltale.core.runlog import RunLog
from telltale.tools.dns.resolve import forward
from telltale.tools.locate import dvr
from telltale.tools.locate.trace import (
    MacFormat,
    Sighting,
    Trace,
    looks_like_mac,
    macs_for_ip,
    normalise_mac,
    sightings_for,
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

A hostname is resolved on this machine. An IP is resolved on the switches: DvR
host-entries first, then ARP. In a DvR estate only the Controllers route, so an
edge switch has no ARP table and ARP alone would answer nothing anywhere.

A DvR node answers only for the hosts on its OWN ports - asked about any other
host it returns an empty table, which reads exactly like "no such host". So
every DvR node in the selection is asked and the answers are merged, and when
one of them could not be read, or an answer names a node that was not in the
selection, the result is INCOMPLETE and never NOT FOUND.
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
        f"not in ARP, and not in DvR on any of the {len(found.asked)} DvR node(s) in the "
        f"selection - which is the whole of it, so the host has not spoken to its gateway"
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


def _row_sort(sighting: Sighting) -> tuple[int, str, str]:
    from telltale.tools.locate.trace import RANK

    return (RANK.index(sighting.placement), sighting.device, sighting.port or "")


def run_where(args: argparse.Namespace) -> int:
    items = _items(args)
    if not items:
        sys.exit("nothing to look for: give a MAC, an IP or a name, or -f FILE (or -f -)")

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

    asks = list(ASKS) + ([DVR_ASK, DVR_MEMBERS_ASK, DVR_BACKBONE_ASK, ARP_ASK] if ips else [])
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
            for ask in asks:
                runner.run(ask.command)
            print(f"{node.name} would be sent:")
            for command in runner.commands:  # type: ignore[attr-defined]
                print(f"    {command}")
        return 0

    captures = collect(supported, asks, factory, workers=args.workers, raw_dir=raw_dir)
    answered = [c for c in captures if c.reachable]
    if log is not None:
        for capture in captures:
            log.log_capture(capture)
            if factory.mode == "live":
                log.write_raw(capture, verbatim=args.raw_verbatim)

    facts_by_device = {c.name: facts_for(c) for c in answered}

    # An IP is resolved through the switches themselves, because that mapping
    # exists nowhere else at the moment the question is asked. DvR host-entries
    # first, then ARP: in a DvR estate only the Controllers route, so an edge
    # switch has no ARP table and ARP alone would answer nothing anywhere.
    unread = tuple(c.name for c in captures if not c.reachable)
    for ip in dict.fromkeys(ips):
        trace = next((t for t in traces if t.query.endswith(f"({ip})")), None)
        if trace is None:
            trace = Trace(query=ip)
            traces.append(trace)

        found = dvr.search(facts_by_device, ip, unread)
        trace.dvr = found
        sources: list[str] = []
        for mac in found.macs:
            if mac not in trace.macs:
                trace.macs.append(mac)
        if found.macs:
            who = ", ".join(sorted({h.device for h in found.hits}))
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
            continue
        # Name the switches that answered: if two disagree that is itself the
        # finding, and if one is wrong you want to know which to go and clear.
        trace.query = f"{trace.query} = {', '.join(trace.macs)} ({'; '.join(sources)})"

    for query, mac in macs.items():
        # Echo the canonical spelling when the query used another one: the
        # switch prints colons, so that is the form to match against its output.
        label = query if query.lower() == mac else f"{query} = {mac}"
        traces.append(Trace(query=label, macs=[mac]))

    wanted = frozenset(m for t in traces for m in t.macs)
    if wanted:
        for facts in facts_by_device.values():
            for sighting in sightings_for(facts, wanted):
                for trace in traces:
                    if sighting.mac in trace.macs:
                        trace.sightings.append(sighting)

    unreachable = [c for c in captures if not c.reachable]
    print(f"tt where · {len(answered)} switch(es) read · {len(traces)} target(s)\n")
    for capture in unreachable:
        print(f"  NOT READ  {capture.name}: {capture.error}")
    if unreachable:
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

    if any(not c.reachable for c in captures):
        return 2
    # A DvR search that did not cover the estate cannot report absence, so it
    # exits INCOMPLETE and not FAIL - a SKIP must never roll up into a verdict.
    if any(t.verdict == "incomplete" for t in traces):
        return 2
    located = sum(1 for t in traces if t.located)
    if located == len(traces):
        return 0
    return 1 if located else 2
