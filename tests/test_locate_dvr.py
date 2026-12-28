"""`tt where` against two real DvR Controllers, and the hole they expose.

These two capture sets are the evidence for the rule this module enforces: a DvR
node answers only for the hosts on its OWN UNI ports. fe-01 holds 10.10.40.1,
fe-02 holds 10.10.40.2, and asked for each other's host both answer an empty
table - which reads exactly like "no such host".

The dangerous case is not an unreachable switch. It is a search that succeeds:
select one Controller of a pair, ask it for the other one's host, and everything
works - one node, reachable, answering normally, finding nothing. Only the
domain's own member count (`1 out of 2`) shows that half the estate was never
asked. Every test here exists to keep that distinction.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from telltale.core.facts import Facts
from telltale.core.runners import RunnerFactory
from telltale.tools.locate import dvr
from telltale.tools.locate.cli import (
    ARP_ASK,
    ASKS,
    DVR_ASK,
    DVR_BACKBONE_ASK,
    DVR_MEMBERS_ASK,
)
from telltale.tools.locate.trace import Trace

from .conftest import read_asks

CONTROLLERS = ("fe-9.4-dojo-dvr4-fe-01", "fe-9.4-dojo-dvr4-fe-02")
#: Each Controller's own host, the one it learned on its own UNI port.
OWN_HOST = {CONTROLLERS[0]: "10.10.40.1", CONTROLLERS[1]: "10.10.40.2"}


@pytest.fixture(scope="session")
def controllers(factory: RunnerFactory) -> dict[str, Facts]:
    asks = [*ASKS, DVR_ASK, DVR_MEMBERS_ASK, DVR_BACKBONE_ASK, ARP_ASK]
    return {name: read_asks(name, factory, asks) for name in CONTROLLERS}


def test_a_node_places_its_own_host_on_a_real_port(controllers: dict[str, Facts]) -> None:
    found = dvr.search(controllers, "10.10.40.1", ())
    assert found.complete
    best = found.best
    assert best is not None
    assert best.is_location
    assert (best.device, best.port) == (CONTROLLERS[0], "1/4")
    assert best.mac == "00:50:79:66:68:06"


def test_each_controller_holds_only_its_own_host(controllers: dict[str, Facts]) -> None:
    # The finding, pinned: fe-01's answer never mentions fe-02's host.
    for name, address in OWN_HOST.items():
        found = dvr.search({name: controllers[name]}, address, ())
        assert [h.device for h in found.hits] == [name]
        other = next(a for n, a in OWN_HOST.items() if n != name)
        alone = dvr.search({name: controllers[name]}, other, ())
        assert alone.hits == (), f"{name} should not know {other}"


def test_asking_one_node_of_a_two_node_domain_is_never_an_answer(
    controllers: dict[str, Facts],
) -> None:
    """The case a reachability check cannot see: a complete-looking partial search."""
    one = {CONTROLLERS[0]: controllers[CONTROLLERS[0]]}
    found = dvr.search(one, "10.10.40.2", ())
    assert found.hits == ()
    assert found.domain_size == 2, "the member count has to come from the switch's own footer"
    assert len(found.asked) == 1
    assert found.short_of_the_domain
    assert not found.complete, "one node of two is not a search of the estate"

    trace = Trace(query="10.10.40.2", dvr=found)
    assert trace.verdict == "incomplete", "a partial search must never read as NOT FOUND"
    caveat = found.caveat()
    assert caveat is not None
    assert "1 of the domain's 2" in caveat


def test_asking_the_whole_domain_and_finding_nothing_is_an_answer(
    controllers: dict[str, Facts],
) -> None:
    found = dvr.search(controllers, "10.10.40.99", ())
    assert found.hits == ()
    assert len(found.asked) == 2
    assert found.domain_size == 2
    assert found.complete
    assert found.caveat() is None
    assert Trace(query="10.10.40.99", dvr=found).verdict == "not found"


def test_an_unread_node_makes_the_search_partial(controllers: dict[str, Facts]) -> None:
    found = dvr.search(controllers, "10.10.40.99", unread=("fe-03",))
    assert not found.complete
    assert Trace(query="10.10.40.99", dvr=found).verdict == "incomplete"
    caveat = found.caveat()
    assert caveat is not None
    assert "fe-03" in caveat


def test_the_switchs_own_gateway_address_is_not_a_host(controllers: dict[str, Facts]) -> None:
    found = dvr.search(controllers, "10.10.40.252", ())
    assert [h.entry_type for h in found.hits] == ["LOCAL"]
    hit = found.hits[0]
    assert hit.is_switch_address
    assert not hit.is_location, "a `cpp` row is the switch itself, not somewhere to go"
    assert "itself" in hit.where


def test_the_domain_size_is_the_declared_total_not_the_row_count(
    controllers: dict[str, Facts],
) -> None:
    # Both Controllers name only themselves, so counting rows would give 1.
    rows = [m for f in controllers.values() for m in f.records(dvr.MEMBERS)]
    assert len(rows) == 2
    assert {m.system_name for m in rows} == {"fe-01", "fe-02"}
    assert dvr.domain_size(controllers) == 2
    single = {CONTROLLERS[0]: controllers[CONTROLLERS[0]]}
    assert len(list(single[CONTROLLERS[0]].records(dvr.MEMBERS))) == 1
    assert dvr.domain_size(single) == 2, "one node still knows how big the domain is"


def test_a_node_with_no_dvr_is_not_counted_as_asked(fe01: Facts) -> None:
    # The lab6 captures have no DvR at all; such a node must not inflate `asked`,
    # or a selection of non-DvR switches would look like a searched domain.
    found = dvr.search({"fe-9.4-gns3-lab6-fe-01": fe01}, "10.10.40.1", ())
    assert found.asked == ()
    assert not found.in_a_dvr_estate


# --- A HEALTHY domain, which no capture anywhere holds yet -------------------
#
# Every real DvR capture in this repository comes from the fabric-dojo lab,
# whose domain never paired: `show dvr members` says `1 out of 4` on every node
# and `show dvr host-entries` says `Remote: 0 out of 0`. That is a fault, not
# how DvR behaves, so testing only against those captures would pin the
# pathology and leave the normal case - one node answering for the whole domain
# - untested.
#
# These two are therefore RECONSTRUCTED: the headers and footers are copied
# verbatim from the real fe-01 captures, the rows follow the real ones' shape,
# and only the counts and the remote row are changed to what a paired domain
# prints. They are here and not in tests/captures because they are not real
# output, and `docs/captures-wanted.md` asks for the real thing.


RECONSTRUCTED = Path(__file__).parent / "reconstructed"


def healthy() -> Facts:
    """One Controller of a paired domain. Reconstructed - see that folder's README."""
    paired = RunnerFactory("offline", capture_root=RECONSTRUCTED)
    return read_asks("fe-paired-01", paired, [DVR_ASK, DVR_MEMBERS_ASK])


