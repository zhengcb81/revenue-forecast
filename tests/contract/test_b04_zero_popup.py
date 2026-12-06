"""Bind the canonical B-04 zero-popup and loopback-stub fixtures to RF.

The audit against the original request found B-04 was never bound: the canonical
fixtures ship assert_no_new_console_windows and LocalLoopbackStub, and no RF test
called either, so "R01-R05 + B-04 green" was not actually verified.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from anti_trick_gate_spec.fixtures import (  # noqa: E402
    LocalLoopbackStub,
    assert_no_new_console_windows,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def test_b04_no_console_window_from_the_job_worker_spawn() -> None:
    """RF spawns child processes; none of them may flash a console window."""
    result = assert_no_new_console_windows(
        lambda: __import__(
            "rf_forecast.jobs.rf_job_worker", fromlist=["rf_job_worker"]
        )
    )
    assert result["new_visible_windows"] == 0, result
    if sys.platform == "win32":
        assert result["checked"] is True
    else:
        assert result["checked"] is False


def test_b04_no_console_window_from_a_real_child_process() -> None:
    """A real child process spawned the way RF spawns them must stay windowless."""
    import subprocess

    command = [
        sys.executable,
        "-B",
        "-c",
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import rf_forecast.observability.rf_local_diagnostics as d; "
        "print(d.log_limit_bytes())",
        str(SCRIPTS),
    ]

    def _spawn():
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    result = assert_no_new_console_windows(_spawn)
    assert result["new_visible_windows"] == 0, result
    completed = result["result"]
    assert completed.returncode == 0, completed.stderr
    assert int(completed.stdout.strip()) > 0


def test_b04_local_loopback_stub_is_isolated_and_reachable() -> None:
    """The canonical loopback stub answers on 127.0.0.1 and records the request."""
    import urllib.request

    with LocalLoopbackStub(response_body=b'{"status":"ok"}') as stub:
        url = f"http://127.0.0.1:{stub.port}/probe"
        with urllib.request.urlopen(url, timeout=30) as response:
            body = response.read()
            status = response.status
    assert status == 200
    assert json.loads(body.decode("utf-8")) == {"status": "ok"}
    assert stub.request_count == 1
    assert stub.requests[0]["path"] == "/probe"


def test_b04_loopback_stub_fault_mode_is_observable() -> None:
    """The stub's fault hook must actually fault, so a fault test can rely on it.

    The supported modes are None, drop_after_headers, truncated_content_length and
    malformed_json; an unsupported mode must be refused rather than silently
    ignored, otherwise a fault test could pass against a healthy stub.
    """
    import urllib.error
    import urllib.request

    with LocalLoopbackStub(fault_mode="malformed_json") as stub:
        url = f"http://127.0.0.1:{stub.port}/probe"
        with urllib.request.urlopen(url, timeout=30) as response:
            body = response.read()
    with __import__("pytest").raises(ValueError):
        json.loads(body.decode("utf-8"))
    assert stub.request_count == 1

    with LocalLoopbackStub() as healthy:
        try:
            healthy.set_fault("unsupported-mode")
        except ValueError:
            pass
        else:  # pragma: no cover - a permissive stub would fail this test
            raise AssertionError("an unsupported fault mode must be refused")
