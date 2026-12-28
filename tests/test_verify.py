"""The check engine, against real captures: every path, pass and fail.

The rule under test everywhere here: a check that could not run is a SKIP and
never a PASS, and a subject the switch does not have is a FAIL and never a skip.
"""

from __future__ import annotations

import pytest

from telltale.core.model import Status
from telltale.tools.statecheck.expectation import DeviceExpect, Expectation
from telltale.tools.statecheck.verify import unparsed_findings, verify_device

from .conftest import LAB, read


def expect_for(device: str, body: dict) -> DeviceExpect:
    return Expectation.parse({"devices": {device: body}}, "test").devices[device]


def run(facts, body: dict):
    return verify_device(expect_for(facts.device, body), facts)


def statuses(findings, check: str | None = None):
    return [f.status for f in findings if check is None or f.check == check]


# --- ports ----------------------------------------------------------------


def test_a_port_that_matches_passes(fe01):
    out = run(fe01, {"ports": {"1/1": {"admin": "up", "oper": "up"}}})
    assert statuses(out) == [Status.PASS, Status.PASS]


def test_a_port_that_is_down_fails_and_says_when_it_changed(fe01):
    (finding,) = run(fe01, {"ports": {"1/8": {"oper": "up"}}})
    assert finding.status is Status.FAIL
    assert finding.expected == "up" and finding.actual == "down"
    # The reason and timestamp are the first thing anybody asks for.
    assert "2026-11-22" in finding.detail


def test_a_port_the_switch_does_not_have_fails_rather_than_skipping(fe01):
    (finding,) = run(fe01, {"ports": {"9/99": {"oper": "up"}}})
    assert finding.status is Status.FAIL
    assert finding.check == "exists"


def test_a_port_check_with_no_capture_skips_and_never_passes(sparse):
    out = run(sparse, {"ports": {"1/1": {"oper": "up"}}})
    assert statuses(out) == [Status.SKIP]
    assert Status.PASS not in statuses(out)


# --- lacp -----------------------------------------------------------------


def test_the_real_lacp_partner_passes(fe01):
    out = run(fe01, {"lacp": {"1/6": {"partner_system_id": "0c:e7:42:7f:00:00"}}})
    assert statuses(out) == [Status.PASS]


def test_a_wrong_lacp_partner_fails(fe01):
    (finding,) = run(fe01, {"lacp": {"1/6": {"partner_system_id": "aa:bb:cc:dd:ee:ff"}}})
    assert finding.status is Status.FAIL
    assert "0c:e7:42:7f:00:00" in (finding.actual or "")


def test_a_port_with_no_partner_at_all_says_so(fe01):
    # 1/1 is an IS-IS NNI, not an LACP member: no partner.
    (finding,) = run(fe01, {"lacp": {"1/1": {"partner_system_id": "aa:bb:cc:dd:ee:ff"}}})
    assert finding.status is Status.FAIL
    assert finding.actual == "none"
    assert "no LACP partner" in finding.detail


# --- mlt ------------------------------------------------------------------


def test_mlt_members_match(fe01):
    (finding,) = run(fe01, {"mlt": {10: {"members": ["1/6", "1/7"]}}})
    assert finding.status is Status.PASS


def test_mlt_member_order_does_not_matter(fe01):
    (finding,) = run(fe01, {"mlt": {10: {"members": ["1/7", "1/6"]}}})
    assert finding.status is Status.PASS


def test_a_missing_mlt_member_is_named(fe01):
    (finding,) = run(fe01, {"mlt": {10: {"members": ["1/6", "1/7", "1/20"]}}})
    assert finding.status is Status.FAIL
    assert "missing 1/20" in finding.detail


def test_an_mlt_that_does_not_exist_fails(fe01):
    (finding,) = run(fe01, {"mlt": {99: {"oper": "up"}}})
    assert finding.status is Status.FAIL
    assert finding.check == "exists"


def test_mlt_oper_says_which_rule_decided_it(fe01):
    (finding,) = run(fe01, {"mlt": {10: {"oper": "up"}}})
    assert finding.status is Status.PASS
    # A LACP MLT and a static one are not the same guarantee, so the report
    # says which was used.
    assert "LACP operational state" in finding.detail


# --- vist -----------------------------------------------------------------


def test_asserting_no_vist_passes_when_there_is_none(fe01):
    (finding,) = run(fe01, {"vist": {"absent": True}})
    assert finding.status is Status.PASS


def test_asserting_a_vist_fails_when_there_is_none(fe01):
    (finding,) = run(fe01, {"vist": {"state": "up"}})
    assert finding.status is Status.FAIL


def test_asserting_no_vist_skips_when_the_command_could_not_be_read(fe01, monkeypatch):
    """Absence and no-answer are the same `None` here, and they are not the same thing.

    Rule 1 of the module under test: an assertion that could not be evaluated
    is a SKIP, never a PASS. The `absent` branch was the one place that did not
    consult `gaps`, so `vist: {absent: true}` passed on a switch whose
    `show virtual-ist` was refused - which proves nothing at all.
    """
    monkeypatch.setitem(fe01.gaps, "show virtual-ist", "was refused by the account")
    (finding,) = run(fe01, {"vist": {"absent": True}})
    assert finding.status is Status.SKIP
    assert "refused" in finding.detail


