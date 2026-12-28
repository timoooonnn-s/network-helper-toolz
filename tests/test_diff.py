"""`tt diff`: the comparison, and the two things it refuses to call a change."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from telltale.tools.snapdiff.compare import Kind, compare, compare_device


def snapshot(**devices: Any) -> dict[str, Any]:
    return {
        "schema": 1,
        "label": "test",
        "taken_at": "2026-12-26T10:00:00+00:00",
        "devices": {name: {"reachable": True, "facts": facts} for name, facts in devices.items()},
    }


@pytest.fixture
def before() -> dict[str, Any]:
    return snapshot(
        sw1={
            "port_states": [
                {"port": "1/1", "admin_up": True, "oper_up": True, "changed_at": "t0"},
                {"port": "1/2", "admin_up": True, "oper_up": True, "changed_at": "t0"},
            ],
            "mlts": [{"mlt_id": 10, "name": "uplink", "members": ["1/6", "1/7"]}],
            "vlans": [{"vlan_id": 735, "name": "service-a"}],
            "sys_info": {"chassis": "VSP-7254XSQ", "uptime": 100},
            "arp_entries": [
                {"vrf": "GlobalRouter", "ip_address": "10.0.0.1", "mac": "aa", "ttl_seconds": 100}
            ],
        }
    )


# --- the refusals ---------------------------------------------------------


def test_a_group_read_on_one_side_only_is_not_a_page_of_removals(before):
    after = copy.deepcopy(before)
    del after["devices"]["sw1"]["facts"]["arp_entries"]
    diff = compare(before, after)
    assert diff.changes == []
    assert [g for _, g, _ in diff.incomparable] == ["arp_entries"]
    assert "would otherwise look removed" in diff.incomparable[0][2]
    assert diff.verdict == "INCOMPLETE"


def test_a_device_in_one_snapshot_only_is_a_gap_not_a_change(before):
    after = copy.deepcopy(before)
    after["devices"]["sw2"] = after["devices"]["sw1"]
    diff = compare(before, after)
    assert diff.only_after == ["sw2"]
    assert diff.changes == []
    assert diff.verdict == "INCOMPLETE"


def test_an_unreachable_device_is_not_compared(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["reachable"] = False
    diff = compare(before, after)
    assert diff.devices_compared == []
    assert diff.incomparable[0][2] == "not reachable in the after snapshot"


# --- verdicts -------------------------------------------------------------


def test_identical_snapshots_are_identical(before):
    diff = compare(before, copy.deepcopy(before))
    assert diff.verdict == "IDENTICAL"
    assert diff.exit_code == 0


def test_a_change_is_exit_one(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["vlans"].append({"vlan_id": 999, "name": "new"})
    diff = compare(before, after)
    assert diff.verdict == "CHANGED"
    assert diff.exit_code == 1


def test_a_gap_with_changes_still_reports_the_changes(before):
    after = copy.deepcopy(before)
    del after["devices"]["sw1"]["facts"]["arp_entries"]
    after["devices"]["sw1"]["facts"]["vlans"].append({"vlan_id": 999, "name": "new"})
    diff = compare(before, after)
    assert diff.verdict == "CHANGED"
    assert diff.incomparable


# --- what it reports ------------------------------------------------------


def test_a_port_going_down_is_reported_with_its_fields(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["port_states"][1]["oper_up"] = False
    (change,) = compare(before, after).changes
    assert change.kind is Kind.CHANGED
    assert change.key == "1/2"
    assert str(change.fields[0]) == "oper_up: true -> false"


def test_a_port_that_flapped_is_reported_even_though_the_state_matches(before):
    # Same oper_up, different changed_at: it went down and came back between
    # the two reads. This is one of the most useful things the tool can say, so
    # `changed_at` is deliberately not treated as noise.
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["port_states"][0]["changed_at"] = "t1"
    (change,) = compare(before, after).changes
    assert change.fields[0].name == "changed_at"


def test_a_clock_that_always_moves_is_not_reported(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["sys_info"]["uptime"] = 9999
    after["devices"]["sw1"]["facts"]["arp_entries"][0]["ttl_seconds"] = 42
    assert compare(before, after).changes == []


def test_a_real_change_next_to_a_clock_still_shows(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["sys_info"]["uptime"] = 9999
    after["devices"]["sw1"]["facts"]["sys_info"]["chassis"] = "VSP-7400"
    (change,) = compare(before, after).changes
    assert [f.name for f in change.fields] == ["chassis"]


def test_an_mlt_losing_a_member_is_reported(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["mlts"][0]["members"] = ["1/6"]
    (change,) = compare(before, after).changes
    assert str(change.fields[0]) == "members: 1/6, 1/7 -> 1/6"


def test_an_added_row_is_described_so_the_line_reads(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["vlans"].append({"vlan_id": 999, "name": "new-service"})
    (change,) = compare(before, after).changes
    assert change.kind is Kind.ADDED
    assert change.key == "999"
    assert "new-service" in change.line


def test_a_removed_row_is_reported_as_removed(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["vlans"] = []
    (change,) = compare(before, after).changes
    assert change.kind is Kind.REMOVED
    assert change.line.startswith("- 735")


def test_rows_are_paired_by_key_not_by_position(before):
    # The switch does not promise an order, and a reordered table must not read
    # as every row having changed.
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["port_states"].reverse()
    assert compare(before, after).changes == []


def test_a_single_record_group_is_compared_field_wise(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["sys_info"]["chassis"] = "VSP-7400"
    (change,) = compare(before, after).changes
    assert change.group == "sys_info"
    assert change.key == "sys_info"


# --- filtering ------------------------------------------------------------


def test_only_the_asked_groups_are_compared(before):
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["vlans"].append({"vlan_id": 999, "name": "new"})
    after["devices"]["sw1"]["facts"]["port_states"][0]["oper_up"] = False
    changes, _ = compare_device(
        "sw1",
        before["devices"]["sw1"]["facts"],
        after["devices"]["sw1"]["facts"],
        groups=frozenset({"port_states"}),
    )
    assert {c.group for c in changes} == {"port_states"}


def test_changed_devices_lists_only_the_ones_that_changed(before):
    before["devices"]["sw2"] = copy.deepcopy(before["devices"]["sw1"])
    after = copy.deepcopy(before)
    after["devices"]["sw1"]["facts"]["vlans"] = []
    diff = compare(before, after)
    assert diff.changed_devices == ["sw1"]
    assert "sw2" in diff.devices_compared


# --- finding the snapshot -------------------------------------------------


def run_dir(root, name: str):
    """A run directory as `tt snap` would leave it."""
    d = root / name
    d.mkdir(parents=True)
    (d / "snapshot.json").write_text('{"schema": 1, "devices": {}}', encoding="utf-8")
    return d


def test_a_label_finds_the_snapshot_so_nobody_pastes_a_path(tmp_path):
    from pathlib import Path

    from telltale.tools.snapdiff.cli import resolve_snapshot

    runs = tmp_path / "runs"
    want = run_dir(runs, "2026-12-26T2231Z-snap-pre")
    run_dir(runs, "2026-12-26T2300Z-snap-post")
    assert resolve_snapshot(Path("pre"), runs) == want / "snapshot.json"


def test_the_newest_snapshot_with_that_label_wins(tmp_path):
    from pathlib import Path

    from telltale.tools.snapdiff.cli import resolve_snapshot

    runs = tmp_path / "runs"
    run_dir(runs, "2026-12-25T1000Z-snap-pre")
    newer = run_dir(runs, "2026-12-26T1000Z-snap-pre")
    assert resolve_snapshot(Path("pre"), runs) == newer / "snapshot.json"


def test_last_means_the_most_recent_whatever_it_is_called(tmp_path):
    from pathlib import Path

    from telltale.tools.snapdiff.cli import resolve_snapshot

    runs = tmp_path / "runs"
    run_dir(runs, "2026-12-25T1000Z-snap-pre")
    newest = run_dir(runs, "2026-12-26T1000Z-health-")
    assert resolve_snapshot(Path("last"), runs) == newest / "snapshot.json"


def test_a_path_still_works(tmp_path):

    from telltale.tools.snapdiff.cli import resolve_snapshot

    runs = tmp_path / "runs"
    d = run_dir(runs, "2026-12-26T2231Z-snap-pre")
    assert resolve_snapshot(d / "snapshot.json", runs) == d / "snapshot.json"
    assert resolve_snapshot(d, runs) == d / "snapshot.json"


def test_an_unknown_label_lists_the_real_ones_without_the_timestamp(tmp_path):
    from pathlib import Path

    from telltale.tools.snapdiff.cli import resolve_snapshot

    runs = tmp_path / "runs"
    run_dir(runs, "2026-12-26T2231Z-snap-pre-change")
    with pytest.raises(SystemExit) as exc:
        resolve_snapshot(Path("nope"), runs)
    # The stamp has hyphens of its own, so a naive split reports 'snap-pre-change'.
    assert "pre-change" in str(exc.value)
    assert "2026" not in str(exc.value)


# --- the counters, which are the reason to read anything twice ---------------


def test_a_rising_error_counter_is_a_change_and_not_noise():
    """FCS 0 -> 4821 across a change window is the finding, not the noise.

    Every field of `port_errors` is a counter, so it is tempting to put the
    group in `NOISE` - which would delete the one thing reading it twice is for.
    A single absolute count is a question; a count that moved during the window
    is a verdict. On VOSS the CRC errors are the `fcs` column.
    """
    before = {"port_errors": [{"port": "1/3", "fcs": 0, "align": 0}]}
    after = {"port_errors": [{"port": "1/3", "fcs": 4821, "align": 3}]}
    (changes, _) = compare_device("sw1", before, after)
    (change,) = changes
    assert change.kind is Kind.CHANGED
    assert change.group == "port_errors"
    assert change.key == "1/3"
    assert "fcs: 0 -> 4821" in change.line


def test_vlacp_going_down_is_a_change():
    """A path that stopped answering during the window, which nothing else sees."""
    row = {"port": "1/1", "admin_enabled": True, "oper_enabled": True, "port_state": "UP"}
    before = {"vlacp_ports": [row]}
    after = {"vlacp_ports": [{**row, "oper_enabled": False, "port_state": "DOWN"}]}
    (changes, _) = compare_device("sw1", before, after)
    (change,) = changes
    assert change.kind is Kind.CHANGED
    assert "oper_enabled" in change.line and "port_state" in change.line


def test_free_space_falling_is_a_change():
    """What an upgrade consumes, which is why the group is stored at all."""
    before = {"flash": {"free_bytes": 6_060_000_000, "total_bytes": 6_260_000_000}}
    after = {"flash": {"free_bytes": 1_200_000_000, "total_bytes": 6_260_000_000}}
    (changes, _) = compare_device("sw1", before, after)
    (change,) = changes
    assert change.kind is Kind.CHANGED
    assert "free_bytes" in change.line
