"""D5: the business answer survives a degraded observability and storage sidecar.

When the diagnostics directory and its fallback are both unwritable, a shipped CLI must
still produce its business result and its documented exit code, keep the machine JSON on
stdout parseable, keep stderr readable, and leak none of the credential classes the
redaction contract enumerates.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from rf_e2e_harness import (
    CANONICAL_INPUT,
    ROOT,
    TOOLS,
    child_env,
    diagnostics_log_dir,
    isolated_root,
    run_cli,
    run_dual_readonly_fault,
    spec_fixtures,
    strict_object,
    write_json,
)

_REDACTION_VECTORS = 32


def _dual_readonly_env(root: Path) -> dict[str, str]:
    return child_env(root)


def test_d5_forecast_keeps_its_result_when_log_and_fallback_are_unwritable(
    tmp_path: Path,
) -> None:
    """A success stays a success: same exit code, same report, readable diagnostics."""
    root = isolated_root(tmp_path, "d5-forecast")
    env = _dual_readonly_env(root)
    output = root / "out" / "degraded.json"
    command = [sys.executable, "-B", str(ROOT / "scripts" / "revenue_forecast.py"),
               str(CANONICAL_INPUT), "--output", str(output)]

    healthy = run_dual_readonly_fault(command, env=dict(env), timeout_s=300)
    assert healthy.returncode == 0, healthy.stderr[:1000]
    baseline = output.read_bytes()
    output.unlink()

    degraded = run_dual_readonly_fault(
        command,
        env=dict(env),
        timeout_s=300,
        primary_env_var="LOCALAPPDATA",
        fallback_env_var="XDG_STATE_HOME",
    )

    assert degraded.returncode == healthy.returncode, (
        "degraded observability must not change the business exit code: "
        f"{degraded.stderr[:1200]}"
    )
    assert degraded.stdout == healthy.stdout
    assert output.read_bytes() == baseline, "the report must be identical"
    assert "Traceback" not in degraded.stderr
    for blocked in degraded.blocked_paths:
        assert blocked not in degraded.stderr, "a blocked path must not leak into stderr"


def test_d5_machine_stdout_stays_pure_while_diagnostics_are_degraded(tmp_path: Path) -> None:
    """A machine channel keeps exactly one JSON object even with no writable log."""
    root = isolated_root(tmp_path, "d5-machine")
    env = _dual_readonly_env(root)
    command = [sys.executable, "-B", str(ROOT / "scripts" / "rf_job_cli.py"),
               "--owner-root", str(root / "owner"), "list-jobs"]

    degraded = run_dual_readonly_fault(
        command,
        env=dict(env),
        timeout_s=180,
        primary_env_var="LOCALAPPDATA",
        fallback_env_var="XDG_STATE_HOME",
    )
    assert degraded.returncode == 0, degraded.stderr[:1000]
    payload = strict_object(degraded.stdout)
    assert payload["schema_version"] == "rf-job/1"
    assert payload["jobs"] == []
    assert "Traceback" not in degraded.stderr


def test_d5_refusal_is_still_named_when_no_log_can_be_written(tmp_path: Path) -> None:
    """A refusal keeps its exact code and stays single-line without any log sink."""
    root = isolated_root(tmp_path, "d5-refusal")
    env = _dual_readonly_env(root)
    request = root / "request.json"
    request.write_text(json.dumps({"company_query": "D5 Co", "filing_intent": "reuse_only"}),
                       encoding="utf-8")

    degraded = run_dual_readonly_fault(
        [sys.executable, "-B", str(ROOT / "scripts" / "filing_fetch_client.py"),
         "--request-file", str(request)],
        env=dict(env, RF_FILING_TIMEOUT_SECONDS="0"),
        timeout_s=180,
        primary_env_var="LOCALAPPDATA",
        fallback_env_var="XDG_STATE_HOME",
    )
    assert degraded.returncode == 2
    assert degraded.stdout == ""
    lines = [line for line in degraded.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, degraded.stderr[:800]
    assert json.loads(lines[0])["error_code"] == "config_error"
    assert "Traceback" not in degraded.stderr


def test_d5_all_thirty_two_credential_classes_are_redacted() -> None:
    """The redaction contract's full vector set must pass against the shipped redactor."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from anti_trick_gate_spec.compliance_redaction import (
        REDACTION_VECTORS,
        assert_redaction_compliance,
    )

    assert len(REDACTION_VECTORS) == _REDACTION_VECTORS, (
        f"expected {_REDACTION_VECTORS} credential vectors, found {len(REDACTION_VECTORS)}"
    )
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    from rf_forecast.observability.rf_local_diagnostics import redact_text

    assert_redaction_compliance(redact_text)


def test_d5_a_credential_in_a_refusal_is_not_written_to_the_diagnostics_log(
    tmp_path: Path,
) -> None:
    """A secret-shaped locator must not survive into the rotating local log."""
    root = isolated_root(tmp_path, "d5-secret")
    env = child_env(root)
    secret = "AKIAIOSFODNN7EXAMPLE"
    request = write_json(root / "request.json", {"company_query": "D5 Co", "filing_intent": "reuse_only"})
    poisoned = str(root / f"{secret}" / "tools")
    completed = run_cli(
        "filing_fetch_client.py",
        "--request-file", str(request),
        env=dict(env, RF_FILING_FETCH_ROOT=poisoned),
    )
    assert completed.returncode == 2
    assert completed.stderr, "the refusal must be observable"
    assert secret not in completed.stderr, "a credential leaked onto stderr"

    log_dir = diagnostics_log_dir(root)
    assert log_dir.is_dir(), "expected the diagnostics log directory to exist"
    written = "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in log_dir.rglob("*")
        if path.is_file()
    )
    assert written, "expected a non-empty diagnostics log entry to be written"
    assert secret not in written, "a credential reached the local diagnostics log"


def test_d5_dual_readonly_fault_helper_really_blocks_both_paths(tmp_path: Path) -> None:
    """The harness itself must be proven to block, or the cases above mean nothing."""
    fixtures = spec_fixtures()
    scratch = tmp_path / "blocked"
    blocker = fixtures.create_readonly_dir_blocker(scratch)
    try:
        assert blocker.is_file()
        with pytest.raises(OSError):
            (blocker / "child").mkdir(parents=True)
    finally:
        fixtures.remove_readonly_dir_blocker(blocker)
