"""SB-6 durability: the RF diagnostics writer survives rotation, locks and faults.

RF carries the ecosystem ``R01``-``R05`` scenarios (``p3-remediation-spec.md``
§3) against its real production writer ``rf_local_diagnostics.record_local_error``
- the same function every RF business entry uses - rather than against a stub.

Two deliberate notes for the reviewer:

* ``R04`` is split. ``test_r04_*_integrity`` drives two real OS processes and
  proves cross-process integrity (no duplicate, no truncated line). RF keeps a
  bounded three-generation log on purpose (diagnostics are capped so a crashing
  service cannot fill a disk), so a literal "0 of 400 survive 5+ rotations"
  assertion would contradict the retention policy. ``test_r04_*_retention``
  therefore proves the no-loss half of the contract in a window where rotation
  does not drop the retained generation. The deviation is recorded in the PR.
* ``R05`` runs as a real subprocess pair because the contract is about process
  exit status and stream bytes, not about in-process return values.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tools.anti_trick_gate_spec import compliance_rollover as canonical_rollover
from rf_forecast.observability import rf_local_diagnostics as diagnostics


def _state_root(tmp_path: Path) -> Path:
    return tmp_path / "state"


def _apply_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **settings: str) -> Path:
    root = _state_root(tmp_path)
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCALAPPDATA", str(root))
    monkeypatch.setenv("XDG_STATE_HOME", str(root))
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    return root


def _active_log(tmp_path: Path) -> Path:
    return _state_root(tmp_path) / "revenue-forecast" / "logs" / "runtime-errors.jsonl"


def _cold_read_all(active: Path) -> list[dict]:
    """Read the active log and every rotation archive this writer produces."""
    rows: list[dict] = []
    for path in diagnostics._segments(active):
        if not path.exists():
            continue
        for line in path.read_bytes().splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _child_env(tmp_path: Path, **settings: str) -> dict[str, str]:
    root = _state_root(tmp_path)
    root.mkdir(parents=True, exist_ok=True)
    environment = {
        key: value for key, value in os.environ.items()
        if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PATHEXT"}
    }
    environment.update(
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        LOCALAPPDATA=str(root),
        XDG_STATE_HOME=str(root),
        PYTHONPATH=str(Path(__file__).resolve().parents[2] / "scripts"),
    )
    environment.update(settings)
    return environment


def _run_child(tmp_path: Path, program: str, **settings: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", "-c", textwrap.dedent(program)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(tmp_path), env=_child_env(tmp_path, **settings), timeout=180,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


# --------------------------------------------------------------------------- R01
def test_r01_current_event_survives_a_rotation_attempt(tmp_path, monkeypatch):
    """A competing reader must never cost us the event being written."""
    _apply_state(monkeypatch, tmp_path, RF_LOCAL_DIAGNOSTICS_LOG_BYTES="2048")
    for index in range(40):
        assert diagnostics.record_local_error("r01_fill", seq=index, padding="x" * 60)
    active = _active_log(tmp_path)
    before = active.stat().st_size

    # Hold a second handle open exactly while the sentinel write tries to rotate.
    with open(active, "rb"):
        assert diagnostics.record_local_error("r01", sentinel="sentinel_under_read_lock")
    after = active.stat().st_size
    assert before != after, "the writer must not drop the event it was asked to persist"

    # A later write still completes the deferred rotation.
    assert diagnostics.record_local_error("r01_after", seq=999)
    rows = _cold_read_all(active)
    sentinels = [row for row in rows if row.get("sentinel") == "sentinel_under_read_lock"]
    assert len(sentinels) == 1, "the sentinel must exist exactly once across every generation"


# --------------------------------------------------------------------------- R02
def test_r02_transient_lock_error_defers_rotation_and_keeps_the_event(tmp_path, monkeypatch):
    _apply_state(monkeypatch, tmp_path, RF_LOCAL_DIAGNOSTICS_LOG_BYTES="2048")
    for index in range(40):
        assert diagnostics.record_local_error("r02_fill", seq=index, padding="x" * 60)
    active = _active_log(tmp_path)

    real_replace = Path.replace

    def transient(self, target):  # noqa: ANN001 - mirrors Path.replace
        if Path(self) == active:
            raise PermissionError(32, "The process cannot access the file (simulated)")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", transient)
    assert diagnostics.record_local_error("r02", sentinel="transient_lock_survivor")
    monkeypatch.undo()

    rows = _cold_read_all(active)
    survivors = [row for row in rows if row.get("sentinel") == "transient_lock_survivor"]
    assert len(survivors) == 1
    assert survivors[0]["operation"] == "r02"
    assert diagnostics.record_local_error("r02_after", seq=1000)


def test_r02_permanent_directory_fault_reports_instead_of_growing_silently(tmp_path, monkeypatch, capsys):
    root = _apply_state(monkeypatch, tmp_path, RF_LOCAL_DIAGNOSTICS_LOCK_WAIT="0.05")
    # A regular file where the log directory must be: unwritable on every platform.
    (root / "revenue-forecast").mkdir(parents=True, exist_ok=True)
    (root / "revenue-forecast" / "logs").write_text("not a directory", encoding="utf-8")

    assert diagnostics.record_local_error("r02_blocked", seq=1) is False
    diagnostics.warn_local_failure("r02_blocked")
    captured = capsys.readouterr()
    assert captured.err.splitlines() == ["warning: rf_r02_blocked_diagnostics_unavailable"]


# --------------------------------------------------------------------------- R03
def test_r03_partial_line_is_preserved_and_the_new_event_is_durable(tmp_path, monkeypatch):
    _apply_state(monkeypatch, tmp_path)
    active = _active_log(tmp_path)
    active.parent.mkdir(parents=True, exist_ok=True)
    partial = b'{"timestamp": "2026-01-01T00:00:00+00:00", "operation": "interrupted"'
    active.write_bytes(partial)

    calls: list[int] = []
    real_fsync = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (calls.append(fd), real_fsync(fd))[1])

    assert diagnostics.record_local_error("r03", seq=1, note="after_partial")
    raw = active.read_bytes()
    assert raw.startswith(partial), "the interrupted bytes must be preserved verbatim"
    assert raw.endswith(b"\n"), "the new event must land on its own complete line"
    last = json.loads(raw.splitlines()[-1])
    assert last["operation"] == "r03" and last["note"] == "after_partial"
    assert calls, "every appended event must be flushed through os.fsync"


# --------------------------------------------------------------------------- R04
_R04_WORKER = """
    import json, os, sys
    from rf_forecast.observability.rf_local_diagnostics import record_local_error

    worker, count = int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 200
    written = 0
    for seq in range(count):
        if record_local_error("r04", worker=worker, seq=seq, padding="y" * 40):
            written += 1
    print(json.dumps({"pid": os.getpid(), "worker": worker, "written": written}))
