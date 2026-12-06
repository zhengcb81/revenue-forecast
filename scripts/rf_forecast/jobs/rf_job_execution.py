"""Run the durable stages of one RF job under the owner's execution lock."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from rf_forecast.sources.filing_upstream_cause import validated_acquisition_observation
from rf_forecast.jobs.rf_job_artifacts import ATTEMPT_LAYOUT, latest_attempt
from rf_forecast.jobs.rf_job_contract import (
    STAGES,
    STATUS_FAILED,
    STATUS_INTERRUPTED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    JobFacadeError,
    now_iso,
)
from rf_forecast.jobs.rf_job_deployment import Deployment
from rf_forecast.jobs.rf_job_evidence import (
    confirms_no_provider_effect,
    companion_is_read_only,
    freeze_source_artifact,
    is_local_source_request,
    local_stage_observations,
    source_failure_observations,
    source_observations,
)
from rf_forecast.observability.rf_job_feedback import publish_attempt
from rf_forecast.jobs.rf_job_store import JobStore, hash_job_artifact, read_job_json, write_job_json
from rf_forecast.jobs.rf_job_worker import StageRunner, build_stage_command
from rf_forecast.observability.rf_local_diagnostics import (
    child_traceback_facts,
    public_reference,
    record_local_error,
    warn_local_failure,
    traceback_facts,
)


def _note_diagnostic(operation: str, **facts: Any) -> None:
    """Keep one stage diagnostic and warn the operator if the recorder itself failed."""
    if not record_local_error(operation, **facts):
        warn_local_failure(operation)


def _acquisition_usage(envelope: dict[str, Any]) -> tuple[bool, Any | None]:
    """Split the optional filing-fetch acquisition observation out of the envelope."""
    filing = envelope.get("filing_fetch")
    if not isinstance(filing, dict) or "acquisition_observation" not in filing:
        return False, None
    return True, validated_acquisition_observation(filing["acquisition_observation"])


def _mark_stage_failed(job: dict[str, Any], store: JobStore, stage: str) -> None:
    job["stages"][stage]["status"] = "failed"
    job["status"] = STATUS_FAILED
    store.save_job(job)


def _run_stage(job: dict[str, Any], *, stage: str, store: JobStore, deployment: Deployment,
               runner: StageRunner) -> None:
    owner_job_id = job["owner_job_id"]
    limits = job["limits"]
    attempts = job["stages"][stage]["attempts"]
    max_attempts = limits.get("max_attempts_per_stage")
    max_attempts = max_attempts if isinstance(max_attempts, int) and max_attempts >= 1 else 3
    if len(attempts) >= max_attempts:
        raise JobFacadeError("stage_attempts_exhausted",
                             f"stage {stage} has exhausted its configured attempt budget")
    attempt_no = len(attempts) + 1
    attempt_id = f"{stage}-{attempt_no}"
    record: dict[str, Any] = {
        "attempt_id": attempt_id,
        "attempt_no": attempt_no,
        "artifact_layout": ATTEMPT_LAYOUT,
        "stage": stage,
        "status": "running",
        "started_at": now_iso(),
        "pid": os.getpid(),
        "exit_code": None,
        "execution_state": "launch_pending",
        "input_sha256": job["request_sha256"],
        "feedback_run_id": public_reference(
            (os.environ.get("RESEARCH_FEEDBACK_RUN_ID") or "").strip() or owner_job_id, "run"),
        "feedback_attempt_id": public_reference(
            (os.environ.get("RESEARCH_FEEDBACK_ATTEMPT_ID") or "").strip() or attempt_id, "attempt"),
    }
    companion_read_only = companion_is_read_only(deployment.source_request_template)
    if stage == "source":
        record["source_route"] = (
            "local_catalog" if is_local_source_request(deployment.source_request_template) else "provider_possible"
        )
    attempts.append(record)
    job["stages"][stage]["status"] = "running"
    job["status"] = STATUS_RUNNING
    command, env, timeout, stage_input = build_stage_command(job, store, deployment, stage, record)
    record["command_shape"] = [
        "<configured-source-reader>" if index and command[index - 1] == "--source-reader-command-json" else value
        for index, value in enumerate(command)
    ]
    try:
        record["code_version"] = hash_job_artifact(Path(command[2]))
    except OSError:
        pass
    store.save_job(job)
    publish_attempt(owner_job_id, record, started=True)
    if stage_input is not None:
        try:
            write_job_json(*stage_input)
        except OSError as exc:
            record.update(status="failed", ended_at=now_iso(), failure_code="stage_setup_failed",
                          error_detail=type(exc).__name__, execution_state="not_started",
                          observations={"download_events": 0, "model_calls": 0, "source_no_external_effect": True})
            _mark_stage_failed(job, store, stage)
            raise JobFacadeError("stage_failed", f"stage {stage} could not prepare its workspace") from exc
    # Children can bind their own process exit only to this stage, never to the outer job CLI.
    env = dict(env or {}, RF_JOB_ACTIVE_RECORD=str(store.job_file(owner_job_id)),
               RESEARCH_FEEDBACK_PROCESS_STEP_ID=f"{owner_job_id}/{record['attempt_id']}",
               RESEARCH_FEEDBACK_RUN_ID=record["feedback_run_id"],
               RESEARCH_FEEDBACK_ATTEMPT_ID=record["feedback_attempt_id"])
    outcome = runner.run(stage=stage, attempt_no=attempt_no, command=command,
                         timeout_seconds=timeout, env=env)
    record["ended_at"] = now_iso()
    record["elapsed_seconds"] = round(outcome.elapsed_seconds, 6)
    record["exit_code"] = outcome.exit_code
    record["diagnostics"] = {
        "stdout_bytes": len(outcome.stdout), "stderr_bytes": len(outcome.stderr),
        "child_errors": child_traceback_facts(outcome.stderr.decode("utf-8", errors="replace"),
                                              source=Path(command[2]).name),
    }
    if not outcome.started:
        record.update(execution_state="not_started", failure_code="stage_spawn_failed",
                      error_detail=outcome.process_error)
    else:
        record["execution_state"] = "unknown" if outcome.killed else "exited"
    if outcome.killed:
        record["status"] = "interrupted"
        record["failure_code"] = "stage_transport_interrupted" if outcome.process_error else "stage_timeout"
        if outcome.process_error:
            record["error_detail"] = outcome.process_error
        job["stages"][stage]["status"] = "interrupted"
        job["status"] = STATUS_INTERRUPTED
        store.save_job(job)
        raise JobFacadeError("stage_interrupted", f"stage {stage} was interrupted by its timeout")
    if outcome.exit_code != 0:
        record["status"] = "failed"
        record["observations"] = (source_failure_observations(
            outcome.stderr, companion_read_only=companion_read_only,
        ) if stage == "source" else None)
        if not outcome.started:
            record["observations"] = {"download_events": 0, "model_calls": 0, "source_no_external_effect": True}
        _mark_stage_failed(job, store, stage)
        raise JobFacadeError("stage_failed",
                             f"stage {stage} failed with exit code {outcome.exit_code}")
    # completed: freeze and verify the durable result artifact
    artifact = store.result_artifact(owner_job_id, stage, record)
    if stage == "source":
        envelope = freeze_source_artifact(outcome.stdout, artifact)
        if envelope is None:
            record["failure_code"] = "stage_result_unreadable"
            record["status"] = "failed"
            _mark_stage_failed(job, store, stage)
            raise JobFacadeError("stage_failed",
                                 "the source stage exited zero without a readable source-preparation result")
    elif stage == "publication":
        write_job_json(artifact, {"schema_version": "rf-publication-audit/1", "status": "verified", "exit_code": 0})
    else:  # compute: the engine wrote result.json itself; it must parse
        try:
            read_job_json(artifact)
        except (OSError, json.JSONDecodeError, ValueError, UnicodeDecodeError) as exc:
            _note_diagnostic("rf_job_compute", code="stage_result_unreadable",
                             job_id=owner_job_id, attempt_id=record["attempt_id"],
                             exception_type=type(exc).__name__,
                             cause_chain=traceback_facts(exc),
                             code_version=record.get("code_version"),
                             input_ref=record.get("input_sha256"))
            record["status"] = "failed"
            record["failure_code"] = "stage_result_unreadable"
            record["error_detail"] = type(exc).__name__
            _mark_stage_failed(job, store, stage)
            raise JobFacadeError(
                "stage_failed",
                "the compute stage exited zero without a readable forecast result",
            ) from exc
    record["result_artifact"] = artifact.name
    record["result_sha256"] = hash_job_artifact(artifact)
    if stage == "source":
        assert envelope is not None  # the unreadable case raised above
        observations = source_observations(envelope)
        if observations is None:
            record["status"] = "failed"
            _mark_stage_failed(job, store, stage)
            raise JobFacadeError("stage_failed",
                                 "the source result envelope does not carry a usable reuse receipt")
        has_usage, usage = _acquisition_usage(envelope)
        no_effect = (confirms_no_provider_effect(usage) if usage is not None
                     else not has_usage and record["source_route"] == "local_catalog")
        if (no_effect and companion_read_only and observations["source_outcome"] == "reused_existing"
                and observations["download_events"] == 0 and observations["model_calls"] == 0):
            observations["source_no_external_effect"] = True
    else:
        observations = local_stage_observations(stage)
    record["observations"] = observations
    record["status"] = "completed"
    job["stages"][stage]["status"] = "completed"
    budget = job["budget"]
    budget["wall_seconds_used"] = round(
        budget["wall_seconds_used"] + float(record.get("elapsed_seconds", 0.0)), 6)
    if isinstance(observations.get("download_events"), int):
        budget["new_downloads"] += observations["download_events"]
    if isinstance(observations.get("model_calls"), int):
        budget["paid_model_calls"] += observations["model_calls"]
    _enforce_budget(job, store)
    store.save_job(job)


def _project_stage_diagnostics(runner: StageRunner, attempt: dict[str, Any], job_id: str) -> None:
    diagnostics = attempt.get("diagnostics", {})
    try:
        stdout_path, stderr_path = runner.log_paths(attempt["stage"], attempt["attempt_no"])
        write_job_json(stdout_path, {"bytes": diagnostics.get("stdout_bytes", 0)})
        write_job_json(stderr_path, {
            "bytes": diagnostics.get("stderr_bytes", 0), "child_errors": diagnostics.get("child_errors", []),
            "process_error": attempt.get("error_detail"), "failure_code": attempt.get("failure_code"),
        })
    except (OSError, ValueError, RuntimeError) as exc:
        _note_diagnostic("rf_job_diagnostics", code="stage_log_unavailable",
                         job_id=job_id, attempt_id=attempt["attempt_id"],
                         exception_type=type(exc).__name__,
                         cause_chain=traceback_facts(exc),
                         code_version=attempt.get("code_version"),
                         input_ref=attempt.get("input_sha256"))


def _enforce_budget(job: dict[str, Any], store: JobStore) -> None:
    """Post-hoc owner budget gate: stop the pipeline when a limit is crossed."""
    limits = job["limits"]
    budget = job["budget"]
    max_wall = limits.get("max_wall_seconds")
    if isinstance(max_wall, (int, float)) and not isinstance(max_wall, bool):
        if budget["wall_seconds_used"] > float(max_wall):
            job["status"] = STATUS_FAILED
            store.save_job(job)
            raise JobFacadeError("budget_exceeded",
                                 "the job exceeded its configured wall-clock budget")
    max_downloads = limits.get("max_new_downloads")
    if isinstance(max_downloads, int) and not isinstance(max_downloads, bool):
        if budget["new_downloads"] > max_downloads:
            job["status"] = STATUS_FAILED
            store.save_job(job)
            raise JobFacadeError("budget_exceeded",
                                 "the job exceeded its configured new-download budget")


def run_stages(job: dict[str, Any], *, store: JobStore, deployment: Deployment,
                 runner: StageRunner) -> None:
    """Run the pipeline from the first non-completed stage."""
    for stage in STAGES:
        if job["stages"][stage]["status"] == "completed":
            continue
        previous = len(job["stages"][stage]["attempts"])
        try:
            _run_stage(job, stage=stage, store=store, deployment=deployment, runner=runner)
        except JobFacadeError as exc:
            # A job-level stop (attempt budget exhausted, owner budget gate)
            # must stay derivable from the durable record even though the
            # stage itself left no failed/interrupted attempt.
            job["stop"] = {"reason": exc.code, "stage": stage, "at": now_iso()}
            if job.get("status") not in (STATUS_FAILED, STATUS_INTERRUPTED):
                job["status"] = STATUS_FAILED
            store.save_job(job)
            raise
        finally:
            attempts = job["stages"][stage]["attempts"]
            if len(attempts) > previous and attempts[-1]["status"] != "running":
                # Optional projection. Check the durable terminal write rather
                # than publishing a result from an interrupted in-memory write.
                persisted: dict[str, Any] | None
                try:
                    persisted = store.load_job(job["owner_job_id"])
                except (OSError, JobFacadeError):
                    persisted = None
                if persisted and persisted["stages"][stage]["attempts"][-1] == attempts[-1]:
                    _project_stage_diagnostics(runner, attempts[-1], job["owner_job_id"])
                    publish_attempt(job["owner_job_id"], attempts[-1], started=False)
    _finalize_succeeded(job, store)


def _finalize_succeeded(job: dict[str, Any], store: JobStore) -> None:
    job["status"] = STATUS_SUCCEEDED
    artifacts = {}
    for stage in STAGES:
        attempt = latest_attempt(job["stages"][stage])
        if attempt is not None:
            artifacts[stage] = {"artifact": attempt["result_artifact"], "sha256": attempt["result_sha256"]}
    job["result"] = {"stage_artifacts": artifacts}
    store.save_job(job)
