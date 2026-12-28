"""`tt diff` - what changed between two snapshots."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from telltale.core.cliargs import (
    add_output,
    add_run_mode,
    add_selection,
)
from telltale.tools.snapdiff.compare import HEAVY, KEYS, SINGLE, Diff, Kind, compare
from telltale.tools.statecheck.commands import DEFAULT_GROUPS

DESCRIPTION = """\
Compare two snapshots and say what the switches report differently.

`tt verify` asks whether reality matches an intent you declared. This asks the
other question, with nothing declared: what changed between two reads. It is
the drift check - what moved since Monday that nobody ticketed - and the
quickest post-change check, because no expectation file has to be written.

With one snapshot and --now, the switches are read again and compared against
it, which is the usual shape after a change.

A group read on one side and not the other is reported as NOT COMPARABLE and
never as a page of removals: if the first read took the MAC table and the
second did not, every MAC would otherwise look deleted.
"""

EPILOG = """\
examples:
  tt diff pre --now --site dc1          the usual one: read again, compare to 'pre'
  tt diff last --now --site dc1         ... against whatever was snapped last
  tt diff pre post                      two snapshots you already took
  tt diff pre post --only ports,lldp_neighbors       just those groups
  tt diff pre post --with macs                       include the MAC tables
  tt diff runs/2026-12-26T2231Z-snap-pre/snapshot.json ...   a path still works

