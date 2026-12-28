"""Which devices a run is about.

A device list is never typed into a command line for a real change: it is
resolved from the inventory, which is the system of record. This module reads
the Nornir YAML shape the estate already keeps, so no inventory has to be
rewritten, and a small native shape for a one-off list.

It reads no credentials. Resolving those is the tool's job - see
`telltale.core.runners` - because this layer should be safe to import, print and
test with nothing secret anywhere near it.
"""

from __future__ import annotations

import csv
import fnmatch
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from fabric_weft.session import Device, Platform

# netmiko driver names as a Nornir inventory spells them, to our platform.
_NETMIKO_PLATFORMS = {
    "extreme_vsp": Platform.VOSS,
    "extreme_voss": Platform.VOSS,
    "avaya_vsp": Platform.VOSS,
    "extreme_ers": Platform.ERS,
    "avaya_ers": Platform.ERS,
    "extreme_boss": Platform.ERS,
    "juniper": Platform.JUNOS,
    "juniper_junos": Platform.JUNOS,
}

# ?? ?? X 00 ??  -  building, floor/room, vendor letter, generation, function.
# Only the vendor letter is trusted enough to read; the function segment is
# explicitly untrusted and nothing here branches on it.
HOSTNAME_RE = re.compile(
    r"^(?P<building>[^-]{2})-(?P<floor>[^-]{2})-(?P<vendor>[a-z])(?P<gen>\d{2})-(?P<function>.{2})$",
    re.I,
)
_VENDOR_LETTERS = {"s": "extreme", "j": "juniper", "c": "cisco"}


class InventoryError(Exception):
    """The inventory could not be read, or a selection matched nothing."""


@dataclass(frozen=True, slots=True)
class Node:
    """One device, as the inventory knows it.

    `role` and `site` come from the inventory, never from the hostname: the
    function segment of a name is untrusted by policy, so deriving a role from
    it would build automation on the one thing the estate says not to trust.
    """

    name: str
    host: str
    platform: Platform
    site: str | None = None
    role: str | None = None
    release: str | None = None
    groups: tuple[str, ...] = ()
    console: str = ""
    data: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def device(self) -> Device:
        """The `fabric_weft.session` value a runner takes."""
        return Device(self.name, self.host, self.platform, self.console)

    def field(self, name: str) -> Any:
        """One named value, whether it is a column of its own or a `data:` key.

        This is what makes `--where` work for a column nobody has invented yet:
        add `upgrade_group: wave-2` to the inventory and it is filterable the
        same day, with no change here.
        """
        key = name.strip().lower()
        if key in {"name", "hostname"}:
            return self.name if key == "name" else self.host
        if key in {"platform"}:
            return self.platform.value
        if key in {"site", "role", "release", "console"}:
            return getattr(self, key)
        if key in {"group", "groups"}:
            return list(self.groups)
        for found, value in self.data.items():
            if found.strip().lower() == key:
                return value
        return None

    @property
    def fields(self) -> list[str]:
        """Every name `field()` would answer to on this node, for an error
        message that tells somebody what they could have typed."""
        return sorted(
            {"name", "hostname", "platform", "site", "role", "release", "groups"}
            | {str(k) for k in self.data}
        )

    @property
    def vendor_from_name(self) -> str | None:
        """The vendor the hostname claims, or None if it does not parse.

        Informational only - for flagging a device whose name and inventory
        platform disagree, which is a data-quality finding worth seeing.
        """
        m = HOSTNAME_RE.match(self.name)
        return _VENDOR_LETTERS.get(m["vendor"].lower()) if m else None


def _platform(value: Any, name: str) -> Platform:
    if isinstance(value, Platform):
        return value
    text = str(value or "").strip().lower()
    if not text:
        raise InventoryError(f"{name}: no platform. Set 'platform:' to voss, ers or junos.")
    if text in _NETMIKO_PLATFORMS:
        return _NETMIKO_PLATFORMS[text]
    try:
        return Platform(text)
    except ValueError:
        known = sorted({p.value for p in Platform} | set(_NETMIKO_PLATFORMS))
        raise InventoryError(
            f"{name}: unknown platform {value!r}; known: {', '.join(known)}"
        ) from None


def _node_from_mapping(name: str, raw: dict[str, Any]) -> Node:
    data = dict(raw.get("data") or {})
    host = raw.get("hostname") or raw.get("host") or data.get("mgmt_ip") or ""
    if not host:
        raise InventoryError(f"{name}: no hostname/host. A run needs an address to reach it.")
    groups = raw.get("groups") or []
    if isinstance(groups, str):
        groups = [g.strip() for g in groups.replace(";", ",").split(",") if g.strip()]
    return Node(
        name=name,
        host=str(host),
        platform=_platform(raw.get("platform") or data.get("platform"), name),
        site=raw.get("site") or data.get("site"),
        role=raw.get("role") or data.get("role"),
        release=str(raw["release"])
        if raw.get("release")
        else (str(data["release"]) if data.get("release") else None),
        groups=tuple(str(g) for g in groups),
        console=str(raw.get("console") or ""),
        data=data,
    )


