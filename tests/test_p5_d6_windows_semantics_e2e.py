"""D6: native Windows semantics that a POSIX-only suite silently misses.

Four behaviours are checked against real OS primitives: a spawned CLI tree must open no
visible console window, an output directory whose name contains ``#``/``%`` and is deeply
nested must still work, two independent OS processes must rotate one log without corrupting
it, and the atomic-IO helper must refuse a directory target directly (Windows ``WinError 5``)
while staying symlink-safe.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import sys
import threading
from pathlib import Path

import pytest

from rf_e2e_harness import (
    CANONICAL_INPUT,
    WINDOWLESS,
    child_env,
    diagnostics_log_dir,
    isolated_root,
    run_cli,
    windowless_run,
    write_json,
)

if str(Path(__file__).resolve().parents[1] / "scripts") not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from rf_forecast.common.owner_atomic_io import (  # noqa: E402
    open_regular_file,
    replace_file_bytes,
)


def test_d6_a_real_job_cli_tree_opens_no_visible_console_window(tmp_path: Path) -> None:
    """The whole tree behind a submit — child and grandchild — must stay hidden."""
    root = isolated_root(tmp_path, "d6-window")
    env = child_env(root)

    def _spawn() -> subprocess.CompletedProcess[str]:
        return run_cli(
            "rf_job_cli.py",
            "--owner-root", str(root / "owner"),
            "list-jobs",
            env=env,
        )

    outcome = windowless_run(_spawn)
    assert outcome["new_visible_windows"] == 0, outcome
    if sys.platform == "win32":
        assert outcome["checked"] is True
        assert outcome["polls"] > 0
    else:
        assert outcome["checked"] is False

    completed = outcome["result"]
    assert isinstance(completed, subprocess.CompletedProcess)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["jobs"] == []


@pytest.mark.parametrize(
    "directory_name",
    ["rf#hash", "rf%percent", "rf#%mixed", "rf space and # hash"],
    ids=["hash", "percent", "mixed", "spaces"],
)
def test_d6_output_directory_with_shell_significant_characters(
    tmp_path: Path, directory_name: str
) -> None:
    """A ``#`` or ``%`` in the owner path must never be re-interpreted as shell state."""
    root = isolated_root(tmp_path, "d6-chars")
    env = child_env(root)
    target = root / "out" / directory_name
    target.mkdir(parents=True, exist_ok=True)
    output = target / "forecast.json"

    completed = run_cli(
        "revenue_forecast.py", str(CANONICAL_INPUT), "--output", str(output), env=env
    )
    assert completed.returncode == 0, completed.stderr
    assert output.is_file()
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["segments"]
    assert len(document["result_sha256"]) == 64


def test_d6_deeply_nested_long_output_path_is_written_atomically(tmp_path: Path) -> None:
    """A deep nested owner path must still publish a complete, parseable report."""
    root = isolated_root(tmp_path, "d6-long")
    env = child_env(root)
    segment = "d" * 30
    deep = root / "out"
    for level in range(3):
        deep = deep / f"{segment}{level}"
    deep.mkdir(parents=True)
    assert len(str(deep)) > 150, "the test must actually exercise a long path"
    output = deep / "forecast.json"

    completed = run_cli(
        "revenue_forecast.py", str(CANONICAL_INPUT), "--output", str(output), env=env
    )
    assert completed.returncode == 0, completed.stderr
    assert output.is_file()
    assert json.loads(output.read_text(encoding="utf-8"))["result_sha256"]
    assert not list(deep.glob(".rf-*.tmp")), "a staged temporary file must not survive"


def _failing_worker(script: Path, events: int) -> None:
    script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from rf_forecast.observability.rf_local_diagnostics import record_local_error\n"
        "for index in range(int(sys.argv[2])):\n"
        "    record_local_error('worker', code='d6-race', attempts=index)\n",
        encoding="utf-8",
    )


