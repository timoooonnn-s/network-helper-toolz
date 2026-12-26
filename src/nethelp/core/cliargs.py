"""Argument groups every tool shares, so selection means the same thing twice.

Device selection, run mode and output location are identical across tools on
purpose: `--site dc1 --offline captures/` picks the same switches whichever
subcommand reads them, and an operator learns it once.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nethelp.core.inventory import InventoryError, Node, load_inventory, select
from nethelp.core.runners import RunnerFactory, make_factory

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
        help="device name or glob, repeatable (e.g. -d 'dc1-*')",
    )
    group.add_argument("--site", action="append", default=[], help="site, repeatable")
    group.add_argument("--role", action="append", default=[], help="role, repeatable")
    group.add_argument("--group", action="append", default=[], help="inventory group, repeatable")
    group.add_argument(
        "--platform", action="append", default=[], help="voss / ers / junos, repeatable"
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
    group.add_argument("-u", "--username", help="login name (else $NH_USERNAME, else asked)")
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


def resolve_nodes(args: argparse.Namespace) -> list[Node]:
    """The selected nodes, or exit with a message a human can act on."""
    try:
        nodes = load_inventory(args.inventory)
        return select(
            nodes,
            names=args.device,
            sites=args.site,
            roles=args.role,
            groups=args.group,
            platforms=args.platform,
        )
    except InventoryError as exc:
        sys.exit(f"inventory: {exc}")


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