def load_inventory(path: str | Path) -> list[Node]:
    """Read an inventory file. YAML (Nornir `hosts.yaml` or native) or CSV.

    Nornir shape - a mapping of name to host - is detected rather than declared,
    because that file already exists and should not need a wrapper key added to
    it just for this suite.
    """
    p = Path(path)
    if not p.is_file():
        raise InventoryError(f"no inventory at {p}")
    if p.suffix.lower() == ".csv":
        return _load_csv(p)
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise InventoryError(f"{p}: not valid YAML: {exc}") from exc
    if not isinstance(doc, dict):
        raise InventoryError(f"{p}: expected a mapping of devices at the top level")

    raw_devices = doc.get("devices")
    if raw_devices is None:
        # Nornir hosts.yaml: every top-level key is a device.
        raw_devices = {k: v for k, v in doc.items() if isinstance(v, dict)}
    if isinstance(raw_devices, list):
        pairs = []
        for entry in raw_devices:
            if not isinstance(entry, dict) or not entry.get("name"):
                raise InventoryError(f"{p}: every entry under 'devices:' needs a 'name'")
            pairs.append((str(entry["name"]), entry))
    else:
        pairs = [(str(k), v) for k, v in raw_devices.items()]
    if not pairs:
        raise InventoryError(f"{p}: no devices found")
    return [_node_from_mapping(name, raw) for name, raw in pairs]


def _load_csv(p: Path) -> list[Node]:
    """`hostname,ip,platform[,groups,site,role,release]`, as voss-audit writes it."""
    rows = list(csv.DictReader(p.read_text(encoding="utf-8").splitlines()))
    if not rows:
        raise InventoryError(f"{p}: no rows")
    nodes = []
    for i, row in enumerate(rows, start=2):
        clean = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        name = clean.get("hostname") or clean.get("name")
        if not name:
            raise InventoryError(f"{p}:{i}: no hostname column")
        nodes.append(
            _node_from_mapping(
                name,
                {
                    "hostname": clean.get("ip") or clean.get("host"),
                    "platform": clean.get("platform") or "voss",
                    "groups": clean.get("groups", ""),
                    "site": clean.get("site") or None,
                    "role": clean.get("role") or None,
                    "release": clean.get("release") or None,
                },
            )
        )
    return nodes


def matches(node: Node, key: str, pattern: str) -> bool:
    """Does `node`'s `key` match `pattern`? Case-insensitive, globs allowed.

    A list-valued field (groups) matches if any of its entries does, so
    `--where groups=wave-*` reads the way somebody expects.
    """
    value = node.field(key)
    want = pattern.strip().lower()
    if value is None:
        return False
    candidates = value if isinstance(value, (list, tuple)) else [value]
    return any(fnmatch.fnmatch(str(v).strip().lower(), want) for v in candidates)


def select(
    nodes: Sequence[Node],
    *,
    names: Iterable[str] = (),
    sites: Iterable[str] = (),
    roles: Iterable[str] = (),
    groups: Iterable[str] = (),
    platforms: Iterable[str] = (),
    where: Iterable[tuple[str, str]] = (),
    exclude: Iterable[str] = (),
) -> list[Node]:
    """The nodes matching every filter given. `names` accepts shell globs.

    Filters of different kinds are ANDed and values within one kind are ORed,
    so `-d a -d b --site dc1` means "(a or b) and in dc1" - which is how
    everybody reads it. `exclude` is applied last and always wins: "this
    upgrade group, except the two that are already done" is the common shape
    and it cannot be expressed any other way.

    An empty filter does not match everything *silently*: a caller that passes
    no filter at all gets the whole list back, which is what a health sweep
    wants, but a filter that matches nothing raises rather than returning an
    empty run that would report a cheerful zero failures.
    """
    names, sites = list(names), [s.lower() for s in sites]
    roles, groups = [r.lower() for r in roles], [g.lower() for g in groups]
    wanted_platforms = {_platform(p, "--platform") for p in platforms}
    where, exclude = list(where), list(exclude)

    known = {f for n in nodes for f in n.fields}
    for key, _ in where:
        if key.strip().lower() not in known:
            raise InventoryError(
                f"--where {key}=...: no device in the inventory has a '{key}'. "
                f"Known: {', '.join(sorted(known))}"
            )

    out = []
    for n in nodes:
        if names and not any(fnmatch.fnmatch(n.name, pat) for pat in names):
            continue
        if sites and (n.site or "").lower() not in sites:
            continue
        if roles and (n.role or "").lower() not in roles:
            continue
        if groups and not ({g.lower() for g in n.groups} & set(groups)):
            continue
        if wanted_platforms and n.platform not in wanted_platforms:
            continue
        if where and not all(matches(n, key, value) for key, value in where):
            continue
        if exclude and any(fnmatch.fnmatch(n.name, pat) for pat in exclude):
            continue
        out.append(n)

    if not out and (names or sites or roles or groups or wanted_platforms or where):
        asked = ", ".join(
            part
            for part in (
                f"names={list(names)}" if names else "",
                f"sites={sites}" if sites else "",
                f"roles={roles}" if roles else "",
                f"groups={groups}" if groups else "",
                f"platforms={[p.value for p in wanted_platforms]}" if wanted_platforms else "",
                f"where={[f'{k}={v}' for k, v in where]}" if where else "",
            )
            if part
        )
        raise InventoryError(
            f"no device in the inventory matches {asked}. "
            f"{len(nodes)} device(s) available: {', '.join(n.name for n in nodes[:8])}"
            + (", ..." if len(nodes) > 8 else "")
        )
    return out
