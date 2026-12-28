"""Tidying the switch's own text, without changing what it said.

Fabric Engine prefixes every command's output with a three-line banner::

    ********************************************************************
                    Command Execution Time: Fri Jul 17 20:19:17 2026 CEST
    ********************************************************************

It is the single most annoying thing about diffing two captures: the one line
that is guaranteed to differ is the one line that carries no information about
the switch. Every ordinary diff tool reports it, so every comparison starts
with a false hit, on every file.

It is stripped when `raw/` is written, so that `diff`, `vimdiff` and whatever
else is to hand are useful on a run directory without being told to ignore
anything. `--raw-verbatim` keeps it for a run where the bytes matter more than
the reading.

Nothing else is touched. This is not a normaliser: trailing spaces, blank lines
and the switch's own column alignment are left exactly as they came, because
`raw/` is evidence and the only defensible edit is one that removes a clock.
"""

from __future__ import annotations

import re

#: The rule line above and below the banner. Length varies with the command.
_RULE = re.compile(r"^\*{10,}\s*$")

#: The banner's own line. The indent is 16 spaces on 8.10 and two tabs on 9.4,
#: which is why matching the literal text, not the layout, is the only thing
#: that works across releases.
_STAMP = re.compile(r"^\s*Command Execution Time:", re.IGNORECASE)


def strip_banner(text: str) -> str:
    """Remove every execution-time banner, and the blank line that follows it.

    Only a complete rule / stamp / rule block is removed. A `***` line on its
    own, or the words appearing in a table, are left alone - a half-matched
    pattern must never eat a line of real output.
    """
    if "Command Execution Time:" not in text:
        return text

    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        if (
            i + 2 < len(lines)
            and _RULE.match(lines[i])
            and _STAMP.match(lines[i + 1])
            and _RULE.match(lines[i + 2])
        ):
            i += 3
            # The banner is followed by one blank line. Dropping it too leaves
            # the output starting at its real first line.
            if i < len(lines) and not lines[i].strip():
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "".join(out)


def banner_time(text: str) -> str | None:
    """The time the switch said it ran the command, if it said.

    Stripped from `raw/`, but worth keeping where it belongs: `run.log` records
    when *we* asked, and these two disagreeing is how you find a switch whose
    clock is wrong.
    """
    for line in text.splitlines()[:8]:
        if match := _STAMP.match(line):
            return line[match.end() :].strip() or None
    return None
