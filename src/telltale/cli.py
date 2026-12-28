"""`tt` - the one entry point. A tool per subcommand, one shared core.

Each tool registers its own subparser and owns its own `run(args)`. Nothing
here knows what a check or a DNS record is; it resolves the subcommand and
hands over.
"""

from __future__ import annotations

import argparse
import sys

from telltale import __version__

EPILOG = """\
examples:
  tt health --site dc1                         what is already broken, before a change
  tt snap -d 'dc1-s1-*' --label pre            read the switches and keep the evidence
  tt expect --from runs/<run>/snapshot.json    draft an expectation from that snapshot
  tt verify -d 'dc1-s1-*' --expect expected.yaml   did the change do what the ticket said
  tt dns -f hosts.txt                          resolve a list of names
  tt dns --reverse 10.7.35.0/24                what is registered in that subnet
  tt run --site dc1 -c 'show mlt'              one show command across many switches

Every tool is read-only: no subcommand ever changes a device.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tt",
        description="Helper tools for an Extreme Fabric Engine estate. Read-only, always.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"telltale {__version__}")
    subparsers = parser.add_subparsers(dest="tool", metavar="TOOL")

    from telltale.tools.bulkrun import cli as bulkrun_cli
    from telltale.tools.dns import cli as dns_cli
    from telltale.tools.locate import cli as locate_cli
    from telltale.tools.snapdiff import cli as snapdiff_cli
    from telltale.tools.statecheck import cli as statecheck_cli

    for module in (statecheck_cli, snapdiff_cli, locate_cli, dns_cli, bulkrun_cli):
        module.register(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "tool", None):
        parser.print_help()
        return 0
    handler = getattr(args, "handler", None)
    if handler is None:  # a subcommand group with no action of its own
        parser.parse_args([args.tool, "--help"])
        return 0
    try:
        return int(handler(args))
    except KeyboardInterrupt:
        print("\ninterrupted; nothing was changed on any device", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
