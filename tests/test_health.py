"""Health rules, including the cross-device ones a single node cannot see."""

from __future__ import annotations

import shutil
from pathlib import Path

from telltale.core.facts import Facts
from telltale.core.model import Status
from telltale.core.runners import RunnerFactory
from telltale.tools.statecheck.health import health_device, health_fabric

from .conftest import CAPTURES, DVR4, FABRIC4, LAB, read


def by_check(findings, group: str, check: str):
    return [f for f in findings if f.group == group and f.check == check]


def test_a_healthy_fabric_node_reports_its_adjacencies_up(fe01):
    (finding,) = by_check(health_device(fe01), "isis", "all_up")
    assert finding.status is Status.PASS


def test_a_node_with_no_capture_skips_rather_than_claiming_health(sparse):
    (finding,) = by_check(health_device(sparse), "isis", "all_up")
    assert finding.status is Status.SKIP


def test_an_mlt_with_no_members_is_flagged(factory):
    facts = read(LAB[2], factory)
    members = by_check(health_device(facts), "mlt", "members")
    assert any(f.status is Status.WARN and "no members" in f.detail for f in members)


def test_a_down_port_bound_to_a_service_warns_but_an_unused_one_does_not(fe01):
    out = by_check(health_device(fe01), "ports", "oper")
    flagged = {f.subject for f in out}
    assert "1/8" in flagged, "1/8 is bound to I-SID 30100 and down"
    # An admin-up, unpatched access port is normal. Reporting all of them every
    # run is how a report gets ignored.
    assert "1/20" not in flagged


def test_off_scheme_isids_are_aggregated_into_one_finding(fe01):
    out = by_check(health_device(fe01), "isid", "convention")
    assert len(out) == 1, "one finding per I-SID buries everything else in the report"
    assert out[0].status is Status.WARN
    assert "20040" in out[0].detail


def test_health_never_invents_a_failure_on_a_clean_node(fe01):
    assert not [f for f in health_device(fe01) if f.status is Status.FAIL]


# --- across the run -------------------------------------------------------


def test_cross_device_rules_need_more_than_one_device(fe01):
    assert health_fabric({fe01.device: fe01}) == []


def test_a_consistent_release_across_the_run_passes(factory):
    facts = {n: read(n, factory) for n in LAB}
    (finding,) = [f for f in health_fabric(facts) if f.check == "consistency"]
    assert finding.status is Status.PASS
    assert finding.device == "run"


def test_a_release_spread_warns_and_names_who_runs_what(factory):
    facts = {n: read(n, factory) for n in LAB[:2]}
    # Pretend one node was upgraded, which is the situation before a rollout.
    object.__setattr__(facts[LAB[1]].software, "primary_release", "FEGNS3.9.4.2.0.GA")
    (finding,) = [f for f in health_fabric(facts) if f.check == "consistency"]
    assert finding.status is Status.WARN
    assert LAB[1] in finding.detail
    assert "9.4.2.0" in finding.detail


def test_a_service_reaching_the_fabric_is_not_flagged(factory):
    # fe-01 advertises 20040 and fe-02 has discovered it.
    facts = {n: read(n, factory) for n in LAB[:2]}
    reach = [f for f in health_fabric(facts) if f.check == "reaches_fabric"]
    assert not any("20040" in f.subject for f in reach)


def test_a_service_nobody_else_discovered_is_flagged(factory):
    facts = {n: read(n, factory) for n in LAB[:2]}
    # fe-03's VLAN-10 service is not in fe-01/fe-02's world at all.
    facts[LAB[0]] = read(LAB[2], factory)
    out = [f for f in health_fabric(facts) if f.check == "reaches_fabric"]
    # `all(...)` alone passed if the rule stopped firing altogether, which is
    # the failure this test is named for. Say that something was flagged, and
    # which service.
    assert out, "fe-03's service is in nobody else's database and nothing was flagged"
    assert all(f.status is Status.FAIL for f in out)


def test_duplicate_nicknames_are_a_failure(factory):
    facts = {n: read(n, factory) for n in LAB[:2]}
    rows = facts[LAB[0]].spbm_nicknames
    object.__setattr__(rows[0], "nickname", rows[1].nickname)
    out = [f for f in health_fabric(facts) if f.check == "unique"]
    assert out and out[0].status is Status.FAIL
    assert "breaks SPBM forwarding" in out[0].detail


