"""The CLI end to end, offline, on real captures."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from nethelp.cli import main

from .conftest import CAPTURES, LAB


def nh(*argv: str, capsys=None) -> int:
    """Run the CLI and return its exit code.

    `sys.exit("message")` sets `code` to the string and exits 1, which is how
    every "stop and tell the operator why" path in this CLI ends.
    """
    try:
        return main(list(argv))
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 1
        return int(exc.code)


@pytest.fixture
def base(inventory: Path) -> list[str]:
    return ["-i", str(inventory), "--offline", str(CAPTURES)]


def test_help_works():
    assert nh() == 0


def test_health_runs_and_reports(base, tmp_path, capsys):
    code = nh("health", *base, "--site", "lab", "-o", str(tmp_path / "runs"))
    out = capsys.readouterr().out
    assert "nh health" in out
    assert "RESULT:" in out
    assert code in (0, 2)


def test_health_writes_the_run_directory_with_every_artefact(base, tmp_path, capsys):
    nh("health", *base, "--site", "lab", "-o", str(tmp_path / "runs"))
    capsys.readouterr()
    (run_dir,) = list((tmp_path / "runs").iterdir())
    names = {p.name for p in run_dir.iterdir()}
    assert {"run.log", "report.txt", "report.md", "result.json"} <= names
    assert "started" in (run_dir / "run.log").read_text()
    doc = json.loads((run_dir / "result.json").read_text())
    assert doc["tool"] == "nh health"


def test_no_log_writes_nothing(base, tmp_path, capsys):
    nh("health", *base, "--site", "lab", "-o", str(tmp_path / "runs"), "--no-log")
    capsys.readouterr()
    assert not (tmp_path / "runs").exists()


def test_the_whole_snap_expect_verify_flow(base, tmp_path, capsys):
    assert nh("snap", *base, "--site", "lab", "--label", "pre", "-o", str(tmp_path / "runs")) == 0
    capsys.readouterr()
    (snap_dir,) = list((tmp_path / "runs").iterdir())
    snapshot = snap_dir / "snapshot.json"
    assert snapshot.is_file()

    expected = tmp_path / "expected.yaml"
    assert nh("expect", "--from", str(snapshot), "-o", str(expected)) == 0
    capsys.readouterr()
    assert "EDIT THIS FILE" in expected.read_text()

    # Nothing changed between the two reads, so every seeded line must hold.
    code = nh("verify", *base, "--site", "lab", "--expect", str(expected), "--no-log")
    out = capsys.readouterr().out
    assert "RESULT: PASS" in out
    assert code == 0


def test_verify_fails_on_a_wrong_expectation(base, tmp_path, capsys):
    expected = tmp_path / "e.yaml"
    expected.write_text(
        "schema: 1\ndevices:\n"
        f"  {LAB[0]}:\n"
        '    ports: {"1/1": {oper: down}}\n'
        '    lldp: {"1/1": {system_name: wrong-peer}}\n',
        encoding="utf-8",
    )
    code = nh("verify", *base, "--expect", str(expected), "--no-log")
    out = capsys.readouterr().out
    assert "RESULT: FAIL" in out
    assert "check the patching" in out
    assert code == 1


def test_verify_reports_a_device_in_the_file_that_was_not_read(base, tmp_path, capsys):
    expected = tmp_path / "e.yaml"
    expected.write_text(
        'schema: 1\ndevices:\n  not-in-this-run:\n    ports: {"1/1": up}\n', encoding="utf-8"
    )
    code = nh("verify", *base, "--expect", str(expected), "--no-log")
    out = capsys.readouterr().out
    assert "not in this run's selection" in out
    assert code == 1


def test_a_broken_expectation_file_stops_before_any_device_is_touched(base, tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text('devices: {a: {ports: {"1/1": {opr: up}}}}\n', encoding="utf-8")
    code = nh("verify", *base, "--expect", str(bad), "--no-log")
    assert code != 0
    assert "unknown key" in capsys.readouterr().err


def test_dry_run_prints_the_commands_and_connects_to_nothing(inventory, capsys):
    code = nh("run", "-i", str(inventory), "-d", LAB[0], "-c", "show mlt", "--dry-run", "--no-log")
    out = capsys.readouterr().out
    assert "would be sent" in out
    assert "show mlt" in out
    # The session-setup commands are part of the honest answer.
    assert "enable" in out
    assert code == 0


def test_run_parses_into_one_table_across_switches(base, capsys):
    code = nh(
        "run",
        *base,
        "--site",
        "lab",
        "-c",
        "show isis adjacencies",
        "--parse",
        "--field",
        "port,state,host_name",
        "--no-log",
    )
    out = capsys.readouterr().out
    assert "HOST_NAME" in out
    assert out.count("UP") >= 4
    assert code == 0


def test_run_filters_rows(base, capsys):
    nh(
        "run",
        *base,
        "-d",
        LAB[0],
        "-c",
        "show interfaces gigabitEthernet state",
        "--parse",
        "--field",
        "port,oper_up",
        "--where",
        "oper_up=false",
        "--no-log",
    )
    out = capsys.readouterr().out
    assert "yes" not in out.replace("DEVICE", "")


def test_run_rejects_a_write_command_before_connecting(base, capsys):
    assert nh("run", *base, "-c", "config terminal", "--no-log") != 0
    assert "refused" in capsys.readouterr().err


def test_run_rejects_two_commands_in_one_string(base, capsys):
    assert nh("run", *base, "-c", "show mlt; reset", "--no-log") != 0
    assert "refused" in capsys.readouterr().err


def test_run_lists_what_parse_understands(capsys):
    assert nh("run", "--parsable") == 0
    assert "show mlt" in capsys.readouterr().out


def test_dns_resolves_and_exits_nonzero_on_a_failure(capsys):
    # .invalid is reserved by RFC 2606 and never resolves, on any resolver.
    code = nh("dns", "localhost", "no-such-host.invalid")
    out = capsys.readouterr().out
    assert "localhost" in out
    assert code == 1


def test_dns_writes_csv(tmp_path, capsys):
    nh("dns", "localhost", "--csv", str(tmp_path / "out.csv"), "-q")
    capsys.readouterr()
    text = (tmp_path / "out.csv").read_text()
    assert text.startswith("query,")
    assert "localhost" in text


def test_dns_json_output_parses(capsys):
    nh("dns", "localhost", "--json")
    doc = json.loads(capsys.readouterr().out)
    assert doc[0]["query"] == "localhost"


def test_an_unknown_check_group_names_the_known_ones(base, capsys):
    assert nh("health", *base, "--groups", "nope", "--no-log") != 0
    assert "unknown check group" in capsys.readouterr().err
