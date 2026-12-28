"""`tt snap`, `tt expect`, `tt verify`, `tt health`."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from telltale.core import report as render
from telltale.core.cliargs import (
    add_output,
    add_run_mode,
    add_selection,
    resolve_factory,
    resolve_nodes,
    selection_flags,
)
from telltale.core.collect import DeviceCapture, collect
from telltale.core.facts import Facts, facts_for
from telltale.core.model import DeviceResult, RunResult
from telltale.core.runlog import RunLog
from telltale.tools.statecheck.commands import (
    DEFAULT_GROUPS,
    GROUPS,
    HEAVY,
    SUPPORTED,
    UnknownGroup,
    asks_for,
)
from telltale.tools.statecheck.expectation import Expectation, ExpectationError
from telltale.tools.statecheck.health import health_device, health_fabric
from telltale.tools.statecheck.preflight import (
    MIN_FREE_MIB,
    preflight_device,
    preflight_fabric,
)
from telltale.tools.statecheck.seed import PORT_POLICIES, seed_expectation
from telltale.tools.statecheck.snapshot import Snapshot, build_snapshot
from telltale.tools.statecheck.verify import unparsed_findings, verify_device

RAW_SKIP = ("show running-config",)


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    health = subparsers.add_parser(
        "health",
        help="what is already broken on these switches (no expectation needed)",
        description=(
            "Read a set of switches and apply the rules that hold for a healthy Fabric "
            "Engine node whatever the ticket says. Run this before a big change or a "
            "software upgrade, so the change does not get blamed for what was already wrong."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_read_args(health)
    health.set_defaults(handler=run_health)

    preflight = subparsers.add_parser(
        "preflight",
        help="is it safe to reboot these switches right now (upgrade preflight)",
        description=(
            "Whether a particular switch can be taken down, which is not the same question "
            "as whether the fabric is healthy - and the difference is where upgrade nights "
            "go wrong. A fabric in perfect health will still lose a service when you reboot "
            "the only node carrying it. Every rule here is about redundancy: if this switch "
            "stopped forwarding in the next minute, what has no second path? Nothing it "
            "reports is a reason not to proceed; it is the list of what you accept when you "
            "do, which is what a change board asks for."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_read_args(preflight)
    preflight.add_argument(
        "--to",
        dest="target_release",
        metavar="RELEASE",
        help="the release you intend to boot, e.g. 9.4.2.0 - checked to be on the switch",
    )
    preflight.add_argument(
        "--min-free-mb",
        dest="min_free_mib",
        type=float,
        default=MIN_FREE_MIB,
        metavar="MiB",
        help=(
            f"free flash to insist on (default {MIN_FREE_MIB:,.0f}). The default is a floor "
            "chosen to clear an image with room to spare, not a vendor figure - the finding "
            "always prints the real free space beside it"
        ),
    )
    preflight.set_defaults(handler=run_preflight)

    snap = subparsers.add_parser(
        "snap",
        help="read the switches and write a snapshot (the pre-change evidence)",
        description=(
            "Capture state and keep it. Fabric Engine has no configuration rollback, so "
            "this capture IS the rollback reference - and it is what `tt expect` seeds an "
            "expectation from."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_read_args(snap)
    snap.add_argument("--label", default="snapshot", help="what this snapshot is, e.g. 'pre'")
    snap.add_argument("--change", help="change ticket id, recorded in the snapshot")
    snap.add_argument("--out", type=Path, help="write the snapshot here as well")
    snap.set_defaults(handler=run_snap)

    expect = subparsers.add_parser(
        "expect",
        help="draft an expectation file from a snapshot, for you to edit",
        description=(
            "Turn a snapshot into a commented YAML expectation that says what is already "
            "true. Edit the handful of lines the ticket changes; the diff against this "
            "draft is a precise statement of intent a reviewer can read."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    expect.add_argument("--from", dest="snapshot", required=True, type=Path, help="snapshot JSON")
    expect.add_argument("-o", "--out", type=Path, help="write here (default: stdout)")
    expect.add_argument(
        "--ports",
        choices=PORT_POLICIES,
        default="up",
        help="which ports to seed: up (admin-up only, default), all, or none",
    )
    expect.add_argument("--change", help="change ticket id to record in the file")
    expect.add_argument("-d", "--device", action="append", default=[], help="only these devices")
    expect.set_defaults(handler=run_expect)

    verify = subparsers.add_parser(
        "verify",
        help="read the switches and check them against an expectation file",
        description=(
            "The read step of generate / read / apply. Reports pass, fail or incomplete "
            "per assertion, with the command each finding came from."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_read_args(verify)
    verify.add_argument("--expect", required=True, type=Path, help="the expectation YAML")
    verify.set_defaults(handler=run_verify)


def _add_read_args(parser: argparse.ArgumentParser) -> None:
    add_selection(parser)
    add_run_mode(parser)
    add_output(parser)
    # On every reading command, not just `verify`: each of them can skip a check
    # it could not run, and each of them prints the same "accept them
    # deliberately with --allow-skips" advice when it does. Registering it on
    # one of the three made that advice an error on the other two.
    parser.add_argument(
        "--allow-skips",
        action="store_true",
        help="accept checks that could not run; the report still names every one",
    )
    group = parser.add_argument_group("what to read")
    group.add_argument(
        "--groups",
        default=",".join(DEFAULT_GROUPS),
        help=f"check groups, comma-separated (default: all of {', '.join(GROUPS)})",
    )
    group.add_argument(
        "--with",
        dest="extras",
        default="",
        help=(
            "extra, expensive reads, comma-separated: "
            f"{', '.join(HEAVY)}. The MAC table alone is 1.6 MB on a busy leaf."
        ),
    )


# --------------------------------------------------------------------------


def _read(
    args: argparse.Namespace, tool: str, label: str
) -> tuple[list[DeviceCapture], dict[str, Facts], RunLog | None]:
    """Select, read and parse. Shared by health, snap and verify."""
    nodes = resolve_nodes(args)
    unsupported = [n for n in nodes if n.platform not in SUPPORTED]
    if unsupported:
        # ERS/BOSS is read through differently named parsers that are
        # deliberately outside the command map, so it needs its own command
        # table and its own checks - not a silent half-run under the Fabric
        # Engine ones.
        names = ", ".join(f"{n.name} ({n.platform.value})" for n in unsupported)
        print(
            f"skipping {len(unsupported)} device(s) this tool cannot check yet: {names}",
            file=sys.stderr,
        )
        nodes = [n for n in nodes if n.platform in SUPPORTED]
    if not nodes:
        sys.exit("no supported devices selected")

    try:
        asks = asks_for(
            [g.strip() for g in args.groups.split(",") if g.strip()],
            [e.strip() for e in args.extras.split(",") if e.strip()],
        )
    except UnknownGroup as exc:
        sys.exit(str(exc))

    factory = resolve_factory(args, raw_skip=RAW_SKIP)
    log = None if args.no_log else RunLog(args.runs_dir, tool, label)
    raw_dir = None
    if log is not None:
        log.ensure()
        raw_dir = log.raw_dir
        log.log(f"{tool} · {len(nodes)} device(s) · mode {factory.mode}")
        log.log("commands: " + ", ".join(a.command for a in asks))

    if factory.mode == "dry-run":
        for node in nodes:
            runner = factory.for_node(node)
            for ask in asks:
                runner.run(ask.command)
            print(f"{node.name} ({node.platform.value}) would be sent:")
            for command in runner.commands:  # type: ignore[attr-defined]
                print(f"    {command}")
        sys.exit(0)

    captures = collect(nodes, asks, factory, workers=args.workers, raw_dir=raw_dir)
    facts = {c.name: facts_for(c) for c in captures}
    if log is not None:
        for capture in captures:
            log.log_capture(capture)
            if factory.mode == "live":
                log.write_raw(capture, skip=RAW_SKIP, verbatim=args.raw_verbatim)
    return captures, facts, log


def _finish(
    result: RunResult,
    log: RunLog | None,
    args: argparse.Namespace,
    context: dict[str, str],
) -> int:
    text = render.terminal(result, verbose=args.verbose)
    print(text, end="")
    if log is not None:
        log.write("report.txt", text)
        log.write("report.md", render.markdown(result, context=context))
        log.write("result.json", render.as_json(result, context=context))
        log.finish()
        print(f"\nrun directory: {log.dir}")
    return result.exit_code


def _harvest_parse_warnings(result: RunResult, facts: dict[str, Facts]) -> None:
    """Copy each device's parse warnings onto its result, after every check has run.

    `Facts.records()` parses on first access and records a warning there, so
    this has to happen *last*. Harvesting it right after the per-device checks
    missed every command only a cross-device rule reads - `show isis spbm
    nick-name` is read by `health_fabric` alone, so a short parse of the
    nickname table was collected into a list nobody looked at again.

    A short parse matters more than it sounds: the records that did parse are
    still true, but a table missing three rows and a switch missing three rows
    look identical to every check downstream.
    """
    for device in result.devices:
        device_facts = facts.get(device.device)
        if device_facts is not None:
            device.warnings += device_facts.parse_warnings


def run_health(args: argparse.Namespace) -> int:
    captures, facts, log = _read(args, "health", "")
    result = RunResult(
        tool="tt health",
        label="pre-change health",
        started_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
    )
    result.allow_skips = args.allow_skips
    for capture in captures:
        device = DeviceResult(
            capture.name, capture.reachable, capture.error, list(capture.warnings)
        )
        if capture.reachable:
            device.findings = health_device(facts[capture.name])
        result.devices.append(device)

    for finding in health_fabric(facts):
        if finding.device == "run":
            result.run_findings.append(finding)
        else:
            # A cross-device rule can still land on one switch, e.g. LLDP and
            # IS-IS disagreeing about the same port.
            for device in result.devices:
                if device.device == finding.device:
                    device.findings.append(finding)
    _harvest_parse_warnings(result, facts)
    return _finish(args=args, result=result, log=log, context={"Mode": "health sweep"})


def run_preflight(args: argparse.Namespace) -> int:
    captures, facts, log = _read(args, "preflight", args.target_release or "")
    result = RunResult(
        tool="tt preflight",
        label=f"safe to reboot{f' onto {args.target_release}' if args.target_release else ''}",
        started_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
    )
    result.allow_skips = args.allow_skips
    for capture in captures:
        device = DeviceResult(
            capture.name, capture.reachable, capture.error, list(capture.warnings)
        )
        if capture.reachable:
            device.findings = preflight_device(
                facts[capture.name],
                target_release=args.target_release,
                min_free_mib=args.min_free_mib,
            )
        result.devices.append(device)

    for finding in preflight_fabric(facts):
        for device in result.devices:
            if device.device == finding.device:
                device.findings.append(finding)

    _harvest_parse_warnings(result, facts)
    return _finish(
        args=args,
        result=result,
        log=log,
        context={
            "Mode": "reboot preflight",
            **({"Target release": args.target_release} if args.target_release else {}),
        },
    )


def run_snap(args: argparse.Namespace) -> int:
    captures, facts, log = _read(args, "snap", args.label)
    snapshot = build_snapshot(
        captures,
        label=args.label,
        change=args.change,
        mode="offline" if args.offline else "live",
        facts_by_device=facts,
    )
    text = snapshot_summary(snapshot)
    print(text, end="")
    written = []
    if log is not None:
        written.append(log.write("snapshot.json", snapshot_json(snapshot)))
        log.finish()
    if args.out:
        written.append(snapshot.write(args.out))
    for path in written:
        print(f"snapshot: {path}")
    if log is not None:
        print(f"run directory: {log.dir}")
        # Both paths from here, simplest first. The comparison is two commands
        # and needs nothing written; the expectation is four and is for saying
        # what the change was *supposed* to do. Printing only the second made
        # the cheap one invisible.
        label = args.label or "this snapshot"
        # Reproduce the whole selection, not just -d and --site: a suggested
        # command that drops half the filter reads as correct and selects
        # something else. Carry -o too, or `tt diff pre` looks in the default
        # runs/ and cannot find a snapshot written somewhere else.
        selection = selection_flags(args) or "--site <site>"
        if str(args.runs_dir) != "runs":
            selection += f" -o {args.runs_dir}"
        print("\nafter the change, either:")
        print(f"  tt diff {label} --now {selection}".rstrip())
        print("      what changed, no expectation file needed")
        where = written[0] if written else "snapshot.json"
        print(f"  tt expect --from {where} -o expected.yaml")
        print("      then edit it and `tt verify`, to assert what the ticket promised")
    return 0 if any(d.reachable for d in snapshot.devices.values()) else 2


def snapshot_json(snapshot: Snapshot) -> str:
    import json

    return json.dumps(snapshot.as_dict(), indent=2) + "\n"


def snapshot_summary(snapshot: Snapshot) -> str:
    lines = [
        f"tt snap · {snapshot.label} · {snapshot.taken_at} ({snapshot.mode})",
        "",
    ]
    for name, device in snapshot.devices.items():
        if not device.reachable:
            lines.append(f"  NOT READ  {name}: {device.error}")
            continue
        ok = sum(1 for s in device.commands.values() if s == "ok")
        lines.append(
            f"  ok        {name}: {ok}/{len(device.commands)} command(s), "
            f"{len(device.facts)} fact group(s)"
            + (f", {len(device.gaps)} gap(s)" if device.gaps else "")
        )
        for warning in device.warnings:
            lines.append(f"              note: {warning}")
    lines.append("")
    return "\n".join(lines)


def run_expect(args: argparse.Namespace) -> int:
    try:
        snapshot = Snapshot.read(args.snapshot)
    except (FileNotFoundError, ValueError) as exc:
        sys.exit(str(exc))
    try:
        text = seed_expectation(
            snapshot,
            source=str(args.snapshot),
            change=args.change,
            ports=args.ports,
            devices=args.device or None,
        )
    except ValueError as exc:
        sys.exit(str(exc))

    # Prove the draft parses before handing it over: a seed that its own loader
    # rejects would be discovered by the operator at 23:30.
    try:
        import yaml

        Expectation.parse(yaml.safe_load(text), source=str(args.out or "the draft"))
    except ExpectationError as exc:
        sys.exit(f"the generated draft does not validate, which is a bug: {exc}")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
        print("\nEdit it: every line says what was already true. Change the ones the ticket")
        print("changes, delete what it does not care about, then:")
        print(f"  tt verify --expect {args.out}")
    else:
        print(text, end="")
    return 0


def run_verify(args: argparse.Namespace) -> int:
    try:
        expectation = Expectation.read(args.expect)
    except ExpectationError as exc:
        sys.exit(str(exc))

    captures, facts, log = _read(args, "verify", expectation.change or "")
    result = RunResult(
        tool="tt verify",
        label=expectation.label or "read-back",
        started_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
    )
    result.allow_skips = args.allow_skips

    read_names = {c.name for c in captures}
    for name, device_expect in expectation.devices.items():
        capture = next((c for c in captures if c.name == name), None)
        if capture is None:
            result.devices.append(
                DeviceResult(
                    name,
                    reachable=False,
                    error=(
                        "in the expectation but not in this run's selection - "
                        "widen the selection or remove it from the file"
                    ),
                )
            )
            continue
        device = DeviceResult(name, capture.reachable, capture.error, list(capture.warnings))
        if capture.reachable:
            device.findings = verify_device(device_expect, facts[name])
            device.findings += unparsed_findings(name, facts[name])
        result.devices.append(device)

    extra = sorted(read_names - set(expectation.devices))
    if extra:
        print(
            f"note: {len(extra)} switch(es) were read but the expectation says nothing about "
            f"them: {', '.join(extra)}",
            file=sys.stderr,
        )

    _harvest_parse_warnings(result, facts)
    context = {
        "Change": expectation.change or "-",
        "Expectation": str(args.expect),
        "Seeded from": expectation.seeded_from or "-",
        "Assertions in file": str(expectation.assertion_count),
    }
    return _finish(args=args, result=result, log=log, context=context)
