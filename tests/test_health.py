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