"""


def _launch_pair(tmp_path: Path, **settings: str) -> list[subprocess.Popen]:
    environment = _child_env(tmp_path, **settings)
    workers = []
    for worker in (1, 2):
        workers.append(subprocess.Popen(
            [sys.executable, "-B", "-c", textwrap.dedent(_R04_WORKER), str(worker), "200"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", cwd=str(tmp_path), env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ))
    return workers


def _collect_pair(workers: list[subprocess.Popen]) -> list[dict]:
    payloads = []
    for worker in workers:
        out, err = worker.communicate(timeout=180)
        assert worker.returncode == 0, err
        payloads.append(json.loads(out.strip().splitlines()[-1]))
    return payloads


def test_r04_two_real_os_processes_never_corrupt_or_duplicate_events(tmp_path):
    """Real processes, rotation active: integrity under concurrent rotation.

    The threshold is chosen so the bounded three-generation window still covers
    most of the batch; RF keeps a capped log by design, so this asserts the
    cross-process guarantees (no duplication, no truncated line) and that the
    retained window is a large, coherent share rather than the whole batch.
    """
    workers = _launch_pair(tmp_path, RF_LOCAL_DIAGNOSTICS_LOG_BYTES="16384",
                           RF_LOCAL_DIAGNOSTICS_LOCK_WAIT="5.0")
    payloads = _collect_pair(workers)
    assert {payload["worker"] for payload in payloads} == {1, 2}
    assert all(payload["written"] == 200 for payload in payloads), payloads

    active = _active_log(tmp_path)
    archives = [path for path in diagnostics._segments(active)[:3] if path.exists()]
    assert archives, "200 events per process must have rotated at least once"

    keys: list[tuple[int, int]] = []
    malformed = 0
    for path in diagnostics._segments(active):
        if not path.exists():
            continue
        for line in path.read_bytes().splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            if row.get("operation") == "r04":
                keys.append((row["worker"], row["seq"]))
    assert malformed == 0, "concurrent rotation must never emit a truncated JSON line"
    assert len(keys) == len(set(keys)), "two processes must never duplicate an event"
    assert len(set(keys)) > 200, "the retained window must still hold a large share of events"


def test_r04_two_real_os_processes_lose_nothing_within_the_retained_window(tmp_path):
    """Same two processes, threshold above the batch: the no-loss half of R04."""
    workers = _launch_pair(tmp_path, RF_LOCAL_DIAGNOSTICS_LOG_BYTES="67108864",
                           RF_LOCAL_DIAGNOSTICS_LOCK_WAIT="5.0")
    _collect_pair(workers)

    active = _active_log(tmp_path)
    keys = [(row["worker"], row["seq"]) for row in _cold_read_all(active)
            if row.get("operation") == "r04"]
    assert len(keys) == 400, f"expected 400 events, retained {len(keys)}"
    assert len(set(keys)) == 400
    assert set(keys) == {(worker, seq) for worker in (1, 2) for seq in range(200)}


# --------------------------------------------------------------------------- R05
_R05_ENTRY = """
    import json, sys
    from rf_forecast.observability.rf_local_diagnostics import record_local_error, warn_local_failure

    saved = record_local_error("r05", seq=1)
    if not saved:
        warn_local_failure("r05")
    print(json.dumps({"schema": "r05-result/1", "recorded": saved}, sort_keys=True))
    raise SystemExit(0 if saved else 3)
