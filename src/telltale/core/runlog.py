"""The run directory: everything one run produced, in one place.

A run leaves a folder rather than a line on a terminal, because the terminal is
gone by morning and the change record is not. The layout is fixed so that a
second person, or a later version of the tool, can find things without being
told:

    runs/2026-12-26T2231Z-verify-CHG0012345/
        run.log          every command sent, in order, with timings
        report.txt       exactly what the terminal showed
        report.md        the paste-ready evidence for the change record
        result.json      findings, machine-readable
        snapshot.json    the state this run read
        raw/<device>/<command>.txt   what each switch actually said

`raw/` is the evidence and the rest is interpretation. A parser that improves
next month must not retroactively change what the switch said, which is why the
raw text is kept even though every fact in it is also in the snapshot.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from fabric_weft.session import command_slug

from telltale.core.collect import DeviceCapture
from telltale.core.rawtext import strip_banner

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(text: str) -> str:
    return _SAFE.sub("-", text).strip("-") or "run"


class RunLog:
    """One run's output directory, created on first write."""

    def __init__(self, root: str | Path, tool: str, label: str = "") -> None:
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%MZ")
        name = f"{stamp}-{_safe(tool)}" + (f"-{_safe(label)}" if label else "")
        self.dir = Path(root) / name
        self.raw_dir = self.dir / "raw"
        self._log_lines: list[str] = []
        self.started = datetime.now(UTC)

    def ensure(self) -> Path:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        return self.dir

    def log(self, line: str) -> None:
        stamp = datetime.now(UTC).strftime("%H:%M:%S")
        self._log_lines.append(f"{stamp}  {line}")

    def log_capture(self, capture: DeviceCapture) -> None:
        """One device's command-by-command record, and its raw text."""
        if not capture.reachable:
            self.log(f"{capture.name}: NOT READ - {capture.error}")
            return
        for warning in capture.warnings:
            self.log(f"{capture.name}: session warning: {warning}")
        for command, outcome in capture.outcomes.items():
            self.log(
                f"{capture.name}: {outcome.status:<9} {outcome.seconds:5.2f}s  {command}"
                + (f"  [{outcome.error}]" if outcome.error else "")
            )

    def write_raw(
        self,
        capture: DeviceCapture,
        *,
        skip: tuple[str, ...] = (),
        verbatim: bool = False,
    ) -> None:
        """The text each command returned, one file per command.

        `skip` keeps a command's output off disk - the running-config holds SNMP
        users and RADIUS keys, and a tool that reads it for one field should not
        leave those behind.

        The execution-time banner is removed unless `verbatim`, so that an
        ordinary diff of two run directories reports only what the switch
        actually said differently. See `telltale.core.rawtext`.
        """
        device_dir = self.raw_dir / capture.name
        device_dir.mkdir(parents=True, exist_ok=True)
        for command, outcome in capture.outcomes.items():
            if any(command.startswith(s) for s in skip) or not outcome.text:
                continue
            text = outcome.text if verbatim else strip_banner(outcome.text)
            (device_dir / f"{command_slug(command)}.txt").write_text(text, encoding="utf-8")

    def write(self, name: str, text: str) -> Path:
        self.ensure()
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def finish(self) -> Path:
        """Flush run.log. Always called, even when the run failed."""
        self.ensure()
        elapsed = (datetime.now(UTC) - self.started).total_seconds()
        text = "\n".join(
            [
                f"# started {self.started.isoformat()}",
                *self._log_lines,
                f"# finished in {elapsed:.1f}s",
            ]
        )
        path = self.dir / "run.log"
        path.write_text(text + "\n", encoding="utf-8")
        return path
