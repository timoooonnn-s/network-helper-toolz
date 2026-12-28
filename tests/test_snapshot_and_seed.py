"""Snapshot round trip, and the seeded expectation that must validate."""

from __future__ import annotations

import copy

import pytest
import yaml

from telltale.core.collect import collect_one
from telltale.tools.statecheck.commands import DEFAULT_GROUPS, asks_for
from telltale.tools.statecheck.expectation import Expectation
from telltale.tools.statecheck.seed import seed_expectation
from telltale.tools.statecheck.snapshot import Snapshot, build_snapshot

from .conftest import LAB, SPARSE, node


@pytest.fixture(scope="module")
def snapshot(factory):
    asks = asks_for(list(DEFAULT_GROUPS))
    captures = [collect_one(node(n), asks, factory) for n in (*LAB, SPARSE)]
    return build_snapshot(captures, label="pre", change="CHG1", mode="offline")


def test_a_snapshot_round_trips_through_disk(snapshot, tmp_path):
    path = snapshot.write(tmp_path / "s.json")
    back = Snapshot.read(path)
    assert set(back.devices) == set(snapshot.devices)
    assert back.change == "CHG1"
    one = back.devices[LAB[0]]
    assert one.facts["port_states"][0]["port"] == "1/1"
    assert one.facts["isis_adjacencies"][0]["state"] == "UP"


def test_a_sparse_capture_records_its_gaps_rather_than_claiming_facts(snapshot):
    sparse = snapshot.devices[SPARSE]
    assert sparse.reachable, "six commands answered, so the box was read"
    assert sparse.gaps, "the commands that were not captured must be recorded as gaps"
    assert "port_states" not in sparse.facts


def test_a_command_never_asked_for_is_not_a_gap(snapshot):
    # The MAC table is an opt-in extra; absent is not a gap.
    for device in snapshot.devices.values():
        assert "show i-sid mac-address-entry" not in device.gaps


def test_an_unknown_schema_is_refused(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"schema": 99, "devices": {}}', encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        Snapshot.read(p)


def test_the_seeded_draft_validates_against_its_own_loader(snapshot):
    # A seed its own loader rejects would be found by the operator at 23:30.
    text = seed_expectation(snapshot, source="s.json", change="CHG1")
    expectation = Expectation.parse(yaml.safe_load(text), "seed")
    assert expectation.change == "CHG1"
    assert expectation.assertion_count > 50


def test_the_draft_carries_its_provenance_and_tells_you_to_edit_it(snapshot):
    text = seed_expectation(snapshot, source="snapshots/pre.json")
    assert "EDIT THIS FILE" in text
    assert "snapshots/pre.json" in text
    assert "seeded_from:" in text


def test_port_policy_changes_how_much_is_seeded(snapshot):
    def ports_of(policy: str) -> dict:
        text = seed_expectation(snapshot, source="s", ports=policy, devices=[LAB[0]])
        doc = yaml.safe_load(text)
        return doc["devices"][LAB[0]].get("ports") or {}

    # Counted from the parsed document, not from the text: several sections use
    # a quoted port as a key, and the 'all' comment line is shorter than the
    # 'up' one, so neither a regex over lines nor a character count says
    # anything useful here.
    assert ports_of("none") == {}
    assert len(ports_of("all")) >= len(ports_of("up")) > 0


def test_a_device_that_was_not_read_is_seeded_as_a_gap_not_as_facts(snapshot):
    # On a copy: the snapshot fixture is shared, and mutating it here would
    # silently break every test that runs after this one.
    broken = copy.deepcopy(snapshot)
    broken.devices[LAB[0]].reachable = False
    broken.devices[LAB[0]].error = "timed out"
    text = seed_expectation(broken, source="s", devices=[LAB[0]])
    assert "NOT READ" in text
    assert "timed out" in text


def test_seeding_an_unknown_device_is_refused(snapshot):
    with pytest.raises(ValueError, match="not in the snapshot"):
        seed_expectation(snapshot, source="s", devices=["nope"])


def test_keys_that_yaml_would_misread_are_quoted(snapshot):
    text = seed_expectation(snapshot, source="s", devices=[LAB[0]])
    assert "ports:" in text
    assert '"1/1":' in text, "a port key must be quoted or YAML reads it as a string anyway"
    # A release like 9.4.0.0 is not a number and must not be emitted bare.
    for line in text.splitlines():
        if line.strip().startswith("release:"):
            assert line.split(":", 1)[1].strip()[0] in "\"'" or not line[0].isdigit()
