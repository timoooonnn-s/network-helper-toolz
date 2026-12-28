"""The inventory: the Nornir shape, the native shape, CSV, and selection."""

from __future__ import annotations

import pytest
from fabric_weft.session import Platform

from telltale.core.inventory import InventoryError, load_inventory, select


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


# --- filtering on anything the inventory carries ---------------------------


@pytest.fixture
def rich(tmp_path):
    """An inventory with upgrade groups and columns nobody built a flag for."""
    p = tmp_path / "inventory.yaml"
    p.write_text(
        "devices:\n"
        "  dc1-s1-01:\n"
        "    {hostname: 10.1.1.1, platform: voss, site: dc1, role: bcb,\n"
        "     groups: [fabric, wave-1],\n"
        "     data: {upgrade_group: wave-1, rack: A11}}\n"
        "  dc1-s1-02:\n"
        "    {hostname: 10.1.1.2, platform: voss, site: dc1, role: bcb,\n"
        "     groups: [fabric, wave-2],\n"
        "     data: {upgrade_group: wave-2, rack: A12}}\n"
        "  dc2-s1-01:\n"
        "    {hostname: 10.2.1.1, platform: ers, site: dc2, role: access,\n"
        "     groups: [edge, wave-2],\n"
        "     data: {upgrade_group: wave-2, rack: B01}}\n",
        encoding="utf-8",
    )
    return p


def names(nodes) -> list[str]:
    return sorted(n.name for n in nodes)


def test_a_column_nobody_built_a_flag_for_is_filterable(rich):
    nodes = load_inventory(rich)
    assert names(select(nodes, where=[("upgrade_group", "wave-2")])) == [
        "dc1-s1-02",
        "dc2-s1-01",
    ]


def test_where_accepts_a_glob(rich):
    assert names(select(load_inventory(rich), where=[("rack", "A*")])) == [
        "dc1-s1-01",
        "dc1-s1-02",
    ]


def test_where_is_case_insensitive(rich):
    assert names(select(load_inventory(rich), where=[("UPGRADE_GROUP", "WAVE-1")])) == ["dc1-s1-01"]


def test_where_matches_a_list_valued_field_if_any_entry_matches(rich):
    assert names(select(load_inventory(rich), where=[("groups", "wave-2")])) == [
        "dc1-s1-02",
        "dc2-s1-01",
    ]


def test_where_reaches_the_built_in_columns_too(rich):
    assert names(select(load_inventory(rich), where=[("site", "dc2")])) == ["dc2-s1-01"]
    assert names(select(load_inventory(rich), where=[("platform", "ers")])) == ["dc2-s1-01"]


def test_an_unknown_where_key_names_the_real_ones(rich):
    with pytest.raises(InventoryError, match="upgrade_group"):
        select(load_inventory(rich), where=[("nonsense", "1")])


def test_a_where_that_matches_nothing_raises_rather_than_passing_quietly(rich):
    with pytest.raises(InventoryError, match="no device in the inventory matches"):
        select(load_inventory(rich), where=[("upgrade_group", "wave-99")])


# --- exclude ---------------------------------------------------------------


def test_exclude_takes_one_out_of_a_set(rich):
    nodes = load_inventory(rich)
    assert names(select(nodes, groups=["wave-2"], exclude=["dc2-*"])) == ["dc1-s1-02"]


def test_exclude_wins_over_an_explicit_name(rich):
    # "this group, except the two already done" cannot be said any other way,
    # so exclude is applied last and always wins. Excluding the only thing you
    # asked for leaves nothing, and an empty selection raises by the same rule
    # as any other: it would otherwise report a cheerful zero failures.
    nodes = load_inventory(rich)
    with pytest.raises(InventoryError, match="no device in the inventory matches"):
        select(nodes, names=["dc1-s1-01"], exclude=["dc1-s1-01"])
    # ... and it really is the exclude doing it.
    assert names(select(nodes, names=["dc1-s1-01"])) == ["dc1-s1-01"]


def test_exclude_accepts_globs(rich):
    assert names(select(load_inventory(rich), exclude=["dc1-*"])) == ["dc2-s1-01"]


# --- how the filters combine ----------------------------------------------


def test_different_filters_and_together_values_or_together(rich):
    nodes = load_inventory(rich)
    # (01 or 02) and in dc1 -> both; (01 or dc2's) and in dc1 -> just the one.
    assert len(select(nodes, names=["dc1-s1-01", "dc1-s1-02"], sites=["dc1"])) == 2
    assert names(select(nodes, names=["dc1-s1-01", "dc2-s1-01"], sites=["dc1"])) == ["dc1-s1-01"]


def test_the_field_lookup_answers_for_everything_it_claims(rich):
    node = next(n for n in load_inventory(rich) if n.name == "dc1-s1-01")
    # `fields` is what the lookup answers to, not what happens to be filled in -
    # `release` is a real column and is empty on this node.
    assert "release" in node.fields
    assert node.field("release") is None
    for name in ("name", "hostname", "platform", "site", "role", "groups", "upgrade_group", "rack"):
        assert name in node.fields
        assert node.field(name) is not None, name
    assert node.field("nothing-like-this") is None
