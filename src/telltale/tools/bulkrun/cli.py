"""`tt run` - send one or more read-only show commands to many switches."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fabric_weft import supported_commands
from fabric_weft.session import NotReadOnly, read_only_command

from telltale.core import table
from telltale.core.cliargs import (
    add_output,
    add_run_mode,
    add_selection,
    resolve_factory,
    resolve_nodes,
)
from telltale.core.collect import Ask, collect
from telltale.core.facts import facts_for, to_jsonable
from telltale.core.runlog import RunLog

DESCRIPTION = """\
Send the same read-only show command to a set of switches and show what came
back. With --parse, the output is turned into typed records and tabled, so you
can sort and filter it instead of reading thirty screens of text.

Only read-only commands are accepted, and that is enforced by the session
library before anything is sent - not by a word list here.
"""

EPILOG = """\
examples:
  tt run --site dc1 -c 'show mlt'                     raw output per switch
  tt run --site dc1 -c 'show mlt' --parse             one table, all switches
  tt run -d 'dc1-*' -c 'show interfaces gigabitEthernet state' --parse \\
      --field port,admin_up,oper_up --row-where oper_up=false
  tt run --site dc1 -c 'show isis adjacencies' --parse --csv adj.csv
  tt run --site dc1 -c 'show mlt' --dry-run           what would be sent, nothing connected
  tt run --parsable                                   list the commands --parse understands

exit codes: 0 every switch answered · 1 some did not · 2 none did
"""


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "run",
        help="send a read-only show command to many switches, optionally parsed into a table",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-c",
        "--command",
        action="append",
        default=[],
        metavar="CMD",
        help="the show command, repeatable. Words may be abbreviated as on the switch.",
    )
    parser.add_argument(
        "--parsable",
        action="store_true",
        help="list every command --parse can turn into records, and exit",
    )
    add_selection(parser)
    add_run_mode(parser)
    add_output(parser)

    shape = parser.add_argument_group("output shape")
    shape.add_argument(
        "--parse",
        action="store_true",
        help="parse the output into typed records and print one table for all switches",
    )
    shape.add_argument(
        "--field",
        default="",
        metavar="A,B",
        help="with --parse: only these record fields, in this order",
    )
    shape.add_argument(
        "--row-where",
        dest="row_where",
        action="append",
        default=[],
        metavar="FIELD=VALUE",
        help="with --parse: keep only rows where FIELD equals VALUE (repeatable, "
        "case-insensitive; use true/false for yes-no fields)",
    )
    shape.add_argument("--csv", type=Path, metavar="FILE", help="also write the table as CSV")
    shape.add_argument("--json", dest="as_json", action="store_true", help="print JSON instead")
    parser.set_defaults(handler=run)


def _matches(row: dict[str, object], conditions: list[tuple[str, str]]) -> bool:
    for field, wanted in conditions:
        value = row.get(field)
        if isinstance(value, bool):
            got = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            got = ",".join(str(v) for v in value)
        else:
            got = "" if value is None else str(value)
        if got.lower() != wanted.lower():
            return False
    return True


def run(args: argparse.Namespace) -> int:
    if args.parsable:
        print("--parse understands these commands:\n")
        for command in supported_commands():
            print(f"  {command}")
        print("\nAny other read-only command still works; it is printed as the switch returned it.")
        return 0

    if not args.command:
        sys.exit("give at least one command with -c, or --parsable to see what --parse covers")

    # Fail on an unsendable command before touching a device, and name which
    # rule it broke - the guard would refuse it anyway, but after connecting.
    for command in args.command:
        try:
            read_only_command(command, what="-c")
        except NotReadOnly as exc:
            sys.exit(f"refused: {exc}")

    conditions: list[tuple[str, str]] = []
    for raw in args.row_where:
        if "=" not in raw:
            sys.exit(f"--row-where needs FIELD=VALUE, got {raw!r}")
        field, _, value = raw.partition("=")
        conditions.append((field.strip(), value.strip()))

    nodes = resolve_nodes(args)
    factory = resolve_factory(args)
    asks = [Ask(c, "run") for c in args.command]

    log = None if args.no_log else RunLog(args.runs_dir, "run", args.command[0])
    raw_dir = None
    if log is not None:
        log.ensure()
        raw_dir = log.raw_dir
        log.log(f"run · {len(nodes)} device(s) · mode {factory.mode}")

    if factory.mode == "dry-run":
        for node in nodes:
            runner = factory.for_node(node)
            for ask in asks:
                runner.run(ask.command)
            print(f"{node.name} ({node.platform.value}) would be sent:")
            for command in runner.commands:  # type: ignore[attr-defined]
                print(f"    {command}")
        return 0

    captures = collect(nodes, asks, factory, workers=args.workers, raw_dir=raw_dir)
    if log is not None:
        for capture in captures:
            log.log_capture(capture)
            if factory.mode == "live":
                log.write_raw(capture, verbatim=args.raw_verbatim)

    unreachable = [c for c in captures if not c.reachable]
    answered = [c for c in captures if c.reachable]

    if args.parse:
        rows: list[dict[str, object]] = []
        problems: list[str] = []
        for capture in answered:
            facts = facts_for(capture)
            for command in args.command:
                records = facts.records(command)
                if not records:
                    why = facts.gaps.get(command)
                    if why:
                        problems.append(f"{capture.name}: {command}: {why}")
                    continue
                for record in records:
                    row: dict[str, object] = {"device": capture.name}
                    if len(args.command) > 1:
                        row["command"] = command
                    row.update(to_jsonable(record))
                    rows.append(row)
            problems += [f"{capture.name}: {w}" for w in facts.parse_warnings]

        if conditions:
            rows = [r for r in rows if _matches(r, conditions)]
        columns = None
        if args.field:
            wanted = [f.strip() for f in args.field.split(",") if f.strip()]
            known = set().union(*(r.keys() for r in rows)) if rows else set()
            unknown = [f for f in wanted if f not in known and rows]
            if unknown:
                sys.exit(
                    f"no such field(s): {', '.join(unknown)}. Available: "
                    + ", ".join(sorted(known))
                )
            columns = ["device", *([*wanted])] if "device" not in wanted else wanted

        if args.as_json:
            print(table.as_json(rows), end="")
        else:
            print(table.text(rows, columns, empty="no records matched"), end="")
        if args.csv:
            args.csv.parent.mkdir(parents=True, exist_ok=True)
            args.csv.write_text(table.as_csv(rows, columns), encoding="utf-8")
            print(f"\nwrote {args.csv}")
        if problems:
            print(f"\n{len(problems)} switch/command pair(s) produced no records:", file=sys.stderr)
            for problem in problems:
                print(f"    {problem}", file=sys.stderr)
    else:
        for capture in answered:
            for command in args.command:
                outcome = capture.outcomes.get(command)
                print(f"===== {capture.name} · {command} =====")
                if outcome is None:
                    print("    (not asked)")
                elif outcome.ok:
                    print(outcome.text.rstrip())
                else:
                    print(f"    {outcome.status}: {outcome.error}")
                print()

    if unreachable:
        print(f"\n{len(unreachable)} switch(es) were not read:", file=sys.stderr)
        for capture in unreachable:
            print(f"    {capture.name}: {capture.error}", file=sys.stderr)

    if log is not None:
        log.finish()
        print(f"run directory: {log.dir}")

    if not answered:
        return 2
    return 1 if unreachable else 0
