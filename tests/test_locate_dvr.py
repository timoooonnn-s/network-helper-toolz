"""`nh where` against two real DvR Controllers, and the hole they expose.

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

import pytest

from nethelp.core.facts import Facts
from nethelp.core.runners import RunnerFactory
from nethelp.tools.locate import dvr
from nethelp.tools.locate.cli import ARP_ASK, ASKS, DVR_ASK, DVR_MEMBERS_ASK
from nethelp.tools.locate.trace import Trace

from .conftest import read_asks

CONTROLLERS = ("fe-9.4-dojo-dvr4-fe-01", "fe-9.4-dojo-dvr4-fe-02")
#: Each Controller's own host, the one it learned on its own UNI port.
OWN_HOST = {CONTROLLERS[0]: "10.10.40.1", CONTROLLERS[1]: "10.10.40.2"}


@pytest.fixture(scope="session")
def controllers(factory: RunnerFactory) -> dict[str, Facts]:
    asks = [*ASKS, DVR_ASK, DVR_MEMBERS_ASK, ARP_ASK]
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