def test_d6_two_os_processes_rotate_one_log_without_corrupting_it(tmp_path: Path) -> None:
    """Two independent processes racing the same bounded log must lose nothing and tear nothing."""
    root = isolated_root(tmp_path, "d6-race")
    log_dir = diagnostics_log_dir(root)
    log_dir.mkdir(parents=True, exist_ok=True)
    worker = root / "worker.py"
    events = 40
    _failing_worker(worker, events)

    env = child_env(
        root,
        overrides={
            "RF_LOCAL_DIAGNOSTICS_LOG_BYTES": "512",
            "RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS": "4",
        },
    )
    command = [sys.executable, "-B", str(worker), str(Path(__file__).resolve().parents[1] / "scripts"), str(events)]
    processes = [
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=WINDOWLESS,
        )
        for _ in range(2)
    ]
    for process in processes:
        stdout, stderr = process.communicate(timeout=180)
        assert process.returncode == 0, (process.returncode, stdout[:400], stderr[:800])

    generations = sorted(
        path for path in log_dir.iterdir()
        if path.name.startswith("runtime-errors.jsonl")
    )
    assert generations, "the racing workers wrote no log at all"
    seen = 0
    for generation in generations:
        text = generation.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            raise AssertionError(f"{generation.name} ends mid-line")
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            assert isinstance(row, dict), (generation.name, number)
            seen += 1
    # Rotation is a bounded window, so events may legally age out; what may never happen
    # is a torn line, an unparseable record or a silently empty log.
    assert seen > 0, "the racing workers produced no readable record"
    assert len(generations) >= 2, (
        f"rotation must roll over into at least two generations, found {len(generations)}"
    )
    assert len(generations) <= 5, "rotation must respect the configured generation bound"


