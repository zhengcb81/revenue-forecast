"""Dispatch the configured RF stage commands and capture their native results."""

from __future__ import annotations

import json
from rf_forecast.common.runtime_layout import legacy_script, runtime_directory, stage_arguments
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Protocol

from rf_forecast.jobs.rf_job_artifacts import latest_attempt
from rf_forecast.jobs.rf_job_contract import JobFacadeError
from rf_forecast.jobs.rf_job_deployment import Deployment
from rf_forecast.jobs.rf_job_store import JobStore
from rf_forecast.observability.rf_local_diagnostics import (
    record_local_error,
    traceback_facts,
    warn_local_failure,
)

PROJECT_ROOT = runtime_directory()


_SOURCE_SCRIPT = legacy_script("source_preparation.py")


_COMPUTE_SCRIPT = legacy_script("revenue_forecast.py")


_AUDIT_SCRIPT = legacy_script("publication_registry.py")


class AttemptOutcome:
    """What the runner observed about one stage invocation."""

    def __init__(self, *, exit_code: int | None, killed: bool, elapsed_seconds: float,
                 stdout: bytes = b"", stderr: bytes = b"", started: bool = True,
                 process_error: str | None = None):
        self.exit_code = exit_code
        self.killed = killed
        self.elapsed_seconds = elapsed_seconds
        self.stdout = stdout
        self.stderr = stderr
        self.started = started
        self.process_error = process_error


class StageRunner(Protocol):
    """Worker boundary used by RF jobs to execute and report one stage."""

    def log_paths(self, stage: str, attempt_no: int) -> tuple[Path, Path]: ...

    def run(self, *, stage: str, attempt_no: int, command: list[str], timeout_seconds: float,
            env: dict[str, str] | None = None) -> AttemptOutcome: ...


class SubprocessStageRunner:
    """Capture child bytes for typed attribution before writing diagnostics."""

    def __init__(self, store: JobStore, owner_job_id: str):
        self._store = store
        self._owner_job_id = owner_job_id

    def log_paths(self, stage: str, attempt_no: int) -> tuple[Path, Path]:
        return self._store.log_paths(self._owner_job_id, stage, attempt_no)

    def run(self, *, stage: str, attempt_no: int, command: list[str], timeout_seconds: float,
            env: dict[str, str] | None = None) -> AttemptOutcome:
        started = time.monotonic()
        full_env = dict(os.environ)
        full_env["PYTHONUTF8"] = "1"
        if env:
            full_env.update(env)
        try:
            proc = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=full_env, cwd=PROJECT_ROOT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
        except OSError as exc:
            if not record_local_error("rf_job_worker_launch", stage=stage, job_id=self._owner_job_id,
                                      attempt_id=f"{stage}-{attempt_no}",
                                      cause_chain=traceback_facts(exc)):
                warn_local_failure("job_worker_launch")
            return AttemptOutcome(exit_code=3, killed=False, elapsed_seconds=time.monotonic() - started,
                                  started=False, process_error=type(exc).__name__)
        with proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                proc.kill()
                stdout, stderr = proc.communicate()
                return AttemptOutcome(exit_code=None, killed=True, elapsed_seconds=time.monotonic() - started,
                                      stdout=stdout, stderr=stderr)
            except OSError as exc:
                proc.kill()
                proc.wait()
                return AttemptOutcome(exit_code=None, killed=True, elapsed_seconds=time.monotonic() - started,
                                      process_error=type(exc).__name__)
        return AttemptOutcome(exit_code=proc.returncode, killed=False, elapsed_seconds=time.monotonic() - started,
                              stdout=stdout, stderr=stderr)


def build_stage_command(job: dict[str, Any], store: JobStore, deployment: Deployment,
                   stage: str, attempt: dict[str, Any]
                   ) -> tuple[list[str], dict[str, str] | None, float, tuple[Path, dict] | None]:
    owner_job_id = job["owner_job_id"]
    python = deployment.python
    work = store.stage_dir(owner_job_id, stage, attempt)
    if stage == "source":
        request = dict(deployment.source_request_template)
        request["company_query"] = job["scope"]["company_query"]
        request["as_of_date"] = job["scope"]["information_as_of"]
        request_path = work / "request.json"
        command = [
            python, "-B", *stage_arguments(_SOURCE_SCRIPT, "rf_forecast.entrypoints.source_preparation"),
            "--result-envelope",
            "--request-file", str(request_path),
            "--filing-fetch-root", str(deployment.source_filing_fetch_root),
            "--company-wiki-config", str(deployment.source_company_wiki_config),
            "--company-wiki-catalog-config", str(deployment.source_catalog_config),
            "--source-reader-receipt-version", deployment.source_receipt_version,
            "--timeout-seconds", str(deployment.source_timeout),
        ]
        if deployment.source_reader_command is not None:
            command.extend(("--source-reader-command-json", json.dumps(deployment.source_reader_command)))
        return command, None, deployment.source_timeout, (request_path, request)
    if stage == "compute":
        input_path = work / "input.json"
        output_path = work / "result.json"
        markdown_path = work / "report.md"
        command = [
            python, "-B", *stage_arguments(_COMPUTE_SCRIPT, "rf_forecast.entrypoints.revenue_forecast"),
            str(input_path),
            "--output", str(output_path),
            "--markdown", str(markdown_path),
        ]
        env = {"REVENUE_PUBLICATION_REGISTRY": str(store.registry_file(job))}
        return command, env, deployment.compute_timeout, (input_path, job["forecast_input"])
    compute = latest_attempt(job["stages"]["compute"])
    if compute is None:
        raise JobFacadeError("stage_result_unavailable", "the job has no selected compute result")
    result_path = store.result_artifact(owner_job_id, "compute", compute)
    command = [
        python, "-B", *stage_arguments(_AUDIT_SCRIPT, "rf_forecast.entrypoints.publication_registry"),
        "audit", "--result", str(result_path),
    ]
    env = {"REVENUE_PUBLICATION_REGISTRY": str(store.registry_file(job))}
    return command, env, deployment.publication_timeout, None
