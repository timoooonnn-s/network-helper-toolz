"""The examples in `docs/commands.md` have to stay runnable.

Every example on that page is real output, produced by replaying the captures in
`tests/captures/` through the real code. That is only worth something while the
commands still exist: a renamed flag turns the whole page into confident
fiction, and nothing about reading it would reveal that.

So this pins the two things that rot silently - the invocations and the flags
they use - against the actual parser.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from telltale.cli import build_parser

DOCS = Path(__file__).resolve().parent.parent / "docs" / "commands.md"
README = Path(__file__).resolve().parent.parent / "README.md"

#: Lines in the page that show a command being run, e.g. `$ tt health --site dc1`.
INVOCATION = re.compile(r"^\$ (tt .+?)(?: \\)?$", re.MULTILINE)


def invocations() -> list[str]:
    text = DOCS.read_text()
    found: list[str] = []
    # A wrapped invocation ends in a backslash and continues on the next line.
    for block in re.split(r"\n(?=\$ tt )", text):
        if not block.startswith("$ tt "):
            continue
        line = block.split("\n\n", 1)[0]
        found.append(" ".join(part.rstrip("\\").strip() for part in line.splitlines())[2:])
    return found


def test_the_page_actually_contains_the_examples() -> None:
    """Guard the guard: a regex that matches nothing would pass every test below."""
    assert len(invocations()) >= 12, "docs/commands.md should show every command being run"


@pytest.mark.parametrize("command", invocations(), ids=lambda c: c.split()[1])
def test_every_example_invocation_still_parses(command: str) -> None:
    """Each `$ tt ...` on the page is accepted by the real CLI.

    This is what catches a renamed or moved flag. `--allow-skips` lived on
    `tt verify` alone while `tt health` printed advice to use it, which is the
    exact failure this test exists for.
    """
    argv = shlex.split(command)[1:]
    build_parser().parse_args(argv)


def test_every_command_is_documented() -> None:
    """No command may be missing from the page."""
    # Taken from the help text rather than argparse internals: it is what a
    # reader sees, and it does not break when argparse changes shape.
    help_text = build_parser().format_help()
    body = help_text.split("positional arguments:", 1)[-1].split("options:", 1)[0]
    tools = set(re.findall(r"^    ([a-z]+)$", body, re.MULTILINE))
    assert tools, "no subcommands found in the help text; this test needs rewriting"
    page = DOCS.read_text()
    undocumented = sorted(t for t in tools if f"## `tt {t}`" not in page)
    assert not undocumented, f"docs/commands.md has no section for: {undocumented}"


def test_the_readme_points_at_the_page() -> None:
    """The overview has to lead somewhere, or nobody finds the detail."""
    assert "docs/commands.md" in README.read_text()
