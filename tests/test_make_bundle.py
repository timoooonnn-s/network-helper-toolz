"""tools/make-bundle.py: the bundle carries this suite and NOT fabric-weft, unpacks to
exactly the shipped files, says where the library it needs has to be, and updates a copy
in place without touching the site's own files.

The library moved out of the bundle on 2026-12-28. Before that it rode along in
vendor/fabric-weft/, which meant installing this suite decided for the whole host which
parser every other tool that reads it got. What replaces it is a statement of the
requirement and an unpacker that says where it looked - so these tests are mostly about
what the unpacker SAYS, because on the RHEL host that text is the only instruction anyone
gets.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "make-bundle.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_bundle", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> tuple[ModuleType, Path]:
    mb = _load()
    missing = [str(p.root) for p in mb.PARTS if not (p.root / ".git").exists()]
    if missing:
        pytest.skip(f"bundles are built from git checkouts: {', '.join(missing)}")
    out: Path = mb.build(tmp_path_factory.mktemp("dist"))
    return mb, out


def _run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=cwd,
        input="",
        capture_output=True,
        text=True,
        check=False,
    )


def _manifest(mb: ModuleType) -> str:
    return f".{mb.FOLDER}-files"


def _library(target: Path, version: str) -> Path:
    """A stand-in for the folder fabric-weft's own bundle unpacks beside the target.
    NEEDS[0].folder is relative to the unpacked copy, not to where the bundle was run."""
    need = _load().NEEDS[0]
    path = Path(os.path.normpath(target / need.folder))
    (path / need.version_file).parent.mkdir(parents=True, exist_ok=True)
    (path / need.version_file).write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    return path


def test_it_unpacks_exactly_the_shipped_files(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    mb, script = bundle
    done = _run(script, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    target = tmp_path / mb.FOLDER
    expected = {p.prefix + n: p.root / n for p in mb.PARTS for n in mb.part_files(p)}
    found = {f.relative_to(target).as_posix() for f in target.rglob("*") if f.is_file()}
    assert found - {_manifest(mb)} == set(expected)
    for name, source in expected.items():
        assert (target / name).read_bytes() == source.read_bytes(), name


def test_the_bundle_carries_this_repository_and_no_library(
    bundle: tuple[ModuleType, Path],
) -> None:
    """Nothing of fabric-weft is in here - not vendored, not a stray copy.

    A second Part added back would pass every other test in this file: the bundle would
    unpack, update and check out fine, and only be wrong about what it is FOR.
    """
    mb, _ = bundle
    assert [p.root for p in mb.PARTS] == [ROOT]
    shipped = [p.prefix + n for p in mb.PARTS for n in mb.part_files(p)]
    assert [n for n in shipped if n.startswith("vendor/")] == []
    assert [n for n in shipped if "fabric_weft" in n or "fabric-engine-parser" in n] == []


def test_the_requirement_is_read_from_pyproject(bundle: tuple[ModuleType, Path]) -> None:
    """The version the unpacker asks for is the one pip will accept, because it is the
    same string. Written out twice it could state an older floor than pyproject does,
    and send someone to fetch a fabric-weft that `pip install` then refuses."""
    mb, _ = bundle
    stated = mb.need_requirement(mb.NEEDS[0])
    assert stated.startswith(mb.NEEDS[0].package)
    assert f'"{stated}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_a_need_this_project_does_not_require_is_refused(
    bundle: tuple[ModuleType, Path],
) -> None:
    mb, _ = bundle
    nowhere = mb.Need("nothing", "not-a-dependency", "../x", "src/x/__init__.py", "x.py")
    with pytest.raises(mb.BundleError, match="does not require"):
        mb.need_requirement(nowhere)


def test_it_says_the_library_is_missing_and_what_to_unpack(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    mb, script = bundle
    done = _run(script, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    need = mb.NEEDS[0]
    beside = os.path.normpath(tmp_path / mb.FOLDER / need.folder)
    assert f"{need.label} is NOT in {beside}" in done.stdout
    assert mb.need_requirement(need) in done.stdout
    assert need.bundle in done.stdout  # the file to ask for, by name
    # ...and it does not pretend the pip step will work
    assert "fails until what Needs says is there" in done.stdout


def test_it_says_which_version_it_found_beside_the_target(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    mb, script = bundle
    path = _library(tmp_path / mb.FOLDER, "99.0.0")
    done = _run(script, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    assert f"{mb.NEEDS[0].label} 99.0.0 in {path}" in done.stdout
    assert "is NOT in" not in done.stdout
    assert "fails until" not in done.stdout


def test_a_library_older_than_the_requirement_is_called_too_old(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    """Too old is not the same as missing, and both have to be said. A folder that is
    there satisfies every `os.path.exists` check in the unpacker; the version in it is
    the only thing that distinguishes 'ready to install' from an ImportError later."""
    mb, script = bundle
    _library(tmp_path / mb.FOLDER, "0.0.1")
    done = _run(script, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    assert "0.0.1" in done.stdout
    assert "TOO OLD" in done.stdout
    assert mb.need_requirement(mb.NEEDS[0]) in done.stdout


def test_an_update_from_a_bundle_that_vendored_the_library_says_to_install_again(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    """The one upgrade that breaks a working install: vendor/ goes, and the .venv's
    editable install of the library is left pointing at a folder that is gone. The
    unpacker used to answer 'nothing to install' here, which was wrong."""
    mb, script = bundle
    _run(script, cwd=tmp_path)
    target = tmp_path / mb.FOLDER
    _library(target, "99.0.0")
    (target / ".venv").mkdir()  # an install that is already there
    vendored = target / "vendor" / "fabric-weft" / "pyproject.toml"
    vendored.parent.mkdir(parents=True)
    vendored.write_text("the copy an older bundle installed")
    with (target / _manifest(mb)).open("a") as manifest:
        manifest.write("vendor/fabric-weft/pyproject.toml\n")

    done = _run(script, cwd=target)  # inside a copy: update in place
    assert done.returncode == 0, done.stderr
    assert not vendored.exists()
    assert not vendored.parent.exists()  # and the empty folders with it
    assert "vendor/ is gone from this version" in done.stdout
    assert "install again" in done.stdout
    assert "nothing to install" not in done.stdout
    assert mb.INSTALL[0] in done.stdout


def test_an_update_that_changes_nothing_asks_for_no_pip_run(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    mb, script = bundle
    _run(script, cwd=tmp_path)
    target = tmp_path / mb.FOLDER
    _library(target, "99.0.0")
    (target / ".venv").mkdir()
    done = _run(script, cwd=target)
    assert done.returncode == 0, done.stderr
    assert "nothing to install" in done.stdout


def test_an_update_keeps_the_sites_files_and_drops_what_is_gone(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    mb, script = bundle
    _run(script, cwd=tmp_path)
    target = tmp_path / mb.FOLDER
    own = target / "runs" / "2026-12-28.log"  # the site's evidence: never touched
    own.parent.mkdir()
    own.write_text("mine")
    gone = target / "dropped-in-this-version.txt"  # an earlier bundle's file
    gone.write_text("old")
    with (target / _manifest(mb)).open("a") as manifest:
        manifest.write("dropped-in-this-version.txt\nruns/2026-12-28.log\n")

    done = _run(script, cwd=target)
    assert done.returncode == 0, done.stderr
    assert own.read_text() == "mine"
    assert not gone.exists()
    assert "removed dropped-in-this-version.txt" in done.stdout
    assert "file(s) unchanged" in done.stdout


def test_a_damaged_bundle_writes_nothing(bundle: tuple[ModuleType, Path], tmp_path: Path) -> None:
    mb, script = bundle
    damaged = tmp_path / "damaged.py"
    damaged.write_text(script.read_text().replace('SHA256 = "', 'SHA256 = "0', 1))
    done = _run(damaged, cwd=tmp_path)
    assert done.returncode != 0
    assert "damaged" in done.stderr
    assert not (tmp_path / mb.FOLDER).exists()


def test_the_same_contents_give_the_same_bundle(
    bundle: tuple[ModuleType, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    mb, script = bundle
    assert mb.build(script.parent) == script
    assert "already up to date" in capsys.readouterr().out


def test_the_suite_passes_from_an_unpacked_copy(
    bundle: tuple[ModuleType, Path], tmp_path: Path
) -> None:
    """`pytest` inside an unpacked bundle: the command the install is checked with.

    It runs against the fabric-weft of THIS environment, not one in the bundle - which is
    now the whole arrangement, and the reason a capture replay has to work with a library
    that was installed separately.

    `test_make_bundle.py` travels too and skips in there (no .git to build from), which
    is why the run reports skips.
    """
    mb, script = bundle
    done = _run(script, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    target = tmp_path / mb.FOLDER

    ran = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=target,
        env={**os.environ, "PYTHONPATH": str(target / "src")},
        capture_output=True,
        text=True,
        check=False,
    )

    assert ran.returncode == 0, ran.stdout[-3000:]
    summary = ran.stdout.strip().splitlines()[-1]
    assert "failed" not in summary, summary
    assert "error" not in summary, summary
    assert "skipped" in summary, summary  # test_make_bundle.py itself
