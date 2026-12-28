"""`tt where`: the placement rules, which are the whole point of the tool.

The failure this guards against is reading a *direction* as a *location*. A MAC
is in the forwarding table of nearly every switch in its service; all but one of
those rows says which way the switch forwards.
"""

from __future__ import annotations

from typing import Any

import pytest

from telltale.tools.locate.trace import (
    MacFormat,
    Placement,
    Sighting,
    Topology,
    Trace,
    looks_like_mac,
    macs_for_ip,
    normalise_mac,
    sightings_for,
)

from .conftest import LAB, read

PROD_FDB = "prod-vsp7520-fe9.4.2-isid-fdb"

# --- MAC spelling ---------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["aa:bb:cc:dd:ee:ff", "AA-BB-CC-DD-EE-FF", "aabb.ccdd.eeff", "aabbccddeeff", "AABB.CCDD.EEFF"],
)
def test_every_spelling_anybody_pastes_is_accepted(text):
    # The switch uses colons, Windows uses hyphens, a wiki uses dots and a CMDB
    # export uses nothing. Accepting one would mean the tool only works when
    # the MAC came from a switch, which is the case you already solved.
    assert normalise_mac(text) == "aa:bb:cc:dd:ee:ff"


@pytest.mark.parametrize("text", ["10.0.0.1", "host-a", "aa:bb:cc:dd:ee", "", "zz:bb:cc:dd:ee:ff"])
def test_what_is_not_a_mac_is_rejected(text):
    assert not looks_like_mac(text)
    with pytest.raises(MacFormat):
        normalise_mac(text)


def test_the_error_says_how_many_digits_it_found():
    with pytest.raises(MacFormat, match="9 hex digit"):
        normalise_mac("aa:bb:cc:dd:e")


# --- placement ------------------------------------------------------------


def placements(facts, mac: str) -> list[Placement]:
    return [s.placement for s in sightings_for(facts, frozenset({mac}))]


def test_a_mac_learned_over_the_fabric_is_not_claimed_as_local(fe01_macs):
    # fe-01 holds this on Port-1/1 with TUNNEL=fe-02. Port-1/1 is an NNI, and
    # the honest answer is "fe-02", not "fe-01 port 1/1".
    assert Placement.FABRIC in placements(fe01_macs, "0c:e7:42:7f:01:01")


def test_the_fabric_sighting_names_the_beb_to_look_at(fe01_macs):
    (sighting,) = [
        s
        for s in sightings_for(fe01_macs, frozenset({"0c:e7:42:7f:01:01"}))
        if s.placement is Placement.FABRIC
    ]
    assert sighting.behind == "fe-02"


def test_the_switchs_own_address_is_placed_as_self(fe01_macs):
    assert Placement.SELF in placements(fe01_macs, "0c:52:cf:92:01:01")


def test_a_local_entry_on_an_lacp_pair_is_an_endpoint_not_an_uplink(prod_fdb):
    # 48:df:37:2a:12:9b is 'u:MLT-408' with type LOCAL - a dual-homed server,
    # which is exactly the thing somebody is hunting. Calling every MLT an
    # uplink would report it as a direction and send them nowhere.
    assert placements(prod_fdb, "48:df:37:2a:12:9b") == [Placement.EDGE]


def test_a_non_local_isid_entry_names_the_remote_beb(prod_fdb):
    found = sightings_for(prod_fdb, frozenset({"00:50:56:a3:e8:39"}))
    # One endpoint, six I-SIDs: a server in six services is normal, and every
    # row has to agree about where it is or the answer means nothing.
    assert len(found) == 6
    assert {s.placement for s in found} == {Placement.FABRIC}
    assert {s.behind for s in found} == {"hc-85-e34-jk"}
    assert len({s.isid for s in found}) == 6


def test_one_endpoint_in_many_services_still_gives_one_answer(prod_fdb):
    trace = Trace(query="x", macs=["00:50:56:a3:e8:39"])
    trace.sightings = list(sightings_for(prod_fdb, frozenset(trace.macs)))
    assert trace.best is not None
    assert "hc-85-e34-jk" in trace.summary()


