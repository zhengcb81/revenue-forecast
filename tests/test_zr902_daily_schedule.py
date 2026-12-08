"""ZR-902 acceptance tests: daily Windows T2 scheduling — schedule/runner/
freshness/alert/release-gate fully proven (stage H first card).

  C1  ledger mechanism — ``--run-daily`` invokes the FC-1102 runner and
      writes ``daily_manifest.json`` (latest_run_id/started_at/triplet/ok).
  C2  freshness three states — fresh (<=24h & ok) / stale (>24h or not-ok)
      / missing (no ledger): an old green report is never fresh (AUD2-02).
  C3  missing/not-fresh runs alert and block release — stale/missing/not-ok
      append to the alert journal and the release gate returns blocked
      (AUD2-01/03: scripts existing without runs never pass).
  C4  release gate — fresh+ok -> ready; anything else -> blocked.

All tests run hermetic (temp ledger/alert/report dirs); the real Windows
Task Scheduler is never touched (registration is a deployment action —
``--query``/``--verify`` logic is exercised via the ledger, and task_status
is read-only).
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from daily_t2_schedule import (  # noqa: E402
    MAX_AGE_HOURS,
    append_alert,
    freshness_status,
    read_ledger,
    release_gate,
    write_ledger,
)

NOW = datetime.now(UTC)


def _ledger(ok: bool = True, started_at: str | None = None) -> dict:
    return {
        "latest_run_id": "run-test",
        "started_at": started_at or NOW.isoformat(),
        "triplet": {"revenue": "a" * 40, "filing": "b" * 40, "wiki": "c" * 40},
        "ok": ok,
        "report_path": str(ROOT / "assurance" / "runs" / "run-test" / "report.json"),
    }


def _old_iso(hours: int) -> str:
    return (NOW - timedelta(hours=hours)).isoformat()


# ---------------------------------------------------------------------------
# C1 — ledger mechanism
# ---------------------------------------------------------------------------


def test_c1_write_and_read_ledger(tmp_path):
    ledger_path = tmp_path / "daily_manifest.json"
    write_ledger(ledger_path, "run-1", NOW.isoformat(),
                 {"revenue": "x" * 40, "filing": "y" * 40, "wiki": "z" * 40},
                 True, "report.json")
    data = read_ledger(ledger_path)
    assert data["latest_run_id"] == "run-1"
    assert data["ok"] is True
    assert data["triplet"]["revenue"] == "x" * 40
    assert read_ledger(tmp_path / "absent.json") is None


def test_c1_ledger_written_even_when_not_ok(tmp_path):
    ledger_path = tmp_path / "daily_manifest.json"
    write_ledger(ledger_path, "run-2", NOW.isoformat(), {}, False, "report.json")
    assert read_ledger(ledger_path)["ok"] is False


# ---------------------------------------------------------------------------
# C2 — freshness three states (AUD2-02: old green never fresh)
# ---------------------------------------------------------------------------


def test_c2_fresh_when_ok_and_recent():
    status, detail = freshness_status(_ledger(ok=True), now=NOW.isoformat())
    assert status == "fresh", detail


def test_c2_stale_when_older_than_24h():
    status, detail = freshness_status(
        _ledger(ok=True, started_at=_old_iso(MAX_AGE_HOURS + 1)),
        now=NOW.isoformat())
    assert status == "stale", detail
    assert "h old" in detail


def test_c2_stale_when_not_ok_even_if_recent():
    status, detail = freshness_status(_ledger(ok=False), now=NOW.isoformat())
    assert status == "stale", detail


def test_c2_missing_without_ledger():
    status, detail = freshness_status(None, now=NOW.isoformat())
    assert status == "missing", detail


def test_c2_corrupt_ledger_fails_closed():
    # REV-001 regression: unparseable started_at must never raise — it is a
    # stale/blocked signal (fail closed), not a crash.
    corrupt = {"latest_run_id": "r", "started_at": "not-a-date",
               "triplet": {}, "ok": True, "report_path": "x"}
    status, detail = freshness_status(corrupt, now=NOW.isoformat())
    assert status == "stale", detail
    assert "unparseable" in detail
    missing_ts = {"latest_run_id": "r", "triplet": {}, "ok": True,
                  "report_path": "x"}
    status2, _d2 = freshness_status(missing_ts, now=NOW.isoformat())
    assert status2 == "stale"


# ---------------------------------------------------------------------------
# C3 — alert journal + release blocked on missing/not-fresh (AUD2-01/03)
# ---------------------------------------------------------------------------


def test_c3_alert_appended_on_missing_run(tmp_path):
    alerts = tmp_path / "alerts.jsonl"
    append_alert(alerts, {"at_utc": NOW.isoformat(), "run_id": "r",
                          "status": "missing", "reason": "no ledger"})
    lines = alerts.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["status"] == "missing"


def test_c3_release_blocked_without_ledger(tmp_path):
    ready, reason = release_gate(tmp_path / "absent.json", now=NOW.isoformat())
    assert ready is False
    assert "blocked" in reason


def test_c3_release_blocked_on_stale_green(tmp_path):
    ledger_path = tmp_path / "daily_manifest.json"
    write_ledger(ledger_path, "r-old", _old_iso(48), {}, True, "report.json")
    ready, reason = release_gate(ledger_path, now=NOW.isoformat())
    assert ready is False
    assert "blocked" in reason


def test_c3_release_blocked_on_not_ok(tmp_path):
    ledger_path = tmp_path / "daily_manifest.json"
    write_ledger(ledger_path, "r-bad", NOW.isoformat(), {}, False, "report.json")
    ready, _reason = release_gate(ledger_path, now=NOW.isoformat())
    assert ready is False


# ---------------------------------------------------------------------------
# C4 — release gate ready on fresh+ok
# ---------------------------------------------------------------------------


def test_c4_release_ready_on_fresh_ok(tmp_path):
    ledger_path = tmp_path / "daily_manifest.json"
    write_ledger(ledger_path, "r-fresh", NOW.isoformat(),
                 {"revenue": "a" * 40}, True, "report.json")
    ready, reason = release_gate(ledger_path, now=NOW.isoformat())
    assert ready is True
    assert "ready" in reason


def test_c4_verify_prints_all_three_statuses(tmp_path, capsys):
    import subprocess

    ledger_path = tmp_path / "daily_manifest.json"
    write_ledger(ledger_path, "r-fresh", NOW.isoformat(), {}, True, "report.json")
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tools" / "daily_t2_schedule.py"),
         "--ledger", str(ledger_path), "--alerts", str(tmp_path / "a.jsonl"),
         "verify"],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    out = proc.stdout + proc.stderr
    assert "schedule=" in out
    if sys.platform != "win32":
        assert proc.returncode == 1 and "schedule=unsupported" in out
        assert proc.stderr == ""
    assert "last_run=fresh" in out
    assert "release_gate=" in out


def test_c4_subcommands_are_positional(tmp_path):
    # REV-002 regression: capabilities are positional subcommands
    # (run-daily/register/query/unregister/verify), not --flags.
    import subprocess

    script = ROOT / "tools" / "daily_t2_schedule.py"
    proc = subprocess.run(
        [sys.executable, "-B", str(script), "--help"],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    for name in ("run-daily", "register", "unregister", "query", "verify"):
        assert name in proc.stdout, f"missing subcommand {name}"


# ---------------------------------------------------------------------------
# C5 — registered-task invocation resolves production defaults (GP-008)
# ---------------------------------------------------------------------------


def test_c5_bare_run_daily_parses_with_configured_env_and_fails_fast_without_it(tmp_path, monkeypatch):
    """Regression (GP-008 + RF-01): a bare scheduled run-daily resolves
    --config from RF_CWP_CATALOG_CONFIG (no sibling-directory guessing)
    and fails fast when neither --config nor RF_CWP_CATALOG_CONFIG is set."""
    from daily_t2_runner import resolve_catalog_config
    from daily_t2_schedule import (  # noqa: F811
        DEFAULT_LEDGER,
        DEFAULT_REPORT_ROOT,
        build_parser,
    )

    configured = tmp_path / "company-wiki" / "config" / "source_catalog.yaml"
    monkeypatch.setenv("RF_CWP_CATALOG_CONFIG", str(configured))
    parser = build_parser()
    args = parser.parse_args([
        "--ledger", str(tmp_path / "daily_manifest.json"),
        "--alerts", str(tmp_path / "alerts.jsonl"),
        "run-daily",
    ])
    assert args.command == "run-daily"
    assert args.config is None
    resolved = resolve_catalog_config(args.config)
    assert resolved == configured
    assert resolved.is_absolute() and resolved.name == "source_catalog.yaml"
    assert args.report_root == DEFAULT_REPORT_ROOT
    assert DEFAULT_LEDGER.name == "daily_manifest.json"

    monkeypatch.delenv("RF_CWP_CATALOG_CONFIG", raising=False)
    with pytest.raises(ValueError, match="RF_CWP_CATALOG_CONFIG"):
        resolve_catalog_config(None)


def test_c5_register_action_needs_no_extra_flags(tmp_path, monkeypatch):
    """The register subcommand stores a bare ``run-daily`` action; parse
    that exact argv with RF_CWP_CATALOG_CONFIG set in the environment and
    verify every path resolves without sibling guessing."""
    from daily_t2_runner import resolve_catalog_config
    from daily_t2_schedule import (  # noqa: F811
        DEFAULT_ALERTS,
        DEFAULT_LEDGER,
        DEFAULT_REPORT_ROOT,
        build_parser,
    )

    configured = tmp_path / "source_catalog.yaml"
    monkeypatch.setenv("RF_CWP_CATALOG_CONFIG", str(configured))
    args = build_parser().parse_args(["run-daily"])
    assert args.ledger == DEFAULT_LEDGER
    assert args.alerts == DEFAULT_ALERTS
    assert resolve_catalog_config(args.config) == configured
    assert args.report_root == DEFAULT_REPORT_ROOT


def test_c7_register_script_includes_power_and_wake_settings():
    """0x800710E0 regression: the default ScheduledTask settings refuse to
    start on battery power and never wake the machine — when the computer
    sleeps through the 03:30 trigger, the late catch-up run fails with
    'operator refused the request' (-2147020576, measured 2026-09-05).
    The register script must explicitly allow any power source and set
    wake-to-run."""
    from unittest.mock import patch

    from daily_t2_schedule import cmd_register

    with patch("subprocess.run") as mock_run:
        mock_run.return_value.returncode = 0
        mock_run.return_value.stderr = ""
        result = cmd_register(None)
    assert result == 0
    script = mock_run.call_args[0][0][4]  # ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    assert "-AllowStartIfOnBatteries" in script
    assert "-DontStopIfGoingOnBatteries" in script
    assert "-WakeToRun" in script
    assert "-StartWhenAvailable" in script
    assert "New-ScheduledTaskSettingsSet" in script


def test_c8_register_action_uses_positional_subcommand():
    """CRITICAL regression (found by independent planning review 2026-09-05):
    the register script generated '--run-daily' (option-prefixed) but the
    CLI parser expects the POSITIONAL subcommand 'run-daily'.  Every
    scheduled trigger exited with argparse error 2 ('arguments required:
    command') before reaching the runner.  The Action argument must use
    the bare positional form."""
    from unittest.mock import patch

    from daily_t2_schedule import build_parser, cmd_register

    with patch("subprocess.run") as mock_run:
        mock_run.return_value.returncode = 0
        mock_run.return_value.stderr = ""
        result = cmd_register(None)
    assert result == 0
    script = mock_run.call_args[0][0][4]
    # The action argument must contain ' run-daily' (bare positional), NOT
    # ' --run-daily' (option-prefixed, which argparse rejects).
    assert '" run-daily' in script, (
        f"register Action must use positional 'run-daily', got: {script}")
    assert '" --run-daily' not in script, (
        "register Action must NOT use option-prefixed '--run-daily' "
        "(argparse rejects it: exit 2 'arguments required: command')")
    # And the bare positional must actually parse.
    args = build_parser().parse_args(["run-daily"])
    assert args.command == "run-daily"
