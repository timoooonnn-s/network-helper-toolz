"""`tt dns` - resolve a list of names or addresses from wherever it lives."""

from __future__ import annotations

import argparse
import ipaddress
import sys
from pathlib import Path

from telltale.core import table
from telltale.core.inventory import InventoryError, load_inventory, select
from telltale.tools.dns.resolve import (
    DEFAULT_WORKERS,
    Direction,
    Query,
    Summary,
    expand_network,
    looks_like_address,
    looks_like_network,
    resolve_all,
)

DESCRIPTION = """\
Resolve many names or addresses at once, taking the list from wherever it
already is: arguments, a file, a pipe, a CIDR, or the inventory.

Each item is read for what it is - a name is resolved forward, an address
backward, a CIDR expanded into a reverse sweep - so a mixed list needs no
sorting first. Force it with --forward or --reverse.
"""

EPILOG = """\
examples:
  tt dns host-a host-b                         two names
  tt dns -f hosts.txt                          one per line, # comments allowed
  cut -d, -f2 export.csv | tt dns -f -         from a pipe
  tt dns --reverse 10.7.35.0/24                what is registered in that subnet
  tt dns 10.7.35.0/24 host-a                   a sweep and a name in one run
  tt dns --from-inventory --site dc1           every device the inventory knows at dc1
  tt dns -f hosts.txt --csv out.csv            table on screen, CSV on disk

exit codes: 0 everything resolved · 1 some did not · 2 nothing did
"""


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "dns",
        help="resolve many names or addresses, from a file, a pipe, a CIDR or the inventory",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "items",
        nargs="*",
        metavar="NAME|IP|CIDR",
        help="what to look up; a name, an address, or a CIDR to sweep",
    )
    source = parser.add_argument_group("where the list comes from")
    source.add_argument(
        "-f",
        "--file",
        action="append",
        default=[],
        metavar="FILE",
        help="read one item per line; '-' reads stdin. Repeatable. Blank lines and "
        "'#' comments are skipped, and anything after the first whitespace or comma "
        "on a line is ignored, so a CSV column or a hosts-file line works as it is.",
    )
    source.add_argument(
        "--from-inventory",
        action="store_true",
        help="look up the devices in the inventory (use the selection flags to narrow it)",
    )
    source.add_argument("-i", "--inventory", default="inventory.yaml", help=argparse.SUPPRESS)
    source.add_argument("-d", "--device", action="append", default=[], help="device name or glob")
    source.add_argument("--site", action="append", default=[], help="site, repeatable")
    source.add_argument("--role", action="append", default=[], help="role, repeatable")
    source.add_argument("--group", action="append", default=[], help="inventory group, repeatable")
    source.add_argument("--platform", action="append", default=[], help=argparse.SUPPRESS)

    how = parser.add_argument_group("how to resolve")
    direction = how.add_mutually_exclusive_group()
    direction.add_argument(
        "--forward", action="store_true", help="treat every item as a name to resolve"
    )
    direction.add_argument(
        "--reverse", action="store_true", help="treat every item as an address to reverse-resolve"
    )
    how.add_argument(
        "--limit",
        type=int,
        default=1024,
        metavar="N",
        help="most addresses one CIDR may expand to (default: 1024; a /16 is 65534)",
    )
    how.add_argument(
        "-w",
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help=f"lookups in parallel (default: {DEFAULT_WORKERS})",
    )
    how.add_argument(
        "-t", "--timeout", type=float, default=5.0, help="seconds per lookup (default: 5)"
    )

    out = parser.add_argument_group("output")
    out.add_argument("--csv", type=Path, metavar="FILE", help="also write the rows as CSV")
    out.add_argument("--json", dest="as_json", action="store_true", help="print JSON instead")
    out.add_argument("--failed-only", action="store_true", help="show only what did not resolve")
    out.add_argument("-q", "--quiet", action="store_true", help="table only, no summary")
    parser.set_defaults(handler=run)