def test_lldp_and_isis_disagreeing_about_a_port_warns(factory):
    facts = {n: read(n, factory) for n in LAB[:2]}
    adj = facts[LAB[0]].isis_adjacencies[0]
    object.__setattr__(adj, "host_name", "someone-else")
    out = [f for f in health_fabric(facts) if f.check == "agreement"]
    assert out and out[0].status is Status.WARN
    # It lands on the device, not on the run: it is about one cable.
    assert out[0].device == LAB[0]


def test_a_pending_software_commit_is_a_failure(factory):
    facts = read(LAB[0], factory, groups=["system"])
    object.__setattr__(facts.software, "auto_commit", False)
    out = [f for f in health_device(facts) if f.check == "commit"]
    assert out and out[0].status is Status.FAIL
    assert "revert to the previous release" in out[0].detail


# --- the vIST, which could not report anything until the field name was fixed -


def test_a_real_vist_is_read_rather_than_passed_over(sparse):
    """The 8.10 leaf prints `IST STATUS up`; the sweep has to say so.

    This is the regression test for a field name. `health_device` asked
    `VirtualIst` for `oper_up`, a field it has never had, so the read returned
    None on every switch and *neither* branch fired - a split pair produced no
    finding at all. The only vIST tests in this suite ran against fe-01, which
    has no vIST, so they exercised the `None` path and nothing else.
    """
    (finding,) = by_check(health_device(sparse), "mlt", "state")
    assert finding.status is Status.PASS
    assert "10.41.8.10" in finding.detail, "name the peer: it is what an engineer looks up next"


def test_a_down_vist_is_a_failure(sparse, monkeypatch):
    """The branch that matters, forced: the lab has no split pair to capture."""
    vist = sparse.virtual_ist
    assert vist is not None and vist.up, "fixture no longer has an up vIST"
    monkeypatch.setattr(type(sparse), "virtual_ist", property(lambda self: _down(vist)))
    (finding,) = by_check(health_device(sparse), "mlt", "state")
    assert finding.status is Status.FAIL
    assert "pair is split" in finding.detail


def _down(vist):
    import dataclasses

    return dataclasses.replace(vist, up=False, state="Down")


def test_an_mlt_is_not_called_healthy_when_the_port_table_is_missing(sparse):
    """Eight MLTs, seven of them SMLT, and no `show interfaces ... state`.

    The member test used `getattr(states.get(m), "oper_up", True)`, so a member
    with no row defaulted to *up* and every MLT on this switch read as healthy
    in silence. A skip is the honest answer.
    """
    (finding,) = [f for f in by_check(health_device(sparse), "mlt", "members")]
    assert finding.status is Status.SKIP
    assert "show interfaces gigabitEthernet state" in finding.detail
    # One finding for all eight, not eight copies of the same sentence - the
    # argument the I-SID rule already makes about burying the report.
    for mlt in sparse.mlts:
        assert str(mlt.mlt_id) in finding.detail


def test_a_member_missing_from_the_port_table_is_unknown_not_up(fe01, monkeypatch):
    """One absent row must not read as a healthy member.

    The whole table going missing is the obvious case; one row going missing is
    the one that used to pass silently, because `getattr(None, "oper_up", True)`
    answers `True`.
    """
    members = [m for mlt in fe01.mlts for m in (mlt.members or ())]
    known = {r.port for r in fe01.port_states}
    missing = next(m for m in members if m in known)
    trimmed = tuple(r for r in fe01.port_states if r.port != missing)
    monkeypatch.setattr(type(fe01), "port_states", property(lambda self: trimmed))
    out = [f for f in health_device(fe01) if f.status is Status.SKIP and missing in f.detail]
    assert out, f"{missing} vanished from the port table and no MLT rule noticed"


# --- the three commands that were collected and thrown away ------------------


def test_vlacp_is_read_at_all(fabric4):
    """`show vlacp interface` was sent on every run and never looked at.

    It stayed in the `UNPARSED` map after fabric-weft's parser landed, then came
    out of it, and nothing replaced it: no `Facts` property, no check, no
    snapshot group. The command cost a round trip per device and produced
    nothing. It is also on the operator's must-have list.
    """
    assert len(fabric4.vlacp_ports) == 26
    assert [p.port for p in fabric4.vlacp_ports if p.admin_enabled] == ["1/1"]


def test_a_healthy_vlacp_port_is_not_reported(fabric4):
    """1/1 is up and the other 25 are disabled. None of that is a finding."""
    assert by_check(health_device(fabric4), "lacp", "vlacp") == []


