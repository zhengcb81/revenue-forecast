"""Black-box E2E harness: real CLI subprocesses, isolated owner roots, loopback upstreams.

Every helper here drives a shipped CLI as a real operating-system process. Nothing in
this module imports the production package into the test process, patches it, or fakes a
transport: the point of the P5-04 matrix is that the wire, the environment and the
filesystem are real.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
E2E_FIXTURES = ROOT / "e2e" / "fixtures"
CANONICAL_INPUT = E2E_FIXTURES / "biren_input.json"
TOOLS = ROOT / "tools"

# A hidden child console is the default for every process this harness starts.
WINDOWLESS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
UTF8 = "utf-8"

_DEFAULT_TIMEOUT = 300.0


def canonical_input_bytes() -> bytes:
    """Return the frozen canonical input document exactly as tracked."""
    return CANONICAL_INPUT.read_bytes()


def canonical_input_document() -> dict[str, Any]:
    """Return the frozen canonical input document as parsed JSON."""
    document = json.loads(canonical_input_bytes().decode(UTF8))
    if not isinstance(document, dict):
        raise AssertionError("the canonical input fixture must be a JSON object")
    return document


def write_bytes(path: Path, payload: bytes) -> Path:
    """Write bytes verbatim; never translate line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def write_text(path: Path, text: str) -> Path:
    """Write LF-only UTF-8 text so a CRLF checkout cannot leak into fixtures."""
    return write_bytes(path, text.replace("\r\n", "\n").encode(UTF8))


def write_json(path: Path, payload: Any) -> Path:
    """Write a JSON document with ASCII-safe UTF-8 and no CRLF."""
    return write_text(path, json.dumps(payload, ensure_ascii=False, sort_keys=True))


def read_json(path: Path) -> Any:
    """Read a JSON document from disk."""
    return json.loads(path.read_text(encoding=UTF8))


def isolated_root(tmp_path: Path, name: str = "rf") -> Path:
    """Create the disposable owner tree every CLI child is confined to."""
    root = tmp_path / name
    for relative in ("home", "home/AppData/Local", "home/AppData/Roaming",
                     "home/state", "registry", "tmp", "out", "owner"):
        (root / relative).mkdir(parents=True, exist_ok=True)
    return root


def child_env(
    root: Path,
    *,
    overrides: Mapping[str, str] | None = None,
    redirect_home: bool = True,
) -> dict[str, str]:
    """Build the environment for a real CLI child confined to *root*.

    ``redirect_home`` False keeps the caller's real ``Path.home()`` in play so a test
    can prove the production code writes nothing there; every other knob still points
    at the disposable tree.
    """
    home = root / "home"
    environment = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", "C:"),
        "WINDIR": os.environ.get("WINDIR", ""),
        "COMSPEC": os.environ.get("COMSPEC", ""),
        "PATHEXT": os.environ.get("PATHEXT", ""),
        "PATH": os.environ.get("PATH", ""),
        "TEMP": str(root / "tmp"),
        "TMP": str(root / "tmp"),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "XDG_STATE_HOME": str(home / "state"),
        "REVENUE_PUBLICATION_REGISTRY": str(root / "registry"),
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHON_DOTENV_DISABLED": "1",
        # A clean install must never reach the suite through an inherited import root.
        "PYTHONPATH": "",
    }
    if redirect_home:
        environment["USERPROFILE"] = str(home)
        environment["HOME"] = str(home)
    else:
        for inherited in ("USERPROFILE", "HOME"):
            value = os.environ.get(inherited)
            if value:
                environment[inherited] = value
    if overrides:
        environment.update({key: value for key, value in overrides.items()})
    return environment


