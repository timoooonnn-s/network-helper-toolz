"""The expectation file: a typo must fail the run, never assert nothing."""

from __future__ import annotations

import pytest
import yaml

from telltale.tools.statecheck.expectation import Expectation, ExpectationError

MINIMAL = {
    "schema": 1,
    "change": "CHG1",
    "devices": {"a": {"ports": {"1/1": {"admin": "up", "oper": "up"}}}},
}


def parse(doc):
    return Expectation.parse(doc, "test")


def test_a_full_file_parses_into_typed_records():
    e = parse(
        {
            "schema": 1,
            "devices": {
                "a": {
                    "system": {"release": "9.4.2.0", "min_uptime": 600},
                    "ports": {"1/1": {"admin": "up", "oper": "down", "name": "uplink"}},
                    "lacp": {"1/1": {"aggregating": True, "partner_key": 10}},
                    "mlt": {10: {"oper": "up", "members": ["1/1", "1/2"]}},
                    "vist": {"state": "up"},
                    "lldp": {"1/1": {"system_name": "b", "remote_port": "1/2"}},
                    "isis": {"all_up": True, "adjacencies": {"1/1": {"host_name": "b"}}},
                    "isid": {2710735: {"vlan": 735, "ports": ["1/3"], "min_macs": 1}},
                    "l3": {
                        "interfaces": {"Vlan735": {"ip": "10.0.0.1", "oper": "up"}},
                        "arp": ["10.0.0.2"],
                    },
                    "fabric": {"advertised_isids": [2710735], "nickname": "0.00.11"},
                }
            },
        }
    )
    a = e.devices["a"]
    assert a.ports["1/1"].admin is True and a.ports["1/1"].oper is False
    assert a.mlt[10].members == ("1/1", "1/2")
    assert a.isis.adjacencies["1/1"].host_name == "b"
    assert a.isid[2710735].min_macs == 1
    assert a.l3.interfaces["Vlan735"].oper is True
    assert a.fabric.advertised_isids == (2710735,)
    assert a.assertion_count > 0


@pytest.mark.parametrize("shorthand", ["up", "down", True, False])
def test_a_port_may_be_written_as_a_bare_state(shorthand):
    e = parse({"devices": {"a": {"ports": {"1/1": shorthand}}}})
    assert e.devices["a"].ports["1/1"].oper is (shorthand in ("up", True))


def test_an_lldp_neighbour_may_be_written_as_a_bare_name():
    e = parse({"devices": {"a": {"lldp": {"1/1": "peer-01"}}}})
    assert e.devices["a"].lldp["1/1"].system_name == "peer-01"


def test_an_adjacency_written_as_a_bare_name_implies_up():
    e = parse({"devices": {"a": {"isis": {"adjacencies": {"1/1": "peer-01"}}}}})
    adj = e.devices["a"].isis.adjacencies["1/1"]
    assert (adj.host_name, adj.state) == ("peer-01", "UP")


def test_a_misspelled_key_is_an_error_not_a_silent_pass():
    # `opr: up` would otherwise assert nothing and report a cheerful pass.
    with pytest.raises(ExpectationError, match="unknown key"):
        parse({"devices": {"a": {"ports": {"1/1": {"opr": "up"}}}}})


def test_a_misspelled_section_is_an_error():
    with pytest.raises(ExpectationError, match="unknown key"):
        parse({"devices": {"a": {"portz": {}}}})


def test_an_unreadable_state_is_an_error():
    with pytest.raises(ExpectationError, match="expected up/down"):
        parse({"devices": {"a": {"ports": {"1/1": {"oper": "maybe"}}}}})


def test_the_error_names_the_path_to_the_bad_value():
    with pytest.raises(ExpectationError, match=r"a\.ports\.1/1\.oper"):
        parse({"devices": {"a": {"ports": {"1/1": {"oper": "maybe"}}}}})


def test_a_file_with_no_devices_is_refused():
    # An expectation that asserts nothing passes everything.
    with pytest.raises(ExpectationError, match="asserts nothing"):
        parse({"devices": {}})


def test_a_future_schema_is_refused_rather_than_guessed():
    with pytest.raises(ExpectationError, match="schema"):
        parse({"schema": 99, "devices": {"a": {}}})


def test_reading_from_disk(tmp_path):
    p = tmp_path / "e.yaml"
    p.write_text(yaml.safe_dump(MINIMAL), encoding="utf-8")
    assert Expectation.read(p).change == "CHG1"


def test_a_missing_file_says_so(tmp_path):
    with pytest.raises(ExpectationError, match="no expectation file"):
        Expectation.read(tmp_path / "nope.yaml")


def test_broken_yaml_says_so(tmp_path):
    p = tmp_path / "e.yaml"
    p.write_text("devices: {a: {\n", encoding="utf-8")
    with pytest.raises(ExpectationError, match="not valid YAML"):
        Expectation.read(p)
