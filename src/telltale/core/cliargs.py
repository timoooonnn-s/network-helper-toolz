"""Argument groups every tool shares, so selection means the same thing twice.

Device selection, run mode and output location are identical across tools on
purpose: `--site dc1 --offline captures/` picks the same switches whichever
subcommand reads them, and an operator learns it once.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

from telltale.core import table
from telltale.core.inventory import InventoryError, Node, load_inventory, select
from telltale.core.runners import RunnerFactory, make_factory

DEFAULT_INVENTORY = "inventory.yaml"


def add_selection(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("which switches")
    group.add_argument(
        "-i",
        "--inventory",
        default=DEFAULT_INVENTORY,
        help="inventory file, YAML (Nornir hosts.yaml or native) or CSV "
        f"(default: {DEFAULT_INVENTORY})",
    )
    group.add_argument(
        "-d",
        "--device",
        action="append",
        default=[],
        metavar="GLOB",
        help="device name or glob, repeatable (e.g. -d 'dc1-*'). "
        "'-d @hosts.txt' reads a list from a file, one per line",
    )
    group.add_argument("--site", action="append", default=[], help="site, repeatable")
    group.add_argument("--role", action="append", default=[], help="role, repeatable")
    group.add_argument("--group", action="append", default=[], help="inventory group, repeatable")
    group.add_argument(
        "--platform", action="append", default=[], help="voss / ers / junos, repeatable"
    )
    group.add_argument(
        "--where",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="match any inventory column or data key, globs allowed, repeatable "
        "(e.g. --where upgrade_group=wave-2 --where 'rack=A*'). Add a column to the "
        "inventory and it is filterable the same day, with no new flag",
    )
    group.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="drop these by name, applied last and always wins, repeatable "
        "(e.g. --group wave-2 --exclude 'dc1-s1-07')",
    )
    group.add_argument(
        "--list",
        dest="list_hosts",
        action="store_true",
        help="print the switches this selection resolves to and stop, touching nothing",
    )


def add_run_mode(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("how to read them")
    mode = group.add_mutually_exclusive_group()
    mode.add_argument(
        "--offline",
        metavar="DIR",
        type=Path,
        help="replay a saved capture directory instead of connecting to anything",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="connect to nothing and print the exact commands that would be sent",
    )
    group.add_argument("-u", "--username", help="login name (else $TT_USERNAME, else asked)")
    group.add_argument(
        "-w",
        "--workers",
        type=int,
        default=None,
        help="devices read in parallel (default: cautious - these run against production)",
    )
    group.add_argument(
        "--read-timeout",
        type=int,
        default=60,
        help="seconds to wait for one command (default: 60; a full MAC table wants more)",
    )


def add_output(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("output")
    group.add_argument(
        "-o",
        "--runs-dir",
        type=Path,
        default=Path("runs"),
        help="where the run directory goes (default: runs/)",
    )
    group.add_argument("--no-log", action="store_true", help="do not write a run directory")
    group.add_argument(
        "--raw-verbatim",
        action="store_true",
        help="keep the execution-time banner in raw/ (it is stripped by default, "
        "so an ordinary diff of two runs reports only real differences)",
    )
    group.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="show the checks that passed, not only the rest",
    )


def _devices(args: argparse.Namespace) -> list[str]:
    """`-d` values, with any `@file` expanded.

    Pasting forty hostnames onto a command line is how the wrong forty get
    pasted, so a maintenance window's device list can come from the file it
    was reviewed in.
    """
    out: list[str] = []
    for item in args.device:
        if not item.startswith("@"):
            out.append(item)
            continue
        path = Path(item[1:])
        if not path.is_file():
            sys.exit(f"-d {item}: no such file: {path}")
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                out.append(line.replace(",", " ").split()[0])
    return out


def _where(args: argparse.Namespace) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for raw in args.where:
        if "=" not in raw:
            sys.exit(f"--where needs KEY=VALUE, got {raw!r}")
        key, _, value = raw.partition("=")
        if not key.strip():
            sys.exit(f"--where needs a key before the '=', got {raw!r}")
        pairs.append((key.strip(), value.strip()))
    return pairs


def print_selection(nodes: list[Node]) -> None:
    """What `--list` prints: the selection, before anything is touched."""
    rows = [
        {
            "device": n.name,
            "host": n.host,
            "platform": n.platform.value,
            "site": n.site or "",
            "role": n.role or "",
            "release": n.release or "",
            "groups": ", ".join(n.groups),
        }
        for n in nodes
    ]
    print(table.text(rows))
    print(f"\n{len(nodes)} switch(es) selected")


def selection_flags(args: argparse.Namespace) -> str:
    """The selection arguments as typed, for a command this run suggests next.

    A suggested command that quietly drops half the filter is worse than no
    suggestion: it reads as correct and selects something else.
    """
    parts: list[str] = []
    for flag, values in (
        ("-d", args.device),
        ("--site", args.site),
        ("--role", args.role),
        ("--group", args.group),
        ("--platform", args.platform),
        ("--where", args.where),
        ("--exclude", args.exclude),
    ):
        for value in values:
            # shlex.quote, because a glob pasted unquoted is expanded by the
            # shell against the current directory and selects something else.
            parts.append(f"{flag} {shlex.quote(str(value))}")
    if args.inventory != DEFAULT_INVENTORY:
        parts.insert(0, f"-i {shlex.quote(str(args.inventory))}")
    return " ".join(parts)


def resolve_nodes(args: argparse.Namespace) -> list[Node]:
    """The selected nodes, or exit with a message a human can act on.

    `--list` prints them and stops here: checking a filter must never need a
    run that reads devices to find out it was wrong.
    """
    try:
        nodes = load_inventory(args.inventory)
        chosen = select(
            nodes,
            names=_devices(args),
            sites=args.site,
            roles=args.role,
            groups=args.group,
            platforms=args.platform,
            where=_where(args),
            exclude=args.exclude,
        )
    except InventoryError as exc:
        sys.exit(f"inventory: {exc}")
    if getattr(args, "list_hosts", False):
        print_selection(chosen)
        sys.exit(0)
    return chosen


def resolve_factory(args: argparse.Namespace, *, raw_skip: tuple[str, ...] = ()) -> RunnerFactory:
    try:
        return make_factory(
            offline=getattr(args, "offline", None),
            dry_run=getattr(args, "dry_run", False),
            username=getattr(args, "username", None),
            read_timeout=getattr(args, "read_timeout", 60),
            raw_skip=raw_skip or ("show running-config",),
        )
    except Exception as exc:
        sys.exit(f"cannot start a run: {exc}")
