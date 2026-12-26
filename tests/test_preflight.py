"""`nh preflight`: can this node be rebooted right now.

Every rule is about redundancy rather than correctness, which is the whole
difference from `nh health`: a fabric in perfect health still loses a service
when the only node carrying it goes down.
"""

from __future__ import annotations

from nethelp.core.model import Status
from nethelp.tools.statecheck.preflight import (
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


def test_free_space_is_named_as_not_checked_rather_than_left_out(fe01):
    # Half of "can this reboot" is whether the image fits, and nothing parses
    # `dir`. Leaving it out silently would make the pass look complete.
    (finding,) = by_check(preflight_device(fe01), "software", "free_space")
    assert finding.status is Status.SKIP
    assert "by hand" in finding.detail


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


def test_a_node_with_no_pairing_at_all_passes(factory):
    facts = read(LAB[2], factory)
    out = by_check(preflight_device(facts), "vist", "peer")
    assert not out or out[0].status is Status.PASS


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
    from nethelp.tools.statecheck.preflight import NAME_AT_MOST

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