def test_one_node_that_sees_the_whole_domain_is_a_complete_search() -> None:
    """The answer to "must it log in to every switch?": no, and this is why."""
    facts = healthy()
    assert dvr.sees_whole_domain(facts)
    assert not dvr.is_island(facts)

    one = {"fe-paired-01": facts}
    found = dvr.search(one, "10.10.40.2", ())
    assert found.authoritative == ("fe-paired-01",)
    assert found.complete, "a node that has resolved the whole domain answers for all of it"
    assert found.caveat() is None
    # And it places the host on the node that owns it, which it learned by
    # distribution and not from its own ports.
    best = found.best
    assert best is not None
    assert best.points_at == "fe-02"
    assert Trace(query="10.10.40.2", dvr=found).verdict != "incomplete"


def test_an_island_is_reported_as_a_broken_domain_not_a_narrow_search(
    controllers: dict[str, Facts],
) -> None:
    """The lab's own state, named for what it is.

    Both real Controllers report `Remote: 0 out of 0` and `1 out of 2` members,
    so neither can answer for the domain however many of them are asked. Telling
    the user to select more switches would be wrong advice.
    """
    for facts in controllers.values():
        assert dvr.is_island(facts)
        assert not dvr.sees_whole_domain(facts)

    found = dvr.search(controllers, "10.10.40.99", ())
    assert found.authoritative == ()
    assert len(found.islands) == 2
    # Asking BOTH islands of a two-node domain does cover every port: the union
    # of their own ports is all of them. So this is complete, and telling the
    # user to select more switches would be wrong advice.
    assert found.complete
    assert found.caveat() is None
    # The broken domain is still worth saying, as its own fact.
    note = found.health_note()
    assert note is not None
    assert "paired with no other DvR node" in note
    assert "not distributing" in note

    # One island of the two, however, proves nothing.
    half = {next(iter(controllers)): next(iter(controllers.values()))}
    partial = dvr.search(half, "10.10.40.99", ())
    assert not partial.complete
    assert Trace(query="10.10.40.99", dvr=partial).verdict == "incomplete"