def _read_items(paths: list[str]) -> list[tuple[str, str]]:
    """(item, where it came from) for every usable line of every file."""
    out: list[tuple[str, str]] = []
    for path in paths:
        if path == "-":
            text, label = sys.stdin.read(), "stdin"
        else:
            p = Path(path)
            if not p.is_file():
                sys.exit(f"no such file: {p}")
            text, label = p.read_text(encoding="utf-8", errors="replace"), str(p)
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            # First field only: a pasted CSV row, a hosts-file line and a plain
            # list all work without being cleaned up first.
            item = line.replace(",", " ").replace("\t", " ").split()[0]
            if item:
                out.append((item, label))
    return out


def _inventory_items(args: argparse.Namespace) -> list[tuple[str, str]]:
    try:
        nodes = select(
            load_inventory(args.inventory),
            names=args.device,
            sites=args.site,
            roles=args.role,
            groups=args.group,
            platforms=args.platform,
        )
    except InventoryError as exc:
        sys.exit(f"inventory: {exc}")
    return [(n.name, f"inventory:{args.inventory}") for n in nodes]


def build_queries(args: argparse.Namespace) -> list[Query]:
    """Every item, expanded and classified. Order is the order given."""
    items = [(i, "argument") for i in args.items]
    items += _read_items(args.file)
    if args.from_inventory or (not items and (args.device or args.site or args.role or args.group)):
        items += _inventory_items(args)
    if not items:
        sys.exit(
            "nothing to look up. Give names or addresses, -f FILE, -f - for stdin, "
            "or --from-inventory."
        )

    forced = Direction.FORWARD if args.forward else (Direction.REVERSE if args.reverse else None)
    queries: list[Query] = []
    seen: set[tuple[str, Direction]] = set()
    for item, source in items:
        if looks_like_network(item):
            # A CIDR is a sweep whichever direction was asked for: the useful
            # question about a subnet is which addresses answer, and a name
            # lookup of a prefix is meaningless.
            try:
                addresses = expand_network(item, limit=args.limit)
            except ValueError as exc:
                sys.exit(str(exc))
            for address in addresses:
                key = (address, Direction.REVERSE)
                if key not in seen:
                    seen.add(key)
                    queries.append(Query(address, Direction.REVERSE, f"{source} ({item})"))
            continue
        direction = forced or (Direction.REVERSE if looks_like_address(item) else Direction.FORWARD)
        key = (item, direction)
        if key not in seen:
            seen.add(key)
            queries.append(Query(item, direction, source))
    return queries


def _sort_key(row: dict[str, object]) -> tuple[int, object]:
    """Addresses numerically, names alphabetically - so a /24 sweep reads in order."""
    value = str(row.get("query", ""))
    try:
        return (0, int(ipaddress.ip_address(value)))
    except ValueError:
        return (1, value)


def run(args: argparse.Namespace) -> int:
    queries = build_queries(args)
    answers = resolve_all(queries, workers=args.workers, timeout=args.timeout)
    summary = Summary.of(answers)

    rows = [a.as_row() for a in answers]
    if args.failed_only:
        rows = [r for r in rows if r["status"] != "ok"]
    # One direction in the run means the column says nothing; several means it
    # is the first thing a reader needs.
    directions = {a.direction for a in answers}
    columns = ["query", "result", "status"]
    if len(directions) > 1:
        columns.insert(1, "direction")
    if summary.multi:
        columns.append("count")
    if summary.failed:
        columns.append("detail")
    if len({r["source"] for r in rows}) > 1:
        columns.append("source")

    rows.sort(key=_sort_key)
    if args.as_json:
        print(table.as_json(rows), end="")
    else:
        print(table.text(rows, columns, empty="nothing resolved"), end="")

    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        args.csv.write_text(table.as_csv(rows, columns), encoding="utf-8")
        print(f"\nwrote {args.csv}")

    if not args.quiet and not args.as_json:
        parts = [f"{summary.total} looked up", f"{summary.ok} resolved"]
        if summary.failed:
            parts.append(f"{summary.failed} not found")
        if summary.multi:
            parts.append(f"{summary.multi} with more than one address")
        print(f"\n{' · '.join(parts)}")
        for reason, count in sorted(summary.by_error.items(), key=lambda kv: -kv[1]):
            print(f"    {count:>4}  {reason}")
    return summary.exit_code
