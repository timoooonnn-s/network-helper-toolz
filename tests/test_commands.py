"""The command set: what this tool sends, and what it can do with the answers.

Both tests here guard against the same kind of rot - a gap between the commands
this tool reads and the parsers that exist - in opposite directions. Neither
failure mode is visible in a report: one makes a complete run say INCOMPLETE
forever, the other reads a command from the switch and quietly ignores it.
"""

from __future__ import annotations

from fabric_weft import UnknownCommandError
from fabric_weft.registry import find_parser

from nethelp.tools.statecheck.commands import GROUPS, UNPARSED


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