def test_the_footer_counts_are_read(controllers: dict[str, Facts]) -> None:
    rows = [r for f in controllers.values() for r in f.records(dvr.COMMAND)]
    assert {r.remote_total for r in rows} == {0}
    assert {r.home_total for r in rows} == {2}
    members = [m for f in controllers.values() for m in f.records(dvr.MEMBERS)]
    assert {(m.resolved_here, m.declared_total) for m in members} == {(1, 2)}


# --- the backbone table: who learned the host, not which way it is ----------


def paired() -> Facts:
    """The paired Controller, read with the backbone table as well."""
    runner = RunnerFactory("offline", capture_root=RECONSTRUCTED)
    return read_asks("fe-paired-01", runner, [DVR_ASK, DVR_MEMBERS_ASK, DVR_BACKBONE_ASK])


def test_the_backbone_names_the_controller_that_learned_the_host() -> None:
    """The host entry on this node says `NEXT HOP fe-02` and `PORT 1/1`, where
    1/1 is this node's own uplink - a direction. The backbone table says fe-02
    advertised it, which is the node with it on a port."""
    found = dvr.search({"fe-paired-01": paired()}, "10.10.40.2", ())
    assert found.owners == ("fe-02",)
    note = found.owner_note()
    assert note is not None
    assert "fe-02" in note
    assert "ask it for the port" in note


def test_the_owner_is_not_repeated_once_a_row_names_a_port(
    controllers: dict[str, Facts],
) -> None:
    """On the real fe-01, 10.10.40.1 sits on its own 1/4 and the backbone names
    fe-01 as the advertiser - the same node. The answer is already a place, so
    repeating "ask fe-01 for the port" adds a line and no information."""
    found = dvr.search(controllers, "10.10.40.1", ())
    assert any(hit.is_location for hit in found.hits)
    assert found.owners == ("fe-01",)
    assert found.owner_note() is None


def test_a_relayed_entry_names_the_controller_and_not_the_path() -> None:
    """The case the ADV-CONTROLLER column exists for, which no real capture has.

    dc2-ctrl-01 learned the host; dc1-bcb-01 is only the backbone node the entry
    came through. The host table's NEXT HOP would send someone to the BCB, which
    has no host on it. The owner is also recorded as a node that was never asked
    - `complete` stays True here only because this node has resolved its own
    whole domain, and it did find the address rather than failing to.
    """
    found = dvr.search({"fe-paired-01": paired()}, "10.20.30.41", ())
    assert found.owners == ("dc2-ctrl-01",)
    assert "dc2-ctrl-01" in found.elsewhere
    note = found.owner_note()
    assert note is not None
    assert "dc2-ctrl-01" in note
    assert "dc1-bcb-01" not in note


def test_the_backbone_next_hop_is_not_treated_as_a_node_to_ask() -> None:
    """dc1-bcb-01 is on the path and holds nothing. Counting it as unasked
    would make every relayed entry report a backbone node as a place to look."""
    found = dvr.search({"fe-paired-01": paired()}, "10.20.30.41", ())
    assert "dc1-bcb-01" not in found.elsewhere


def test_the_backbone_supplies_a_mac_the_host_table_does_not_have() -> None:
    """The address has no host entry on this node at all, so without the
    backbone row `tt where` would have no MAC to trace and would stop here."""
    found = dvr.search({"fe-paired-01": paired()}, "10.20.30.41", ())
    assert found.hits == ()
    assert found.macs == ("00:50:79:66:68:aa",)
