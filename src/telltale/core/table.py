"""Plain text tables, and the CSV/JSON of the same rows.

Every tool that produces rows gets the same three outputs from one place, so
`--csv` means the same thing everywhere and a column never renders differently
in two tools.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Sequence
from typing import Any

Row = dict[str, Any]


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(_cell(v) for v in value)
    return str(value)


def columns_of(rows: Sequence[Row]) -> list[str]:
    """Every key any row has, first-seen order preserved."""
    out: list[str] = []
    for row in rows:
        for key in row:
            if key not in out:
                out.append(key)
    return out


def text(
    rows: Sequence[Row],
    columns: Sequence[str] | None = None,
    *,
    empty: str = "nothing to show",
    max_width: int = 60,
) -> str:
    """A left-aligned table. No colour: these go to files as well as screens."""
    if not rows:
        return empty + "\n"
    cols = list(columns or columns_of(rows))
    cells = [[_cell(row.get(c)) for c in cols] for row in rows]
    widths = [
        min(max(len(c), max((len(r[i]) for r in cells), default=0)), max_width)
        for i, c in enumerate(cols)
    ]
    lines = ["  ".join(c.upper().ljust(w) for c, w in zip(cols, widths, strict=True)).rstrip()]
    lines.append("  ".join("-" * w for w in widths).rstrip())
    for row in cells:
        lines.append(
            "  ".join(
                (v if len(v) <= w else v[: w - 1] + "\u2026").ljust(w)
                for v, w in zip(row, widths, strict=True)
            ).rstrip()
        )
    return "\n".join(lines) + "\n"


def as_csv(rows: Sequence[Row], columns: Sequence[str] | None = None) -> str:
    if not rows:
        return ""
    cols = list(columns or columns_of(rows))
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({c: _cell(row.get(c)) for c in cols})
    return buf.getvalue()


def as_json(rows: Iterable[Row]) -> str:
    return json.dumps(list(rows), indent=2, default=str) + "\n"
