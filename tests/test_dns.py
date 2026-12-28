"""The DNS tool. The input handling is pure and tested exhaustively; only the
two loopback lookups touch a resolver, so the suite runs with no network."""

from __future__ import annotations

import argparse

import pytest

from telltale.tools.dns.cli import build_queries
from telltale.tools.dns.resolve import (
    Answer,
    Direction,
    Summary,
    expand_network,
    forward,
    looks_like_address,
    looks_like_network,
    reverse,
)


def args(**kwargs) -> argparse.Namespace:
    base = {
        "items": [],
        "file": [],
        "from_inventory": False,
        "inventory": "inventory.yaml",
        "device": [],
        "site": [],
        "role": [],
        "group": [],
        "platform": [],
        "forward": False,
        "reverse": False,
        "limit": 1024,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


# --- classification -------------------------------------------------------


@pytest.mark.parametrize("text", ["10.0.0.1", "::1", "0.0.0.0"])
def test_addresses_are_recognised(text):
    assert looks_like_address(text)


@pytest.mark.parametrize("text", ["host-a", "10.0.0", "10.0.0.0/24", ""])
def test_non_addresses_are_not(text):
    assert not looks_like_address(text)


@pytest.mark.parametrize("text", ["10.0.0.0/24", "10.0.0.5/24", "2001:db8::/126"])
def test_networks_are_recognised(text):
    assert looks_like_network(text)


def test_a_bare_address_is_not_a_network():
    assert not looks_like_network("10.0.0.1")


# --- CIDR -----------------------------------------------------------------


def test_a_cidr_expands_to_its_hosts():
    assert expand_network("10.7.35.0/30") == ["10.7.35.1", "10.7.35.2"]


def test_a_single_address_prefix_still_expands():
    # /32 and /31 have no "hosts" by the usual definition but are reasonable
    # things to ask about.
    assert expand_network("10.7.35.9/32") == ["10.7.35.9"]
    assert len(expand_network("10.7.35.8/31")) == 2


def test_a_large_prefix_is_refused_with_the_number_it_would_take():
    with pytest.raises(ValueError, match="65534 addresses"):
        expand_network("10.0.0.0/16")


def test_the_limit_can_be_raised_deliberately():
    assert len(expand_network("10.0.0.0/22", limit=2000)) == 1022


# --- input handling -------------------------------------------------------


def test_a_name_goes_forward_and_an_address_goes_back():
    queries = build_queries(args(items=["host-a", "10.0.0.1"]))
    assert [q.direction for q in queries] == [Direction.FORWARD, Direction.REVERSE]


def test_a_cidr_becomes_a_reverse_sweep():
    queries = build_queries(args(items=["10.7.35.0/30"]))
    assert len(queries) == 2
    assert all(q.direction is Direction.REVERSE for q in queries)
    assert "10.7.35.0/30" in queries[0].source


def test_forcing_a_direction_overrides_the_guess():
    (query,) = build_queries(args(items=["10.0.0.1"], forward=True))
    assert query.direction is Direction.FORWARD


def test_a_cidr_is_a_sweep_even_when_forward_is_forced():
    # Resolving a prefix as a name is meaningless; the useful question about a
    # subnet is which addresses answer.
    queries = build_queries(args(items=["10.7.35.0/30"], forward=True))
    assert len(queries) == 2, "an empty list would satisfy the all() below"
    assert all(q.direction is Direction.REVERSE for q in queries)


def test_duplicates_are_looked_up_once():
    queries = build_queries(args(items=["host-a", "host-a", "10.0.0.1", "10.0.0.1"]))
    assert len(queries) == 2


def test_a_file_is_read_with_comments_and_blank_lines_skipped(tmp_path):
    p = tmp_path / "hosts.txt"
    p.write_text("# comment\nhost-a\n\n  host-b  \n", encoding="utf-8")
    queries = build_queries(args(file=[str(p)]))
    assert [q.value for q in queries] == ["host-a", "host-b"]


def test_only_the_first_field_of_a_line_is_used(tmp_path):
    # A pasted CSV row or a hosts-file line works without being cleaned up.
    p = tmp_path / "hosts.txt"
    p.write_text("10.0.0.1, some label, ignored\nhost-b\tcomment\n", encoding="utf-8")
    queries = build_queries(args(file=[str(p)]))
    assert [q.value for q in queries] == ["10.0.0.1", "host-b"]


def test_an_inline_comment_is_stripped(tmp_path):
    p = tmp_path / "hosts.txt"
    p.write_text("host-a  # the core switch\n", encoding="utf-8")
    (query,) = build_queries(args(file=[str(p)]))
    assert query.value == "host-a"


def test_files_and_arguments_combine(tmp_path):
    p = tmp_path / "hosts.txt"
    p.write_text("host-b\n", encoding="utf-8")
    queries = build_queries(args(items=["host-a"], file=[str(p)]))
    assert [q.value for q in queries] == ["host-a", "host-b"]


def test_a_missing_file_exits_with_a_message(tmp_path):
    with pytest.raises(SystemExit, match="no such file"):
        build_queries(args(file=[str(tmp_path / "nope.txt")]))


def test_no_input_at_all_exits_with_what_to_do(tmp_path):
    with pytest.raises(SystemExit, match="nothing to look up"):
        build_queries(args())


def test_the_inventory_can_be_the_list(inventory):
    queries = build_queries(args(from_inventory=True, inventory=str(inventory), site=["lab"]))
    assert len(queries) == 4
    assert all(q.direction is Direction.FORWARD for q in queries)


# --- resolving ------------------------------------------------------------


def test_loopback_resolves_both_ways():
    answer = forward("localhost")
    assert answer.ok and any(a in answer.results for a in ("127.0.0.1", "::1"))
    assert reverse("127.0.0.1").ok


def test_every_address_is_reported_not_just_the_first():
    # gethostbyname returns one address and hides round-robin; getaddrinfo does
    # not. localhost normally has both a v4 and a v6 address.
    answer = forward("localhost")
    assert len(answer.results) >= 1
    assert answer.as_row()["count"] == len(answer.results)


def test_a_malformed_address_blames_the_input_not_dns():
    answer = reverse("192.168.1")
    assert not answer.ok
    assert "not an IP address" in answer.error


def test_a_bad_entry_returns_an_answer_rather_than_raising():
    # One bad line in a pasted list must not end the run.
    assert reverse("not-an-ip").ok is False


# --- summary --------------------------------------------------------------


def test_the_summary_counts_and_sets_the_exit_code():
    answers = [
        Answer("a", Direction.FORWARD, True, ("10.0.0.1", "10.0.0.2")),
        Answer("b", Direction.FORWARD, False, error="no such name"),
    ]
    s = Summary.of(answers)
    assert (s.total, s.ok, s.failed, s.multi) == (2, 1, 1, 1)
    assert s.exit_code == 1
    assert s.by_error == {"no such name": 1}


def test_nothing_resolved_is_exit_two_not_one():
    s = Summary.of([Answer("a", Direction.FORWARD, False, error="x")])
    assert s.exit_code == 2


def test_everything_resolved_is_exit_zero():
    assert Summary.of([Answer("a", Direction.FORWARD, True, ("1.1.1.1",))]).exit_code == 0


def test_an_empty_run_is_not_a_pass():
    assert Summary.of([]).exit_code == 2


def test_a_truncated_address_that_resolves_anyway_is_flagged():
    # getaddrinfo("192.168.1") returns 192.168.0.1 rather than failing: a
    # pasted column with a truncated value would otherwise produce a
    # plausible-looking row with no hint that anything was wrong.
    answer = forward("192.168.1")
    if answer.ok:  # the behaviour is the resolver's, not ours
        assert answer.note
        assert "not a full IP address" in answer.note
        assert answer.as_row()["detail"] == answer.note
    else:
        assert answer.error


def test_a_normal_name_carries_no_note():
    assert not forward("localhost").note
