"""The resolving itself: stdlib `socket`, in a thread pool.

Kept separate from the CLI so the input handling and the lookups can be tested
without either touching the other, and so a different source of answers could
be dropped in later without reshaping anything.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum

#: Lookups in flight. DNS is IO-bound and the resolver is usually on the LAN,
#: so this can be generous - unlike a sweep of switches, which is not.
DEFAULT_WORKERS = 32


class Direction(StrEnum):
    """`StrEnum` rather than `(str, Enum)`: this package's floor is 3.11.

    fabric-weft spells the same idea the older way on purpose, to keep its own
    3.10 floor - that is its constraint, not this one's.
    """

    FORWARD = "forward"  # name -> addresses
    REVERSE = "reverse"  # address -> name


@dataclass(frozen=True, slots=True)
class Query:
    """One thing to look up, and which way."""

    value: str
    direction: Direction
    source: str = ""  # where it came from: a file, a CIDR, the inventory


@dataclass(frozen=True, slots=True)
class Answer:
    """What came back. `ok` is false for every kind of not-found."""

    query: str
    direction: Direction
    ok: bool
    results: tuple[str, ...] = ()
    error: str = ""
    source: str = ""
    note: str = ""
    """A successful answer that should still be looked at. Separate from
    `error` because the lookup did work - it is the question that was odd."""

    @property
    def result(self) -> str:
        return ", ".join(self.results)

    def as_row(self) -> dict[str, object]:
        return {
            "query": self.query,
            "direction": self.direction.value,
            "status": "ok" if self.ok else "not found",
            "result": self.result,
            "count": len(self.results),
            "detail": self.error or self.note,
            "source": self.source,
        }


def looks_like_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def looks_like_network(text: str) -> bool:
    if "/" not in text:
        return False
    try:
        ipaddress.ip_network(text, strict=False)
        return True
    except ValueError:
        return False


def expand_network(text: str, *, limit: int = 1024) -> list[str]:
    """Every host address in a CIDR, as strings.

    `limit` is a guard, not a preference: a /16 is 65 534 lookups and somebody
    will type one. The caller raises the limit deliberately rather than
    discovering it by waiting.
    """
    network = ipaddress.ip_network(text, strict=False)
    # A /31 or /32 has no "hosts" by the usual definition but is a perfectly
    # reasonable thing to ask about, so fall back to the addresses themselves.
    hosts = list(network.hosts()) or list(network)
    if len(hosts) > limit:
        raise ValueError(
            f"{text} is {len(hosts)} addresses, over the limit of {limit}. "
            f"Raise it with --limit {len(hosts)} if you mean it."
        )
    return [str(h) for h in hosts]


def forward(name: str, *, source: str = "") -> Answer:
    """Every address `name` resolves to, v4 and v6, de-duplicated in order.

    `getaddrinfo`, not `gethostbyname`: a name with several A records - any
    load-balanced service - has one of them returned at random by the latter,
    which makes a resolution table quietly wrong.
    """
    try:
        infos = socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        return Answer(name, Direction.FORWARD, False, error=_gai_reason(exc), source=source)
    except OSError as exc:
        return Answer(name, Direction.FORWARD, False, error=str(exc), source=source)
    seen: list[str] = []
    for info in infos:
        address = str(info[4][0])
        if address not in seen:
            seen.append(address)
    if not seen:
        return Answer(name, Direction.FORWARD, False, error="no address returned", source=source)
    return Answer(
        name, Direction.FORWARD, True, tuple(seen), source=source, note=_odd_question(name, seen)
    )


_DOTTED_NUMERIC = re.compile(r"^[0-9]+(\.[0-9]+)*\.?$")


def _odd_question(name: str, results: list[str]) -> str:
    """A note for an answer that is correct and probably not what was meant.

    A truncated address is the one to catch. `getaddrinfo("192.168.1")` does
    not fail: the resolver reads a short dotted-decimal as a packed address and
    returns 192.168.0.1. In a batch run over a pasted column that silently
    turns a typo into a plausible row, which is worse than an error.
    """
    if _DOTTED_NUMERIC.match(name) and not looks_like_address(name):
        return (
            f"{name} is not a full IP address; the resolver expanded it to "
            f"{results[0]}. Probably a truncated value."
        )
    return ""


def reverse(address: str, *, source: str = "") -> Answer:
    """The PTR name for `address`, plus any aliases."""
    if not looks_like_address(address):
        # `gethostbyaddr('192.168.1')` quietly tries a *forward* lookup and
        # comes back "no PTR record", which blames DNS for a typo. Say what is
        # actually wrong instead.
        return Answer(
            address,
            Direction.REVERSE,
            False,
            error="not an IP address, so it has no PTR to look up",
            source=source,
        )
    try:
        name, aliases, _ = socket.gethostbyaddr(address)
    except socket.herror as exc:
        return Answer(address, Direction.REVERSE, False, error=_herror_reason(exc), source=source)
    except socket.gaierror as exc:
        # Fires on a malformed entry like '192.168.1'. One bad line in a pasted
        # list must not end the run, which is why every lookup returns an
        # Answer and none of them raises.
        return Answer(address, Direction.REVERSE, False, error=_gai_reason(exc), source=source)
    except OSError as exc:
        return Answer(address, Direction.REVERSE, False, error=str(exc), source=source)
    results = (name, *(a for a in aliases if a != name))
    return Answer(address, Direction.REVERSE, True, results, source=source)


def _gai_reason(exc: socket.gaierror) -> str:
    if exc.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)):
        return "no such name"
    return exc.strerror or str(exc)


def _herror_reason(exc: socket.herror) -> str:
    return "no PTR record" if not exc.args or exc.args[0] == 1 else str(exc)


def resolve_one(query: Query) -> Answer:
    if query.direction is Direction.REVERSE:
        return reverse(query.value, source=query.source)
    return forward(query.value, source=query.source)


def resolve_all(
    queries: list[Query], *, workers: int = DEFAULT_WORKERS, timeout: float | None = None
) -> list[Answer]:
    """Every query, in parallel. Order of the result matches `queries`."""
    if not queries:
        return []
    if timeout is not None:
        socket.setdefaulttimeout(timeout)
    if len(queries) == 1:
        return [resolve_one(queries[0])]
    with ThreadPoolExecutor(
        max_workers=min(workers, len(queries)), thread_name_prefix="tt-dns"
    ) as pool:
        return list(pool.map(resolve_one, queries))


@dataclass
class Summary:
    """Counts, for the verdict line and the exit code."""

    total: int = 0
    ok: int = 0
    failed: int = 0
    multi: int = 0  # names with more than one address - worth seeing
    by_error: dict[str, int] = field(default_factory=dict)

    @classmethod
    def of(cls, answers: list[Answer]) -> Summary:
        s = cls(total=len(answers))
        for a in answers:
            if a.ok:
                s.ok += 1
                if len(a.results) > 1:
                    s.multi += 1
            else:
                s.failed += 1
                s.by_error[a.error or "unknown"] = s.by_error.get(a.error or "unknown", 0) + 1
        return s

    @property
    def exit_code(self) -> int:
        if not self.total:
            return 2
        if self.failed and not self.ok:
            return 2
        return 1 if self.failed else 0
