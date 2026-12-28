"""`tt where` and DvR: one Controller's host table, not every Controller's.

The healthy case - a node that has paired with the whole domain and so answers
for all of it - exists only in `tests/reconstructed/fe-paired-01`, because no
real domain here ever paired. It is used as `a-ctrl-1`. `a-ctrl-2` is the real
dvr4 `fe-02`, the node whose own port the host 10.10.40.2 is on. `edge-1` is a
lab switch with no DvR at all, standing in for "the few boxes I selected".

What these pin:

* a selection with no DvR node still gets a DvR answer, from ONE switch of the
  inventory's Controller role, never a sweep;
* host tables are read from one node per domain when one can answer for it;
* a MAC query uses `show dvr host-entries` too;
* the node DvR names as the owner is followed for the port, and a relayed
  entry's next hop (a BCB with no host on it) is not;
* a switch with no DvR instance is not counted as a DvR node that was asked.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fabric_weft.session import Platform

from telltale.core.collect import collect_one
from telltale.core.facts import facts_for
from telltale.core.inventory import Node
from telltale.core.runners import RunnerFactory
from telltale.tools.locate import dvr
from telltale.tools.locate.cli import DVR_ASK, DVR_MEMBERS_ASK

from .conftest import CAPTURES, DVR4, LAB
from .test_cli import tt

RECONSTRUCTED = Path(__file__).parent / "reconstructed"
PROD_FDB = "prod-vsp7520-fe9.4.2-isid-fdb"

INVENTORY = """devices:
  edge-1: {hostname: 10.0.0.1, platform: voss, site: s1, role: edge}
  leaf-9: {hostname: 10.0.0.9, platform: voss, site: s1, role: edge}
  a-ctrl-1: {hostname: 10.0.0.2, platform: voss, site: s1, role: controller, data: {sysname: fe-01}}
  a-ctrl-2: {hostname: 10.0.0.3, platform: voss, site: s1, role: controller, data: {sysname: fe-02}}
  dc2-ctrl-01: {hostname: 10.0.0.4, platform: voss, site: s2, role: core}
  dc1-bcb-01: {hostname: 10.0.0.5, platform: voss, site: s2, role: core}
