#!/usr/bin/env python3
"""Pack telltale - this repository and nothing else - into ONE self-extracting
text file, for a host with no index and no git.

    python3 tools/make-bundle.py            ->  dist/telltale-bundle-<version>.py
    python3 tools/make-bundle.py --force    ->  replace a bundle of the same name
    python3 tools/make-bundle.py --out DIR  ->  write it to DIR instead of dist/

This exists because the production runtime is a company RHEL host with no internet and
only an internal pip mirror that does not carry fabric-weft. `pip install -e` is not a
thing you can do there, so without a bundle the suite does not run where it is needed.

**fabric-weft is not in here.** It is its own repository with its own bundle, built there
and unpacked into its own folder beside this one:

    cd ../fabric-engine-parser && python3 tools/make-bundle.py   # its bundle
    cd ../telltale && python3 tools/make-bundle.py   # this one

Two files to copy over instead of one, and that is the point. The parser is a library
several tools read, and a bundle that carries a copy of it decides, for the whole host,
which version those tools get - so updating this suite could silently move another tool's
parser, and a site that already had a newer fabric-weft would be stepped on by whatever
copy happened to be vendored here. What this bundle carries instead is the requirement
(`NEEDS` below, read from pyproject.toml so the two cannot drift), and the unpacker says
where it looked for the folder, what version it found there, and what to do when it is
not there or is too old.

Until 2026-12-28 it did carry one, in vendor/fabric-weft/. An update from such a bundle
removes that folder (the manifest says this version no longer has it) and the .venv's
editable install of it is then pointing at nothing - so a removal under vendor/ is
treated like a changed pyproject: run the pip steps again, against the folder this time.

The file name carries the version (__version__ in src/telltale/__init__.py, matching
pyproject.toml), so bump it before shipping changed contents: two different bundles must
never share a name, or someone installs the wrong one.

On the target machine:

    python3 telltale-bundle-<...>.py                 # inside an existing copy (or its
                                                     # git checkout): update in place;
                                                     # elsewhere: new ./telltale
    python3 telltale-bundle-<...>.py /srv/telltale   # unpack / update exactly there
    python3 telltale-bundle-<...>.py --list          # only show what is inside

The bundle is plain ASCII (a base64-encoded tar.gz) with a SHA-256 checksum, so a damaged
attachment is detected before anything is written. It never contains, overwrites or removes
the site's own files (runs/, snapshots/, inventories, .venv), so it is also the way to
update. Only files under git are packed - as they are on disk, uncommitted edits included
(they are listed).

Building needs git. Unpacking needs Python 3.8+ and nothing else; the Python packages the
tool depends on come from pip afterwards, and the bundle prints the command. The same
contents always give the same checksum, so rebuilding an unchanged tree is a no-op.

Adapted from pre-migration-checker's tools/make-bundle.py, which solved this first. The
marked configuration block below differs between the two, and so now does a little of the
unpacker: `NEEDS` (a folder this bundle does not carry), `TRY` (the example commands, which
pre-migration-checker's EXAMPLES prints as config files to copy) and `REINSTALL`.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import re
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Part:
    """One git checkout that goes into the bundle."""

    label: str  # its name, as the bundle's title gives it
    root: Path
    prefix: str  # where its files land inside the bundle; "" = the top level
    ship: str  # regex: which of its tracked files are shipped
    version_file: str  # holds its __version__


@dataclass(frozen=True)
class Need:
    """A package this bundle does NOT carry, and the folder it is installed from."""

    label: str  # what to call it
    package: str  # its name in this project's pyproject.toml dependencies
    folder: str  # where it is installed from, relative to the unpacked target
    version_file: str  # inside that folder, holds its __version__
    bundle: str  # the file to unpack there to get it


# --- what this bundle is (the only part that differs between the projects) ----------------
FOLDER = "telltale"  # the folder a fresh unpack creates
PARTS = (Part("telltale", ROOT, "", r"^(?!dist/)", "src/telltale/__init__.py"),)
# ...and what it does NOT carry. fabric-weft is a library several tools read: it has its
# own repository, its own bundle and its own folder, and this one only states what it
# needs. See the module docstring for why that is worth a second file to copy.
NEEDS = (
    Need(
        "fabric-weft",
        "fabric-weft",
        "../fabric-engine-parser",
        "src/fabric_weft/__init__.py",
        "fabric-engine-parser-bundle-<version>.py",
    ),
)
# the site's own files: never packed, never overwritten, never removed by an update.
# runs/ and snapshots/ are a site's evidence - an update that deleted them would destroy
# the only rollback reference a Fabric Engine change has.
SITE_FILES = (
    r"(^|/)(runs?|snapshots?|dist|\.git|\.venv|venv|\.claude|__pycache__|\.DS_Store)(/|$)"
    r"|(^|/)snapshot[^/]*\.json$|(^|/)result[^/]*\.json$|(^|/)expected[^/]*\.ya?ml$"
    r"|(^|/)inventory[^/]*\.(ya?ml|csv)$|\.(pyc|log)$"
)
REQUIRES = (3, 11)  # the tool's own Python floor (pyproject)
# pip install steps, run in order inside the target. One command, so pip resolves the
# library and this suite together: the path comes from NEEDS[0].folder.
INSTALL = ("-e ../fabric-engine-parser -e '.[live]'",)
# printed at the end as the first things to run. (pre-migration-checker's EXAMPLES, which
# this replaces, is a list of config files to copy; this suite has none to copy.)
TRY = (
    ("a health snapshot before a change", ".venv/bin/tt health --site dc1"),
    (
        "try it with no switches at all",
        ".venv/bin/tt health -i examples/lab-inventory.yaml --offline tests/captures --site lab",
    ),
)
# A removal matching this means the install itself moved, not just a file: an update from
# a bundle that still vendored fabric-weft deletes vendor/, and the .venv's editable
# install of it is left pointing at a folder that is gone. "Nothing to install" would be
# a lie there.
# src/nethelp/ is the package under its name before the rename to telltale: the .venv's
# editable install points at it, so its removal means the install moved too.
REINSTALL = r"^(vendor|src/nethelp)/"
CHECK = ".venv/bin/tt --version"
NOTES = (
    "tests/captures/ is packed: it is how you check the install works without touching a",
    "switch. The values in it are anonymised.",
)
# ------------------------------------------------------------------------------------------

_VERSION_RE = re.compile(r'^__version__ = "([^"]+)"', re.MULTILINE)
_PYPROJECT_VERSION_RE = re.compile(
    r'^\[project\][^\[]*?^version = "([^"]+)"', re.MULTILINE | re.DOTALL
)
_DEPENDENCIES_RE = re.compile(r"^dependencies = \[(.*?)\]", re.MULTILINE | re.DOTALL)
_PAYLOAD_LINE = 76


class BundleError(Exception):
    """The bundle cannot be built as asked."""


def _git(root: Path, *args: str) -> list[str]:
    done = subprocess.run(["git", "-C", str(root), *args, "-z"], capture_output=True, check=False)
    if done.returncode:
        raise BundleError(
            f"{root}: git {' '.join(args)} failed - bundles are built from "
            f"a git checkout ({done.stderr.decode(errors='replace').strip()})"
        )
    return [n for n in done.stdout.decode("utf-8").split("\0") if n]


def part_files(part: Part) -> list[str]:
    """The part's shipped files, relative to its root. What is left out and why is said."""
    site = re.compile(SITE_FILES)
    ship = re.compile(part.ship)
    missing_code = []
    for name in _git(part.root, "ls-files", "--others", "--exclude-standard"):
        print(f"  not included ({part.label}, not in git - commit it to ship it): {name}")
        if name.endswith(".py") and ship.search(name) and not site.search(name):
            missing_code.append(name)
    if missing_code:
        # A warning is not enough here. An untracked module that a tracked one
        # imports produces a bundle that unpacks cleanly and then dies on
        # ImportError at the target, which is worse than no bundle at all.
        raise BundleError(
            f"{part.label}: these Python files are not in git, so they would be left out "
            f"of the bundle while the code that imports them is packed:\n    "
            + "\n    ".join(missing_code)
            + "\nCommit them (or delete them) and build again."
        )
    for name in _git(part.root, "ls-files", "--modified"):
        print(f"  packed with UNCOMMITTED changes ({part.label}): {name}")
    names = []
    for name in _git(part.root, "ls-files", "--cached"):
        if not ship.search(name) or not (part.root / name).is_file():
            continue
        if site.search(name):
            print(f"  not included ({part.label}, a site file even though tracked): {name}")
            continue
        names.append(name)
    return sorted(names)