def test_vlacp_configured_and_not_answering_is_a_failure(fabric4, monkeypatch):
    """The condition VLACP exists to detect, and the one no other check sees.

    Constructed: the lab has no transport network to break, so no capture of
    this estate can contain a `true/false/DOWN` row. Everything else about the
    record is the real one from 1/1.
    """
    import dataclasses

    real = next(p for p in fabric4.vlacp_ports if p.admin_enabled)
    assert real.oper_enabled, "1/1 is supposed to be up in this capture"
    broken = dataclasses.replace(real, oper_enabled=False, port_state="DOWN")
    monkeypatch.setattr(type(fabric4), "vlacp_ports", property(lambda self: (broken,)))
    (finding,) = by_check(health_device(fabric4), "lacp", "vlacp")
    assert finding.status is Status.FAIL
    assert "carries nothing" in finding.detail


def test_port_errors_are_read_and_a_clean_port_is_quiet(fabric4):
    assert len(fabric4.port_errors) == 26
    assert all(p.clean for p in fabric4.port_errors), "fixture is supposed to be all zeros"
    assert by_check(health_device(fabric4), "ports", "errors") == []


def test_a_port_counting_crc_errors_is_reported_as_fcs(fabric4, monkeypatch):
    """Constructed: all four real captures of this command are entirely zeros.

    VOSS prints CRC under ERROR FCS and has no column called CRC, so the
    finding has to name both or nobody will find it.
    """
    import dataclasses

    real = fabric4.port_errors[0]
    dirty = dataclasses.replace(real, fcs=4821, align=3)
    monkeypatch.setattr(type(fabric4), "port_errors", property(lambda self: (dirty,)))
    (finding,) = by_check(health_device(fabric4), "ports", "errors")
    assert finding.status is Status.WARN
    assert "FCS/CRC 4,821" in finding.detail
    assert "cumulative" in finding.detail, "a raw counter without that caveat misleads"


def test_a_discard_only_port_is_not_called_faulty(fabric4, monkeypatch):
    """A rate-limit drop is policy working; a discard can be a full buffer."""
    import dataclasses

    real = fabric4.port_errors[0]
    policy = dataclasses.replace(real, in_discards=90_000, rate_limit_drops=12_000)
    monkeypatch.setattr(type(fabric4), "port_errors", property(lambda self: (policy,)))
    assert by_check(health_device(fabric4), "ports", "errors") == []


def test_the_factory_ddm_state_is_reported(fabric4):
    """Traps on, monitoring off: every switch ships this way.

    Reading `ddm-traps-send` alone says optical alerting is on, about a switch
    where nothing is watching the optics, so no trap can ever be sent.
    """
    optics = fabric4.optics
    assert optics is not None and optics.traps_send and not optics.monitoring
    (finding,) = by_check(health_device(fabric4), "optics", "monitoring")
    assert finding.status is Status.WARN
    assert "factory default" in finding.detail, "do not make this read like somebody's error"


def test_ddm_actually_watching_passes(fabric4, monkeypatch):
    import dataclasses

    watching = dataclasses.replace(fabric4.optics, monitoring=True)
    monkeypatch.setattr(type(fabric4), "optics", property(lambda self: watching))
    (finding,) = by_check(health_device(fabric4), "optics", "monitoring")
    assert finding.status is Status.PASS


def test_optics_that_could_not_be_read_is_a_skip_not_a_silence(fe01):
    """The lab6 sets predate the command, which is the release-spread case."""
    assert fe01.optics is None
    (finding,) = by_check(health_device(fe01), "optics", "monitoring")
    assert finding.status is Status.SKIP


# --- DvR -------------------------------------------------------------------


def test_a_dvr_controller_reports_its_role_and_domain(dvr4: Facts) -> None:
    out = health_device(dvr4)
    state = [f for f in out if f.group == "dvr" and f.check == "state"]
    assert len(state) == 1
    assert state[0].status is Status.PASS
    assert "Controller" in state[0].detail
    assert "domain 1" in state[0].detail


def test_a_node_that_resolved_half_its_domain_fails(dvr4: Facts) -> None:
    """The real state of both dvr4 Controllers, and the reason this check exists.

    Each prints `1 out of 2` in `show dvr members`: the domain declares two
    members and this node has paired with neither of the others. It goes on
    answering host queries for its own ports and sounds no less certain, which
    is what makes it worth failing over rather than warning about.
    """
    out = health_device(dvr4)
    resolved = [f for f in out if f.group == "dvr" and f.subject == "domain"]
    assert len(resolved) == 1
    assert resolved[0].status is Status.FAIL
    assert "1 of the 2" in resolved[0].detail
    assert resolved[0].command == "show dvr members"