"""


@pytest.fixture
def estate(tmp_path: Path) -> dict[str, Path]:
    caps = tmp_path / "caps"
    caps.mkdir()
    for name, target in {
        "edge-1": CAPTURES / LAB[0],
        "leaf-9": CAPTURES / PROD_FDB,
        "a-ctrl-1": RECONSTRUCTED / "fe-paired-01",
        "a-ctrl-2": CAPTURES / DVR4[1],
    }.items():
        (caps / name).symlink_to(target)
    inventory = tmp_path / "inventory.yaml"
    inventory.write_text(INVENTORY, encoding="utf-8")
    return {"caps": caps, "inventory": inventory, "runs": tmp_path / "runs"}


def where(estate: dict[str, Path], *argv: str) -> int:
    base = ["-i", str(estate["inventory"]), "--offline", str(estate["caps"])]
    if "-o" not in argv:
        base.append("--no-log")
    return tt("where", *base, *argv)


def run_log(estate: dict[str, Path]) -> str:
    (log,) = estate["runs"].glob("*/run.log")
    return log.read_text(encoding="utf-8")


# --- a selection with no DvR node -----------------------------------------


def test_with_no_dvr_node_selected_one_controller_is_asked(estate, capsys):
    code = where(estate, "-d", "edge-1", "10.10.40.2")
    out = capsys.readouterr().out
    assert "no DvR node in the selection, so a-ctrl-1 (role controller) was asked" in out
    assert "on a-ctrl-2 port 1/4" in out
    assert "advertised by fe-02 -> read a-ctrl-2" in out
    assert code == 0


def test_the_seed_is_one_switch_not_every_controller(estate, capsys):
    # a-ctrl-1 answers for the whole domain, so a-ctrl-2 is read only because
    # DvR names it as the owner - and then once.
    where(estate, "-d", "edge-1", "-o", str(estate["runs"]), "10.10.40.1")
    log = run_log(estate)
    assert "a-ctrl-1: ok" in log
    assert "a-ctrl-2" not in log


def test_no_follow_does_not_reach_outside_the_selection_for_dvr(estate, capsys):
    where(estate, "-d", "edge-1", "--no-follow", "10.10.40.2")
    out = capsys.readouterr().out
    assert "a-ctrl" not in out
    assert "none of them is in a DvR domain" in out


def test_a_role_nobody_has_says_dvr_was_not_searched(estate, capsys):
    where(estate, "-d", "edge-1", "--dvr-role", "nope", "10.10.40.2")
    assert "DvR was not searched" in capsys.readouterr().out


def test_the_seed_prefers_the_selections_own_site(estate, capsys):
    # Same role, earlier name, other site: not the one asked.
    text = estate["inventory"].read_text(encoding="utf-8")
    estate["inventory"].write_text(
        text + "  0-ctrl: {hostname: 10.0.0.6, platform: voss, site: far, role: controller}\n",
        encoding="utf-8",
    )
    where(estate, "-d", "edge-1", "10.10.40.2")
    assert "so a-ctrl-1 (role controller) was asked" in capsys.readouterr().out


def test_a_mac_already_on_a_port_asks_no_dvr(estate, capsys):
    code = where(estate, "-d", "leaf-9", "48:df:37:2a:12:9b")
    out = capsys.readouterr().out
    assert "FOUND" in out
    assert "DvR" not in out
    assert code == 0


# --- one node per domain --------------------------------------------------


def test_host_tables_come_from_one_node_per_domain(estate, capsys):
    # Both Controllers selected. a-ctrl-1 has resolved the domain (2 out of 2)
    # and owns 10.10.40.1, so a-ctrl-2's host table is never needed.
    #
    # Only which nodes are read is asserted. The verdict is not: the
    # reconstructed table has no LOCAL row, and a node's own name is taken from
    # that row, so it cannot claim its own host. A real table always has one.
    where(estate, "-d", "a-ctrl-*", "-o", str(estate["runs"]), "10.10.40.1")
    log = run_log(estate)
    assert "a-ctrl-1: ok         0.00s  show dvr host-entries" in log
    assert "a-ctrl-2: ok         0.00s  show dvr members" in log
    assert "a-ctrl-2: ok         0.00s  show dvr host-entries" not in log


def test_a_selected_owner_whose_tables_were_skipped_is_read_for_its_port(estate, capsys):
    code = where(estate, "-d", "a-ctrl-*", "10.10.40.2")
    out = capsys.readouterr().out
    assert "on a-ctrl-2 port 1/4" in out
    assert code == 0


def test_a_dry_run_says_where_the_host_tables_will_come_from(estate, capsys):
    tt("where", "-i", str(estate["inventory"]), "--dry-run", "--no-log", "-d", "edge-1", "10.0.0.1")
    out = capsys.readouterr().out
    assert "show dvr members" in out
    assert "show dvr host-entries" not in out.split("would be sent:")[1].split("\n\n")[0]
    assert "on one DvR node per domain" in out
    assert "role 'controller'" in out


# --- by MAC ---------------------------------------------------------------


def test_a_mac_query_is_answered_from_dvr_host_entries(estate, capsys):
    code = where(estate, "-d", "edge-1", "00:50:79:66:68:07")
    out = capsys.readouterr().out
    assert "00:50:79:66:68:07 = 10.10.40.2" in out
    assert "on a-ctrl-2 port 1/4" in out
    assert code == 0


def test_dvr_search_matches_by_mac(factory):
    facts = facts_for(collect_one(Node(DVR4[1], "x", Platform.VOSS), [DVR_ASK], factory))
    found = dvr.search({DVR4[1]: facts}, "00:50:79:66:68:07", (), by_mac=True)
    assert [h.address for h in found.hits] == ["10.10.40.2"]


# --- following the owner, not the path ------------------------------------


def test_a_relayed_entry_follows_the_owner_and_never_the_bcb(estate, capsys):
    # dc2-ctrl-01 advertises 10.20.30.41; dc1-bcb-01 is only the next hop.
    code = where(estate, "-d", "edge-1", "10.20.30.41")
    out = capsys.readouterr().out
    assert "advertised by dc2-ctrl-01" in out
    assert "dc1-bcb-01" not in out
    # Nothing is captured for dc2-ctrl-01, so it cannot be read here.
    assert "dc2-ctrl-01 could not be read" in out
    assert code == 2


def test_known_to_dvr_is_a_direction_and_never_not_found(estate, capsys):
    where(estate, "-d", "edge-1", "10.20.30.41")
    out = capsys.readouterr().out
    assert "DIRECTION ONLY" in out
    assert "NOT FOUND" not in out


# --- what counts as a DvR node --------------------------------------------


def test_a_switch_with_no_dvr_instance_is_not_a_dvr_node(tmp_path):
    # The live answer of every switch outside a domain. It comes back without
    # an error, which is why it used to be counted as a DvR node that was asked.
    box = tmp_path / "plain-1"
    box.mkdir()
    for name in ("show_dvr_host-entries.txt", "show_dvr_members.txt"):
        (box / name).write_text("There is no DVR instance.\n", encoding="utf-8")
    factory = RunnerFactory("offline", capture_root=tmp_path)
    capture = collect_one(Node("plain-1", "x", Platform.VOSS), [DVR_ASK, DVR_MEMBERS_ASK], factory)
    facts = facts_for(capture)
    assert capture.reachable
    assert not dvr.carries_dvr(facts)
    assert not dvr.is_dvr_node(facts)
    assert dvr.search({"plain-1": facts}, "10.0.0.1", ()).asked == ()


def test_sources_take_the_authoritative_node_and_skip_what_it_covers(factory):
    paired = RunnerFactory("offline", capture_root=RECONSTRUCTED)
    asks = [DVR_MEMBERS_ASK]
    facts = {
        "a": facts_for(collect_one(Node("fe-paired-01", "x", Platform.VOSS), asks, paired)),
        "b": facts_for(collect_one(Node(DVR4[1], "x", Platform.VOSS), asks, factory)),
    }
    assert dvr.sources(facts) == ["a"]


def test_with_no_node_authoritative_every_dvr_node_is_a_source(factory):
    asks = [DVR_MEMBERS_ASK]
    facts = {n: facts_for(collect_one(Node(n, "x", Platform.VOSS), asks, factory)) for n in DVR4}
    assert dvr.sources(facts) == list(DVR4)