def part_version(part: Part) -> str:
    """__version__ of the part, which must agree with its pyproject.toml."""
    text = (part.root / part.version_file).read_text(encoding="utf-8")
    found = _VERSION_RE.search(text)
    if found is None:
        raise BundleError(f"no __version__ in {part.root / part.version_file}")
    pyproject = (part.root / "pyproject.toml").read_text(encoding="utf-8")
    declared = _PYPROJECT_VERSION_RE.search(pyproject)
    if declared is not None and declared.group(1) != found.group(1):
        raise BundleError(
            f"{part.label}: {part.version_file} says {found.group(1)}, "
            f"pyproject.toml says {declared.group(1)} - make them agree"
        )
    return found.group(1)


def need_requirement(need: Need) -> str:
    """What pyproject.toml asks for, e.g. "fabric-weft>=0.1.0".

    Taken from there rather than written here a second time: the unpacker prints this
    line and compares the folder it finds against it, so a bundle stating an older
    requirement than `pip install` will accept sends someone to fetch the wrong version.
    """
    text = (PARTS[0].root / "pyproject.toml").read_text(encoding="utf-8")
    block = _DEPENDENCIES_RE.search(text)
    wanted = re.compile(rf"{re.escape(need.package)}\s*(?:[<>=!~\[]|$)")
    found = [item for item in re.findall(r'"([^"]+)"', block.group(1) if block else "")]
    stated = [item for item in found if wanted.match(item)]
    if not stated:
        raise BundleError(
            f"{need.label}: the bundle tells the target to install {need.package} from "
            f"{need.folder}, but pyproject.toml does not require it "
            f"(it requires: {', '.join(found) or 'nothing'}) - make them agree"
        )
    return stated[0]