def test_the_area_count_does_not_stand_in_for_the_domain_count(dvr4: Facts) -> None:
    """Both are reported, because on these captures they disagree.

    `show dvr backbone-members` says Home 1 of 1 - this node has resolved its
    whole area - while `show dvr members` says 1 out of 2. Judging membership by
    the area count alone passes a node that has resolved half its domain, which
    is exactly what the first version of this check did.
    """
    out = health_device(dvr4)
    backbone = [f for f in out if f.group == "dvr" and f.subject == "backbone"]
    domain = [f for f in out if f.group == "dvr" and f.subject == "domain"]
    assert len(backbone) == 1
    assert backbone[0].status is Status.PASS
    assert domain[0].status is Status.FAIL


def test_a_switch_with_no_dvr_instance_says_nothing_about_dvr(fe01: Facts) -> None:
    """`There is no DVR instance.` is an answer, so it produces no finding.

    Not a PASS - "not a DvR node" on every switch of a sweep is noise - and not
    a SKIP, which would claim nobody asked. The switch was asked and answered.
    """
    out = health_device(fe01)
    assert [f for f in out if f.group == "dvr"] == []


def test_an_unreadable_dvr_command_is_a_skip_and_not_silence(sparse: Facts) -> None:
    """The 8.10 box has no `show dvr` in its capture set at all."""
    out = health_device(sparse)
    skips = [f for f in out if f.group == "dvr"]
    assert skips
    assert all(f.status is Status.SKIP for f in skips)
    assert any("show dvr" in f.detail for f in skips)


# --- VLACP, globally off -----------------------------------------------------


def test_ports_configured_while_vlacp_is_globally_off_are_reported_once(
    factory: RunnerFactory, tmp_path: Path
) -> None:
    """The trap: `vlacp enable` on a port while the switch-wide switch is off.

    `show vlacp interface` prints such a port `true/false`, character for
    character what it prints for a port whose partner has gone silent. One is a
    cable to go and look at; the other is one missing global command. Reported
    once, against the global setting, instead of once per port with a reason
    that is not true.
    """
    capture = tmp_path / FABRIC4[0]
    shutil.copytree(CAPTURES / FABRIC4[0], capture)
    (capture / "show_vlacp.txt").write_text(
        (capture / "show_vlacp.txt").read_text().replace("Vlacp: enable", "Vlacp: disable")
    )
    facts = read(FABRIC4[0], RunnerFactory("offline", capture_root=tmp_path))
    out = health_device(facts)

    globals_ = [f for f in out if f.subject == "vlacp global"]
    assert len(globals_) == 1
    assert globals_[0].status is Status.FAIL
    assert "1/1" in globals_[0].detail
    assert "disabled for the switch" in globals_[0].detail
    # ... and the per-port reading, whose stated reason would be wrong, is gone.
    assert [f for f in out if f.check == "vlacp"] == []


def test_with_vlacp_on_globally_the_per_port_check_still_fires(
    factory: RunnerFactory, tmp_path: Path
) -> None:
    """The mirror case: the guard must not switch the per-port rule off.

    Same port in the same state - `true/false/DOWN` - but VLACP is on for the
    switch, so this time the far end really is not answering and the per-port
    FAIL is the right finding. If the global guard were wrong, this is the
    report that would go quiet.
    """
    capture = tmp_path / FABRIC4[0]
    shutil.copytree(CAPTURES / FABRIC4[0], capture)
    per_port = capture / "show_vlacp_interface.txt"
    per_port.write_text(
        per_port.read_text().replace("1/1   true    true    UP", "1/1   true    false   DOWN", 1)
    )
    facts = read(FABRIC4[0], RunnerFactory("offline", capture_root=tmp_path))
    out = health_device(facts)

    assert [f for f in out if f.subject == "vlacp global"] == []
    port_findings = [f for f in out if f.check == "vlacp"]
    assert len(port_findings) == 1
    assert port_findings[0].status is Status.FAIL
    assert port_findings[0].subject == "1/1"
    assert "far end is not answering" in port_findings[0].detail


# --- DvR: a Controller that advertises nothing -------------------------------
#
# The rule used to compare `show dvr interfaces` against `show dvr routes` and
# FAIL on an enabled interface whose subnet was missing. Measured on a live
# 9.4.0.0 Controller on 2026-12-28: that state cannot be reached. A dead access
# port leaves the route in place, removing the VLAN's I-SID is refused, and
# turning IP Shortcuts off empties both tables at once. What DOES happen is
# `no dvr enable` on the VLANs - the interfaces stay listed with Admin State
# disable and the routes go - and the old rule PASSED on it, because it filtered
# on `admin_enabled` before looking, and that is the one state the fault
# switches off. These tests use that switch's real output.

