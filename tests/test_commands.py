"""The command set: what this tool sends, and what it can do with the answers.

Both tests here guard against the same kind of rot - a gap between the commands
this tool reads and the parsers that exist - in opposite directions. Neither
failure mode is visible in a report: one makes a complete run say INCOMPLETE
forever, the other reads a command from the switch and quietly ignores it.
"""

from __future__ import annotations

from fabric_weft import UnknownCommandError
from fabric_weft.registry import find_parser

from telltale.tools.statecheck.commands import GROUPS, UNPARSED


def test_unparsed_is_not_stale() -> None:
    """Every UNPARSED entry must still genuinely lack a parser.

    An entry costs a SKIP on every run and a SKIP forces INCOMPLETE, so a stale
    one makes a complete run report as incomplete forever - and nothing about
    reading the report would reveal that the command parses fine now.
    `show vlacp interface` sat here after its parser landed and did exactly that.
    """
    stale = []
    for command in UNPARSED:
        try:
            find_parser(command)
        except UnknownCommandError:
            continue
        stale.append(command)
    assert not stale, f"these now have a parser and must be removed from UNPARSED: {stale}"


def test_every_command_this_tool_sends_can_be_parsed_or_is_declared() -> None:
    """No command may be sent whose output quietly goes nowhere.

    Either fabric-weft parses it, or it is in UNPARSED with a reason the report
    prints. A command in neither is read from the switch, written to raw/, and
    then silently ignored.
    """
    undeclared = []
    for asks in GROUPS.values():
        for ask in asks:
            try:
                find_parser(ask.command)
            except UnknownCommandError:
                if ask.command not in UNPARSED:
                    undeclared.append(ask.command)
    assert not undeclared, f"sent but neither parsed nor declared in UNPARSED: {undeclared}"


def test_every_command_this_tool_sends_is_read_by_something(factory, monkeypatch) -> None:
    """A command that parses, and that nothing reads, is still thrown away.

    The two tests above both passed for a whole day while
    `show vlacp interface` was sent on every run with a `lacp` group, had a
    working parser and no `UNPARSED` entry - and no `Facts` property, no check
    and no snapshot group. It cost a round trip per device and produced
    nothing. Parseability and consumption are different questions and this is
    the second one.

    `Facts` is the only route from a captured command to a check, so touching
    every property of it is the same as asking "could anything read this".

    Several capture sets, unioned, because one of those properties is a
    fallback: `lldp_neighbors` reads `show lldp neighbor summary` only when the
    detailed command gave nothing. On a switch where the detailed command works
    the summary is never touched, and on the 8.10 box it is the only one there
    is. Both are correct, so the question is whether *any* switch can reach the
    command, not whether this one did. This test found that distinction itself.
    """
    from telltale.core.facts import Facts

    from .conftest import FABRIC4, LAB, SPARSE, read

    asked = {ask.command for group in GROUPS.values() for ask in group}
    seen: set[str] = set()
    original = Facts.records

    def spy(self: Facts, command: str) -> tuple[object, ...]:
        seen.add(command)
        return original(self, command)

    monkeypatch.setattr(Facts, "records", spy)
    for device in (FABRIC4[0], SPARSE, LAB[0]):
        facts = read(device, factory)
        for name in dir(Facts):
            if isinstance(getattr(Facts, name, None), property):
                getattr(facts, name)

    unread = asked - seen - set(UNPARSED)
    assert not unread, (
        f"sent to every switch and read by nothing: {sorted(unread)}. "
        f"Give it a `Facts` property and a check, or declare it in UNPARSED."
    )
