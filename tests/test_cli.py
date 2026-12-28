"""The CLI end to end, offline, on real captures."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from telltale.cli import build_parser, main
from telltale.core import report
from telltale.core.model import DeviceResult, Finding, RunResult, Status

from .conftest import CAPTURES, LAB


def tt(*argv: str, capsys=None) -> int:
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
    assert tt() == 0


def test_health_runs_and_reports(base, tmp_path, capsys):
    code = tt("health", *base, "--site", "lab", "-o", str(tmp_path / "runs"))
    out = capsys.readouterr().out
    assert "tt health" in out
    assert "RESULT:" in out
    assert code in (0, 2)


def test_health_writes_the_run_directory_with_every_artefact(base, tmp_path, capsys):
    tt("health", *base, "--site", "lab", "-o", str(tmp_path / "runs"))
    capsys.readouterr()
    (run_dir,) = list((tmp_path / "runs").iterdir())
    names = {p.name for p in run_dir.iterdir()}
    assert {"run.log", "report.txt", "report.md", "result.json"} <= names
    assert "started" in (run_dir / "run.log").read_text()
    doc = json.loads((run_dir / "result.json").read_text())
    assert doc["tool"] == "tt health"


def test_no_log_writes_nothing(base, tmp_path, capsys):
    tt("health", *base, "--site", "lab", "-o", str(tmp_path / "runs"), "--no-log")
    capsys.readouterr()
    assert not (tmp_path / "runs").exists()


def test_the_whole_snap_expect_verify_flow(base, tmp_path, capsys):
    assert tt("snap", *base, "--site", "lab", "--label", "pre", "-o", str(tmp_path / "runs")) == 0
    capsys.readouterr()
    (snap_dir,) = list((tmp_path / "runs").iterdir())
    snapshot = snap_dir / "snapshot.json"
    assert snapshot.is_file()

    expected = tmp_path / "expected.yaml"
    assert tt("expect", "--from", str(snapshot), "-o", str(expected)) == 0
    capsys.readouterr()
    assert "EDIT THIS FILE" in expected.read_text()

    # Nothing changed between the two reads, so every seeded line must hold.
    code = tt("verify", *base, "--site", "lab", "--expect", str(expected), "--no-log")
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
    code = tt("verify", *base, "--expect", str(expected), "--no-log")
    out = capsys.readouterr().out
    assert "RESULT: FAIL" in out
    assert "check the patching" in out
    assert code == 1


def test_verify_reports_a_device_in_the_file_that_was_not_read(base, tmp_path, capsys):
    expected = tmp_path / "e.yaml"
    expected.write_text(
        'schema: 1\ndevices:\n  not-in-this-run:\n    ports: {"1/1": up}\n', encoding="utf-8"
    )
    code = tt("verify", *base, "--expect", str(expected), "--no-log")
    out = capsys.readouterr().out
    assert "not in this run's selection" in out
    assert code == 1


def test_a_broken_expectation_file_stops_before_any_device_is_touched(base, tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text('devices: {a: {ports: {"1/1": {opr: up}}}}\n', encoding="utf-8")
    code = tt("verify", *base, "--expect", str(bad), "--no-log")
    assert code != 0
    assert "unknown key" in capsys.readouterr().err


def test_dry_run_prints_the_commands_and_connects_to_nothing(inventory, capsys):
    code = tt("run", "-i", str(inventory), "-d", LAB[0], "-c", "show mlt", "--dry-run", "--no-log")
    out = capsys.readouterr().out
    assert "would be sent" in out
    assert "show mlt" in out
    # The session-setup commands are part of the honest answer.
    assert "enable" in out
    assert code == 0


def test_run_parses_into_one_table_across_switches(base, capsys):
    code = tt(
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
    tt(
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
    assert tt("run", *base, "-c", "config terminal", "--no-log") != 0
    assert "refused" in capsys.readouterr().err


def test_run_rejects_two_commands_in_one_string(base, capsys):
    assert tt("run", *base, "-c", "show mlt; reset", "--no-log") != 0
    assert "refused" in capsys.readouterr().err


def test_run_lists_what_parse_understands(capsys):
    assert tt("run", "--parsable") == 0
    assert "show mlt" in capsys.readouterr().out


def test_dns_resolves_and_exits_nonzero_on_a_failure(capsys):
    # .invalid is reserved by RFC 2606 and never resolves, on any resolver.
    code = tt("dns", "localhost", "no-such-host.invalid")
    out = capsys.readouterr().out
    assert "localhost" in out
    assert code == 1


def test_dns_writes_csv(tmp_path, capsys):
    tt("dns", "localhost", "--csv", str(tmp_path / "out.csv"), "-q")
    capsys.readouterr()
    text = (tmp_path / "out.csv").read_text()
    assert text.startswith("query,")
    assert "localhost" in text


def test_dns_json_output_parses(capsys):
    tt("dns", "localhost", "--json")
    doc = json.loads(capsys.readouterr().out)
    assert doc[0]["query"] == "localhost"


def test_an_unknown_check_group_names_the_known_ones(base, capsys):
    assert tt("health", *base, "--groups", "nope", "--no-log") != 0
    assert "unknown check group" in capsys.readouterr().err


# --- tt where -------------------------------------------------------------


def test_where_finds_nothing_for_an_unknown_mac(base, capsys):
    code = tt("where", *base, "--site", "lab", "--no-log", "aa:bb:cc:dd:ee:ff")
    out = capsys.readouterr().out
    assert "NOT FOUND" in out
    assert code == 2


def test_where_reports_a_fabric_sighting_as_a_direction(base, capsys):
    code = tt("where", *base, "--site", "lab", "--no-log", "0c:e7:42:7f:01:01")
    out = capsys.readouterr().out
    assert "DIRECTION ONLY" in out
    assert "fe-02" in out
    # The exit code must not say "found": nothing was located.
    assert code != 0


def test_where_accepts_a_mac_in_any_spelling(base, capsys):
    tt("where", *base, "--site", "lab", "--no-log", "0ce7.427f.0101")
    assert "0c:e7:42:7f:01:01" in capsys.readouterr().out


def test_where_resolves_an_ip_through_arp_and_names_the_switch(base, capsys):
    tt("where", *base, "--site", "lab", "--no-log", "192.168.255.2")
    out = capsys.readouterr().out
    assert "0c:e7:42:7f:01:01" in out
    assert "ARP:" in out


def test_where_says_when_an_ip_has_no_arp_entry(base, capsys):
    tt("where", *base, "--site", "lab", "--no-log", "10.99.99.99")
    assert "no ARP entry" in capsys.readouterr().out


def test_where_locates_a_dual_homed_endpoint_on_an_lacp_pair(base, capsys):
    code = tt(
        "where", *base, "-d", "prod-vsp7520-fe9.4.2-isid-fdb", "--no-log", "48:df:37:2a:12:9b"
    )
    out = capsys.readouterr().out
    assert "FOUND" in out
    assert "MLT-408" in out
    assert code == 0


def test_where_reads_the_file_and_the_arguments(base, tmp_path, capsys):
    listing = tmp_path / "macs.txt"
    listing.write_text("# a pasted column\n0ce7.427f.0101  some label\n", encoding="utf-8")
    tt("where", *base, "--site", "lab", "--no-log", "-f", str(listing), "aa:bb:cc:dd:ee:ff")
    out = capsys.readouterr().out
    assert "2 target(s)" in out
    # The comment and the trailing label are stripped, the MAC survives.
    assert "0c:e7:42:7f:01:01" in out
    assert "some label" not in out
    assert "aa:bb:cc:dd:ee:ff" in out


def test_where_needs_something_to_look_for(base, capsys):
    assert tt("where", *base, "--site", "lab", "--no-log") != 0
    assert "nothing to look for" in capsys.readouterr().err


def test_where_does_not_ask_for_arp_when_only_macs_were_given(inventory, capsys):
    tt(
        "where",
        "-i",
        str(inventory),
        "-d",
        LAB[0],
        "--dry-run",
        "--no-log",
        "00:11:22:33:44:55",
    )
    assert "show ip arp" not in capsys.readouterr().out


# --- tt diff --------------------------------------------------------------


def snapshot_at(tmp_path, base, capsys, label):
    assert tt("snap", *base, "--site", "lab", "--label", label, "-o", str(tmp_path / label)) == 0
    capsys.readouterr()
    (run_dir,) = list((tmp_path / label).iterdir())
    return run_dir / "snapshot.json"


def test_diff_of_a_snapshot_with_itself_is_identical(base, tmp_path, capsys):
    snap = snapshot_at(tmp_path, base, capsys, "pre")
    code = tt("diff", str(snap), str(snap))
    out = capsys.readouterr().out
    assert "RESULT: IDENTICAL" in out
    assert code == 0


def test_diff_reports_a_change_and_exits_one(base, tmp_path, capsys):
    snap = snapshot_at(tmp_path, base, capsys, "pre")
    doc = json.loads(snap.read_text())
    doc["label"] = "post"
    doc["devices"][LAB[0]]["facts"]["vlans"].append({"vlan_id": 999, "name": "new-service"})
    after = tmp_path / "after.json"
    after.write_text(json.dumps(doc))
    code = tt("diff", str(snap), str(after))
    out = capsys.readouterr().out
    assert "RESULT: CHANGED" in out
    assert "new-service" in out
    assert code == 1


def test_diff_refuses_a_snapshot_of_an_unknown_schema(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema": 99, "devices": {}}')
    assert tt("diff", str(bad), str(bad)) != 0
    assert "schema" in capsys.readouterr().err


def test_diff_refuses_something_that_is_not_a_snapshot(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"hello": 1}')
    assert tt("diff", str(bad), str(bad)) != 0
    assert "not a snapshot" in capsys.readouterr().err


def test_diff_needs_two_sides(base, tmp_path, capsys):
    snap = snapshot_at(tmp_path, base, capsys, "pre")
    assert tt("diff", str(snap)) != 0
    assert "--now" in capsys.readouterr().err


def test_diff_refuses_both_after_and_now(base, tmp_path, capsys):
    snap = snapshot_at(tmp_path, base, capsys, "pre")
    assert tt("diff", str(snap), str(snap), "--now") != 0
    assert "do not also give AFTER" in capsys.readouterr().err


def test_diff_now_reads_the_switches_again(base, tmp_path, capsys):
    snap = snapshot_at(tmp_path, base, capsys, "pre")
    code = tt("diff", str(snap), "--now", *base, "--site", "lab", "--no-log")
    out = capsys.readouterr().out
    assert "RESULT: IDENTICAL" in out
    assert code == 0


def test_diff_now_with_a_narrower_read_is_incomplete_not_a_pile_of_removals(base, tmp_path, capsys):
    snap = snapshot_at(tmp_path, base, capsys, "pre")
    code = tt("diff", str(snap), "--now", *base, "--site", "lab", "--no-log", "--groups", "ports")
    out = capsys.readouterr().out
    assert "NOT COMPARABLE" in out
    assert "RESULT: INCOMPLETE" in out
    assert code == 2


def test_diff_lists_its_groups(capsys):
    assert tt("diff", "--groups-list") == 0
    out = capsys.readouterr().out
    assert "port_states" in out
    assert "needs --with" in out


def test_diff_rejects_an_unknown_group(base, tmp_path, capsys):
    snap = snapshot_at(tmp_path, base, capsys, "pre")
    assert tt("diff", str(snap), str(snap), "--only", "nope") != 0
    assert "unknown fact group" in capsys.readouterr().err


# --- tt preflight ---------------------------------------------------------


def test_preflight_runs_and_reports(base, capsys):
    code = tt("preflight", *base, "--site", "lab", "--no-log")
    out = capsys.readouterr().out
    assert "tt preflight" in out
    assert "RESULT:" in out
    assert code in (0, 1, 2)


def test_preflight_checks_the_target_release_is_on_the_box(base, capsys):
    tt("preflight", *base, "--site", "lab", "--no-log", "--to", "9.9.9.9")
    out = capsys.readouterr().out
    assert "9.9.9.9 is not among the releases" in out
    assert "copy it before the window" in out


def test_preflight_names_free_space_as_unchecked(base, capsys):
    tt("preflight", *base, "--site", "lab", "--no-log")
    assert "free space on flash: not checked" in capsys.readouterr().out


def test_preflight_flags_an_smlt_with_no_vist(base, capsys):
    tt("preflight", *base, "-d", LAB[0], "--no-log")
    assert "no peer to carry them" in capsys.readouterr().out


# --- selection ------------------------------------------------------------


def test_list_prints_the_selection_and_reads_nothing(inventory, capsys):
    # No --offline and no credentials: if it touched a device this would hang
    # or fail, so passing proves it stopped at the inventory.
    code = tt("health", "-i", str(inventory), "--site", "lab", "--list")
    out = capsys.readouterr().out
    assert "4 switch(es) selected" in out
    assert LAB[0] in out
    assert code == 0


def test_a_device_list_can_come_from_a_file(inventory, tmp_path, capsys):
    listing = tmp_path / "hosts.txt"
    listing.write_text(f"# the window list\n{LAB[0]}\n{LAB[3]}  # the odd one\n", encoding="utf-8")
    tt("health", "-i", str(inventory), "-d", f"@{listing}", "--list")
    out = capsys.readouterr().out
    assert "2 switch(es) selected" in out
    assert LAB[1] not in out


def test_a_missing_device_file_says_so(inventory, tmp_path, capsys):
    assert tt("health", "-i", str(inventory), "-d", f"@{tmp_path / 'nope.txt'}", "--list") != 0
    assert "no such file" in capsys.readouterr().err


def test_where_needs_a_key_and_a_value(inventory, capsys):
    assert tt("health", "-i", str(inventory), "--where", "nokey", "--list") != 0
    assert "KEY=VALUE" in capsys.readouterr().err


def test_exclude_drops_switches_from_the_selection(inventory, capsys):
    tt("health", "-i", str(inventory), "--site", "lab", "--exclude", "*fe-04", "--list")
    out = capsys.readouterr().out
    assert "3 switch(es) selected" in out
    assert LAB[3] not in out


def test_snap_suggests_a_diff_command_that_keeps_the_whole_selection(base, tmp_path, capsys):
    # A suggested command that drops half the filter reads as correct and
    # selects something else.
    tt(
        "snap",
        *base,
        "--site",
        "lab",
        "--exclude",
        "*fe-04",
        "--label",
        "pre",
        "-o",
        str(tmp_path / "runs"),
    )
    out = capsys.readouterr().out
    assert "tt diff pre --now" in out
    assert "--site lab" in out
    assert "--exclude '*fe-04'" in out, "a glob must be quoted or the shell expands it"
    assert f"-o {tmp_path / 'runs'}" in out


def test_diff_finds_the_snapshot_by_its_label(base, tmp_path, capsys):
    runs = tmp_path / "runs"
    tt("snap", *base, "--site", "lab", "--label", "pre", "-o", str(runs))
    capsys.readouterr()
    code = tt("diff", "pre", "--now", *base, "--site", "lab", "--no-log", "-o", str(runs))
    assert "RESULT: IDENTICAL" in capsys.readouterr().out
    assert code == 0


def test_diff_says_which_labels_exist_when_the_one_given_does_not(base, tmp_path, capsys):
    runs = tmp_path / "runs"
    tt("snap", *base, "--site", "lab", "--label", "pre", "-o", str(runs))
    capsys.readouterr()
    assert tt("diff", "nope", "--now", *base, "--site", "lab", "-o", str(runs)) != 0
    err = capsys.readouterr().err
    assert "pre" in err
    assert "2026" not in err, "the timestamp is not part of the label"


@pytest.mark.parametrize("tool", ["health", "preflight", "verify"])
def test_every_reading_command_accepts_the_flag_its_own_report_advises(tool: str) -> None:
    """`--allow-skips` has to exist wherever that advice is printed.

    All three print "Fix the gaps, or accept them deliberately with
    --allow-skips" when a check could not run. It was registered on `verify`
    alone, so on the other two the tool's own suggestion came back as
    `unrecognized arguments: --allow-skips`.
    """
    argv = [tool, "--allow-skips", "--list", "-i", str(CAPTURES.parent / "does-not-matter.yaml")]
    if tool == "verify":
        argv += ["--expect", "x.yaml"]
    # argparse exits 2 on an unrecognised flag before anything runs, which is
    # exactly the bug. Anything else means the flag was accepted.
    parsed = build_parser().parse_args(argv)
    assert parsed.allow_skips is True, f"tt {tool} advises a flag it does not accept"


def test_a_skip_accepted_on_purpose_does_not_read_as_an_unqualified_pass() -> None:
    """Accepting a gap must still say the gap was there.

    `--allow-skips` is an informed decision, not an eraser: the report names
    every check that did not run and the verdict line says how many were
    accepted, so a pasted result cannot read as "everything was checked".
    """
    result = RunResult(tool="tt health", label="t", started_at="2026-01-01T00:00:00+00:00")
    device = DeviceResult("sw1", True, None, [])
    device.findings = [
        Finding("sw1", "isis", "adjacencies", "all_up", Status.SKIP, "not checked: no capture"),
        Finding("sw1", "ports", "1/1", "oper", Status.PASS, "up"),
    ]
    result.devices.append(device)

    result.allow_skips = False
    assert result.verdict == "INCOMPLETE"
    assert result.exit_code == 2

    result.allow_skips = True
    assert result.verdict == "PASS"
    assert result.exit_code == 0
    text = report.terminal(result)
    assert "--allow-skips" in text, "an accepted gap must still be named as accepted"
    assert "not checked" in text


# --- parse warnings, which are harvested last for a reason -------------------


def test_a_short_parse_in_a_cross_device_table_still_reaches_the_report(tmp_path, capsys):
    """`show isis spbm nick-name` is read by `health_fabric` and nothing else.

    `Facts.records()` parses on first access and records its warning there, so
    the harvest has to happen after *every* check. It used to run right after
    the per-device checks, which meant a short parse of any table only a
    cross-device rule reads was collected into a list nobody looked at again.
    Verified both ways before this test was written: 0 notes before, 1 after.

    A short parse is not fatal - the rows that did parse are still true - but a
    table missing three rows and a switch missing three rows look identical to
    every check downstream, which is the whole reason this channel exists.
    """
    from .conftest import FABRIC4

    # Two devices, because the rule that reads this table is the duplicate
    # nickname check and it needs a second switch to compare against. With one
    # device nothing parses the table at all, and no warning exists to lose.
    captures = tmp_path / "captures"
    captures.mkdir()
    for device in FABRIC4:
        dst = captures / device
        dst.mkdir()
        for f in (CAPTURES / device).iterdir():
            (dst / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    nicknames = captures / FABRIC4[0] / "show_isis_spbm_nick-name.txt"
    lines = nicknames.read_text(encoding="utf-8").split("\n")
    at = next(n for n, line in enumerate(lines) if line.startswith("0c29.e92f"))
    lines.insert(at, "this-is-not-an-lsp-id")
    nicknames.write_text("\n".join(lines), encoding="utf-8")

    inventory = tmp_path / "inv.yaml"
    inventory.write_text(
        "devices:\n"
        + "".join(f"  {d}: {{hostname: 10.0.0.1, platform: voss, site: lab}}\n" for d in FABRIC4),
        encoding="utf-8",
    )

    tt("health", "-i", str(inventory), "--offline", str(captures), "--no-log", "-v")
    out = capsys.readouterr().out
    assert "not understood by the parser" in out
    assert "show isis spbm nick-name" in out
