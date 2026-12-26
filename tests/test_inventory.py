"""The inventory: the Nornir shape, the native shape, CSV, and selection."""

from __future__ import annotations

import pytest
from fabric_weft.session import Platform

from nethelp.core.inventory import InventoryError, load_inventory, select


def test_reads_a_nornir_hosts_file(tmp_path):
    p = tmp_path / "hosts.yaml"
    p.write_text(
        "dc1-s1-01:\n"
        "  hostname: 10.1.1.1\n"
        "  platform: extreme_vsp\n"
        "  groups: [fabric, core]\n"
        "  data: {site: dc1, role: bcb, release: 9.4.2}\n",
        encoding="utf-8",
    )
    (node,) = load_inventory(p)
    assert (node.name, node.host, node.platform) == ("dc1-s1-01", "10.1.1.1", Platform.VOSS)
    assert (node.site, node.role, node.release) == ("dc1", "bcb", "9.4.2")
    assert node.groups == ("fabric", "core")


def test_reads_csv_the_way_voss_audit_writes_it(tmp_path):
    p = tmp_path / "inv.csv"
    p.write_text("hostname,ip,groups\ncore-01,10.0.0.1,fabric;core\n", encoding="utf-8")
    (node,) = load_inventory(p)
    assert node.host == "10.0.0.1"
    assert node.groups == ("fabric", "core")


def test_a_device_without_an_address_is_refused(tmp_path):
    p = tmp_path / "hosts.yaml"
    p.write_text("devices:\n  a: {platform: voss}\n", encoding="utf-8")
    with pytest.raises(InventoryError, match="no hostname"):
        load_inventory(p)


def test_an_unknown_platform_names_the_known_ones(tmp_path):
    p = tmp_path / "hosts.yaml"
    p.write_text("devices:\n  a: {hostname: 1.1.1.1, platform: nx-os}\n", encoding="utf-8")
    with pytest.raises(InventoryError, match="voss"):
        load_inventory(p)


def test_selection_filters_and_globs(inventory):
    # Counted against the fixture rather than hard-coded, so adding a capture
    # to the shared inventory does not break an assertion about globbing.
    nodes = load_inventory(inventory)
    leaves = [n for n in nodes if n.role == "leaf"]
    assert len(select(nodes, sites=["lab"])) == 4
    assert len(select(nodes, names=["*fe-01"])) == 1
    assert len(select(nodes, roles=["leaf"])) == len(leaves) > 0
    assert len(select(nodes)) == len(nodes)  # no filter means everything


def test_a_filter_matching_nothing_raises_rather_than_passing_quietly(inventory):
    # An empty selection would report zero failures, which reads as a pass.
    with pytest.raises(InventoryError, match="no device in the inventory matches"):
        select(load_inventory(inventory), sites=["nowhere"])