def test_the_isid_table_is_read_as_well_as_the_vlan_one(prod_fdb):
    # On a flex-UNI port the switch learns end devices in the I-SID table and
    # NOT in the VLAN one, so reading only the VLAN table misses endpoints.
    assert sightings_for(prod_fdb, frozenset({"48:df:37:2a:12:9b"}))


def test_an_unknown_mac_produces_no_sightings(fe01_macs):
    assert sightings_for(fe01_macs, frozenset({"aa:bb:cc:dd:ee:ff"})) == []


# --- the endpoint prefix --------------------------------------------------


def test_the_flex_uni_prefix_is_not_mistaken_for_a_location(prod_fdb):
    # 'u:MLT-408' means "arrived untagged", not "is on interface u:". The
    # parser exposes `endpoint` for exactly this and the tool must read it.
    (sighting,) = sightings_for(prod_fdb, frozenset({"48:df:37:2a:12:9b"}))
    assert not sighting.interface.startswith("u:")
    assert sighting.interface == "MLT-408"


# --- topology -------------------------------------------------------------


def test_an_mlt_is_resolved_to_its_member_ports(fe01_macs):
    topology = Topology.of(fe01_macs)
    assert topology.members_of("lacp-to-peer") == ("1/6", "1/7")
    assert topology.members_of("MLT-10") == ("1/6", "1/7")
    assert topology.members_of("10") == ("1/6", "1/7")


def test_an_unknown_interface_resolves_to_nothing(fe01_macs):
    assert Topology.of(fe01_macs).members_of("MLT-999") == ()


def test_nni_ports_are_known(fe01_macs):
    assert "1/1" in Topology.of(fe01_macs).nni


# --- ARP ------------------------------------------------------------------


def test_an_ip_resolves_through_arp(factory):
    facts = {n: read(n, factory, groups=["l3"]) for n in LAB[:2]}
    assert macs_for_ip(facts, "192.168.255.2") == {
        LAB[0]: "0c:e7:42:7f:01:01",
        LAB[1]: "0c:e7:42:7f:01:01",
    }


def test_an_ip_nobody_has_arped_resolves_to_nothing(factory):
    facts = {n: read(n, factory, groups=["l3"]) for n in LAB[:2]}
    assert macs_for_ip(facts, "10.99.99.99") == {}


# --- ranking and wording --------------------------------------------------


def sighting(placement: Placement, **kwargs: Any) -> Sighting:
    base: dict[str, Any] = {
        "device": "a",
        "mac": "aa:bb:cc:dd:ee:ff",
        "interface": "Port-1/1",
        "port": "1/1",
    }
    base.update(kwargs)
    return Sighting(placement=placement, **base)


def test_the_best_sighting_wins_whatever_order_they_arrive_in():
    trace = Trace(
        query="x",
        macs=["aa:bb:cc:dd:ee:ff"],
        sightings=[
            sighting(Placement.FABRIC, behind="beb-1"),
            sighting(Placement.EDGE, device="b"),
            sighting(Placement.UPLINK),
        ],
    )
    assert trace.best is not None
    assert trace.best.placement is Placement.EDGE
    assert trace.located


@pytest.mark.parametrize(
    ("placement", "located"),
    [
        (Placement.EDGE, True),
        (Placement.BEHIND_SWITCH, False),
        (Placement.UPLINK, False),
        (Placement.FABRIC, False),
        (Placement.IST_PEER, False),
        (Placement.SELF, False),
        (Placement.CPU, False),
    ],
)
def test_only_an_edge_port_counts_as_located(placement, located):
    trace = Trace(query="x", macs=["aa:bb:cc:dd:ee:ff"], sightings=[sighting(placement)])
    assert trace.located is located


def test_a_direction_says_where_to_look_next():
    trace = Trace(
        query="x",
        macs=["aa:bb:cc:dd:ee:ff"],
        sightings=[sighting(Placement.FABRIC, behind="core-sw-a")],
    )
    assert "core-sw-a" in trace.summary()
    assert trace.verdict == "direction only"


def test_nothing_found_says_so_rather_than_guessing():
    assert Trace(query="x").verdict == "not found"
    assert "not seen" in Trace(query="x").summary()


def test_a_note_is_used_when_there_is_nothing_to_report():
    trace = Trace(query="x", note="does not resolve: no such name")
    assert trace.summary() == "does not resolve: no such name"
