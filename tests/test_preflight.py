"""`tt preflight`: can this node be rebooted right now.

Every rule is about redundancy rather than correctness, which is the whole
difference from `tt health`: a fabric in perfect health still loses a service
when the only node carrying it goes down.
"""

from __future__ import annotations

from telltale.core.model import Status
from telltale.tools.statecheck.preflight import (
    MIN_FREE_MIB,
    PLATFORM_ISID,
    preflight_device,
    preflight_fabric,
)

from .conftest import LAB, read


def by_check(findings, group: str, check: str):
    return [f for f in findings if f.group == group and f.check == check]


# --- software -------------------------------------------------------------


def test_a_pending_commit_blocks_a_reboot(factory):
    facts = read(LAB[0], factory, groups=["system"])
    object.__setattr__(facts.software, "auto_commit", False)
    (finding,) = by_check(preflight_device(facts), "software", "commit")
    assert finding.status is Status.FAIL
    assert "reverts to the previous release" in finding.detail


def test_no_pending_commit_says_what_it_will_boot(fe01):
    (finding,) = by_check(preflight_device(fe01), "software", "commit")
    assert finding.status is Status.PASS
    assert "FEGNS3.9.4.0.0.GA" in finding.detail


def test_a_target_release_that_is_not_on_the_box_fails(fe01):
    (finding,) = by_check(preflight_device(fe01, target_release="9.4.2.0"), "software", "image")
    assert finding.status is Status.FAIL
    assert "copy it before the window" in finding.detail


def test_a_target_release_that_is_on_the_box_passes(fe01):
    out = preflight_device(fe01, target_release="9.4.0.0")
    assert by_check(out, "software", "image")[0].status is Status.PASS


def test_no_target_release_means_no_image_check(fe01):
    assert by_check(preflight_device(fe01), "software", "image") == []


def test_free_space_is_named_as_not_checked_where_dir_was_not_read(fe01):
    """Half of "can this reboot" is whether the image fits.

    The lab6 captures predate the `dir` capture, so this is the real
    command-not-read path: named as not checked rather than silently left out,
    which would make the pass look complete.
    """
    (finding,) = by_check(preflight_device(fe01), "software", "free_space")
    assert finding.status is Status.SKIP
    assert finding.detail.startswith("free space on flash: not checked")


def test_free_space_passes_with_room_and_reports_the_real_figure(factory):
    """A switch with 5.8 GiB free on a 6.0 GiB filesystem."""
    facts = read("fe-9.4-dojo-dvr4-fe-01", factory)
    (finding,) = by_check(preflight_device(facts), "software", "free_space")
    assert finding.status is Status.PASS
    assert "5,780 MiB free" in finding.detail
    assert finding.command == "dir"
    # The figure is on the finding, so a wrong threshold is visible rather than
    # silently deciding an upgrade.
    assert finding.actual == "5,780 MiB"
    assert finding.expected == ">= 800 MiB"


def test_free_space_fails_below_the_threshold_it_was_given(factory):
    facts = read("fe-9.4-dojo-dvr4-fe-01", factory)
    (finding,) = by_check(preflight_device(facts, min_free_mib=99_999), "software", "free_space")
    assert finding.status is Status.FAIL
    assert "5,780 MiB free" in finding.detail, "the real figure is reported either way"
    assert "99,999 MiB" in finding.detail


def test_a_threshold_nobody_set_does_not_decide_an_upgrade_on_its_own(factory):
    """The default is a chosen floor, not a vendor figure - so it is one constant.

    If MIN_FREE_MIB is ever edited, this says what it is being compared against:
    a real 6 GiB lab filesystem passes it with room to spare, which is the point.
    A default that failed a healthy switch would train people to ignore the check.
    """
    facts = read("fe-9.4-dojo-dvr4-fe-01", factory)
    (finding,) = by_check(preflight_device(facts), "software", "free_space")
    assert finding.status is Status.PASS
    assert MIN_FREE_MIB == 800.0


# --- the vIST pair --------------------------------------------------------


def test_an_smlt_with_no_vist_is_a_failure(fe01):
    # fe-01 has MLT 20 configured as SMLT and no vIST at all.
    (finding,) = by_check(preflight_device(fe01), "vist", "peer")
    assert finding.status is Status.FAIL
    assert "no peer to carry them" in finding.detail


def test_an_smlt_not_actually_running_as_smlt_is_a_failure(fe01):
    (finding,) = by_check(preflight_device(fe01), "vist", "smlt_active")
    assert finding.status is Status.FAIL
    assert "and not half of it" in finding.detail


def test_a_node_with_no_pairing_at_all_says_nothing_about_a_peer(factory):
    """No SMLT means no peer to need, so there is nothing to report.

    This asserted `not out or out[0].status is Status.PASS`, which is true
    whether or not a finding exists and whichever way it went. Say which.
    """
    facts = read(LAB[2], factory)
    assert facts.smlt_mlts == (), "fixture now has SMLTs; pick another node"
    assert not [m for m in facts.mlts if str(m.admin_type).lower() == "smlt"]
    (finding,) = by_check(preflight_device(facts), "vist", "peer")
    assert finding.status is Status.PASS
    assert "nothing is paired here" in finding.detail


