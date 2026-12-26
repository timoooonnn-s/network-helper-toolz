"""The verdict, and the renderers. A skip must never read as a pass."""

from __future__ import annotations

import json

import pytest

from nethelp.core.model import DeviceResult, Finding, RunResult, Status
from nethelp.core.report import as_json, markdown, terminal


def finding(status: Status, device: str = "a", **kwargs) -> Finding:
    base = {"group": "ports", "subject": "1/1", "check": "oper", "detail": "detail"}
    base.update(kwargs)
    return Finding(device=device, status=status, **base)


def result(*findings: Finding, reachable: bool = True, allow_skips: bool = False) -> RunResult:
    device = DeviceResult("a", reachable=reachable, findings=list(findings))
    run = RunResult("nh verify", "label", "2026-12-26T00:00:00+00:00", [device])
    run.allow_skips = allow_skips
    return run


@pytest.mark.parametrize(
    ("findings", "verdict", "code"),
    [
        ((Status.PASS,), "PASS", 0),
        ((Status.PASS, Status.WARN), "PASS", 0),
        ((Status.FAIL,), "FAIL", 1),
        ((Status.PASS, Status.FAIL), "FAIL", 1),
        ((Status.PASS, Status.SKIP), "INCOMPLETE", 2),
        ((Status.SKIP,), "INCOMPLETE", 2),
        ((Status.FAIL, Status.SKIP), "FAIL", 1),
    ],
)
def test_the_verdict_is_three_valued(findings, verdict, code):
    run = result(*(finding(s) for s in findings))
    assert run.verdict == verdict
    assert run.exit_code == code


def test_a_skip_never_rolls_up_into_a_pass():
    # The commonest flaw in tools of this kind.
    assert result(finding(Status.PASS), finding(Status.SKIP)).verdict != "PASS"


def test_skips_can_be_accepted_deliberately():
    run = result(finding(Status.PASS), finding(Status.SKIP), allow_skips=True)
    assert run.verdict == "PASS"
    assert "accepted (--allow-skips)" in terminal(run)


def test_an_unreachable_device_is_a_failure_not_an_empty_pass():
    run = RunResult("nh verify", "l", "t", [DeviceResult("a", reachable=False, error="timeout")])
    assert run.verdict == "FAIL"
    assert "NOT READ" in terminal(run)
    assert "timeout" in terminal(run)


def test_a_run_with_no_devices_is_incomplete():
    assert RunResult("nh verify", "l", "t", []).verdict == "INCOMPLETE"


def test_failures_come_first_in_the_terminal_output():
    run = result(finding(Status.PASS, subject="1/2"), finding(Status.FAIL, subject="1/1"))
    text = terminal(run)
    assert text.index("FAIL") < text.index("RESULT")


def test_passing_checks_are_hidden_unless_asked_for():
    run = result(finding(Status.PASS, subject="quiet"), finding(Status.FAIL, subject="loud"))
    assert "quiet" not in terminal(run)
    assert "quiet" in terminal(run, verbose=True)


def test_no_ansi_escapes_anywhere():
    # These go to files as well as screens.
    run = result(finding(Status.FAIL), finding(Status.WARN), finding(Status.SKIP))
    assert "\x1b" not in terminal(run, verbose=True)
    assert "\x1b" not in markdown(run)


def test_run_level_findings_are_not_counted_as_a_switch():
    # A pseudo-device in `devices` makes the header say "2 switches".
    run = result(finding(Status.PASS))
    run.run_findings.append(finding(Status.WARN, device="run", group="system", check="consistency"))
    assert len(run.devices) == 1
    assert "1 switch(es)" in terminal(run)
    assert "ACROSS THE RUN" in terminal(run)


def test_markdown_names_what_was_not_checked():
    run = result(finding(Status.SKIP, detail="no capture"))
    text = markdown(run, context={"Change": "CHG1"})
    assert "Not checked" in text
    assert "a pass above does not cover them" in text
    assert "CHG1" in text


def test_markdown_carries_the_verdict():
    assert "**FAIL**" in markdown(result(finding(Status.FAIL)))


def test_json_is_machine_readable_and_carries_the_verdict():
    run = result(finding(Status.FAIL), finding(Status.PASS))
    doc = json.loads(as_json(run, context={"Change": "CHG1"}))
    assert doc["verdict"] == "FAIL"
    assert doc["exit_code"] == 1
    assert doc["counts"]["fail"] == 1
    assert doc["context"]["Change"] == "CHG1"
    assert doc["devices"][0]["findings"][0]["status"] == "fail"