GATEWAYS_OFF = CAPTURES / "_gateways-off"


def _with_gateways_off(tmp_path: Path) -> Facts:
    """The dvr4 set with the three DvR tables replaced by the real broken ones."""
    capture = tmp_path / DVR4[0]
    shutil.copytree(CAPTURES / DVR4[0], capture)
    for name in ("show_dvr.txt", "show_dvr_interfaces.txt", "show_dvr_routes.txt"):
        shutil.copyfile(GATEWAYS_OFF / name, capture / name)
    return read(DVR4[0], RunnerFactory("offline", capture_root=tmp_path))


def test_a_controller_that_advertises_its_subnets_passes(dvr4: Facts) -> None:
    out = health_device(dvr4)
    advertising = [f for f in out if f.group == "dvr" and f.check == "advertising"]
    assert len(advertising) == 1
    assert advertising[0].status is Status.PASS
    assert advertising[0].command == "show dvr routes"
    assert "advertises 1 subnet(s)" in advertising[0].detail


def test_a_controller_that_lists_its_gateways_and_advertises_none_fails(tmp_path: Path) -> None:
    """The finding this rule exists for, from the switch that produced it.

    `show dvr` still says Role Controller and Operational State Up, all four
    interfaces are still listed, and `show dvr routes` is empty. Every other DvR
    rule here passes on this node.
    """
    out = health_device(_with_gateways_off(tmp_path))

    advertising = [f for f in out if f.check == "advertising"]
    assert len(advertising) == 1
    assert advertising[0].status is Status.FAIL
    assert "lists 4 DvR interface(s)" in advertising[0].detail
    assert "4 of them administratively disabled" in advertising[0].detail
    assert advertising[0].expected == "at least 1 subnet advertised"
    assert advertising[0].actual == "0 advertised"


def test_the_disabled_interfaces_do_not_talk_the_rule_out_of_firing(tmp_path: Path) -> None:
    """The bug in the first version of this check, pinned so it cannot come back.

    Filtering the interfaces on `admin_enabled` before comparing leaves nothing
    to compare in exactly this fault, and the rule then reports a Controller
    that routes nothing as healthy.
    """
    facts = _with_gateways_off(tmp_path)
    assert [i.admin_enabled for i in facts.dvr_interfaces] == [False, False, False, False]
    assert facts.dvr_routes == ()
    statuses = {f.status for f in health_device(facts) if f.check == "advertising"}
    assert statuses == {Status.FAIL}, "a Controller advertising nothing must not read as healthy"


def test_a_controller_with_no_dvr_interface_at_all_warns(tmp_path: Path) -> None:
    """A build that stopped after `dvr controller` looks exactly like this."""
    capture = tmp_path / DVR4[0]
    shutil.copytree(CAPTURES / DVR4[0], capture)
    for name in ("show_dvr_interfaces.txt", "show_dvr_routes.txt"):
        rows = [
            line
            for line in (capture / name).read_text().splitlines()
            if not line.startswith("10.10.")
        ]
        (capture / name).write_text("\n".join(rows).replace(" out of 1 ", " out of 0 ") + "\n")
    facts = read(DVR4[0], RunnerFactory("offline", capture_root=tmp_path))

    (advertising,) = [f for f in health_device(facts) if f.check == "advertising"]
    assert advertising.status is Status.WARN
    assert "no DvR interface configured at all" in advertising.detail


def test_an_unreadable_routes_table_on_a_dvr_node_is_a_skip(tmp_path: Path) -> None:
    """Not a pass. A node whose routes could not be read has a domain whose
    subnets nobody checked, which is the gap this whole branch is about.

    It is also why `facts.dvr_routes` is read BEFORE the guard that uses it:
    `Facts.records` is what records the gap, so a table no rule asked for is a
    table `_unread` cannot report, and the check vanishes instead of skipping.
    """
    capture = tmp_path / DVR4[0]
    shutil.copytree(CAPTURES / DVR4[0], capture)
    (capture / "show_dvr_routes.txt").unlink()
    facts = read(DVR4[0], RunnerFactory("offline", capture_root=tmp_path))
    out = health_device(facts)

    advertising = [f for f in out if f.check == "advertising"]
    assert len(advertising) == 1
    assert advertising[0].status is Status.SKIP
    assert "not checked: show dvr routes" in advertising[0].detail