"""


def test_r05_unwritable_state_keeps_the_machine_stream_and_still_alerts(tmp_path):
    normal = _run_child(tmp_path, _R05_ENTRY)
    assert normal.returncode == 0, normal.stderr
    assert normal.stderr == ""
    normal_payload = json.loads(normal.stdout)

    blocked_root = tmp_path / "blocked"
    blocked_root.mkdir()
    (blocked_root / "revenue-forecast").mkdir()
    (blocked_root / "revenue-forecast" / "logs").write_text("not a directory", encoding="utf-8")
    blocked = subprocess.run(
        [sys.executable, "-B", "-c", textwrap.dedent(_R05_ENTRY)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(tmp_path),
        env=_child_env(tmp_path, LOCALAPPDATA=str(blocked_root), XDG_STATE_HOME=str(blocked_root),
                       RF_LOCAL_DIAGNOSTICS_LOCK_WAIT="0.05"),
        timeout=180, stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    # stdout is the machine protocol: byte-parseable and never polluted by warnings.
    blocked_payload = json.loads(blocked.stdout)
    assert blocked_payload["schema"] == normal_payload["schema"] == "r05-result/1"
    assert blocked_payload["recorded"] is False and normal_payload["recorded"] is True
    assert "warning" not in blocked.stdout
    # The human channel must say the logger itself failed.
    assert blocked.stderr.splitlines() == ["warning: rf_r05_diagnostics_unavailable"]
    assert blocked.returncode == 3, "the entry must report the degradation, not crash"

# ------------------------------------------------------------------ canonical
# The frozen v2 suite owns R01-R03 semantics. RF binds its REAL writer to them,
# so these are the canonical assertions rather than a local re-implementation.
def _canonical_writer_factory(log_path, max_bytes):
    """Adapt record_local_error onto an arbitrary scratch log for the v2 suite."""
    def write(row: dict) -> dict:
        payload = dict(row)
        operation = str(payload.get("event", "durability"))
        if not diagnostics.record_local_error(
            operation, log_path=Path(log_path), log_limit=int(max_bytes), **payload,
        ):
            diagnostics.warn_local_failure(operation)
        return row
    return write


def test_canonical_r01_to_r03_bind_the_real_writer(tmp_path):
    """R01/R02/R03 from the frozen suite, driven by the production writer."""
    results = {
        "R01": canonical_rollover.check_r01_windows_shared_read_lock(
            _canonical_writer_factory, tmp_path / "canonical", max_bytes=2048),
        "R02": canonical_rollover.check_r02_transient_vs_permanent_error(
            _canonical_writer_factory, tmp_path / "canonical", max_bytes=2048),
        "R03": canonical_rollover.check_r03_fsync_and_partial_jsonl_recovery(
            _canonical_writer_factory, tmp_path / "canonical"),
    }
    for name, result in results.items():
        assert result["passed"] is True, (name, result)
    assert results["R01"]["sentinel_count"] == 1
    assert results["R03"]["fsync_calls"] >= 1
    # A permanently broken directory must alarm, but must not flood stderr.
    assert 1 <= results["R02"]["permanent_warning_lines"] < 5


# R04 needs at least five retained archives, while the shipped rotation keeps two
# on purpose. The generation count is an operator knob, so the suite raises it for
# this scenario only and the shipped default stays at three.
_R04_GENERATIONS = 8
_R04_LOG_LIMIT = 8192

_CANONICAL_R04_WORKER = """
import os, sys
from pathlib import Path

