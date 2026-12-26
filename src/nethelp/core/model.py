"""What a check produces, and how a run adds up.

Deliberately small: a `Finding` is one sentence a human can read plus the two
values that produced it. Everything that renders a report - terminal, Markdown,
JSON - renders these, so a new check needs no renderer change.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field


class Status(enum.Enum):
    """The verdict on one check.

    `SKIP` is load-bearing and must never be quietly folded into `PASS`: a check
    that could not run because its command was refused or its release does not
    have it has proved nothing, and a ticket that says "pass" when half the
    checks never ran is worse than no report.
    """

    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    SKIP = "skip"

    @property
    def is_bad(self) -> bool:
        return self is Status.FAIL


# Rendered in this order, worst first, so a reader sees failures before noise.
STATUS_ORDER = {Status.FAIL: 0, Status.WARN: 1, Status.SKIP: 2, Status.PASS: 3}


@dataclass(frozen=True, slots=True)
class Finding:
    """One check, its verdict, and the evidence for it.

    `expected` and `actual` are kept as the strings a human should read rather
    than raw objects: the renderers never have to know what a check compared,
    and a finding survives a round trip through JSON unchanged.
    """

    device: str
    group: str  # 'ports', 'isis', ... - the check group, for grouping the report
    subject: str  # what was checked: a port, an I-SID, an MLT id
    check: str  # the property: 'oper', 'partner_system_id', ...
    status: Status
    detail: str  # one sentence, already readable on its own
    expected: str | None = None
    actual: str | None = None
    command: str | None = None  # the command the evidence came from

    @property
    def label(self) -> str:
        return f"{self.subject} {self.check}".strip()

    def as_dict(self) -> dict[str, str | None]:
        return {
            "device": self.device,
            "group": self.group,
            "subject": self.subject,
            "check": self.check,
            "status": self.status.value,
            "detail": self.detail,
            "expected": self.expected,
            "actual": self.actual,
            "command": self.command,
        }


@dataclass
class DeviceResult:
    """Every finding for one device, plus why some checks may be missing."""

    device: str
    reachable: bool = True
    error: str | None = None  # why the device was not read at all
    warnings: list[str] = field(default_factory=list)  # session-setup problems
    findings: list[Finding] = field(default_factory=list)

    def count(self, status: Status) -> int:
        return sum(1 for f in self.findings if f.status is status)

    @property
    def failed(self) -> int:
        return self.count(Status.FAIL)

    @property
    def passed(self) -> bool:
        """A device passes only if it was read and nothing failed.

        An unreachable device is not a pass. This is the whole point of carrying
        `reachable` into the verdict rather than reporting zero findings.
        """
        return self.reachable and self.failed == 0


@dataclass
class RunResult:
    """One run of one tool over a set of devices."""

    tool: str
    label: str
    started_at: str
    devices: list[DeviceResult] = field(default_factory=list)

    run_findings: list[Finding] = field(default_factory=list)
    """Findings about the run rather than about one switch - a split fabric, a
    duplicate nickname, a release spread. Kept apart from `devices` so they
    cannot be counted as a switch: a pseudo-device in that list makes the
    header say "5 switches" when four were read."""

    @property
    def findings(self) -> list[Finding]:
        return [f for d in self.devices for f in d.findings] + self.run_findings

    def count(self, status: Status) -> int:
        return sum(d.count(status) for d in self.devices) + sum(
            1 for f in self.run_findings if f.status is status
        )

    @property
    def unreachable(self) -> list[DeviceResult]:
        return [d for d in self.devices if not d.reachable]

    @property
    def passed(self) -> bool:
        return all(d.passed for d in self.devices) and bool(self.devices)

    allow_skips: bool = False
    """Set by the operator to accept an incomplete verification deliberately.
    It changes the verdict, and the report always says it was set."""

    @property
    def verdict(self) -> str:
        """PASS, FAIL or INCOMPLETE.

        Three values rather than two, because the two-valued version is how a
        verification tool lies: a run where half the checks never executed is
        not a pass, and rolling SKIP into PASS is the single commonest flaw in
        tools of this kind. INCOMPLETE says "nothing contradicted the ticket,
        and I did not see everything", which is the truth.
        """
        if any(not d.reachable for d in self.devices) or self.count(Status.FAIL):
            return "FAIL"
        if not self.devices:
            return "INCOMPLETE"
        if self.count(Status.SKIP) and not self.allow_skips:
            return "INCOMPLETE"
        return "PASS"

    @property
    def exit_code(self) -> int:
        """0 pass, 1 failed or unread, 2 incomplete.

        A scripted caller needs the difference between "the change is wrong"
        and "I never got to look at all of it".
        """
        return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[self.verdict]