exit: 0 identical · 1 something changed · 2 the comparison has a gap
"""


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "diff",
        help="what changed between two snapshots",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("before", type=Path, nargs="?", help="the earlier snapshot.json")
    parser.add_argument(
        "after",
        type=Path,
        nargs="?",
        metavar="AFTER",
        help="the later snapshot, same forms as BEFORE; omit it and pass --now to read "
        "the switches again",
    )
    parser.add_argument(
        "--now",
        action="store_true",
        help="read the selected switches now and compare the result against BEFORE",
    )
    parser.add_argument(
        "--only",
        default="",
        metavar="GROUPS",
        help="compare only these fact groups, comma-separated (see --groups-list)",
    )
    parser.add_argument(
        "--with",
        dest="extras",
        default="",
        metavar="EXTRAS",
        help="also include a heavy group left out by default (macs). With --now this "
        "both reads it and compares it: the same intent, so one flag",
    )
    parser.add_argument(
        "--groups",
        default=",".join(DEFAULT_GROUPS),
        help="with --now: which check groups to read (default: all). A group the before "
        "snapshot has and this run does not read is reported as not comparable",
    )
    parser.add_argument("--groups-list", action="store_true", help="print the fact groups and exit")
    parser.add_argument("--json", action="store_true", help="print the diff as JSON")
    add_selection(parser)
    add_run_mode(parser)
    add_output(parser)
    parser.set_defaults(handler=run_diff)


#: `2026-12-26T2231Z-snap-pre` -> tool `snap`, label `pre`. The timestamp has
#: hyphens, so splitting on them counts the date as part of the name.
RUN_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{4}Z-(?P<tool>[^-]+)-(?P<label>.+)$")


def resolve_snapshot(ref: Path, runs_dir: Path) -> Path:
    """A snapshot from a path, a run directory, a label, or `last`.

    Nobody should have to go and find
    `runs/2026-12-26T2231Z-snap-pre/snapshot.json` and paste it. The label you
    gave `tt snap --label pre` is the name you remember, so that is what this
    takes: `tt diff pre --now`.
    """
    if ref.is_file():
        return ref
    if (ref / "snapshot.json").is_file():
        return ref / "snapshot.json"
    if ref.exists():
        sys.exit(f"{ref} is not a snapshot and holds no snapshot.json")

    label = str(ref)
    if "/" in label or label.endswith(".json"):
        # It was meant as a path, so say that rather than hunting for a label
        # that happens to contain a slash.
        sys.exit(f"no such snapshot: {ref}")

    if not runs_dir.is_dir():
        sys.exit(
            f"no snapshot at {ref}, and no run directory at {runs_dir} to look for the "
            f"label {label!r} in (-o sets where runs are kept)"
        )
    found = sorted(
        (p for p in runs_dir.glob("*/snapshot.json")),
        key=lambda p: p.parent.name,
        reverse=True,
    )
    if label in {"last", "latest"}:
        if not found:
            sys.exit(f"no snapshot under {runs_dir} yet - run `tt snap --label pre` first")
        return found[0]
    # A run directory is <stamp>-<tool>-<label>, and the stamp has hyphens of
    # its own, so the label is taken by matching the stamp rather than by
    # counting separators.
    matching = [p for p in found if p.parent.name.endswith(f"-{label}")]
    if not matching:
        labels = sorted({m["label"] for p in found if (m := RUN_DIR.match(p.parent.name))})
        sys.exit(
            f"no snapshot labelled {label!r} under {runs_dir}."
            + (f" Labels there: {', '.join(labels)}" if labels else " There are none yet.")
        )
    return matching[0]


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        sys.exit(f"no such snapshot: {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.exit(f"{path}: not valid JSON ({exc})")
    if not isinstance(doc, dict) or "devices" not in doc:
        sys.exit(f"{path}: not a snapshot (no 'devices')")
    schema = doc.get("schema")
    if schema != 1:
        # Refuse rather than guess: a snapshot of an unknown shape compared
        # field by field would report nonsense with total confidence.
        sys.exit(f"{path}: snapshot schema {schema!r}, this build reads 1")
    return doc


def terminal(diff: Diff, *, verbose: bool = False) -> str:
    out: list[str] = []
    out.append(
        f"tt diff · {diff.before_label} ({diff.before_taken}) -> "
        f"{diff.after_label} ({diff.after_taken})"
    )
    out.append(
        f"{len(diff.devices_compared)} switch(es) compared · "
        f"{len(diff.changes)} change(s) on {len(diff.changed_devices)}"
    )
    out.append("")

    for device in diff.changed_devices:
        out.append(device)
        mine = [c for c in diff.changes if c.device == device]
        for group in sorted({c.group for c in mine}):
            out.append(f"   {group}")
            for change in [c for c in mine if c.group == group]:
                out.append(f"      {change.line}")
        out.append("")

    clean = [d for d in diff.devices_compared if d not in diff.changed_devices]
    if clean:
        out.append(f"UNCHANGED  {', '.join(clean)}")
        out.append("")

    if diff.only_before or diff.only_after:
        out.append("NOT IN BOTH SNAPSHOTS")
        for device in diff.only_before:
            out.append(f"   {device}: in the before snapshot only")
        for device in diff.only_after:
            out.append(f"   {device}: in the after snapshot only")
        out.append("   (a selection that differed, almost always - not a change)")
        out.append("")

    if diff.incomparable:
        out.append("NOT COMPARABLE")
        # The reason is usually the same for every group - a second read that
        # asked for less - so it is printed once with the groups listed under
        # it. Printing it per group per switch buries the changes next to it.
        by_why: dict[str, dict[str, list[str]]] = {}
        for device, group, why in diff.incomparable:
            by_why.setdefault(why, {}).setdefault(group, []).append(device)
        for why, groups in sorted(by_why.items()):
            out.append(f"   {why}:")
            for group, devices in sorted(groups.items()):
                where = (
                    ""
                    if len(devices) == len(diff.devices_compared) and len(devices) > 1
                    else f"  [{', '.join(sorted(devices))}]"
                )
                out.append(f"      {group}{where}")
            if any(len(d) == len(diff.devices_compared) and len(d) > 1 for d in groups.values()):
                out.append(f"      (on all {len(diff.devices_compared)} switches)")
        out.append("")

    counts = {k: sum(1 for c in diff.changes if c.kind is k) for k in Kind}
    detail = ", ".join(f"{counts[k]} {k}" for k in Kind if counts[k])
    out.append(f"RESULT: {diff.verdict}" + (f" - {detail}" if detail else ""))
    return "\n".join(out)


def markdown(diff: Diff) -> str:
    out = [
        f"# Snapshot comparison: {diff.before_label} -> {diff.after_label}",
        "",
        f"- Before: `{diff.before_label}` taken {diff.before_taken}",
        f"- After: `{diff.after_label}` taken {diff.after_taken}",
        f"- Switches compared: {len(diff.devices_compared)}",
        f"- Result: **{diff.verdict}** ({len(diff.changes)} change(s))",
        "",
    ]
    for device in diff.changed_devices:
        out += [f"## {device}", "", "| Group | What | Change |", "|---|---|---|"]
        for change in [c for c in diff.changes if c.device == device]:
            detail = "; ".join(str(f) for f in change.fields) or change.summary
            out.append(f"| {change.group} | `{change.key}` | {SIGNS[change.kind]} {detail} |")
        out.append("")
    if diff.incomparable:
        out += ["## Not comparable", ""]
        out += [f"- `{d}` {g}: {why}" for d, g, why in diff.incomparable]
        out += ["", "A pass above does not cover these.", ""]
    return "\n".join(out)


SIGNS = {Kind.ADDED: "added", Kind.REMOVED: "removed", Kind.CHANGED: "changed"}


#: `--with macs` names a thing to read; `isid_macs` is the fact group it lands
#: in. One flag covers both so that --now cannot read a table it then ignores.
EXTRA_FACTS: dict[str, str] = {"macs": "isid_macs"}


def _groups_filter(args: argparse.Namespace) -> frozenset[str] | None:
    only = {g.strip() for g in args.only.split(",") if g.strip()}
    extras = {e.strip() for e in args.extras.split(",") if e.strip()}
    known = set(KEYS) | SINGLE

    if unknown := only - known:
        sys.exit(
            f"unknown fact group(s) {', '.join(sorted(unknown))}; "
            f"--groups-list prints the known ones"
        )
    if unknown_extras := extras - set(EXTRA_FACTS):
        sys.exit(
            f"unknown extra(s) {', '.join(sorted(unknown_extras))}; "
            f"known: {', '.join(sorted(EXTRA_FACTS))}"
        )
    if only:
        return frozenset(only)
    wanted = {EXTRA_FACTS[e] for e in extras}
    return frozenset((known - HEAVY) | wanted)


def _read_now(args: argparse.Namespace) -> dict[str, Any]:
    """Read the switches and build a snapshot to compare against."""
    from telltale.tools.statecheck.cli import _read
    from telltale.tools.statecheck.snapshot import build_snapshot

    captures, facts_by_device, log = _read(args, "diff", "now")
    snapshot = build_snapshot(captures, label="now", mode="live", facts_by_device=facts_by_device)
    if log is not None:
        # Keep the read: a comparison nobody can repeat is not evidence, and
        # this snapshot is the 'before' of the next change.
        snapshot.write(log.dir / "snapshot.json")
        log.finish()
        print(f"run directory: {log.dir}\n")
    return snapshot.as_dict()


def run_diff(args: argparse.Namespace) -> int:
    if args.groups_list:
        print("fact groups:")
        for group in sorted(set(KEYS) | SINGLE):
            mark = "  (needs --with)" if group in HEAVY else ""
            print(f"  {group}{mark}")
        return 0

    if args.before is None:
        sys.exit("give a snapshot to compare from")
    if args.after is None and not args.now:
        sys.exit("give two snapshots, or one and --now to read the switches again")
    if args.after is not None and args.now:
        sys.exit("--now reads the second side itself; do not also give AFTER")

    before = _load(resolve_snapshot(args.before, args.runs_dir))
    after = _read_now(args) if args.now else _load(resolve_snapshot(args.after, args.runs_dir))

    diff = compare(before, after, groups=_groups_filter(args))
    if args.json:
        print(
            json.dumps(
                {
                    "before": diff.before_label,
                    "after": diff.after_label,
                    "verdict": diff.verdict,
                    "exit_code": diff.exit_code,
                    "devices_compared": diff.devices_compared,
                    "only_before": diff.only_before,
                    "only_after": diff.only_after,
                    "incomparable": [
                        {"device": d, "group": g, "why": w} for d, g, w in diff.incomparable
                    ],
                    "changes": [c.as_dict() for c in diff.changes],
                },
                indent=2,
            )
        )
    else:
        print(terminal(diff, verbose=args.verbose))
    return diff.exit_code