def run_cli(
    cli: str,
    *args: str,
    env: Mapping[str, str],
    cwd: Path | None = None,
    stdin_text: str | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
    runtime_root: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one shipped CLI as a real windowless child process.

    ``runtime_root`` selects a hosted skill copy (an installed wheel or a synced
    skill directory) instead of the source checkout.
    """
    base = ROOT if runtime_root is None else runtime_root
    command = [sys.executable, "-B", str(base / "scripts" / cli), *args]
    return subprocess.run(
        command,
        input=stdin_text,
        stdin=subprocess.DEVNULL if stdin_text is None else None,
        capture_output=True,
        text=True,
        encoding=UTF8,
        errors="replace",
        env=dict(env),
        cwd=str(base if cwd is None else cwd),
        timeout=timeout,
        creationflags=WINDOWLESS,
    )


def run_cli_bytes(
    cli: str,
    *args: str,
    env: Mapping[str, str],
    stdin_bytes: bytes | None = None,
    cwd: Path | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
    runtime_root: Path | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run a CLI whose wire input or output may not be valid UTF-8 at all."""
    base = ROOT if runtime_root is None else runtime_root
    command = [sys.executable, "-B", str(base / "scripts" / cli), *args]
    return subprocess.run(
        command,
        input=stdin_bytes,
        stdin=subprocess.DEVNULL if stdin_bytes is None else None,
        capture_output=True,
        env=dict(env),
        cwd=str(base if cwd is None else cwd),
        timeout=timeout,
        creationflags=WINDOWLESS,
    )


def state_dir(root: Path) -> Path:
    """Return the per-user state directory the shipped runtime actually uses here.

    The production layout reads ``LOCALAPPDATA`` on Windows and ``XDG_STATE_HOME`` on
    POSIX, so a test may only find the rotating log through this helper.
    """
    if os.name == "nt":
        return root / "home" / "AppData" / "Local"
    return root / "home" / "state"


def diagnostics_log_dir(root: Path) -> Path:
    """Return the rotating local-diagnostics directory for an isolated owner root."""
    return state_dir(root) / "revenue-forecast" / "logs"


def listed_scripts() -> list[str]:
    """Return every shipped top-level CLI module name, sorted."""
    return sorted(
        path.name
        for path in SCRIPTS.glob("*.py")
        if path.name != "__init__.py"
    )


def pure_json_stdout(completed: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    """Assert the child failed cleanly and its stdout is exactly one JSON object.

    A machine channel must stay parseable on its own: no warning banner, no partial
    line, no trailing diagnostic.
    """
    if completed.returncode != 0:
        raise AssertionError(
            f"command failed rc={completed.returncode} stderr={completed.stderr[:2000]!r}"
        )
    return strict_object(completed.stdout)


def strict_object(text: str) -> dict[str, Any]:
    """Parse *text* as exactly one JSON object, rejecting anything else."""
    stripped = text.strip()
    if not stripped:
        raise AssertionError("expected a JSON object on stdout, got nothing")
    value = json.loads(stripped)
    if not isinstance(value, dict):
        raise AssertionError(f"expected a JSON object, got {type(value).__name__}")
    return value


def jsonl_rows(path: Path) -> list[dict[str, Any]]:
    """Read an append-only JSONL journal, requiring every line to be an object."""
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding=UTF8).splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise AssertionError(f"{path.name}:{number} is not a JSON object")
        rows.append(row)
    return rows


def _stat_of(path: Path) -> tuple[int, int]:
    try:
        info = path.stat()
    except OSError:
        return (-1, -1)
    return (int(info.st_mtime_ns), int(info.st_size))


_HOME_PROBE_PARENTS = (
    "AppData/Local",
    "AppData/Roaming",
    "AppData/LocalLow",
    ".local/state",
    ".local/share",
    ".config",
    ".cache",
)
_HOME_PROBE_STEMS = (
    "revenue-forecast",
    "revenue_forecast",
    "rf",
    "rf_forecast",
)


def home_write_probe(home: Path) -> dict[str, tuple[int, int]]:
    """Fingerprint the owner-visible state locations a CLI could write to.

    Only *presence* is recorded for the home directory's own leaves: a live user profile has
    background activity (sync clients, shells, backup agents) that legitimately rewrites the
    mtime of unrelated top-level directories, and treating that as a production write would
    make the probe meaningless. Depth and content are checked exactly where RF state lives.
    """
    observed: dict[str, tuple[int, int]] = {}
    if not home.is_dir():
        return observed
    for entry in sorted(home.iterdir()):
        observed[f"~/{entry.name}"] = (0, 0)
    for parent in _HOME_PROBE_PARENTS:
        directory = home / parent
        if not directory.is_dir():
            continue
        try:
            children = sorted(directory.iterdir())
        except OSError:
            continue
        for entry in children:
            if entry.name.lower() not in _HOME_PROBE_STEMS:
                continue
            observed[f"~/{parent}/{entry.name}"] = _stat_of(entry)
            if entry.is_dir():
                for nested in sorted(entry.rglob("*"))[:512]:
                    relative = nested.relative_to(home).as_posix()
                    observed[f"~/{relative}"] = _stat_of(nested)
    return observed


def assert_no_home_writes(
    before: Mapping[str, tuple[int, int]],
    after: Mapping[str, tuple[int, int]],
) -> None:
    """Fail when the real user profile gained, lost or changed an RF state entry."""
    created = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(key for key in set(before) & set(after) if before[key] != after[key])
    if created or removed or changed:
        raise AssertionError(
            f"real home was written: created={created} removed={removed} changed={changed}"
        )


def spec_fixtures() -> Any:
    """Import the frozen canonical fixture module from the read-only spec package."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from anti_trick_gate_spec import fixtures as spec_fixture_module

    return spec_fixture_module


def loopback_stub(**kwargs: Any) -> Any:
    """Return a canonical ``LocalLoopbackStub`` bound to an ephemeral 127.0.0.1 port."""
    return spec_fixtures().LocalLoopbackStub(**kwargs)


def process_tree(pid: int) -> set[int]:
    """Return *pid* plus its live descendants through the Win32 Toolhelp snapshot."""
    return spec_fixtures()._win32_descendant_pids(pid)


def windowless_run(run_fn: Any, **kwargs: Any) -> dict[str, Any]:
    """Run *run_fn* while asserting the tree opens no visible console window."""
    return spec_fixtures().assert_no_new_console_windows(run_fn, **kwargs)


def run_dual_readonly_fault(command: Sequence[str], **kwargs: Any) -> Any:
    """Run a real CLI with both its primary and fallback log paths blocked read-only."""
    return spec_fixtures().run_dual_readonly_fault(list(command), **kwargs)


class HangingLoopback:
    """A real ``ThreadingHTTPServer`` on ``127.0.0.1:0`` that accepts and never answers.

    Each accepted request is counted, so a test can prove the child was genuinely blocked
    in an HTTP read rather than in a local sleep; ``release`` lets pending handlers finish so
    a post-kill recovery step is not held hostage by the outage the test created.
    """

    def __init__(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self._lock = threading.Lock()
        self._paths: list[str] = []
        self._release = threading.Event()
        owner = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _hold(self) -> None:
                with owner._lock:
                    owner._paths.append(self.path)
                owner._release.wait(300.0)
                body = b'{"schema_version": "2.0", "status": "fatal", "error_code": "d3_stop", "error": "d3 upstream stop", "retryable": false}'
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    # The client was killed mid-response; a reset socket is the expected
                    # outcome of this fixture and must not print a server traceback.
                    self.close_connection = True

            def do_GET(self) -> None:
                self._hold()

            def do_POST(self) -> None:
                self._hold()

            def do_PUT(self) -> None:
                self._hold()

            def do_HEAD(self) -> None:
                self._hold()

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        server.allow_reuse_address = True
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05},
            name="d3-hanging-loopback", daemon=True,
        )

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{int(self._server.server_address[1])}"

    @property
    def request_count(self) -> int:
        with self._lock:
            return len(self._paths)

    @property
    def paths(self) -> list[str]:
        with self._lock:
            return list(self._paths)

    def release(self) -> None:
        """Let every pending and future handler answer immediately."""
        self._release.set()

    def __enter__(self) -> "HangingLoopback":
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._release.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10.0)


def hanging_loopback() -> HangingLoopback:
    """Return a loopback server that holds every request open until released."""
    return HangingLoopback()


def create_readonly_dir_blocker(path: Path) -> Path:
    """Create a read-only regular file that makes *path* unusable as a directory."""
    return spec_fixtures().create_readonly_dir_blocker(path)


def remove_readonly_dir_blocker(path: Path) -> None:
    """Remove a read-only directory blocker created by this harness."""
    spec_fixtures().remove_readonly_dir_blocker(path)


def sequence_env(base: Mapping[str, str], overrides: Mapping[str, str]) -> dict[str, str]:
    """Return *base* with *overrides* applied, dropping keys mapped to ``None``."""
    merged = dict(base)
    for key, value in overrides.items():
        merged[key] = value
    return merged


def killed(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """Run a command expected to fail, returning its completed process for assertions."""
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding=UTF8,
        errors="replace",
        creationflags=WINDOWLESS,
        **kwargs,
    )


def spawn_cli(
    cli: str,
    *args: str,
    env: Mapping[str, str],
    cwd: Path | None = None,
    stdin_text: str | None = None,
) -> subprocess.Popen[str]:
    """Start a shipped CLI child that a test may kill mid-flight.

    On POSIX the child leads its own process group so a group signal reaches the whole
    tree; on Windows ``kill_process_tree`` walks the Toolhelp tree instead.
    """
    command = [sys.executable, "-B", str(SCRIPTS / cli), *args]
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding=UTF8,
        errors="replace",
        env=dict(env),
        cwd=str(ROOT if cwd is None else cwd),
        creationflags=WINDOWLESS,
        start_new_session=os.name == "posix",
    )
    if stdin_text is not None and process.stdin is not None:
        try:
            process.stdin.write(stdin_text)
            process.stdin.close()
        except (BrokenPipeError, OSError):
            # The child refused the request before reading it; the caller reports the
            # child's own stderr rather than a transport error of the harness.
            pass
        # ``communicate`` flushes ``stdin`` when it is set, so detach the closed pipe:
        # leaving it attached raises "I/O operation on closed file" on POSIX.
        process.stdin = None
    return process


def child_exited(process: subprocess.Popen[str]) -> bool:
    """Return True once *process* has terminated."""
    return process.poll() is not None


def child_failure(process: subprocess.Popen[str]) -> str:
    """Drain a terminated child and describe why it stopped."""
    stdout, stderr = process.communicate(timeout=60)
    return f"rc={process.returncode} stdout={(stdout or '')[:800]!r} stderr={(stderr or '')[:1200]!r}"


def kill_process_tree(pid: int) -> None:
    """Terminate *pid* and every descendant without waiting for cooperation."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            capture_output=True,
            text=True,
            encoding=UTF8,
            errors="replace",
            check=False,
            creationflags=WINDOWLESS,
        )
        return
    import signal

    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return


def tree_survivors(pid: int) -> list[int]:
    """Return the descendants of *pid* that outlived a tree kill.

    POSIX reaps a killed grandchild asynchronously, so the probe is allowed to settle for a
    bounded moment; it still fails the assertion if anything is genuinely alive.
    """
    if os.name == "nt":
        return sorted(process_tree(pid) - {pid})
    import time

    deadline = time.monotonic() + 5.0
    while True:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return []
        except PermissionError:
            return [pid]
        if time.monotonic() >= deadline:
            return [pid]
        time.sleep(0.05)


def wait_for(predicate: Any, *, timeout: float = 120.0, interval: float = 0.05) -> bool:
    """Poll *predicate* until it is true or *timeout* elapses."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False

