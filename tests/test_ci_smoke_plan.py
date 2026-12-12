"""Local fast gate and CI workflow run single-pass ruff + mypy + pytest (+ redaction)."""
from __future__ import annotations

import importlib.util
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _gate():
    spec = importlib.util.spec_from_file_location("rf_fast_gate_test", ROOT / "tools/pre_push_gate.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _commands(monkeypatch, mode):
    gate = _gate()
    calls = []
    monkeypatch.setattr(gate, "_run", lambda command, label, **kw: calls.append(command) or 0)
    assert gate.main(mode) == 0
    return gate, calls


def test_workflow_runs_clean_single_pass_gate_without_anti_trick_ceremony():
    workflow_text = (ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(workflow_text)
    assert set(workflow["jobs"]) == {"verify"}
    job = workflow["jobs"]["verify"]
    assert job["runs-on"] == "ubuntu-latest"
    checked_out = job["steps"][0]["with"]
    assert checked_out["persist-credentials"] is False
    commands = [
        shlex.split(line)
        for step in job["steps"]
        for line in step.get("run", "").splitlines()
        if line.strip()
    ]
    gates = [tokens for tokens in commands if tokens[:2] == ["python", "tools/pre_push_gate.py"]]
    assert gates == [["python", "tools/pre_push_gate.py", "--ci", "--workers", "4"]]
    assert "coverage==7.12.0" in workflow_text
    assert not any(step.get("uses", "").startswith("actions/upload-artifact") for step in job["steps"])
    assert "anti_trick_gate_spec" not in workflow_text
    assert "verify-manifest" not in workflow_text
    assert "ci-contract" not in workflow_text
    assert "rf-s6-evidence" not in workflow_text


def test_githook_pre_push_invokes_pre_push_gate_with_skip_opt_out():
    hook = (ROOT / ".githooks" / "pre-push").read_text(encoding="utf-8")
    assert "S6_SKIP_PRE_PUSH" in hook
    assert "tools/pre_push_gate.py" in hook
    assert "anti_trick_gate_spec" not in hook


def test_default_local_plan_runs_ruff_mypy_smoke_and_redaction(monkeypatch):
    gate, commands = _commands(monkeypatch, [])
    assert sum(command[1:3] == ["-m", "ruff"] for command in commands) == 1
    assert sum(command[1:3] == ["-m", "mypy"] for command in commands) == 1
    pytests = [command for command in commands if command[:3] == [sys.executable, "-m", "pytest"]]
    assert len(pytests) == 1
    selected = [arg for arg in pytests[0] if arg.startswith("tests/")]
    assert selected == [*gate.LOCAL_SMOKE_TESTS, *gate.REDACTION_TESTS]
    assert "tests/contract/test_redaction_compliance.py" in selected
    assert "tests/test_p5_source_default_v2.py::test_default_entry_uses_source_ref_v2_without_opt_in" in selected
    assert "tests/test_company_wiki_source_ref_v2.py::test_producer_golden_is_pinned_and_accepted_by_reader" in selected
    assert "tests/test_recognition_bridge.py::RecognitionBridgeTests::test_company_aggregates_recognized_segments" in selected
    assert "tests/test_published_foundation_roundtrip.py::test_forged_opening_base_or_adjustment_is_rejected" in selected
    assert not any("anti_trick_gate_spec" in " ".join(command) for command in commands)


@pytest.mark.parametrize("platform,boundary", [("linux", "windows_only"), ("windows", "posix_only")])
def test_ci_runs_single_pass_ruff_mypy_pytest_without_evidence_ceremony(platform, boundary, tmp_path):
    gate = _gate()
    commands = [command for command, _ in gate._ci_commands(tmp_path / "temp", platform, workers=2)]
    assert len(commands) == 1
    pytest_cmd = commands[0]
    assert pytest_cmd[:3] == [sys.executable, "-m", "pytest"]
    assert "--collect-only" not in pytest_cmd
    assert "tools.anti_trick_gate_spec.pytest_probe" not in pytest_cmd
    assert "--s6-evidence" not in pytest_cmd
    worker_plugin = pytest_cmd.index("xdist.plugin")
    assert pytest_cmd[worker_plugin - 1:worker_plugin + 5] == [
        "-p", "xdist.plugin", "-n", "2", "--dist", "loadfile",
    ]
    assert [arg for arg in pytest_cmd if arg in {"tests", "tools/tests"}] == ["tests", "tools/tests"]
    expression = pytest_cmd[pytest_cmd.index("-m", 3) + 1]
    assert expression == f"not live and not composition and not {boundary}"


def test_ci_mode_executes_ruff_mypy_and_pytest_once(monkeypatch):
    _gate_mod, commands = _commands(monkeypatch, ["--ci", "--workers", "4"])
    assert len(commands) == 3
    assert commands[0][1:3] == ["-m", "ruff"]
    assert commands[1][1:3] == ["-m", "mypy"]
    assert commands[2][1:3] == ["-m", "pytest"]
    assert not any("anti_trick_gate_spec" in " ".join(command) for command in commands)


@pytest.mark.parametrize("mode", [[], ["--ci"]])
def test_child_failure_remains_blocking_in_either_plan(monkeypatch, mode):
    gate = _gate()

    def child(command, *_args, **_kwargs):
        return 19 if command[:3] == [sys.executable, "-m", "pytest"] else 0

    monkeypatch.setattr(gate, "_run", child)
    assert gate.main(mode) == 19


def test_local_nodes_really_collect_fewer_than_fifty_cases(tmp_path):
    gate = _gate()
    nodes = gate.LOCAL_SMOKE_TESTS
    proc = subprocess.run(
        [
            sys.executable, "-B", "-m", "pytest", "--collect-only", "-q",
            "-p", "no:cacheprovider", *nodes, "--basetemp", str(tmp_path / "collection"),
        ],
        cwd=ROOT, env=gate._subprocess_environment(), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        encoding="utf-8", errors="replace", timeout=30,
    )
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-1200:]
    count = re.search(r"(\d+) tests? collected", proc.stdout)
    assert count is not None, proc.stdout[-1200:]
    assert 0 < int(count.group(1)) < 50


def test_unsupported_flags_are_not_a_skip_channel():
    with pytest.raises(SystemExit) as stopped:
        _gate().main(["--skip-tests"])
    assert stopped.value.code == 2


def test_consumer_ci_never_bootstraps_a_sibling_checkout():
    workflow = (ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8")
    assert "ci_checkout_siblings.py" not in workflow
    assert "company-wiki/src" not in workflow
