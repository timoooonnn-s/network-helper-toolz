"""The expected side: what the ticket says these switches should look like.

Nobody hand-writes the expected state of a 48-port switch, and a tool that asks
them to gets an under-specified file that passes everything. So the flow is
**seed, then edit**:

1. `tt snap --label pre` reads the switches before the change. You need this
   capture anyway - Fabric Engine has no config rollback, so it *is* the
   rollback.
2. `tt expect --from pre.json` writes a draft expectation that says what is
   true today, with a comment on every section saying where it came from.
3. You edit the handful of lines the change actually alters, and the diff of
   that file against the seed is a precise statement of intent a reviewer can
   read.
4. `tt verify --expect expected.yaml` reads the switches again and reports
   pass/fail per assertion.

**Nothing is inherited silently.** Every assertion in the file was either seeded
from a named snapshot or typed by a person, and the report says which - because
"it passed" means nothing if nobody knows what was asserted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SCHEMA = 1

_TRUE = {"up", "true", "yes", "on", "enabled", "active"}
_FALSE = {"down", "false", "no", "off", "disabled", "inactive"}


class ExpectationError(Exception):
    """The expectation file is not usable. The message names the exact path."""


# --------------------------------------------------------------------------
# reading values, with errors that name where they came from
# --------------------------------------------------------------------------


def _as_bool(value: Any, where: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ExpectationError(f"{where}: expected up/down (or true/false), got {value!r}")


def _as_int(value: Any, where: str) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ExpectationError(f"{where}: expected a whole number, got {value!r}") from None


def _as_str_list(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, int)):
        return (str(value),)
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    raise ExpectationError(f"{where}: expected a list, got {value!r}")


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ExpectationError(f"{where}: expected a mapping, got {type(value).__name__}")
    return {str(k): v for k, v in value.items()}


def _reject_unknown(raw: dict[str, Any], known: set[str], where: str) -> None:
    """A misspelled key is a silent pass, so it is an error instead.

    `oper: up` misspelled as `opr: up` would otherwise assert nothing and
    report a cheerful pass - the single most dangerous failure mode a
    verification tool has.
    """
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ExpectationError(
            f"{where}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(sorted(known))}"
        )


# --------------------------------------------------------------------------
# the model
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PortExpect:
    admin: bool | None = None
    oper: bool | None = None
    name: str | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> PortExpect:
        # `1/1: up` is the shorthand for `1/1: {oper: up}`, because that is the
        # assertion people actually write most of the time.
        if isinstance(raw, (str, bool)):
            return cls(oper=_as_bool(raw, where))
        data = _mapping(raw, where)
        _reject_unknown(data, {"admin", "oper", "name"}, where)
        return cls(
            admin=_as_bool(data["admin"], f"{where}.admin") if "admin" in data else None,
            oper=_as_bool(data["oper"], f"{where}.oper") if "oper" in data else None,
            name=str(data["name"]) if data.get("name") is not None else None,
        )


@dataclass(frozen=True, slots=True)
class LacpExpect:
    aggregating: bool | None = None
    partner_system_id: str | None = None
    partner_key: int | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> LacpExpect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"aggregating", "partner_system_id", "partner_key"}, where)
        return cls(
            aggregating=(
                _as_bool(data["aggregating"], f"{where}.aggregating")
                if "aggregating" in data
                else None
            ),
            partner_system_id=(
                str(data["partner_system_id"]).lower()
                if data.get("partner_system_id") is not None
                else None
            ),
            partner_key=(
                _as_int(data["partner_key"], f"{where}.partner_key")
                if "partner_key" in data
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class MltExpect:
    oper: bool | None = None
    members: tuple[str, ...] | None = None
    name: str | None = None
    aggregated: bool | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> MltExpect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"oper", "members", "name", "aggregated"}, where)
        return cls(
            oper=_as_bool(data["oper"], f"{where}.oper") if "oper" in data else None,
            members=(
                _as_str_list(data["members"], f"{where}.members") if "members" in data else None
            ),
            name=str(data["name"]) if data.get("name") is not None else None,
            aggregated=(
                _as_bool(data["aggregated"], f"{where}.aggregated")
                if "aggregated" in data
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class LldpExpect:
    system_name: str | None = None
    remote_port: str | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> LldpExpect:
        if isinstance(raw, str):
            return cls(system_name=raw)
        data = _mapping(raw, where)
        _reject_unknown(data, {"system_name", "remote_port"}, where)
        return cls(
            system_name=str(data["system_name"]) if data.get("system_name") else None,
            remote_port=str(data["remote_port"]) if data.get("remote_port") else None,
        )


@dataclass(frozen=True, slots=True)
class AdjacencyExpect:
    host_name: str | None = None
    state: str | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> AdjacencyExpect:
        if isinstance(raw, str):
            return cls(host_name=raw, state="UP")
        data = _mapping(raw, where)
        _reject_unknown(data, {"host_name", "state"}, where)
        return cls(
            host_name=str(data["host_name"]) if data.get("host_name") else None,
            state=str(data["state"]).upper() if data.get("state") else None,
        )


@dataclass(frozen=True, slots=True)
class IsisExpect:
    all_up: bool | None = None
    adjacencies: dict[str, AdjacencyExpect] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: Any, where: str) -> IsisExpect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"all_up", "adjacencies"}, where)
        adjacencies = _mapping(data.get("adjacencies"), f"{where}.adjacencies")
        return cls(
            all_up=_as_bool(data["all_up"], f"{where}.all_up") if "all_up" in data else None,
            adjacencies={
                port: AdjacencyExpect.parse(v, f"{where}.adjacencies.{port}")
                for port, v in adjacencies.items()
            },
        )


@dataclass(frozen=True, slots=True)
class IsidExpect:
    vlan: int | None = None
    ports: tuple[str, ...] | None = None
    min_macs: int | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> IsidExpect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"vlan", "ports", "min_macs"}, where)
        return cls(
            vlan=_as_int(data["vlan"], f"{where}.vlan") if "vlan" in data else None,
            ports=_as_str_list(data["ports"], f"{where}.ports") if "ports" in data else None,
            min_macs=(
                _as_int(data["min_macs"], f"{where}.min_macs") if "min_macs" in data else None
            ),
        )


@dataclass(frozen=True, slots=True)
class IpInterfaceExpect:
    ip: str | None = None
    oper: bool | None = None
    vrf: str | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> IpInterfaceExpect:
        data = _mapping(raw, where)
        # 'oper', not 'up', so a link state is spelled the same way here as in
        # the ports section. One vocabulary across the file.
        _reject_unknown(data, {"ip", "oper", "vrf"}, where)
        return cls(
            ip=str(data["ip"]) if data.get("ip") else None,
            oper=_as_bool(data["oper"], f"{where}.oper") if "oper" in data else None,
            vrf=str(data["vrf"]) if data.get("vrf") else None,
        )


@dataclass(frozen=True, slots=True)
class L3Expect:
    interfaces: dict[str, IpInterfaceExpect] = field(default_factory=dict)
    arp: tuple[str, ...] = ()

    @classmethod
    def parse(cls, raw: Any, where: str) -> L3Expect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"interfaces", "arp"}, where)
        interfaces = _mapping(data.get("interfaces"), f"{where}.interfaces")
        return cls(
            interfaces={
                name: IpInterfaceExpect.parse(v, f"{where}.interfaces.{name}")
                for name, v in interfaces.items()
            },
            arp=_as_str_list(data.get("arp"), f"{where}.arp"),
        )


@dataclass(frozen=True, slots=True)
class FabricExpect:
    advertised_isids: tuple[int, ...] = ()
    nickname: str | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> FabricExpect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"advertised_isids", "nickname"}, where)
        return cls(
            advertised_isids=tuple(
                _as_int(v, f"{where}.advertised_isids")
                for v in _as_str_list(data.get("advertised_isids"), f"{where}.advertised_isids")
            ),
            nickname=str(data["nickname"]) if data.get("nickname") else None,
        )


@dataclass(frozen=True, slots=True)
class SystemExpect:
    release: str | None = None
    min_uptime: int | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> SystemExpect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"release", "min_uptime"}, where)
        return cls(
            release=str(data["release"]) if data.get("release") else None,
            min_uptime=(
                _as_int(data["min_uptime"], f"{where}.min_uptime") if "min_uptime" in data else None
            ),
        )


@dataclass(frozen=True, slots=True)
class VistExpect:
    absent: bool = False
    state: bool | None = None
    peer: str | None = None

    @classmethod
    def parse(cls, raw: Any, where: str) -> VistExpect:
        data = _mapping(raw, where)
        _reject_unknown(data, {"absent", "state", "peer"}, where)
        return cls(
            absent=_as_bool(data["absent"], f"{where}.absent") if "absent" in data else False,
            state=_as_bool(data["state"], f"{where}.state") if "state" in data else None,
            peer=str(data["peer"]) if data.get("peer") else None,
        )


_DEVICE_KEYS = {"system", "ports", "lacp", "mlt", "vist", "lldp", "isis", "isid", "l3", "fabric"}


@dataclass(frozen=True, slots=True)
class DeviceExpect:
    """Everything asserted about one device."""

    name: str
    system: SystemExpect | None = None
    ports: dict[str, PortExpect] = field(default_factory=dict)
    lacp: dict[str, LacpExpect] = field(default_factory=dict)
    mlt: dict[int, MltExpect] = field(default_factory=dict)
    vist: VistExpect | None = None
    lldp: dict[str, LldpExpect] = field(default_factory=dict)
    isis: IsisExpect | None = None
    isid: dict[int, IsidExpect] = field(default_factory=dict)
    l3: L3Expect | None = None
    fabric: FabricExpect | None = None

    @property
    def assertion_count(self) -> int:
        """How many things this file actually claims about this device.

        Printed in the report on purpose. A verification that asserted four
        things and passed is not the same as one that asserted ninety, and a
        reader must be able to tell them apart without opening the file.
        """
        n = len(self.ports) + len(self.lacp) + len(self.mlt) + len(self.lldp) + len(self.isid)
        n += len(self.isis.adjacencies) if self.isis else 0
        n += len(self.l3.interfaces) + len(self.l3.arp) if self.l3 else 0
        n += len(self.fabric.advertised_isids) if self.fabric else 0
        n += 1 if self.system else 0
        n += 1 if self.vist else 0
        return n

    @classmethod
    def parse(cls, name: str, raw: Any) -> DeviceExpect:
        data = _mapping(raw, name)
        _reject_unknown(data, _DEVICE_KEYS, name)
        ports = _mapping(data.get("ports"), f"{name}.ports")
        lacp = _mapping(data.get("lacp"), f"{name}.lacp")
        mlt = _mapping(data.get("mlt"), f"{name}.mlt")
        lldp = _mapping(data.get("lldp"), f"{name}.lldp")
        isid = _mapping(data.get("isid"), f"{name}.isid")
        return cls(
            name=name,
            system=(
                SystemExpect.parse(data["system"], f"{name}.system")
                if data.get("system") is not None
                else None
            ),
            ports={p: PortExpect.parse(v, f"{name}.ports.{p}") for p, v in ports.items()},
            lacp={p: LacpExpect.parse(v, f"{name}.lacp.{p}") for p, v in lacp.items()},
            mlt={
                _as_int(k, f"{name}.mlt key"): MltExpect.parse(v, f"{name}.mlt.{k}")
                for k, v in mlt.items()
            },
            vist=(
                VistExpect.parse(data["vist"], f"{name}.vist")
                if data.get("vist") is not None
                else None
            ),
            lldp={p: LldpExpect.parse(v, f"{name}.lldp.{p}") for p, v in lldp.items()},
            isis=(
                IsisExpect.parse(data["isis"], f"{name}.isis")
                if data.get("isis") is not None
                else None
            ),
            isid={
                _as_int(k, f"{name}.isid key"): IsidExpect.parse(v, f"{name}.isid.{k}")
                for k, v in isid.items()
            },
            l3=L3Expect.parse(data["l3"], f"{name}.l3") if data.get("l3") is not None else None,
            fabric=(
                FabricExpect.parse(data["fabric"], f"{name}.fabric")
                if data.get("fabric") is not None
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class Expectation:
    """One expectation file."""

    change: str | None = None
    label: str = ""
    seeded_from: str | None = None
    devices: dict[str, DeviceExpect] = field(default_factory=dict)

    @property
    def assertion_count(self) -> int:
        return sum(d.assertion_count for d in self.devices.values())

    @classmethod
    def parse(cls, raw: Any, source: str = "expectation") -> Expectation:
        data = _mapping(raw, source)
        _reject_unknown(data, {"schema", "change", "label", "seeded_from", "devices"}, source)
        schema = data.get("schema")
        if schema is not None and _as_int(schema, f"{source}.schema") != SCHEMA:
            raise ExpectationError(f"{source}: schema {schema!r}, this build reads {SCHEMA}")
        devices = _mapping(data.get("devices"), f"{source}.devices")
        if not devices:
            raise ExpectationError(
                f"{source}: no devices. An expectation that asserts nothing passes everything, "
                "which is why this is an error rather than an empty pass."
            )
        return cls(
            change=str(data["change"]) if data.get("change") else None,
            label=str(data.get("label") or ""),
            seeded_from=str(data["seeded_from"]) if data.get("seeded_from") else None,
            devices={name: DeviceExpect.parse(name, v) for name, v in devices.items()},
        )

    @classmethod
    def read(cls, path: str | Path) -> Expectation:
        p = Path(path)
        if not p.is_file():
            raise ExpectationError(f"no expectation file at {p}")
        try:
            raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ExpectationError(f"{p}: not valid YAML: {exc}") from exc
        return cls.parse(raw, source=str(p))