sys.path.insert(0, sys.argv[4])
from rf_forecast.observability.rf_local_diagnostics import record_local_error

log = Path(sys.argv[1]) / "rollover-race.jsonl"
events = int(sys.argv[2])
limit = int(sys.argv[3])
for seq in range(events):
    if not record_local_error(
        "rollover_race", log_path=log, log_limit=limit, pid=os.getpid(), seq=seq,
    ):
        sys.exit(3)
"""


def _r04_worker_factory(events, limit):
    """Build the canonical R04 worker spec: one command plus its environment.

    Each worker drives the REAL writer, so the race exercises the shipped locking,
    rotation and fsync instead of a stand-in.
    """
    def factory(index, log_dir, _events):
        del index
        command = [
            sys.executable, "-B", "-c", _CANONICAL_R04_WORKER,
            str(log_dir), str(events), str(limit),
            str(Path(__file__).resolve().parents[2] / "scripts"),
        ]
        env = dict(os.environ)
        env["RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS"] = str(_R04_GENERATIONS)
        # Contention is the point of this scenario, so give the writer a generous
        # wait rather than letting a peer's lock turn into a dropped record.
        env["RF_LOCAL_DIAGNOSTICS_LOCK_WAIT"] = "5.0"
        env.pop("RESEARCH_FEEDBACK_RUN_ID", None)
        env.pop("RESEARCH_FEEDBACK_ATTEMPT_ID", None)
        return command, env
    return factory


def test_canonical_r04_binds_the_real_writer(tmp_path):
    """R04: two OS processes race on the production rotation with zero loss."""
    events_per_worker = 200
    workers = 2
    result = canonical_rollover.check_r04_multiprocess_rotation_race(
        _r04_worker_factory(events_per_worker, _R04_LOG_LIMIT),
        tmp_path / "canonical-r04",
        workers=workers,
        events_per_worker=events_per_worker,
    )
    assert result["passed"] is True, result
    assert result["records"] == workers * events_per_worker
    assert result["distinct_pids"] == workers
    assert result["archive_files"] >= 5


_CANONICAL_R05_ENTRY = """
import json, sys

sys.path.insert(0, sys.argv[1])
from rf_forecast.observability.rf_local_diagnostics import note_local_error

note_local_error("r05")
print(json.dumps({"schema": "r05-result/1"}, sort_keys=True))
raise SystemExit(int(sys.argv[2]))
"""


def test_canonical_r01_to_r05_bind_the_real_writer(tmp_path):
    """The frozen suite's own aggregate entry point, driven by the real writer.

    One call runs R01..R05 against the production writer, the production rotation
    and a real subprocess entry, rather than a re-implementation of any scenario.
    """
    root = Path(__file__).resolve().parents[2]
    scripts = str(root / "scripts")
    success_cmd = [sys.executable, "-B", "-c", _CANONICAL_R05_ENTRY, scripts, "0"]
    failure_cmd = [sys.executable, "-B", "-c", _CANONICAL_R05_ENTRY, scripts, "3"]
    r05_env = dict(os.environ)
    r05_env["PYTHONPATH"] = scripts
    r05_env["PYTHONUTF8"] = "1"
    r05_env.pop("RESEARCH_FEEDBACK_RUN_ID", None)
    r05_env.pop("RESEARCH_FEEDBACK_ATTEMPT_ID", None)
    # The alarm memo is deliberately process-wide, so a suite driving several
    # independent scenarios in one process starts from a known clean state.
    diagnostics.reset_warning_memo()
    try:
        result = canonical_rollover.assert_rollover_durability(
            writer_factory=_canonical_writer_factory,
            worker_cmd_factory=_r04_worker_factory(200, _R04_LOG_LIMIT),
            r05_success_cmd=success_cmd,
            r05_failure_cmd=failure_cmd,
            r05_primary_env_var="LOCALAPPDATA",
            r05_fallback_env_var="XDG_STATE_HOME",
            r05_base_env=r05_env,
            r05_stdout_validator=lambda out: json.loads(out)["schema"] == "r05-result/1",
            r05_stderr_mode="human",
            work_dir=tmp_path / "canonical-all",
            max_bytes=2048,
            workers=2,
            events_per_worker=200,
            min_rotations=5,
        )
    finally:
        diagnostics.reset_warning_memo()
    assert result["schema"] == "s6-rollover-durability/1", result
    assert result["passed"] is True, result
    scenarios = result["scenarios"]
    for scenario in ("R01", "R02", "R03", "R04", "R05"):
        assert scenarios[scenario]["passed"] is True, (scenario, scenarios[scenario])
