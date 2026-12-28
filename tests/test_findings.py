"""The one sentence that says a check could not run.

`verify`, `health` and `preflight` each grew their own spelling of it, and the
cost showed up in a real report:

    free space on flash: not checked: not checked: dir was refused

One helper supplied the prefix and the caller supplied it again, because
nothing said which of them owned it.
"""

from __future__ import annotations

import pytest

from telltale.core.findings import not_checked


def test_the_ordinary_case():
    assert (
        not_checked("show virtual-ist", "no capture of it in this capture set")
        == "not checked: show virtual-ist no capture of it in this capture set"
    )


@pytest.mark.parametrize(
    "why",
    [
        "not checked: was refused by the account",
        "not checked: not checked: was refused by the account",
        "  not checked: was refused by the account",
    ],
)
def test_a_reason_that_already_carries_the_prefix_does_not_double_it(why: str):
    """The caller got it wrong; the report must not.

    Absorbing this rather than asserting on it is deliberate. A wrong prefix is
    a cosmetic mistake in the one sentence an operator reads when something
    could not be checked, and refusing to render it at all would turn that into
    a crash in the middle of a sweep.
    """
    assert not_checked("dir", why) == "not checked: dir was refused by the account"


def test_a_reason_that_opens_with_the_command_does_not_repeat_it():
    """`gaps` sometimes records "dir was refused", already naming the command."""
    assert not_checked("dir", "dir was refused") == "not checked: dir was refused"


def test_nothing_trailing_when_there_is_no_reason():
    assert not_checked("dir", "") == "not checked: dir"


def test_every_tool_uses_it():
    """A grep, as a test: a fourth spelling is how the doubling got in.

    Two sites build a sentence of their own, both in `health` and both about
    MLT members, because they say something `not_checked()` cannot:

    * the aggregated one, which names every MLT id that could not be judged
      without the port table - one finding instead of eight copies;
    * the partial one, "not checked **in full**", for an MLT where some members
      have a row and some do not.

    So the rule is not "nobody writes the sentence" but "whoever does, says why
    in the same breath". A new bespoke sentence outside `health`, or one that
    is not about MLT members, fails here and has to earn its place.

    `report.py` writes "N not checked and accepted (--allow-skips)", which is a
    count in the summary line rather than a reason on a finding; it is excluded
    by name, not by accident.
    """
    import pathlib

    root = pathlib.Path(__file__).parent.parent / "src" / "telltale"
    bespoke = []
    for path in sorted(root.rglob("*.py")):
        if path.name == "findings.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            text = line.strip()
            if "not checked" not in text or text.startswith("#"):
                continue
            if "not_checked(" in text or "not checked and accepted" in text:
                continue
            bespoke.append((str(path.relative_to(root)), number, text))

    assert bespoke, "not_checked() is not the only sentence; this test has gone blind"
    for where, number, text in bespoke:
        assert where == "tools/statecheck/health.py", (
            f"{where}:{number} writes its own 'not checked' sentence: {text!r}. "
            f"Use `not_checked()` unless it genuinely says something that cannot."
        )
    assert len(bespoke) == 2, (
        f"expected exactly the two MLT member sentences, got {[f'{w}:{n}' for w, n, _ in bespoke]}"
    )
