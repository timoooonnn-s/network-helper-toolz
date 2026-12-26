"""Health rules, including the cross-device ones a single node cannot see."""

from __future__ import annotations

from nethelp.core.model import Status
from nethelp.tools.statecheck.health import health_device, health_fabric

from .conftest import LAB, read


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
