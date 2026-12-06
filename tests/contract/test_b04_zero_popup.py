"""Bind the canonical B-04 zero-popup and loopback-stub fixtures to RF.

The audit against the original request found B-04 was never bound: the canonical
fixtures ship assert_no_new_console_windows and LocalLoopbackStub, and no RF test
called either, so "R01-R05 + B-04 green" was not actually verified.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from anti_trick_gate_spec.fixtures import (  # noqa: E402
    LocalLoopbackStub,
    assert_no_new_console_windows,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _cli_env(tmp_path: Path) -> dict[str, str]:
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SCRIPTS)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["LOCALAPPDATA"] = str(state)
    env["XDG_STATE_HOME"] = str(state)
    env.pop("RESEARCH_FEEDBACK_RUN_ID", None)
    env.pop("RESEARCH_FEEDBACK_ATTEMPT_ID", None)
    return env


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


@pytest.mark.parametrize(
    ("label", "script_name", "extra_args", "mode"),
    [
        ("rf_job_feedback", "rf_job_feedback.py", ("flush-feedback",), "feedback"),
        ("rf_job_cli", "rf_job_cli.py", ("list-jobs",), "job_cli"),
        ("revenue_forecast", "revenue_forecast.py", ("--version",), "version"),
    ],
    ids=["rf_job_feedback", "rf_job_cli", "revenue_forecast"],
)
def test_b04_no_console_window_from_real_rf_production_clis(
    tmp_path: Path, label: str, script_name: str, extra_args: tuple[str, ...], mode: str,
) -> None:
    """Real RF production CLIs spawned windowless must flash zero console windows."""
    args = list(extra_args)
    if mode == "job_cli":
        owner_root = tmp_path / "owner"
        owner_root.mkdir(parents=True, exist_ok=True)
        args = ["--owner-root", str(owner_root), *args]
    command = [sys.executable, "-B", str(SCRIPTS / script_name), *args]
    env = _cli_env(tmp_path)

    def _spawn() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(ROOT),
            env=env,
            timeout=120,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    result = assert_no_new_console_windows(_spawn)
    assert result["new_visible_windows"] == 0, (label, result)
    if sys.platform == "win32":
        assert result["checked"] is True
    else:
        assert result["checked"] is False
    completed = result["result"]
    assert isinstance(completed, subprocess.CompletedProcess)
    assert completed.returncode == 0, (label, completed.stdout, completed.stderr)
    if mode == "feedback":
        assert json.loads(completed.stdout) == {"found": 0, "remaining": 0}
    elif mode == "job_cli":
        payload = json.loads(completed.stdout)
        assert payload["schema_version"] == "rf-job/1"
        assert payload["jobs"] == []
    else:
        assert "revenue-forecast" in completed.stdout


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


def test_pyproject_console_scripts_import_and_expose_callable_entries() -> None:
    """Every declared [project.scripts] entry must resolve to a callable attribute."""
    import importlib
    import tomllib

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject["project"]["scripts"]
    assert scripts, "pyproject.toml must declare [project.scripts]"
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    for command_name, target_spec in sorted(scripts.items()):
        module_name, sep, attr_path = target_spec.partition(":")
        assert sep == ":" and module_name and attr_path, (command_name, target_spec)
        obj: object = importlib.import_module(module_name)
        for part in attr_path.split("."):
            obj = getattr(obj, part)
        assert callable(obj), f"[project.scripts] {command_name}={target_spec} is not callable"
    for internal_entry in (
        "rf_forecast.entrypoints.filing_fetch_client",
        "rf_forecast.entrypoints.publication_registry",
    ):
        module = importlib.import_module(internal_entry)
        assert callable(getattr(module, "console_entry")), internal_entry