def test_a_real_vist_state_is_compared_rather_than_skipped(sparse):
    """`IST STATUS up` in the capture has to reach the comparison.

    This read `VirtualIst.oper_up`, which does not exist, and so skipped every
    time with "printed no state" - about output that printed the state plainly.
    """
    (finding,) = run(sparse, {"vist": {"state": "up"}})
    assert finding.status is Status.PASS
    assert "printed no state" not in finding.detail


def test_a_real_vist_peer_is_compared(sparse):
    (finding,) = run(sparse, {"vist": {"peer": "10.41.8.10"}})
    assert finding.status is Status.PASS


def test_a_wrong_vist_peer_fails(sparse):
    (finding,) = run(sparse, {"vist": {"peer": "10.41.8.99"}})
    assert finding.status is Status.FAIL


# --- lldp -----------------------------------------------------------------


def test_the_real_neighbour_passes(fe01):
    out = run(fe01, {"lldp": {"1/1": {"system_name": "fe-02", "remote_port": "1/1"}}})
    assert statuses(out) == [Status.PASS, Status.PASS]


def test_a_wrong_neighbour_fails_and_suggests_the_patching(fe01):
    (finding,) = run(fe01, {"lldp": {"1/1": {"system_name": "fe-99"}}})
    assert finding.status is Status.FAIL
    assert "check the patching" in finding.detail


def test_a_port_with_no_neighbour_fails(fe01):
    (finding,) = run(fe01, {"lldp": {"1/4": {"system_name": "fe-02"}}})
    assert finding.status is Status.FAIL
    assert "no LLDP neighbour" in finding.detail


# --- isis -----------------------------------------------------------------


def test_all_adjacencies_up_passes(fe01):
    (finding,) = run(fe01, {"isis": {"all_up": True}})
    assert finding.status is Status.PASS
    assert "all 3 adjacencies are UP" in finding.detail


@pytest.mark.parametrize("port", ["1/1", "Port1/1"])
def test_an_adjacency_matches_either_spelling_of_the_port(fe01, port):
    out = run(fe01, {"isis": {"adjacencies": {port: {"host_name": "fe-02"}}}})
    assert statuses(out) == [Status.PASS]


def test_an_adjacency_that_is_not_there_fails(fe01):
    (finding,) = run(fe01, {"isis": {"adjacencies": {"1/4": {"host_name": "fe-99"}}}})
    assert finding.status is Status.FAIL


def test_isis_with_no_capture_skips(sparse):
    out = run(sparse, {"isis": {"all_up": True}})
    assert statuses(out) == [Status.SKIP]


# --- i-sid ----------------------------------------------------------------


def test_an_isid_binding_passes(fe01):
    out = run(fe01, {"isid": {20040: {"ports": ["1/4"]}}})
    assert Status.FAIL not in statuses(out)


def test_an_isid_that_is_not_configured_fails(fe01):
    (finding,) = run(fe01, {"isid": {9999999: {"vlan": 999}}})
    assert finding.status is Status.FAIL
    assert finding.check == "exists"


def test_a_binding_the_ticket_did_not_mention_warns_rather_than_fails(fe01):
    # Extra is not wrong, but somebody should look at it.
    out = run(fe01, {"isid": {30100: {"ports": ["1/8"]}}})
    ports = [f for f in out if f.check == "ports"]
    assert ports[0].status is Status.WARN
    assert "did not mention" in ports[0].detail


def test_min_macs_skips_when_the_mac_table_was_not_read(fe01):
    out = run(fe01, {"isid": {20040: {"min_macs": 1}}})
    macs = [f for f in out if f.check == "macs"]
    assert macs[0].status is Status.SKIP
    assert "--with macs" in macs[0].detail


def test_min_macs_is_checked_when_the_mac_table_was_read(factory):
    facts = read(LAB[0], factory, groups=["isid"])
    facts.capture.outcomes.pop("show i-sid mac-address-entry", None)
    out = run(facts, {"isid": {20040: {"min_macs": 1}}})
    assert [f.status for f in out if f.check == "macs"] == [Status.SKIP]


# --- l3 -------------------------------------------------------------------


def test_a_gateway_that_matches_passes(fe01):
    out = run(fe01, {"l3": {"interfaces": {"Vlan4000": {"ip": "192.168.255.1", "oper": "up"}}}})
    assert statuses(out) == [Status.PASS, Status.PASS]


def test_a_missing_gateway_fails(fe01):
    (finding,) = run(fe01, {"l3": {"interfaces": {"Vlan999": {"ip": "10.0.0.1"}}}})
    assert finding.status is Status.FAIL
    assert "gateway is gone" in finding.detail


def test_an_arp_entry_that_resolved_passes(fe01):
    (finding,) = run(fe01, {"l3": {"arp": ["192.168.255.2"]}})
    assert finding.status is Status.PASS