def pack(files: list[tuple[Path, str]]) -> bytes:
    """A tar.gz of (path on disk, name in the bundle). Deterministic: no dates, no owners,
    so the same contents always give the same bytes and the same checksum."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, name in files:
            data = path.read_bytes()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue(), compresslevel=9, mtime=0)


def render(name: str, version: str, title: str, raw: bytes) -> str:
    """The extractor script with everything filled in."""
    payload = base64.b64encode(raw).decode("ascii")
    values = {
        "TITLE": title,
        "NAME": name,
        "FOLDER": FOLDER,
        "VERSION": version,
        "VERSION_FILE": PARTS[0].version_file,
        "MANIFEST": f".{FOLDER}-files",
        "CREATED": time.strftime("%Y-%m-%d %H:%M"),
        "SHA256": hashlib.sha256(raw).hexdigest(),
        "SITE_FILES": repr(SITE_FILES),
        "REQUIRES": repr(REQUIRES),
        "INSTALL": repr(INSTALL),
        "NEEDS": repr(
            tuple((n.label, need_requirement(n), n.folder, n.version_file, n.bundle) for n in NEEDS)
        ),
        "TRY": repr(TRY),
        "REINSTALL": repr(REINSTALL),
        "CHECK": CHECK,
        "NOTES": repr(NOTES),
    }
    text = EXTRACTOR
    for key, value in values.items():
        text = text.replace(f"@@{key}@@", value)
    lines = (payload[i : i + _PAYLOAD_LINE] for i in range(0, len(payload), _PAYLOAD_LINE))
    return text.replace("@@PAYLOAD@@", "\n".join(lines))


def existing_sha(path: Path) -> str | None:
    """The checksum recorded in a bundle that is already there, or None."""
    try:
        head = path.read_text(encoding="ascii", errors="replace")[:8192]
    except OSError:
        return None
    found = re.search(r'^SHA256 = "([0-9a-f]+)"', head, re.MULTILINE)
    return found.group(1) if found else None


def build(out_dir: Path, force: bool = False) -> Path:
    """Write the bundle; returns its path."""
    files: list[tuple[Path, str]] = []
    versions = []
    for part in PARTS:
        versions.append((part.label, part_version(part)))
        files += [(part.root / n, part.prefix + n) for n in part_files(part)]
    version = versions[0][1]
    name = (
        "-".join([f"{FOLDER}-bundle-{version}", *(f"{label}-{ver}" for label, ver in versions[1:])])
        + ".py"
    )
    title = " + ".join(f"{label} {ver}" for label, ver in versions)
    raw = pack(files)
    digest = hashlib.sha256(raw).hexdigest()
    out = out_dir / name
    old = existing_sha(out)
    if old == digest:
        print(f"{out} is already up to date (same contents).")
        return out
    if old and not force:
        raise BundleError(
            f"{out} exists already with DIFFERENT contents. Two bundles must never share "
            f"a name - someone would install the wrong one. Bump __version__ in "
            f"{PARTS[0].version_file} and pyproject.toml (now {version}), then build "
            f"again. --force overrides."
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    text = render(name, version, title, raw)
    out.write_text(text, encoding="ascii", newline="\n")
    print(f"{title}: {len(files)} files -> {out} ({(len(text) + 1023) // 1024} KB)")
    print(f"SHA-256 of the contents: {digest}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace a bundle of the same name with different contents",
    )
    parser.add_argument(
        "--out", type=Path, default=ROOT / "dist", help="where to write the bundle (default: dist/)"
    )
    args = parser.parse_args(argv)
    try:
        build(args.out, force=args.force)
    except BundleError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


# The self-extracting script. Kept to Python 3.8 and the standard library: it is the
# one thing that has to run on a machine where nothing is installed yet.
EXTRACTOR = r'''#!/usr/bin/env python3
"""@@TITLE@@ - self-extracting bundle, created @@CREATED@@.

    python3 @@NAME@@
        inside a folder that already holds @@FOLDER@@ (e.g. its git checkout): update
        it in place; anywhere else: unpack into a new folder ./@@FOLDER@@
    python3 @@NAME@@ TARGET_DIR
        unpack / update exactly there
    python3 @@NAME@@ --list
        show the contents only

