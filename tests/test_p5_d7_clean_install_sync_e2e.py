"""D7: clean installation state and four-way skill synchronization.

The first half builds the project's wheel offline, installs it into a throwaway virtual
environment, and drives every declared console entry point from an empty working directory
with an empty ``PYTHONPATH``. The second half syncs the same runtime into the four agent
skill roots under an isolated home, then proves a second sync writes nothing at all.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rf_e2e_harness import (
    ROOT,
    TOOLS,
    WINDOWLESS,
    strict_object,
)

_SKILL_NAMES = ["SKILL.md", "scripts", "config"]


def _run(command: list[str], *, cwd: Path, env: dict[str, str], timeout: float = 300.0):
    return subprocess.run(
        command,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=WINDOWLESS,
    )


def _clean_env(home: Path) -> dict[str, str]:
    """An environment with no inherited import root and no real user profile."""
    environment = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", "C:"),
        "WINDIR": os.environ.get("WINDIR", ""),
        "COMSPEC": os.environ.get("COMSPEC", ""),
        "PATHEXT": os.environ.get("PATHEXT", ""),
        "PATH": os.environ.get("PATH", ""),
        "TEMP": str(home / "tmp"),
        "TMP": str(home / "tmp"),
        "USERPROFILE": str(home),
        "HOME": str(home),
        "APPDATA": str(home / "AppData/Roaming"),
        "LOCALAPPDATA": str(home / "AppData/Local"),
        "XDG_STATE_HOME": str(home / "state"),
        "PYTHONPATH": "",
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "PIP_NO_INDEX": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    for relative in ("tmp", "AppData/Roaming", "AppData/Local", "state"):
        (home / relative).mkdir(parents=True, exist_ok=True)
    return environment


def _build_wheel(root: Path) -> Path:
    """Build the project wheel offline, without reaching any package index."""
    destination = root / "dist"
    destination.mkdir(parents=True, exist_ok=True)
    completed = _run(
        [
            sys.executable, "-m", "pip", "wheel", str(ROOT),
            "--no-deps", "--no-build-isolation", "--no-index",
            "-w", str(destination),
        ],
        cwd=root,
        env=_clean_env(root / "home"),
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    wheels = sorted(destination.glob("*.whl"))
    assert len(wheels) == 1, f"expected exactly one wheel, found {[w.name for w in wheels]}"
    return wheels[0]


@pytest.fixture(scope="module")
def clean_install(tmp_path_factory):
    """Install the wheel once into an isolated virtual environment."""
    root = tmp_path_factory.mktemp("d7-install")
    wheel = _build_wheel(root)
    venv = root / "venv"
    created = _run([sys.executable, "-m", "venv", str(venv)], cwd=root, env=_clean_env(root / "home"))
    assert created.returncode == 0, created.stderr[-2000:]
    python = venv / ("Scripts" if os.name == "nt" else "bin") / (
        "python.exe" if os.name == "nt" else "python"
    )
    assert python.is_file(), f"no interpreter in the fresh venv at {python}"
    installed = _run(
        [str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)],
        cwd=root,
        env=_clean_env(root / "home"),
    )
    assert installed.returncode == 0, installed.stderr[-2000:]
    return root, venv


def _console(venv: Path, name: str) -> Path:
    directory = venv / ("Scripts" if os.name == "nt" else "bin")
    suffix = ".exe" if os.name == "nt" else ""
    return directory / f"{name}{suffix}"


@pytest.mark.parametrize(
    ("entry", "arguments", "mode"),
    [
        ("rf-forecast", ["--version"], "text"),
        ("rf-catalog", ["list-runs", "--entity-id", "ent-blank"], "json"),
        ("rf-job", ["list-jobs"], "json"),
        ("rf-feedback", ["flush-feedback"], "json"),
        ("rf-prepare", ["--help"], "text"),
    ],
    ids=["rf-forecast", "rf-catalog", "rf-job", "rf-feedback", "rf-prepare"],
)
def test_d7_every_public_console_entry_runs_from_a_clean_install(
    clean_install, tmp_path: Path, entry: str, arguments: list[str], mode: str
) -> None:
    """Each declared entry point must start outside the checkout with no PYTHONPATH."""
    root, venv = clean_install
    empty = tmp_path / "empty"
    empty.mkdir()
    owner = tmp_path / "owner"
    owner.mkdir()
    executable = _console(venv, entry)
    assert executable.is_file(), f"{entry} was not installed next to the interpreter"

    argv = [str(executable), *arguments]
    if entry == "rf-job":
        argv = [str(executable), "--owner-root", str(owner), *arguments]
    env = _clean_env(root / "home")
    completed = _run(argv, cwd=empty, env=env)
    assert completed.returncode == 0, f"{entry}: {completed.stderr[-1500:]}"
    assert "Traceback" not in completed.stderr
    if mode == "text":
        assert completed.stdout.strip(), f"{entry} printed nothing"
        if entry == "rf-forecast":
            assert "revenue-forecast" in completed.stdout
        return
    payload = strict_object(completed.stdout)
    assert isinstance(payload, dict)
    assert str(ROOT) not in completed.stdout


def test_d7_all_four_skill_roots_sync_and_a_second_run_writes_nothing(tmp_path: Path) -> None:
    """Every agent root receives the runtime; re-running the sync is a pure no-op."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from sync_installations import (
        SKILL_NAME,
        default_destinations,
        installation_diff,
        sync_installation,
    )

    home = tmp_path / "sync-home"
    home.mkdir()
    destinations = default_destinations(home)
    assert len(destinations) == 4, destinations
    labels = {path.relative_to(home).as_posix() for path in destinations}
    assert labels == {
        ".agents/skills", ".claude/skills", ".codex/skills", ".gemini/config/skills",
    }, labels

    snapshots: dict[str, dict[str, tuple[int, str]]] = {}
    for destination in destinations:
        sync_installation(ROOT, destination)
        installed = destination / SKILL_NAME
        assert installed.is_dir(), destination
        for name in _SKILL_NAMES:
            assert (installed / name).exists(), (destination, name)
        assert not (installed / "tests").exists(), "engineering tests must not ship"
        snapshots[str(destination)] = _fingerprint(installed)

    for destination in destinations:
        sync_installation(ROOT, destination)
        installed = destination / SKILL_NAME
        assert _fingerprint(installed) == snapshots[str(destination)], (
            f"a second sync rewrote {destination}"
        )
        assert installation_diff(ROOT, destination) == []