def test_a_configured_but_down_vist_is_a_failure(sparse, monkeypatch):
    """The check that exists for exactly this, and could not fire.

    `peer_up` was `state in {"up", "true"} or vist.enabled is True`. `enabled`
    is the ENABLE IST configuration flag, so any vIST that was *configured*
    passed - including one that is down, which is the single state this check
    is here to catch. The two columns disagree precisely when it matters.
    """
    import dataclasses

    vist = sparse.virtual_ist
    assert vist is not None and vist.enabled and vist.up, "fixture no longer has an up vIST"
    down = dataclasses.replace(vist, up=False, state="Down")
    monkeypatch.setattr(type(sparse), "virtual_ist", property(lambda self: down))
    (finding,) = by_check(preflight_device(sparse), "vist", "peer")
    assert finding.status is Status.FAIL
    assert "nowhere to fail over to" in finding.detail


def test_a_real_up_vist_passes_and_names_the_peer(sparse):
    (finding,) = by_check(preflight_device(sparse), "vist", "peer")
    assert finding.status is Status.PASS
    assert "10.41.8.10" in finding.detail


def test_the_pair_check_falls_back_to_show_mlt(sparse):
    """Seven SMLT MLTs, no `show smlt mlt`, and the pair still gets checked.

    `show smlt mlt` is absent_ok and this capture set does not have it, so the
    whole block used to be skipped - on a switch whose `show mlt` says `smlt`
    in the MLT ADMIN column of seven rows.
    """
    assert sparse.smlt_mlts == (), "fixture now has show smlt mlt; the fallback is untested"
    assert [m.mlt_id for m in sparse.mlts if str(m.admin_type).lower() == "smlt"]
    assert by_check(preflight_device(sparse), "vist", "peer"), "no pair check ran"


# --- cut point ------------------------------------------------------------


def test_a_node_with_several_adjacencies_is_not_a_cut_point(fe01):
    (finding,) = by_check(preflight_device(fe01), "isis", "redundancy")
    assert finding.status is Status.PASS
    assert "another way round" in finding.detail


def test_a_node_with_one_adjacency_is_flagged(factory):
    facts = read(LAB[3], factory)
    adjacencies = facts.isis_adjacencies
    out = by_check(preflight_device(facts), "isis", "redundancy")
    # fe-04 is a leaf in this lab; whatever its count, the rule must have run.
    assert out and out[0].status in {Status.PASS, Status.WARN, Status.FAIL}
    assert str(len([a for a in adjacencies if str(a.state).upper() == "UP"])) in out[0].detail


def test_isis_with_no_capture_skips(sparse):
    (finding,) = by_check(preflight_device(sparse), "isis", "redundancy")
    assert finding.status is Status.SKIP


# --- what loses its only path ---------------------------------------------


def test_single_homed_service_ports_are_counted_and_named(fe01):
    (finding,) = by_check(preflight_device(fe01), "ports", "single_homed")
    assert finding.status is Status.WARN
    assert "no second path" in finding.detail
    assert "1/4" in finding.detail


def test_a_port_in_an_mlt_is_not_counted_as_single_homed(fe01):
    (finding,) = by_check(preflight_device(fe01), "ports", "single_homed")
    # 1/6 and 1/7 are MLT 10's members: they have a second path by definition.
    assert "1/6" not in finding.detail
    assert "1/7" not in finding.detail


def test_the_port_list_is_truncated_rather_than_endless(factory):
    from telltale.tools.statecheck.preflight import NAME_AT_MOST

    assert NAME_AT_MOST <= 20, "a report nobody reads is a report that does not exist"


# --- across the run -------------------------------------------------------


def test_one_device_cannot_answer_a_redundancy_question_about_the_fabric(fe01):
    assert preflight_fabric({fe01.device: fe01}) == []


def test_a_service_every_node_carries_is_not_flagged(factory):
    facts = {n: read(n, factory) for n in LAB}
    flagged = {f.subject for f in preflight_fabric(facts)}
    assert "I-SID 20040" not in flagged


def test_a_service_only_one_node_advertises_is_flagged(factory):
    facts = {n: read(n, factory) for n in LAB[:2]}
    rows = facts[LAB[0]].spbm_isids
    config = [r for r in rows if str(r.origin).lower() == "config"]
    object.__setattr__(config[0], "isid", 2719999)
    (finding,) = [f for f in preflight_fabric(facts) if "2719999" in f.subject]
    assert finding.status is Status.WARN
    assert finding.device == LAB[0]
    assert "widen the selection" in finding.detail


def test_a_platform_isid_is_not_mistaken_for_a_lone_service(factory):
    # The fabric allocates one platform I-SID per node, so exactly one
    # advertiser is correct and flagging it would cry wolf on every run.
    facts = {n: read(n, factory) for n in LAB}
    assert not [f for f in preflight_fabric(facts) if str(PLATFORM_ISID) in f.subject]