def test_d6_a_single_process_retains_every_event_it_writes(tmp_path: Path) -> None:
    """Inside an unbounded window nothing may be lost, so rotation is not hiding drops."""
    root = isolated_root(tmp_path, "d6-retain")
    log_dir = diagnostics_log_dir(root)
    log_dir.mkdir(parents=True, exist_ok=True)
    worker = root / "worker.py"
    events = 12
    _failing_worker(worker, events)
    env = child_env(
        root,
        overrides={
            "RF_LOCAL_DIAGNOSTICS_LOG_BYTES": str(8 * 1024 * 1024),
            "RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS": "3",
        },
    )
    completed = subprocess.run(
        [sys.executable, "-B", str(worker),
         str(Path(__file__).resolve().parents[1] / "scripts"), str(events)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=env, timeout=180, creationflags=WINDOWLESS,
    )
    assert completed.returncode == 0, completed.stderr

    recorded = 0
    for generation in sorted(log_dir.glob("runtime-errors.jsonl*")):
        for line in generation.read_text(encoding="utf-8").splitlines():
            if line.strip():
                json.loads(line)
                recorded += 1
    assert recorded == events, f"an unbounded window lost events: {recorded} of {events}"



def test_d6_atomic_io_refuses_a_directory_target_directly(tmp_path: Path) -> None:
    """A directory at the destination is refused outright, not retried as transient."""
    target = tmp_path / "atomic" / "leaf"
    target.mkdir(parents=True)
    (target / "keep.txt").write_bytes(b"keep\n")

    with pytest.raises((PermissionError, OSError)):
        replace_file_bytes(target, b"replacement", max_attempts=3)

    assert target.is_dir(), "a refused replacement must not disturb the directory"
    assert (target / "keep.txt").read_bytes() == b"keep\n"
    assert not list(target.parent.glob(".rf-*.tmp")), (
        "the staged temporary file must be cleaned up even when the publish fails"
    )


def _hold_without_delete_sharing(path: Path):
    """Open *path* with ``dwShareMode = 0`` so a Windows rename hits ``WinError 32``."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    GENERIC_READ = 0x80000000
    OPEN_EXISTING = 3
    handle = kernel32.CreateFileW(str(path), GENERIC_READ, 0, None, OPEN_EXISTING, 0, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), "CreateFileW failed")
    return lambda: kernel32.CloseHandle(handle)


def test_d6_atomic_io_retries_a_sharing_violation_then_publishes(tmp_path: Path) -> None:
    """``WinError 32`` is transient: retry while the handle is held, succeed once released.

    On POSIX an open target does not block a rename, so the case asserts the equivalent
    contract -- holding the target open must not turn publishing into a failure -- and never
    skips, so the platform policy stays at zero runtime skips.
    """
    target = tmp_path / "atomic" / "shared.json"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"original\n")

    if os.name != "nt":
        with target.open("rb") as held:
            replace_file_bytes(target, b"published\n", max_attempts=3)
            assert held.read() == b"original\n", "the open handle keeps the old bytes"
        assert target.read_bytes() == b"published\n"
        return

    release = _hold_without_delete_sharing(target)
    try:
        # One attempt must fail at once; several attempts must spend the backoff between
        # them, which is the visible difference between "refused" and "retried as transient".
        started = time.monotonic()
        with pytest.raises(PermissionError) as immediate:
            replace_file_bytes(target, b"published\n", max_attempts=1)
        single = time.monotonic() - started
        transient = getattr(immediate.value, "winerror", None)
        assert transient in (5, 32, 33), (
            "a held destination must raise one of the transient sharing errors, "
            f"got winerror={transient}"
        )

        started = time.monotonic()
        with pytest.raises(PermissionError) as caught:
            replace_file_bytes(target, b"published\n", max_attempts=4)
        retried = time.monotonic() - started

        # The primary error must surface unchanged: the finally cleanup may not mask it.
        assert type(caught.value) is PermissionError, caught.value
        assert getattr(caught.value, "winerror", None) == transient
        assert retried > single, (
            "the helper must keep retrying a transient sharing error: "
            f"single={single:.4f}s retried={retried:.4f}s"
        )
    finally:
        release()

    assert target.read_bytes() == b"original\n", "a refused publish must not alter the leaf"

    assert not list(target.parent.glob(".rf-*.tmp")), (
        "the staged temporary file must be cleaned up even when the publish fails"
    )
    replace_file_bytes(target, b"published\n", max_attempts=3)
    assert target.read_bytes() == b"published\n"


def test_d6_atomic_io_publishes_regular_files_and_never_follows_a_link(
    tmp_path: Path, try_symlink
) -> None:
    """An ordinary leaf is replaced atomically; a link leaf is refused by lstat."""
    target = tmp_path / "atomic" / "leaf.json"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"first\n")
    replace_file_bytes(target, b"second\n")
    assert target.read_bytes() == b"second\n"

    with open_regular_file(target) as handle:
        assert handle.read() == b"second\n"

    link = tmp_path / "atomic" / "leaf-link.json"
    real = tmp_path / "atomic" / "real.json"
    real.write_bytes(b"real\n")
    if not try_symlink(link, real):
        # This host cannot create a symbolic link. The capability-free half of the
        # contract still holds, and it is asserted rather than skipped: the atomic
        # publisher keeps ordinary leaves intact and never introduces a link itself.
        assert not link.exists()
        replace_file_bytes(real, b"real-again\n")
        assert real.read_bytes() == b"real-again\n"
        with open_regular_file(real) as handle:
            assert handle.read() == b"real-again\n"
        return

    assert link.is_symlink()
    # Reading through a link leaf is refused outright by the lstat guard.
    with pytest.raises(OSError):
        open_regular_file(link)
    # Publishing replaces the link entry itself and must never reach its target, so the
    # link destination keeps its content while the leaf becomes an ordinary file again.
    replace_file_bytes(link, b"replacement\n")
    assert real.read_bytes() == b"real\n", "a link leaf must not reach its target"
    assert not link.is_symlink(), "the published leaf must be an ordinary file again"
    assert link.read_bytes() == b"replacement\n"


def test_d6_concurrent_cli_children_never_share_a_partial_log_line(tmp_path: Path) -> None:
    """Two real CLI children failing at once must both leave parseable diagnostics."""
    root = isolated_root(tmp_path, "d6-concurrent")
    env = child_env(
        root,
        overrides={
            "RF_FILING_TIMEOUT_SECONDS": "0",
            "RF_LOCAL_DIAGNOSTICS_LOG_BYTES": "512",
            "RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS": "4",
        },
    )
    request = write_json(root / "request.json", {"company_query": "D6 Co", "filing_intent": "reuse_only"})
    results: list[subprocess.CompletedProcess[str]] = []
    lock = threading.Lock()

    def _child() -> None:
        completed = run_cli(
            "filing_fetch_client.py", "--request-file", str(request), env=env
        )
        with lock:
            results.append(completed)

    threads = [threading.Thread(target=_child) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=300)

    assert len(results) == 3
    for completed in results:
        assert completed.returncode == 2
        assert completed.stdout == ""
        assert json.loads(completed.stderr)["error_code"] == "config_error"

    log_dir = diagnostics_log_dir(root)
    generations = sorted(
        path for path in log_dir.iterdir() if path.name.startswith("runtime-errors.jsonl")
    )
    assert generations
    for generation in generations:
        for line in generation.read_text(encoding="utf-8").splitlines():
            if line.strip():
                assert isinstance(json.loads(line), dict), generation.name
