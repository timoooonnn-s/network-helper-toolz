"""`tt where` following a direction to the switch it names, and no further.

The case these are built on is real. On the dojo fabric4 pair, fe-01 learned
00:50:79:66:68:07 over the fabric from `fe-02`, and fe-02 has it on its own
port 1/4. Select only fe-01 and the honest answer used to be "look at fe-02".
The fabric already named the switch, so tt reads it. It reads that switch
only, never a sweep.

The other half is what must NOT happen: a name that matches nothing, or two
things, is not guessed at, and the limits hold.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fabric_weft.session import Platform

from telltale.core.inventory import Node
from telltale.tools.locate.follow import find_node

from .conftest import CAPTURES, FABRIC4, LAB
from .test_cli import tt

#: fe-01 learns this over the fabric from fe-02; fe-02 has it on port 1/4.
MAC = "00:50:79:66:68:07"


def inventory(tmp_path: Path, *lines: str) -> list[str]:
    p = tmp_path / "inventory.yaml"
    p.write_text("devices:\n" + "".join(f"  {line}\n" for line in lines), encoding="utf-8")
    return ["-i", str(p), "--offline", str(CAPTURES), "--no-log", "-d", FABRIC4[0]]


FE01 = f"{FABRIC4[0]}: {{hostname: 10.0.0.1, platform: voss, site: dojo, data: {{sysname: fe-01}}}}"
FE02 = f"{FABRIC4[1]}: {{hostname: 10.0.0.2, platform: voss, site: dojo, data: {{sysname: fe-02}}}}"


@pytest.fixture
def pair(tmp_path: Path) -> list[str]:
    return inventory(tmp_path, FE01, FE02)


# --- following ------------------------------------------------------------


def test_a_fabric_direction_is_followed_to_the_port(pair, capsys):
    code = tt("where", *pair, MAC)
    out = capsys.readouterr().out
    assert "FOUND" in out
    assert f"on {FABRIC4[1]} port 1/4" in out
    assert "1 more followed" in out
    assert f"learned it over the fabric from fe-02 -> read {FABRIC4[1]}" in out
    assert code == 0


def test_no_follow_reads_only_the_selection(pair, capsys):
    code = tt("where", *pair, "--no-follow", MAC)
    out = capsys.readouterr().out
    assert "DIRECTION ONLY" in out
    assert "followed" not in out
    assert code != 0


@pytest.mark.parametrize("flag", ["--max-hops", "--follow-limit"])
def test_a_limit_of_zero_is_the_same_as_no_follow(pair, capsys, flag):
    tt("where", *pair, flag, "0", MAC)
    assert "DIRECTION ONLY" in capsys.readouterr().out


def test_a_negative_limit_is_refused(pair, capsys):
    assert tt("where", *pair, "--max-hops", "-1", MAC) != 0
    assert "cannot be negative" in capsys.readouterr().err


def test_exclude_still_wins_over_a_pointer(pair, capsys):
    tt("where", *pair, "--exclude", "*fe-02", MAC)
    out = capsys.readouterr().out
    assert "DIRECTION ONLY" in out
    assert "is excluded by --exclude" in out


def test_a_switch_already_in_the_selection_is_not_read_twice(tmp_path, capsys):
    args = inventory(tmp_path, FE01, FE02)
    tt("where", *args, "-d", FABRIC4[1], MAC)
    out = capsys.readouterr().out
    assert "2 switch(es) read ·" in out
    assert "more followed" not in out
    assert "followed:" not in out


def test_a_dry_run_says_it_may_follow_without_knowing_where(pair, capsys):
    tt("where", *pair[:2], "--dry-run", "--no-log", "-d", FABRIC4[0], MAC)
    out = capsys.readouterr().out
    assert "at most 10 more switch(es)" in out


# --- what is never guessed -------------------------------------------------


def test_a_pointer_that_matches_nothing_says_how_to_fix_the_inventory(tmp_path, capsys):
    # Inventory name and system name differ, and nothing says they are the same.
    args = inventory(
        tmp_path,
        f"{FABRIC4[0]}: {{hostname: 10.0.0.1, platform: voss}}",
        f"{FABRIC4[1]}: {{hostname: 10.0.0.2, platform: voss}}",
    )
    tt("where", *args, MAC)
    out = capsys.readouterr().out
    assert "DIRECTION ONLY" in out
    assert "not followed" in out
    assert "sysname: fe-02" in out


def test_two_switches_with_the_same_system_name_are_not_guessed_between(tmp_path, capsys):
    # The lab6 four reuse fe-01..04, as labs do. With no site to tell them
    # apart there is no honest choice.
    args = inventory(
        tmp_path,
        f"{FABRIC4[0]}: {{hostname: 10.0.0.1, platform: voss}}",
        f"{FABRIC4[1]}: {{hostname: 10.0.0.2, platform: voss, data: {{sysname: fe-02}}}}",
        f"{LAB[1]}: {{hostname: 10.0.0.3, platform: voss, data: {{sysname: fe-02}}}}",
    )
    tt("where", *args, MAC)
    out = capsys.readouterr().out
    assert "DIRECTION ONLY" in out
    assert "does not guess" in out


def test_the_same_site_settles_a_shared_system_name(tmp_path, capsys):
    args = inventory(
        tmp_path,
        FE01,
        FE02,
        f"{LAB[1]}: {{hostname: 10.0.0.3, platform: voss, site: lab, data: {{sysname: fe-02}}}}",
    )
    assert tt("where", *args, MAC) == 0
    assert f"on {FABRIC4[1]} port 1/4" in capsys.readouterr().out


def test_an_ers_pointer_is_named_and_not_read(tmp_path, capsys):
    args = inventory(
        tmp_path,
        FE01,
        f"{FABRIC4[1]}: {{hostname: 10.0.0.2, platform: ers, data: {{sysname: fe-02}}}}",
    )
    tt("where", *args, MAC)
    out = capsys.readouterr().out
    assert "cannot read an ERS forwarding table" in out
    assert "more followed" not in out


def test_a_followed_switch_that_cannot_be_read_is_incomplete(tmp_path, capsys):
    # In the inventory, but with nothing captured: offline, that is unreachable.
    args = inventory(tmp_path, FE01, "fe-02: {hostname: 10.0.0.2, platform: voss}")
    code = tt("where", *args, MAC)
    out = capsys.readouterr().out
    assert "fe-02 could not be read" in out
    assert code == 2


# --- the limits -----------------------------------------------------------


def test_the_follow_limit_stops_reading_and_says_what_it_skipped(tmp_path, capsys):
    # fe-01 points at fe-02 for one MAC and fe-04 points at fe-03 for another:
    # two pointers, and a limit of one.
    names = {LAB[i]: f"fe-0{i + 1}" for i in range(4)}
    lines = [
        f"{k}: {{hostname: 10.0.0.1, platform: voss, data: {{sysname: {v}}}}}"
        for k, v in names.items()
    ]
    p = tmp_path / "inventory.yaml"
    p.write_text("devices:\n" + "".join(f"  {line}\n" for line in lines), encoding="utf-8")
    base = ["-i", str(p), "--offline", str(CAPTURES), "--no-log", "-d", LAB[0], "-d", LAB[3]]
    tt("where", *base, "--follow-limit", "1", "0c:e7:42:7f:01:01", "0c:bc:fa:d2:01:01")
    out = capsys.readouterr().out
    assert "1 more followed" in out
    assert "follow limit of 1" in out


# --- name matching --------------------------------------------------------


def node(name: str, sysname: str | None = None, site: str | None = None) -> Node:
    data = {"sysname": sysname} if sysname else {}
    return Node(name, "192.0.2.1", Platform.VOSS, site=site, data=data)


@pytest.mark.parametrize("pointer", ["dc1-leaf-7", "DC1-LEAF-7", "dc1-leaf-7.example.net"])
def test_a_name_matches_ignoring_case_and_domain(pointer):
    found, _ = find_node(pointer, [node("dc1-leaf-7")])
    assert found is not None


def test_a_dotted_name_is_not_cut_at_its_first_dot():
    # `fe-9.4-lab-fe-02` is one name, not `fe-9` in domain `4-lab-fe-02`.
    found, _ = find_node("fe-9", [node("fe-9.4-lab-fe-02")])
    assert found is None


def test_a_sysname_key_maps_the_switchs_name_to_the_inventorys():
    found, _ = find_node("fe-02", [node("dc1-core-2", sysname="fe-02")])
    assert found is not None and found.name == "dc1-core-2"


def test_an_address_matches_the_inventory_host():
    found, _ = find_node("192.0.2.1", [node("dc1-core-2")])
    assert found is not None


def test_a_followed_switch_that_holds_it_as_its_own_says_so(tmp_path, capsys):
    # lab6 fe-04 learns 0c:bc:fa:d2:01:01 over the fabric from fe-03, and fe-03
    # holds it as `self`. "Look at fe-03" after fe-03 has answered would send
    # someone to a switch that has already said everything it knows.
    lines = [
        f"{LAB[i]}: {{hostname: 10.0.0.1, platform: voss, data: {{sysname: fe-0{i + 1}}}}}"
        for i in range(4)
    ]
    p = tmp_path / "inventory.yaml"
    p.write_text("devices:\n" + "".join(f"  {line}\n" for line in lines), encoding="utf-8")
    base = ["-i", str(p), "--offline", str(CAPTURES), "--no-log", "-d", LAB[3]]
    tt("where", *base, "0c:bc:fa:d2:01:01")
    out = capsys.readouterr().out
    assert f"{LAB[2]}'s own address" in out
    assert "Look there" not in out
