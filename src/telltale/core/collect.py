"""Sending a set of commands to a set of devices, and keeping what came back.

Three rules this layer exists to keep:

* **Per-device isolation.** One unreachable switch is reported and never stops
  the others. A health sweep across 40 branches must not die on branch 3.
* **One runner per device per thread**, which is the session layer's whole
  safety promise about concurrency.
* **A rejection is data, not a crash.** A command the release does not have is
  a `SKIP` in the report, which is the honest answer, rather than an exception
  that loses the eleven commands after it.

Which commands to send is not decided here - that is a tool's subject matter.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fabric_weft.session import (
    CONSERVATIVE_WORKERS,
    ConnectionFailed,
    DeviceRejected,
    NotReadOnly,
    Platform,
    SessionError,
    TransportFailed,
)

from telltale.core.inventory import Node
from telltale.core.runners import RunnerFactory


@dataclass(frozen=True, slots=True)
class Ask:
    """One command to send, and what its absence means.

    `absent_ok` is the release-spread answer: this estate spans 8.x to 9.4.2 and
    "this command does not exist here" is the commonest failure. A command
    marked `absent_ok` that is refused produces a skip; one that is not produces
    a finding, because its absence is itself news.
    """

    command: str
    group: str = ""  # the check group this feeds, for grouping skips in the report
    absent_ok: bool = False


@dataclass(slots=True)
class Outcome:
    """What one command did."""

    command: str
    status: str  # 'ok' | 'rejected' | 'failed' | 'refused'
    text: str = ""
    error: str | None = None
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass(slots=True)
class DeviceCapture:
    """Everything one device said in one run."""

    name: str
    platform: Platform
    reachable: bool = True
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    outcomes: dict[str, Outcome] = field(default_factory=dict)
    commands_sent: list[str] = field(default_factory=list)

    def text(self, command: str) -> str | None:
        """The output of `command`, or None if it did not come back."""
        out = self.outcomes.get(command)
        return out.text if out is not None and out.ok else None

    def why_missing(self, command: str) -> str:
        out = self.outcomes.get(command)
        if out is None:
            return "not asked"
        return out.error or out.status


def collect_one(
    node: Node,
    asks: Sequence[Ask],
    factory: RunnerFactory,
    *,
    raw_dir: Path | None = None,
    on_command: Callable[[str, str, int], None] | None = None,
) -> DeviceCapture:
    """Read one device. Never raises for anything the device did."""
    capture = DeviceCapture(node.name, node.platform)
    device_raw = (raw_dir / node.name) if raw_dir is not None else None
    try:
        runner = factory.for_node(node, raw_dir=device_raw)
    except ConnectionFailed as exc:
        capture.reachable = False
        capture.error = str(exc)
        return capture
    except Exception as exc:  # a driver, an import, a bad console template
        capture.reachable = False
        capture.error = f"{type(exc).__name__}: {exc}"
        return capture

    if on_command is not None:
        runner.on_command = on_command
    try:
        capture.warnings = list(runner.setup_warnings)
        for ask in asks:
            started = time.monotonic()
            try:
                text = runner.run(ask.command)
                capture.outcomes[ask.command] = Outcome(
                    ask.command, "ok", text, seconds=time.monotonic() - started
                )
            except DeviceRejected as exc:
                # The release does not have it, or the account may not. Never
                # retried: the answer will not change, and a retry hides a real
                # release or privilege finding behind latency.
                capture.outcomes[ask.command] = Outcome(
                    ask.command,
                    "rejected",
                    exc.output if hasattr(exc, "output") else "",
                    error=_first_line(getattr(exc, "output", "") or str(exc)),
                    seconds=time.monotonic() - started,
                )
            except TransportFailed as exc:
                capture.outcomes[ask.command] = Outcome(
                    ask.command,
                    "failed",
                    error=_why(ask.command, str(exc)),
                    seconds=time.monotonic() - started,
                )
            except NotReadOnly as exc:
                # A bug in a command table, not a device problem. Loud, but it
                # must not take the rest of the device down with it.
                capture.outcomes[ask.command] = Outcome(ask.command, "refused", error=str(exc))
            except SessionError as exc:
                capture.outcomes[ask.command] = Outcome(ask.command, "failed", error=str(exc))
        capture.commands_sent = [r.command for r in runner.command_log]
        if all(not o.ok for o in capture.outcomes.values()) and capture.outcomes:
            # Connected, but answered nothing usable. Calling that "reachable"
            # would let a report claim a pass over an empty read.
            capture.reachable = False
            capture.error = "connected, but no command returned usable output"
    finally:
        runner.close()
    return capture


def collect(
    nodes: Sequence[Node],
    asks: Sequence[Ask],
    factory: RunnerFactory,
    *,
    workers: int | None = None,
    raw_dir: Path | None = None,
    on_command: Callable[[str, str, int], None] | None = None,
) -> list[DeviceCapture]:
    """Read every node. Order of the result matches `nodes`.

    Parallelism is this layer's, not the session layer's, and it is cautious by
    default: these runs happen under a named account against production, and
    looking like a burst to a RADIUS server is its own outage.
    """
    if not nodes:
        return []
    count = workers or min(CONSERVATIVE_WORKERS, len(nodes))
    if count <= 1 or len(nodes) == 1:
        return [
            collect_one(n, asks, factory, raw_dir=raw_dir, on_command=on_command) for n in nodes
        ]
    with ThreadPoolExecutor(max_workers=count, thread_name_prefix="tt-read") as pool:
        futures = [
            pool.submit(collect_one, n, asks, factory, raw_dir=raw_dir, on_command=on_command)
            for n in nodes
        ]
        return [f.result() for f in futures]


def _why(command: str, message: str) -> str:
    """A failure message without the command repeated back at the reader.

    The library's text is `command 'show x' got no answer: ...`, which is right
    in a traceback and redundant in a report that already names the command in
    its own column.
    """
    text = message
    prefix = f"command {command!r} got no answer: "
    if text.startswith(prefix):
        text = text[len(prefix) :]
    if "(offline) no capture file" in text:
        return "no capture of it in this capture set"
    return text.strip()


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:200]
    return "rejected"
