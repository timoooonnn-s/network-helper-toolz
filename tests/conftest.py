from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from fabric_weft.session import Platform

from telltale.core.collect import Ask, collect_one
from telltale.core.facts import Facts, facts_for
from telltale.core.inventory import Node
from telltale.core.runners import RunnerFactory
from telltale.tools.locate.cli import ARP_ASK
from telltale.tools.locate.cli import ASKS as LOCATE
from telltale.tools.statecheck.commands import DEFAULT_GROUPS, asks_for

CAPTURES = Path(__file__).parent / "captures"

#: The four-node GNS3 fabric. Everything a check needs is in these captures.
LAB = [f"fe-9.4-gns3-lab6-fe-0{i}" for i in (1, 2, 3, 4)]
#: A real 8.10 box with only six commands captured - the release-spread case.
SPARSE = "prod-vsp7254-voss8.10"
#: The dojo fabric4 pair. The only capture sets here that carry
#: `show vlacp interface`, `show interfaces gigabitEthernet error` and
#: `show pluggable-optical-modules config`, which is why the checks that read
#: those three are tested against these and not the lab6 four.
FABRIC4 = [f"fe-9.4-dojo-fabric4-fe-0{i}" for i in (1, 2)]
#: The dojo dvr4 pair: two real DvR Controllers, and the only capture sets here
#: that carry any `show dvr` output at all. Both have resolved only themselves -
#: `1 out of 2` - which is the state the DvR checks exist to catch.
DVR4 = [f"fe-9.4-dojo-dvr4-fe-0{i}" for i in (1, 2)]


@pytest.fixture(scope="session")
def captures() -> Path:
    assert CAPTURES.is_dir(), "tests/captures is missing"
    return CAPTURES


@pytest.fixture(scope="session")
def factory(captures: Path) -> RunnerFactory:
    return RunnerFactory("offline", capture_root=captures)


def node(name: str) -> Node:
    return Node(name, "198.51.100.1", Platform.VOSS, site="lab")


def read(
    name: str,
    factory: RunnerFactory,
    groups: list[str] | None = None,
    extras: list[str] | None = None,
) -> Facts:
    asks = asks_for(groups or list(DEFAULT_GROUPS), extras or [])
    return facts_for(collect_one(node(name), asks, factory))


def read_asks(name: str, factory: RunnerFactory, asks: Sequence[Ask]) -> Facts:
    """Read an explicit ask list, for a tool with its own set."""
    return facts_for(collect_one(node(name), list(asks), factory))


@pytest.fixture(scope="session")
def fe01(factory: RunnerFactory) -> Facts:
    return read(LAB[0], factory)


@pytest.fixture(scope="session")
def sparse(factory: RunnerFactory) -> Facts:
    return read(SPARSE, factory)


@pytest.fixture(scope="session")
def fabric4(factory: RunnerFactory) -> Facts:
    """fe-01 of the dojo fabric4 lab: VLACP on 1/1, error counters, DDM config."""
    return read(FABRIC4[0], factory)


@pytest.fixture(scope="session")
def dvr4(factory: RunnerFactory) -> Facts:
    """fe-01 of the dojo dvr4 lab: a DvR Controller, up, in a domain of two it
    has resolved one of."""
    return read(DVR4[0], factory)


@pytest.fixture
def inventory(tmp_path: Path) -> Path:
    p = tmp_path / "inventory.yaml"
    body = ["devices:"]
    for name in LAB:
        body.append(f"  {name}: {{hostname: 10.0.0.1, platform: voss, site: lab, role: access}}")
    body.append(f"  {SPARSE}: {{hostname: 10.0.0.9, platform: voss, site: prod, role: leaf}}")
    body.append(f"  {PROD_FDB}: {{hostname: 10.0.0.8, platform: voss, site: prod, role: leaf}}")
    p.write_text("\n".join(body) + "\n", encoding="utf-8")
    return p


@pytest.fixture
def single_ask() -> list[Ask]:
    return [Ask("show mlt", "mlt")]


PROD_FDB = "prod-vsp7520-fe9.4.2-isid-fdb"

#: What `tt where` asks for: both MAC tables plus everything a placement
#: decision needs. Without LLDP, MLT and the IS-IS interfaces every sighting
#: would read as 'edge'.
LOCATE_ASKS = (*LOCATE, ARP_ASK)


@pytest.fixture(scope="module")
def fe01_macs(factory: RunnerFactory) -> Facts:
    """fe-01 with its forwarding tables, LLDP, MLT, IS-IS and ARP."""
    return read_asks(LAB[0], factory, LOCATE_ASKS)


@pytest.fixture(scope="module")
def prod_fdb(factory: RunnerFactory) -> Facts:
    """A real production I-SID FDB, 3278 entries, with LOCAL, NON-LOCAL and
    flex-UNI rows - the shapes a lab capture does not contain."""
    return read_asks(PROD_FDB, factory, LOCATE_ASKS)
