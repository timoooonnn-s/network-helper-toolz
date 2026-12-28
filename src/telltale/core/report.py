"""Rendering a run: the terminal, the change record, and the machine.

Three renderers over one `RunResult`, so a new check needs no renderer change.

The terminal form is written for somebody reading it at 23:30 with the window
open: **failures first**, each one already a sentence, and a verdict line at the
end that does not require counting. The Markdown form is written for somebody
reading the change record cold at 09:00: the same facts, plus what was asserted
and what was *not*, because a pass over four assertions and a pass over ninety
are different claims.

No ANSI colour anywhere. Every one of these goes to a file as well as a screen,
and escape codes in a change record are worse than no colour on a terminal.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from telltale.core.model import STATUS_ORDER, DeviceResult, Finding, RunResult, Status

_MARK = {Status.FAIL: "FAIL", Status.WARN: "WARN", Status.SKIP: "SKIP", Status.PASS: "ok"}


def _sorted(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (STATUS_ORDER[f.status], f.group, f.subject, f.check))


def _counts(result: RunResult) -> str:
    bits = []
    for status in (Status.PASS, Status.FAIL, Status.WARN, Status.SKIP):
        n = result.count(status)
        if n:
            bits.append(f"{n} {status.value}")
    return " · ".join(bits) if bits else "nothing checked"


def _lines_for_device(device: DeviceResult, *, verbose: bool) -> list[str]:
    out: list[str] = []
    shown = [f for f in _sorted(device.findings) if verbose or f.status is not Status.PASS]
    if not shown:
        return out
    width = max((len(f.group) for f in shown), default=0)
    label_width = max((len(f.label) for f in shown), default=0)
    for f in shown:
        out.append(
            f"    {_MARK[f.status]:<4}  {f.group:<{width}}  {f.label:<{label_width}}  {f.detail}"
        )
    return out


def terminal(result: RunResult, *, verbose: bool = False) -> str:
    """The human form. Failures first; the verdict needs no arithmetic."""
    devices = result.devices
    asserted = len(result.findings)
    head = [
        f"{result.tool}{(' · ' + result.label) if result.label else ''}",
        f"{result.started_at} · {len(devices)} switch(es) · {asserted} check(s)"
        f" · {_counts(result)}",
        "",
    ]
    body: list[str] = []

    run_level = _sorted(result.run_findings)
    interesting = [f for f in run_level if verbose or f.status is not Status.PASS]
    if interesting:
        body.append("ACROSS THE RUN - only visible with several switches in front of you")
        width = max(len(f.group) for f in interesting)
        for f in interesting:
            body.append(f"    {_MARK[f.status]:<4}  {f.group:<{width}}  {f.detail}")
        body.append("")

    unreachable = result.unreachable
    if unreachable:
        body.append("NOT READ - nothing was proved about these")
        for d in unreachable:
            body.append(f"    {d.device}: {d.error or 'unknown reason'}")
        body.append("")

    bad = [d for d in devices if d.reachable and (d.failed or d.count(Status.WARN))]
    # `-v` says "show the checks that passed, not only the rest", and for a
    # device with no failure and no warning it did not: such a device was in
    # neither this list nor anywhere else that prints a pass, so its passes were
    # unreachable at any verbosity. That is exactly the switch whose passes are
    # the only good news - a sparse capture set where one check ran, passed, and
    # eight could not run. In verbose mode every reachable device with findings
    # gets its section, which is also why the SKIPPED roll-up below then has
    # nothing left to say: each skip is listed under its own device.
    shown = bad if not verbose else [d for d in devices if d.reachable and d.findings]
    for d in sorted(shown, key=lambda d: (-d.failed, -d.count(Status.WARN), d.device)):
        verdict = "FAIL" if d.failed else ("WARN" if d.count(Status.WARN) else "ok")
        body.append(
            f"{verdict}  {d.device}"
            f"  ({d.failed} failed, {d.count(Status.WARN)} warned, "
            f"{d.count(Status.PASS)} passed of {len(d.findings)})"
        )
        body += _lines_for_device(d, verbose=verbose)
        for warning in d.warnings:
            body.append(f"    note  {warning}")
        body.append("")

    skipped = [d for d in devices if d.reachable and d.count(Status.SKIP) and d not in shown]
    if skipped:
        body.append("SKIPPED - these checks could not run, so they proved nothing")
        for d in skipped:
            for f in _sorted(d.findings):
                if f.status is Status.SKIP:
                    body.append(f"    {d.device}  {f.group}  {f.label}  {f.detail}")
        body.append("")

    # A device with nothing but skips proved nothing, so it does not belong on
    # the pass line - it is already named under SKIPPED.
    clean = [
        d
        for d in devices
        if d.reachable and d.passed and not d.count(Status.WARN) and not d.count(Status.SKIP)
    ]
    if clean:
        body.append(
            "PASS  "
            + ", ".join(
                f"{d.device} ({len(d.findings)})" for d in sorted(clean, key=lambda d: d.device)
            )
        )
        if verbose:
            for d in sorted(clean, key=lambda d: d.device):
                body.append(f"  {d.device}")
                body += _lines_for_device(d, verbose=True)
        body.append("")

    failed_devices = [d for d in devices if not d.passed]
    skips = result.count(Status.SKIP)
    state = result.verdict
    if not devices:
        line = "RESULT: INCOMPLETE - nothing was checked"
    elif state == "PASS":
        line = f"RESULT: PASS - {asserted} check(s) on {len(devices)} switch(es)"
        if skips and result.allow_skips:
            line += f", {skips} not checked and accepted (--allow-skips)"
    elif state == "FAIL":
        line = (
            f"RESULT: FAIL - {result.count(Status.FAIL)} of {asserted} check(s) failed on "
            f"{len(failed_devices)} of {len(devices)} switch(es)"
        )
    else:
        line = (
            f"RESULT: INCOMPLETE - nothing contradicted the expectation, but {skips} check(s) "
            f"could not run, so they prove nothing"
            "\n        Fix the gaps, or accept them deliberately with --allow-skips."
        )
    return "\n".join(head + body + [line]) + "\n"


def markdown(result: RunResult, *, context: Mapping[str, Any] | None = None) -> str:
    """The change-record form: paste-ready evidence, including what was *not* proved."""
    ctx = dict(context or {})
    lines = [
        f"# {result.tool}: {result.label or 'result'}",
        "",
        "| | |",
        "|---|---|",
        f"| Result | **{result.verdict}** |",
        f"| Run at | {result.started_at} |",
        f"| Switches | {len(result.devices)} |",
        f"| Checks | {len(result.findings)} ({_counts(result)}) |",
    ]
    for key, value in ctx.items():
        lines.append(f"| {key} | {value} |")
    lines.append("")

    if result.unreachable:
        lines += [
            "## Not read",
            "",
            "Nothing was proved about these switches.",
            "",
            "| Switch | Reason |",
            "|---|---|",
        ]
        lines += [f"| {d.device} | {d.error or 'unknown'} |" for d in result.unreachable]
        lines.append("")

    failures = [f for f in result.findings if f.status is Status.FAIL]
    if failures:
        lines += [
            "## Failed",
            "",
            "| Switch | Group | Subject | Check | Expected | Actual | Detail |",
            "|---|---|---|---|---|---|---|",
        ]
        for f in failures:
            lines.append(
                f"| {f.device} | {f.group} | {f.subject} | {f.check} | "
                f"{f.expected or ''} | {f.actual or ''} | {f.detail} |"
            )
        lines.append("")

    warnings = [f for f in result.findings if f.status is Status.WARN]
    if warnings:
        lines += [
            "## Worth a look",
            "",
            "Not failures. A human should decide whether each matters.",
            "",
            "| Switch | Subject | Detail |",
            "|---|---|---|",
        ]
        lines += [f"| {f.device} | {f.label} | {f.detail} |" for f in warnings]
        lines.append("")

    skipped = [f for f in result.findings if f.status is Status.SKIP]
    if skipped:
        lines += [
            "## Not checked",
            "",
            "These proved nothing, and a pass above does not cover them.",
            "",
            "| Switch | Subject | Why |",
            "|---|---|---|",
        ]
        lines += [f"| {f.device} | {f.label} | {f.detail} |" for f in skipped]
        lines.append("")

    lines += [
        "## Passed",
        "",
        "| Switch | Checks passed |",
        "|---|---|",
    ]
    for d in sorted(result.devices, key=lambda d: d.device):
        lines.append(f"| {d.device} | {d.count(Status.PASS)} of {len(d.findings)} |")
    if result.run_findings:
        lines.append(
            f"| _across the run_ | "
            f"{sum(1 for f in result.run_findings if f.status is Status.PASS)} of "
            f"{len(result.run_findings)} |"
        )
    lines += [
        "",
        "<details><summary>Every check, in full</summary>",
        "",
        "| Switch | Status | Group | Subject | Check | Expected | Actual | Command |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for d in [*result.devices, DeviceResult("across the run", findings=result.run_findings)]:
        for f in _sorted(d.findings):
            lines.append(
                f"| {f.device} | {f.status.value} | {f.group} | {f.subject} | {f.check} | "
                f"{f.expected or ''} | {f.actual or ''} | `{f.command or ''}` |"
            )
    lines += ["", "</details>", ""]
    return "\n".join(lines)


def as_json(result: RunResult, *, context: Mapping[str, Any] | None = None) -> str:
    """The machine form, for diffing two runs or feeding another tool."""
    return (
        json.dumps(
            {
                "tool": result.tool,
                "label": result.label,
                "started_at": result.started_at,
                "verdict": result.verdict,
                "passed": result.verdict == "PASS",
                "exit_code": result.exit_code,
                "context": dict(context or {}),
                "counts": {s.value: result.count(s) for s in Status},
                "devices": [
                    {
                        "device": d.device,
                        "reachable": d.reachable,
                        "error": d.error,
                        "warnings": d.warnings,
                        "passed": d.passed,
                        "findings": [f.as_dict() for f in _sorted(d.findings)],
                    }
                    for d in result.devices
                ],
            },
            indent=2,
        )
        + "\n"
    )
