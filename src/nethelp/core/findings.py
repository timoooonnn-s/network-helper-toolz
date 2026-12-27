"""The sentences a finding is built from, written once.

`verify`, `health` and `preflight` each build `Finding`s, and each grew its own
constructor and its own spelling of "this could not be checked". That is how
`nh preflight` came to print

    free space on flash: not checked: not checked: dir was refused

- one helper supplied the prefix and the caller supplied it again, because
  nothing said which of them owned it. The wording is a contract with whoever
  reads the report at 03:00, so it lives in one function.
"""

from __future__ import annotations

PREFIX = "not checked: "


def not_checked(command: str, why: str) -> str:
    """ "not checked: <command> <why>", with the prefix applied exactly once.

    `why` is the reason as `Facts.gaps` records it - "no capture of it in this
    capture set", "was refused by the account", "could not be parsed: ...". It
    is a fragment, not a sentence, and it does not carry the prefix. Passing one
    that already does is the mistake this function exists to absorb, so it is
    taken off rather than doubled.
    """
    reason = why.strip()
    while reason.startswith(PREFIX):
        reason = reason[len(PREFIX) :].strip()
    command = command.strip()
    if reason.startswith(command) and command:
        # The caller passed "dir was refused" for the command `dir`: do not say
        # `dir` twice.
        return f"{PREFIX}{reason}"
    return f"{PREFIX}{command} {reason}".rstrip()