Files a newer version no longer has are removed - but only files a bundle installed
(listed in @@MANIFEST@@). .git, .venv, the site's own configuration and output, and any
other file of yours are never touched. Python 3.8+, standard library only.

This bundle does not carry the libraries it is installed from; it says at the end which
folder it needs beside this one, what it found there, and what to unpack if it is missing.
"""
import base64
import hashlib
import io
import os
import re
import sys
import tarfile

FOLDER = "@@FOLDER@@"
VERSION = "@@VERSION@@"
SHA256 = "@@SHA256@@"
MANIFEST = "@@MANIFEST@@"
VERSION_FILE = "@@VERSION_FILE@@"
SITE_FILES = re.compile(@@SITE_FILES@@)
REQUIRES = @@REQUIRES@@
INSTALL = @@INSTALL@@
NEEDS = @@NEEDS@@
TRY = @@TRY@@
REINSTALL = re.compile(@@REINSTALL@@)
CHECK = "@@CHECK@@"
NOTES = @@NOTES@@
# a change to one of these means: run the pip steps again
DEPENDENCY_FILES = re.compile(r"(^|/)(pyproject\.toml|(requirements|constraints)[^/]*\.txt)$")
PAYLOAD = """
@@PAYLOAD@@
"""


def safe(name):
    """A plain relative name inside the target that is not a site file."""
    parts = name.split("/")
    return (bool(name) and not name.startswith("/") and "\\" not in name
            and ".." not in parts and name != MANIFEST and not SITE_FILES.search(name))


def version_at(path):
    """The __version__ in that file: the string, "?" when the file is there without one,
    None when there is no such file."""
    try:
        with open(path, encoding="utf-8") as f:
            found = re.search(r'^__version__ = "([^"]+)"', f.read(), re.M)
    except OSError:
        return None
    return found.group(1) if found else "?"


def installed_version(folder):
    """The version already in that folder, or None when there is none."""
    return version_at(os.path.join(folder, *VERSION_FILE.split("/")))


def satisfies(found, requirement):
    """Whether `found` meets the >= in `requirement`. Nothing else in the requirement is
    judged here - pip does that properly; this only catches the plainly too old, which is
    the failure that would otherwise appear as an ImportError days later."""
    least = re.search(r">=\s*([0-9][0-9._-]*)", requirement)
    if least is None or found in (None, "?"):
        return True
    return as_numbers(found) >= as_numbers(least.group(1))


def report_needs(target):
    """Say, for each folder this bundle does not carry, where it looked and what it found.
    Returns True when something it needs is missing or too old."""
    short = False
    for label, requirement, folder, version_file, bundle in NEEDS:
        path = os.path.normpath(os.path.join(target, folder))
        beside = os.path.dirname(path) or "."
        found = version_at(os.path.join(path, *version_file.split("/")))
        if found is None:
            short = True
            print("Needs:   %s is NOT in %s" % (label, path))
            print("         %s needs %s and does not carry it." % (FOLDER, requirement))
            print("         Unpack its own bundle there first:")
            print("         cd %s && python3 %s" % (beside, bundle))
        elif not satisfies(found, requirement):
            short = True
            print("Needs:   %s %s in %s is TOO OLD for %s" % (label, found, path, requirement))
            print("         Unpack a newer %s there first:  cd %s" % (bundle, beside))
        else:
            print("Needs:   %s %s in %s" % (label, found, path))
    return short


def as_numbers(version):
    return [int(p) if p.isdigit() else 0 for p in re.split(r"[._-]", version or "")]


def read_payload():
    raw = base64.b64decode("".join(PAYLOAD.split()))
    if hashlib.sha256(raw).hexdigest() != SHA256:
        sys.exit("ERROR: the bundle is damaged (checksum mismatch) - nothing was written. "
                 "Please send it again.")
    tar = tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz")
    members = tar.getmembers()
    for m in members:                       # only plain files with safe, relative names
        if not m.isfile() or not safe(m.name):
            sys.exit("ERROR: unexpected entry %r in the bundle - nothing was written." % m.name)
    return tar, members


def choose_target(argv):
    if len(argv) > 1:
        return os.path.abspath(argv[1])
    if installed_version(os.getcwd()):
        return os.getcwd()                  # run inside an existing copy: update it in place
    return os.path.abspath(FOLDER)


def confirm_downgrade(here):
    print("  WARNING: %s is already installed there - this bundle is OLDER (%s)." % (here, VERSION))
    try:
        answer = input("  Install the older version anyway? [y/N] ")
    except EOFError:
        answer = ""
    return answer.strip().lower() == "y"


def write_files(tar, members, target):
    """Write what differs; returns the names that were created or updated."""
    changed = []
    for m in members:
        path = os.path.join(target, *m.name.split("/"))
        data = tar.extractfile(m).read()
        try:
            with open(path, "rb") as f:
                same = f.read() == data
        except OSError:
            same = None                     # a new file
        if not same:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as out:
                out.write(data)
            print("  %s %s" % ("updated" if same is False else "created", m.name))
            changed.append(m.name)
        os.chmod(path, 0o755 if m.mode & 0o111 else 0o644)
    return changed


def remove_dropped(target, names):
    """Remove what an earlier bundle installed and this one no longer has; returns those
    names, because a removal can mean the install moved and not just a file."""
    try:
        with open(os.path.join(target, MANIFEST), encoding="utf-8") as f:
            previous = set(line.strip() for line in f if safe(line.strip()))
    except OSError:
        previous = set()
    gone = []
    for name in sorted(previous - names):
        path = os.path.join(target, *name.split("/"))
        if os.path.isfile(path):
            os.remove(path)
            print("  removed %s" % name)
            gone.append(name)
            folder = os.path.dirname(path)
            while folder != target and not os.listdir(folder):
                os.rmdir(folder)
                folder = os.path.dirname(folder)
    with open(os.path.join(target, MANIFEST), "w", encoding="utf-8") as f:
        f.write("".join(n + "\n" for n in sorted(names)))
    return gone


def next_steps(target, changed, removed):
    python = "python%d.%d" % REQUIRES
    if sys.version_info[:2] < REQUIRES:
        print("Python: this python3 is %d.%d; the tool needs %d.%d or newer - create the venv"
              " with that one (e.g. %s)." % (sys.version_info[0], sys.version_info[1],
                                               REQUIRES[0], REQUIRES[1], python))
    else:
        python = "python3"
    short = report_needs(target)
    steps = ["         .venv/bin/pip install %s" % step for step in INSTALL]
    if short:
        steps.append("         (that fails until what Needs says is there)")
    moved = sorted(n for n in removed if REINSTALL.search(n))
    if not os.path.isdir(os.path.join(target, ".venv")):
        print("Install: cd %s" % target)
        print("         %s -m venv .venv" % python)
        print("\n".join(steps))
    elif moved:
        print("Update:  %s is gone from this version (%d file(s)) - the .venv installed"
              % (moved[0].split("/")[0] + "/", len(moved)))
        print("         the library from there, so install again: cd %s, then" % target)
        print("\n".join(steps))
    elif any(DEPENDENCY_FILES.search(n) for n in changed):
        print("Update:  the dependencies changed - cd %s, then" % target)
        print("\n".join(steps))
    elif short:
        print("Update:  .venv is there, but what Needs says is not - cd %s, then" % target)
        print("\n".join(steps))
    else:
        print("Update:  .venv is there and the dependencies did not change - nothing to install.")
    for what, command in TRY:
        print("Try:     %s" % command)
        print("             %s" % what)
    if os.path.isdir(os.path.join(target, ".git")):
        print("Git:     cd %s && git status   (then commit + push as usual)" % target)
    for line in NOTES:
        print(line)
    print("Check:   cd %s && %s" % (target, CHECK))


def main(argv):
    tar, members = read_payload()
    with tar:
        if argv[1:2] == ["--list"]:
            for m in members:
                print("%8d  %s" % (m.size, m.name))
            return
        target = choose_target(argv)
        here = installed_version(target)
        print("@@TITLE@@ -> %s%s\n" % (target, "   (replacing %s)" % here if here else ""))
        if here and as_numbers(here) > as_numbers(VERSION) and not confirm_downgrade(here):
            print("  Nothing changed.")
            return
        changed = write_files(tar, members, target)
    names = set(m.name for m in members)
    removed = remove_dropped(target, names)
    unchanged = len(members) - len(changed)
    if unchanged:
        print("  %d file(s) unchanged" % unchanged)
    print("\n@@TITLE@@ is in %s\n" % target)
    next_steps(target, changed, removed)


if __name__ == "__main__":
    main(sys.argv)
'''


if __name__ == "__main__":
    sys.exit(main())
