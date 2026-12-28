"""Getting a runner for a device: live, replayed, or previewed.

Three ways to answer `run(command)`, and the rest of the suite never learns
which it was given - so every tool's whole test suite runs against saved
captures with no SSH stack installed and no device anywhere.

Credentials are resolved here and only here, from the environment or a prompt,
never from a file in the repository and never written to one.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from getpass import getpass
from pathlib import Path

from fabric_weft.session import (
    BaseRunner,
    Credentials,
    DryRunRunner,
    OfflineRunner,
    Platform,
    RunnerSettings,
    SshSettings,
)

from telltale.core.inventory import Node


class CaptureRunner(OfflineRunner):
    """`OfflineRunner`, plus the hyphen-preserving fixture name.

    fabric-weft writes and reads captures under two different names, and only
    one of them is `command_slug()`:

    * `tools/capture.py` - and so every folder under `tests/fixtures/` - names a
      file with spaces replaced by `_` and **hyphens kept**: `show sys-info` ->
      `show_sys-info.txt`. `tests/fixtures/README.md` states this as the rule.
    * `command_slug()`, which `OfflineRunner` reads with, collapses every
      non-alphanumeric run to `_`: `show sys-info` -> `show_sys_info.txt`.

    So a stock `OfflineRunner` cannot replay fabric-weft's own captures for any
    command containing a hyphen - `show i-sid`, `show virtual-ist`,
    `show sys-info`, `show isis spbm i-sid all`, `show vlan i-sid` - which is
    most of what matters on Fabric Engine. Its own offline tests write the
    underscore spelling by hand, so they pass and never meet the difference.

    This subclass prefers `command_slug()` - that is the library's contract and
    what a capture written here uses - and falls back to the hyphen spelling, so
    an existing fixture tree replays. Remove it once fabric-weft settles on one.
    """

    def _path_for(self, command: str) -> Path:
        primary = super()._path_for(command)
        if primary.is_file():
            return primary
        legacy = self.device_dir / ("_".join(command.lower().split()) + ".txt")
        return legacy if legacy.is_file() else primary


#: Environment variables, in the order they are tried. `FE_*` is what the other
#: tools in this estate already use, so an operator's existing shell works here.
#: `NH_*` is this tool's name before it became telltale, kept so an old shell still works.
USERNAME_VARS = ("TT_USERNAME", "NH_USERNAME", "FE_USERNAME", "SM_USERNAME", "VOSS_USERNAME")
PASSWORD_VARS = ("TT_PASSWORD", "NH_PASSWORD", "FE_PASSWORD", "SM_PASSWORD", "VOSS_PASSWORD")


class CredentialError(Exception):
    """No usable credential, and no terminal to ask on."""


def _first_env(names: tuple[str, ...]) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def resolve_credentials(username: str | None = None, *, allow_prompt: bool = True) -> Credentials:
    """A login from the environment, or by asking.

    A password is never echoed, never logged and never defaulted. If there is
    no environment variable and no terminal, this raises rather than trying
    something clever: a run that silently used the wrong account is worse than
    a run that did not start.
    """
    user = username or _first_env(USERNAME_VARS)
    password = _first_env(PASSWORD_VARS)
    if not user:
        if not allow_prompt:
            raise CredentialError(f"no username; set one of {', '.join(USERNAME_VARS)}")
        user = input("username: ").strip()
    if not password:
        if not allow_prompt:
            raise CredentialError(f"no password; set one of {', '.join(PASSWORD_VARS)}")
        password = getpass(f"password for {user}: ")
    if not user or not password:
        raise CredentialError("username and password are both required")
    return Credentials(user, password)


@dataclass(frozen=True)
class RunnerFactory:
    """How to get a runner for any node of this run.

    One object instead of three call sites deciding independently, because the
    live / offline / preview choice is a property of the run and getting it
    wrong is how a "dry run" reaches production.
    """

    mode: str  # 'live' | 'offline' | 'dry-run'
    credentials: Credentials | None = None
    capture_root: Path | None = None
    settings: RunnerSettings = RunnerSettings()

    @property
    def reads_devices(self) -> bool:
        return self.mode == "live"

    def for_node(self, node: Node, *, raw_dir: Path | None = None) -> BaseRunner:
        if self.mode == "offline":
            if self.capture_root is None:
                raise ValueError("offline mode needs a capture root")
            return CaptureRunner(node.name, self.capture_root, platform=node.platform)
        if self.mode == "dry-run":
            return DryRunRunner(node.name, node.platform)
        if self.credentials is None:
            raise CredentialError("a live run needs credentials")
        from fabric_weft.session import SshRunner  # needs the [live] extra

        settings = self.settings
        if raw_dir is not None:
            settings = RunnerSettings(
                ssh=settings.ssh,
                command_overrides=dict(settings.command_overrides),
                console_server=settings.console_server,
                raw_dir=raw_dir,
                raw_skip=settings.raw_skip,
            )
        return SshRunner(node.device, self.credentials, settings)


def make_factory(
    *,
    offline: Path | None = None,
    dry_run: bool = False,
    username: str | None = None,
    read_timeout: int = 60,
    allow_prompt: bool = True,
    # The running-config holds SNMP users and RADIUS keys. A tool that reads it
    # for one field and then discards the text would otherwise leave exactly
    # those on disk, which is the opposite of what discarding it was for.
    raw_skip: tuple[str, ...] = ("show running-config",),
) -> RunnerFactory:
    """The factory for one run, from the flags the CLI was given."""
    if offline is not None and dry_run:
        raise ValueError("--offline and --dry-run are different runs; pick one")
    settings = RunnerSettings(ssh=SshSettings(read_timeout=read_timeout), raw_skip=raw_skip)
    if offline is not None:
        root = Path(offline)
        if not root.is_dir():
            raise ValueError(f"no capture directory at {root}")
        return RunnerFactory("offline", capture_root=root, settings=settings)
    if dry_run:
        return RunnerFactory("dry-run", settings=settings)
    return RunnerFactory(
        "live",
        credentials=resolve_credentials(username, allow_prompt=allow_prompt),
        settings=settings,
    )


def platform_of(runner: BaseRunner, fallback: Platform = Platform.VOSS) -> Platform:
    return runner.platform or fallback