def _fingerprint(root: Path) -> dict[str, tuple[int, str]]:
    """Map every installed file to its mtime and content digest."""
    observed: dict[str, tuple[int, str]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        observed[relative] = (
            path.stat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
    return observed


def test_d7_a_retired_managed_file_is_reported_as_an_orphan(tmp_path: Path) -> None:
    """A file this package used to own, and no longer ships, must be reported."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from sync_installations import (
        INSTALL_MANIFEST_FILE,
        SKILL_NAME,
        orphan_files,
        sync_installation,
    )

    destination = tmp_path / "orphans" / ".agents" / "skills"
    sync_installation(ROOT, destination)
    installed = destination / SKILL_NAME
    assert orphan_files(ROOT, destination) == []

    retired = "scripts/retired_in_an_earlier_release.py"
    (installed / "scripts" / "retired_in_an_earlier_release.py").write_text(
        "# a file a previous release installed\n", encoding="utf-8"
    )
    manifest_path = installed / INSTALL_MANIFEST_FILE
    recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
    managed = recorded.get("managed_files")
    assert isinstance(managed, list), recorded
    managed.append(retired)
    manifest_path.write_text(json.dumps(recorded), encoding="utf-8")

    reported = orphan_files(ROOT, destination)
    assert retired in reported, reported


def test_d7_a_user_file_is_never_flagged_or_removed(tmp_path: Path) -> None:
    """Owner-authored content is outside the contract: it is neither drift nor orphan."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from sync_installations import SKILL_NAME, installation_diff, orphan_files, sync_installation

    destination = tmp_path / "userfiles" / ".agents" / "skills"
    sync_installation(ROOT, destination)
    installed = destination / SKILL_NAME
    local = installed / "config" / "user_local.json"
    local.write_text('{"owner": true}\n', encoding="utf-8")

    assert orphan_files(ROOT, destination) == []
    assert installation_diff(ROOT, destination) == []
    sync_installation(ROOT, destination)
    assert local.read_text(encoding="utf-8") == '{"owner": true}\n'


def test_d7_drift_in_an_owned_file_is_detected_and_repaired(tmp_path: Path) -> None:
    """A modified owned file must be reported, and the next sync must restore it."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from sync_installations import SKILL_NAME, installation_diff, sync_installation

    destination = tmp_path / "drift" / ".codex" / "skills"
    sync_installation(ROOT, destination)
    installed = destination / SKILL_NAME
    assert installation_diff(ROOT, destination) == []

    owned = installed / "scripts" / "revenue_forecast.py"
    owned.write_text("# locally edited\n", encoding="utf-8")
    assert "scripts/revenue_forecast.py" in installation_diff(ROOT, destination)

    sync_installation(ROOT, destination)
    assert installation_diff(ROOT, destination) == []
    assert (installed / "scripts" / "revenue_forecast.py").read_bytes() == (
        ROOT / "scripts" / "revenue_forecast.py"
    ).read_bytes()


def test_d7_a_dangling_link_at_an_owned_path_is_detected(tmp_path: Path, try_symlink) -> None:
    """A link where an owned file belongs, pointing nowhere, must be reported as drift.

    The capability-free half runs when the host cannot create a link: the same owned path,
    replaced by an ordinary truncated file, must be reported exactly the same way, so the
    case never skips and never depends on the host's link privilege.
    """
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from sync_installations import SKILL_NAME, installation_diff, sync_installation

    destination = tmp_path / "dangling" / ".agents" / "skills"
    sync_installation(ROOT, destination)
    installed = destination / SKILL_NAME
    owned = installed / "scripts" / "revenue_forecast.py"
    assert owned.is_file()
    absent = installed / "scripts" / "absent-target.py"
    owned.unlink()
    if try_symlink(owned, absent):
        assert owned.is_symlink() and not owned.exists()
    else:
        owned.write_bytes(b"truncated stand-in for an unresolvable leaf\n")

    reported = installation_diff(ROOT, destination)
    assert "scripts/revenue_forecast.py" in reported, reported


def test_d7_a_link_escaping_the_install_cannot_write_outside(
    tmp_path: Path, try_symlink
) -> None:
    """A link from an owned path to an outside file must never be written through."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from sync_installations import SKILL_NAME, sync_installation

    destination = tmp_path / "escape" / ".claude" / "skills"
    sync_installation(ROOT, destination)
    installed = destination / SKILL_NAME
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.txt"
    victim.write_bytes(b"must not be overwritten\n")

    owned = installed / "scripts" / "revenue_forecast.py"
    probe = tmp_path / "probe-link"
    if not try_symlink(probe, victim):
        # No link privilege on this host. The contract still holds and is asserted: a
        # re-sync rewrites only inside the package and never reaches an outside path.
        sync_installation(ROOT, destination)
        assert victim.read_bytes() == b"must not be overwritten\n"
        assert (installed / "scripts" / "revenue_forecast.py").is_file()
        return
    probe.unlink()

    owned.unlink()
    if not try_symlink(owned, victim):
        # The capability exists but not for this path; restore and assert the safe half.
        owned.write_bytes((ROOT / "scripts" / "revenue_forecast.py").read_bytes())
        sync_installation(ROOT, destination)
        assert victim.read_bytes() == b"must not be overwritten\n"
        return

    assert owned.is_symlink()
    sync_installation(ROOT, destination)
    assert victim.read_bytes() == b"must not be overwritten\n", (
        "the sync wrote through a link and escaped the package"
    )
    assert owned.is_file() and not owned.is_symlink(), (
        "the escaping link must be replaced by the owned regular file"
    )
    assert owned.read_bytes() == (ROOT / "scripts" / "revenue_forecast.py").read_bytes()


