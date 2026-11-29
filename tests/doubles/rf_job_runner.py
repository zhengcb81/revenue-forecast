"""Job runner adapters for exercising RF state transitions in unit tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from rf_forecast.common.owner_atomic_io import replace_file_bytes
from rf_forecast.reporting.forecast_application import run_forecast
from rf_forecast.jobs.rf_job_store import JobStore
from rf_forecast.jobs.rf_job_worker import AttemptOutcome


class SimulatedProcessDeath(BaseException):
    """Test-only hard-crash surrogate.

    Derives from BaseException so no ``except Exception`` handler of the
    facade catches it: like a real process kill, it leaves the attempt record
    in its last durable state with no exit update.
    """


class FakeStageRunner:
    """Test double: records the requested commands instead of spawning them.

    It validates the fixed command shape, so a broken command template still
    fails tests.  It never touches the network and never spawns the engine;
    its stage artifacts are produced by the real engine in draft mode (no
    publication write) so downstream state logic exercises real artifacts.
    """

    def __init__(self, store: JobStore, owner_job_id: str, *,
                 behavior: dict[str, Callable[[str, list[str]], AttemptOutcome | None]] | None = None,
                 die_on_stage: str | None = None,
                 failure_stderr: dict[str, Any] | None = None):
        self._store = store
        self._owner_job_id = owner_job_id
        self.requests: list[dict[str, Any]] = []
        self._behavior = behavior or {}
        self._die_on_stage = die_on_stage
        self._failure_stderr = failure_stderr

    def log_paths(self, stage: str, attempt_no: int) -> tuple[Path, Path]:
        return self._store.log_paths(self._owner_job_id, stage, attempt_no)

    def run(self, *, stage: str, attempt_no: int, command: list[str], timeout_seconds: float,
            env: dict[str, str] | None = None) -> AttemptOutcome:
        self.requests.append({"stage": stage, "command": command, "attempt_no": attempt_no,
                              "timeout_seconds": timeout_seconds, "env": env})
        if self._die_on_stage == stage:
            # Leave the attempt record in its durable running state, exactly
            # like a real process kill, then die without any cleanup.
            raise SimulatedProcessDeath
        outcome_factory = self._behavior.get(stage)
        outcome = outcome_factory(stage, command) if outcome_factory is not None else None
        if outcome is None:
            if stage == "compute":
                self._write_compute_artifact(attempt_no)
            outcome = AttemptOutcome(exit_code=0, killed=False, elapsed_seconds=0.05,
                                     stdout=self._success_stdout(stage).encode("utf-8"))
        elif self._failure_stderr:
            outcome.stderr = json.dumps(self._failure_stderr, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return outcome

    def _success_stdout(self, stage: str) -> str:
        if stage == "source":
            return json.dumps({"schema_version": "source-preparation-result/1",
                               "source": {"reuse_receipt": {"download_calls": 0,
                                                            "outcome": "reused_existing",
                                                            "llm_calls": None,
                                                            "parser_calls": None}}},
                              ensure_ascii=False, sort_keys=True)
        return "no problems\n" if stage == "publication" else ""

    def _write_compute_artifact(self, attempt_no: int) -> None:
        job = self._store.load_job(self._owner_job_id)
        attempt = job["stages"]["compute"]["attempts"][attempt_no - 1]
        artifact = self._store.result_artifact(self._owner_job_id, "compute", attempt)
        result = run_forecast(job["forecast_input"], mode="draft")
        data = json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
        replace_file_bytes(artifact, data)
