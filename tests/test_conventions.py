"""The numbering conventions: reported, never corrected, never guessed."""

from __future__ import annotations

import pytest

from telltale.core.conventions import check_isid, isid_for_vlan, load, vlan_note


def test_the_data_file_is_found_and_the_dispute_is_flagged():
    c = load()
    assert c.prefixes, "no prefixes loaded from infra/conventions.yaml"
    # While the estate's own tools contradict each other about which prefixes
    # are production, the tool must not pick a side.
    assert c.disputed is True
    assert "disputed" in c.dispute_note


def test_a_conforming_isid_conforms():
    v = check_isid(2710735, 735)
    assert v.conforms
    assert v.vlan_from_isid == 735


def test_the_environment_is_not_asserted_while_it_is_disputed():
    v = check_isid(2710735, 735)
    assert v.environment is None
    assert "would be production" in v.note


def test_a_vlan_mismatch_is_reported_and_nothing_is_renumbered():
    v = check_isid(2710735, 736)
    assert not v.conforms
    assert "claims VLAN 735" in v.note
    assert v.isid == 2710735  # unchanged: never silently corrected


@pytest.mark.parametrize("isid", [12345, 999999999])
def test_a_number_that_follows_no_scheme_says_so(isid):
    assert not check_isid(isid).conforms


def test_isid_for_vlan_uses_the_default_prefix():
    assert isid_for_vlan(735) == 2710735
    assert isid_for_vlan(735, "299") == 2990735


def test_isid_for_vlan_refuses_an_unknown_prefix():
    with pytest.raises(ValueError, match="unknown environment prefix"):
        isid_for_vlan(735, "123")


def test_a_recorded_exception_is_waived_rather_than_flagged_again(tmp_path):
    data = tmp_path / "conventions.yaml"
    data.write_text(
        "isid:\n"
        "  disputed: false\n"
        "  prefixes:\n"
        '    "271": {environment: production, status: current}\n'
        '  default_prefix: "271"\n'
        "  known_exceptions:\n"
        "    - {isid: 2710735, vlan: 736, reason: migrated, ticket: CHG1}\n",
        encoding="utf-8",
    )
    c = load(data)
    v = check_isid(2710735, 736, conventions=c)
    assert not v.conforms
    assert v.waived
    assert bool(v) is True  # waived counts as acceptable
    assert "CHG1" in v.note
    assert v.environment == "production"  # asserted once the dispute is settled


@pytest.mark.parametrize(
    ("vlan", "expected"),
    [
        (4051, "Zero Touch Fabric"),
        (4050, "vIST"),
        (4090, "C-VLAN UNI ceiling"),
        (3600, "vrf-scaling"),
        (735, ""),
    ],
)
def test_vlan_notes(vlan, expected):
    note = vlan_note(vlan)
    assert expected in note