def test_an_arp_entry_that_is_absent_fails(fe01):
    (finding,) = run(fe01, {"l3": {"arp": ["192.168.255.99"]}})
    assert finding.status is Status.FAIL


# --- fabric ---------------------------------------------------------------


def test_an_advertised_isid_passes(fe01):
    (finding,) = run(fe01, {"fabric": {"advertised_isids": [20040]}})
    assert finding.status is Status.PASS


def test_an_isid_configured_but_not_advertised_fails_with_the_reason(fe01):
    (finding,) = run(fe01, {"fabric": {"advertised_isids": [7777777]}})
    assert finding.status is Status.FAIL
    assert "does not reach the fabric" in finding.detail


def test_the_nickname_is_this_nodes_own(fe01):
    """From `show isis spbm`, this switch's own instance - not a neighbour's."""
    (finding,) = run(fe01, {"fabric": {"nickname": "0.00.11"}})
    assert finding.status is Status.PASS
    assert finding.command == "show isis spbm", "a finding names the output it came from"


def test_a_wrong_nickname_fails(fe01):
    (finding,) = run(fe01, {"fabric": {"nickname": "0.00.99"}})
    assert finding.status is Status.FAIL
    assert "expected 0.00.99" in finding.detail


def test_the_nickname_does_not_depend_on_the_switch_advertising_a_service(fe01, monkeypatch):
    """A switch with a nickname and no I-SIDs still verifies its nickname.

    The check used to read the nickname out of `show isis spbm i-sid all`,
    taking the rows whose origin is `config`. That is the nickname of whoever
    advertised each service, so it happens to be this node's - right up until
    the node advertises nothing, when the check skipped and reported the
    nickname as unverifiable. It also named `show isis spbm nick-name` in the
    skip, a command it never read, and the I-SID table in the pass.
    """
    monkeypatch.setattr(type(fe01), "spbm_isids", property(lambda self: ()))
    (finding,) = run(fe01, {"fabric": {"nickname": "0.00.11"}})
    assert finding.status is Status.PASS
    assert finding.command == "show isis spbm"


# --- system ---------------------------------------------------------------


def test_the_release_is_checked(fe01):
    (finding,) = run(fe01, {"system": {"release": "FEGNS3.9.4.0.0.GA"}})
    assert finding.status is Status.PASS


def test_an_unplanned_reboot_is_caught_by_min_uptime(fe01):
    (finding,) = run(fe01, {"system": {"min_uptime": 999999}})
    assert finding.status is Status.FAIL
    assert "rebooted since the snapshot" in finding.detail


# --- unparsed -------------------------------------------------------------


def test_a_captured_but_unparsed_command_is_reported_as_a_skip(fe01, monkeypatch):
    """`UNPARSED` is empty today, so this has to supply its own entry.

    It used to assert `all(f.status is Status.SKIP for f in out)` over that
    empty map, which is true of an empty list - the test passed and proved
    nothing. The mechanism it is here to guard is that a command we captured
    and cannot read reports as a skip and never as a pass.
    """
    from telltale.tools.statecheck import commands

    monkeypatch.setitem(commands.UNPARSED, "show mlt", "no parser, for the sake of this test")
    (finding,) = unparsed_findings(fe01.device, fe01)
    assert finding.status is Status.SKIP
    assert finding.command == "show mlt"


def test_a_command_that_was_not_captured_produces_no_unparsed_skip(fe01, monkeypatch):
    """An entry for a command this device never sent is not this device's gap."""
    from telltale.tools.statecheck import commands

    monkeypatch.setitem(commands.UNPARSED, "show something nobody sent", "no parser")
    assert unparsed_findings(fe01.device, fe01) == []


def test_every_finding_names_the_command_it_came_from(fe01):
    out = run(fe01, {"ports": {"1/1": {"oper": "up"}}, "isis": {"all_up": True}})
    assert len(out) == 2, "an empty result would satisfy the all() below"
    assert all(f.command for f in out)


# --- the rendering of a value nobody reported --------------------------------


def test_a_state_nobody_reported_does_not_read_as_down():
    """`None` is not `False`, and a finding must not make them look alike.

    `_state` rendered both as "down", so an expectation of `down` against a
    value the switch never reported produced "oper is down, expected down" -
    with a FAIL beside it, because the comparison correctly saw `None != False`.
    A reader cannot act on that: it does not say whether the port is down or
    whether nobody looked.
    """
    from telltale.tools.statecheck.verify import _compare

    finding = _compare("sw1", "ports", "1/3", "oper", False, None, "show x", as_state=True)
    assert finding.status is Status.FAIL
    assert "not reported" in finding.detail
    assert finding.detail != "1/3 oper is down, expected down"


def test_up_and_down_still_render_as_up_and_down():
    from telltale.tools.statecheck.verify import _compare

    assert (
        "is up, as expected"
        in _compare("sw1", "ports", "1/3", "oper", True, True, "show x", as_state=True).detail
    )
    assert (
        "is down, expected up"
        in _compare("sw1", "ports", "1/3", "oper", True, False, "show x", as_state=True).detail
    )
