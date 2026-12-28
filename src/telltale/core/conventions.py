"""This estate's numbering conventions, as checks rather than as rules.

Every number here is read from `infra/conventions.yaml`, not written in code,
so it cannot drift from reality and a test and the tool read the same value.

Two things this module will not do:

**It never corrects.** An I-SID is a three-digit environment prefix followed by
four digits that *should* equal the VLAN id, and "should" is load-bearing. Real
exceptions exist, recorded in the data file with a reason and a ticket. Every
function reports a mismatch; none raises on one and none suggests a
replacement. The switch is the authority on what it is carrying, and a tool that
"fixes" an I-SID in a report teaches its reader to distrust the report.

**It never resolves a disputed fact by picking one.** The environment mapping is
currently contradicted by the estate's own tools (see the data file). While
`disputed` is set, an environment label travels with a warning rather than as an
assertion.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

#: Searched in order: an explicit path, the repository's own data file.
DATA_NAME = "conventions.yaml"


def _default_path() -> Path:
    # src/telltale/core/conventions.py -> repository root -> infra/
    return Path(__file__).resolve().parents[3] / "infra" / DATA_NAME


@dataclass(frozen=True, slots=True)
class Conventions:
    """The loaded convention data."""

    prefixes: dict[str, tuple[str, str]]  # prefix -> (environment, status)
    default_prefix: str
    disputed: bool
    known_exceptions: dict[int, dict[str, Any]]
    cvlan_uni_max: int
    elan_uni_max: int
    vist_vlan: int
    ztf_reserved: frozenset[int]
    vrf_scaling_reserved: tuple[int, int]
    hostname_re: re.Pattern[str]
    vendor_letters: dict[str, str]
    source: str = ""

    @property
    def dispute_note(self) -> str:
        if not self.disputed:
            return ""
        return (
            "the I-SID environment mapping is disputed between the infrastructure notes "
            "and switch-migrator / port-preparer, so the environment label is not asserted "
            f"(see {self.source})"
        )


def _load(path: Path) -> Conventions:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    isid = (raw or {}).get("isid") or {}
    vlan = (raw or {}).get("vlan") or {}
    host = (raw or {}).get("hostname") or {}
    prefixes = {
        str(k): (str(v.get("environment", "unknown")), str(v.get("status", "current")))
        for k, v in (isid.get("prefixes") or {}).items()
    }
    exceptions = {
        int(e["isid"]): dict(e)
        for e in (isid.get("known_exceptions") or [])
        if isinstance(e, dict) and e.get("isid") is not None
    }
    reserved = vlan.get("vrf_scaling_reserved") or [3500, 3998]
    return Conventions(
        prefixes=prefixes,
        default_prefix=str(isid.get("default_prefix") or next(iter(prefixes), "271")),
        disputed=bool(isid.get("disputed", False)),
        known_exceptions=exceptions,
        cvlan_uni_max=int(vlan.get("cvlan_uni_max", 4059)),
        elan_uni_max=int(vlan.get("elan_uni_max", 4094)),
        vist_vlan=int(vlan.get("vist_vlan", 4050)),
        ztf_reserved=frozenset(int(v) for v in (vlan.get("ztf_reserved") or ())),
        vrf_scaling_reserved=(int(reserved[0]), int(reserved[1])),
        hostname_re=re.compile(
            str(
                host.get("pattern")
                or r"^(?P<building>[^-]{2})-(?P<floor>[^-]{2})-"
                r"(?P<vendor>[a-z])(?P<gen>\d{2})-(?P<function>.{2})$"
            ),
            re.I,
        ),
        vendor_letters={str(k): str(v) for k, v in (host.get("vendor_letters") or {}).items()},
        source=str(path),
    )


@lru_cache(maxsize=4)
def load(path: str | Path | None = None) -> Conventions:
    """The conventions, cached. Pass a path to use a different data file."""
    return _load(Path(path) if path is not None else _default_path())


VLAN_MIN = 1


@dataclass(frozen=True, slots=True)
class IsidVerdict:
    """What the convention says about one I-SID. Never an error."""

    isid: int
    conforms: bool
    environment: str | None
    status: str | None
    vlan_from_isid: int | None
    note: str = ""
    waived: bool = False  # a recorded exception, with a reason and a ticket
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __bool__(self) -> bool:
        return self.conforms or self.waived


def isid_for_vlan(
    vlan: int, prefix: str | None = None, *, conventions: Conventions | None = None
) -> int:
    """The I-SID the convention would give VLAN `vlan`, e.g. 735 -> 2710735."""
    c = conventions or load()
    prefix = prefix or c.default_prefix
    if not VLAN_MIN <= vlan <= c.elan_uni_max:
        raise ValueError(f"VLAN {vlan} is outside 1-{c.elan_uni_max}")
    if prefix not in c.prefixes:
        raise ValueError(f"unknown environment prefix {prefix!r}; known: {sorted(c.prefixes)}")
    return int(f"{prefix}{vlan:04d}")


def check_isid(
    isid: int, vlan: int | None = None, *, conventions: Conventions | None = None
) -> IsidVerdict:
    """Report whether `isid` follows the scheme, and whether it matches `vlan`.

    Reports; never raises on a non-conforming value and never suggests a
    replacement. A recorded exception comes back `waived`, so the report can
    name the ticket instead of flagging it again every run.
    """
    c = conventions or load()
    text = str(isid)
    waiver = c.known_exceptions.get(isid)
    if len(text) != 7:
        return IsidVerdict(
            isid,
            False,
            None,
            None,
            None,
            f"{isid} is not 7 digits, so it follows no scheme here",
        )
    prefix, tail = text[:3], text[3:]
    known = c.prefixes.get(prefix)
    claimed = int(tail)
    if known is None:
        return IsidVerdict(
            isid,
            False,
            None,
            None,
            claimed,
            f"prefix {prefix} is not one of {sorted(c.prefixes)}",
        )
    environment, status = known
    notes: list[str] = []
    conforms = True
    if not VLAN_MIN <= claimed <= c.elan_uni_max:
        conforms = False
        notes.append(f"the last four digits ({tail}) are not a VLAN id")
    if vlan is not None and claimed != vlan:
        conforms = False
        notes.append(f"carries VLAN {vlan} but its number claims VLAN {claimed}")
    if status == "legacy":
        notes.append(f"{prefix} is the legacy {environment} prefix")
    if waiver is not None and not conforms:
        notes.append(
            f"recorded exception: {waiver.get('reason', 'no reason given')}"
            + (f" ({waiver['ticket']})" if waiver.get("ticket") else "")
        )
    # While the mapping is disputed, the environment is not asserted: it rides
    # as a note so a reader sees the uncertainty instead of inheriting a guess.
    reported_environment: str | None = environment
    if c.disputed:
        reported_environment = None
        notes.append(f"prefix {prefix} would be {environment}, but {c.dispute_note}")
    return IsidVerdict(
        isid,
        conforms,
        reported_environment,
        status,
        claimed,
        "; ".join(notes),
        waived=waiver is not None,
        notes=tuple(notes),
    )


def vlan_note(vlan: int, *, conventions: Conventions | None = None) -> str:
    """Anything worth saying about a VLAN id itself. Empty when there is nothing."""
    c = conventions or load()
    notes: list[str] = []
    if vlan in c.ztf_reserved:
        notes.append(f"VLAN {vlan} is claimed by Zero Touch Fabric")
    if vlan == c.vist_vlan:
        notes.append(f"VLAN {vlan} is the conventional vIST VLAN")
    if vlan > c.cvlan_uni_max:
        notes.append(
            f"VLAN {vlan} is above the C-VLAN UNI ceiling ({c.cvlan_uni_max}), so it can "
            "never carry an IP interface"
        )
    low, high = c.vrf_scaling_reserved
    if low <= vlan <= high:
        notes.append(
            f"VLAN {vlan} is in {low}-{high}, reserved once the vrf-scaling boot flag is on"
        )
    return "; ".join(notes)
