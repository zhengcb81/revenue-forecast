"""Project durable RF job state and observed effects without running stages."""

from __future__ import annotations

from typing import Any

from rf_forecast.jobs.rf_job_artifacts import latest_attempt
from rf_forecast.jobs.rf_job_contract import (
    ACTION_RECONCILE,
    ACTION_RESUME,
    COMMAND_RECOVERY,
    COST_KNOWN,
    COST_NOT_APPLICABLE,
    COST_UNKNOWN,
    PROTOCOL_SCHEMA,
    RECOVERY_DURABLE,
    STAGES,
    STATUS_FAILED,
    STATUS_INTERRUPTED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_UNKNOWN,
    JobFacadeError,
)
from rf_forecast.jobs.rf_job_store import JobStore, hash_job_artifact


def _stage_artifact_verified(job: dict[str, Any], store: JobStore, stage: str) -> bool:
    attempt = latest_attempt(job["stages"][stage])
    if attempt is None:
        return False
    recorded = attempt.get("result_sha256")
    if not isinstance(recorded, str):
        return False
    try:
        artifact = store.result_artifact(job["owner_job_id"], stage, attempt)
        return hash_job_artifact(artifact) == recorded
    except (OSError, ValueError, JobFacadeError):
        return False


def derive_stage_status(job: dict[str, Any], store: JobStore, stage: str, *,
                         lock_alive: bool) -> str | None:
    """One stage's authoritative status, or None when records are unusable."""
    stage_state = job.get("stages", {}).get(stage)
    if not isinstance(stage_state, dict):
        return None
    last = latest_attempt(stage_state)
    if last is None:
        return "pending"
    recorded = last.get("status")
    if recorded == "running":
        return "running" if lock_alive else "interrupted"
    if recorded == "completed":
        return "completed" if _stage_artifact_verified(job, store, stage) else "interrupted"
    if recorded in ("failed", "interrupted"):
        return str(recorded)
    return None


def derive_live_status(job: dict[str, Any], store: JobStore, *, lock_alive: bool) -> str:
    """Re-derive the authoritative job status from durable records + artifacts."""
    stages = job.get("stages")
    if not isinstance(stages, dict) or set(stages) != set(STAGES):
        return STATUS_UNKNOWN
    derived: dict[str, str] = {}
    for stage in STAGES:
        stage_status = derive_stage_status(job, store, stage, lock_alive=lock_alive)
        if stage_status is None:
            return STATUS_UNKNOWN
        derived[stage] = stage_status
    if lock_alive and any(status == "running" for status in derived.values()):
        return STATUS_RUNNING
    if all(status == "completed" for status in derived.values()):
        return STATUS_SUCCEEDED
    if any(status == "failed" for status in derived.values()):
        return STATUS_FAILED
    if any(status == "interrupted" for status in derived.values()):
        return STATUS_INTERRUPTED
    # a persisted job-level stop (attempt budget, owner budget gate) with no
    # failed/interrupted attempt of its own is still a failed job
    if job.get("stop"):
        return STATUS_FAILED
    return STATUS_QUEUED


def derive_stage_views(job: dict[str, Any], store: JobStore, *, lock_alive: bool) -> list[dict[str, Any]]:
    views: list[dict[str, Any]] = []
    stages = job.get("stages")
    if not isinstance(stages, dict):
        return views
    for stage in STAGES:
        stage_state = stages.get(stage)
        attempts = stage_state.get("attempts") if isinstance(stage_state, dict) else []
        status = derive_stage_status(job, store, stage, lock_alive=lock_alive) or "unknown"
        views.append({
            "stage": stage,
            "status": status,
            "attempt_count": len(attempts) if isinstance(attempts, list) else 0,
            "attempts": [
                {
                    "attempt_id": attempt.get("attempt_id"),
                    "attempt_no": attempt.get("attempt_no"),
                    "status": attempt.get("status"),
                    "exit_code": attempt.get("exit_code"),
                    "started_at": attempt.get("started_at"),
                    "ended_at": attempt.get("ended_at"),
                    "elapsed_seconds": attempt.get("elapsed_seconds"),
                    "observations": attempt.get("observations"),
                    "failure_code": attempt.get("failure_code"),
                    "error_detail": attempt.get("error_detail"),
                    "execution_state": attempt.get("execution_state"),
                    "code_version": attempt.get("code_version"),
                    "feedback_run_id": attempt.get("feedback_run_id"),
                    "feedback_attempt_id": attempt.get("feedback_attempt_id"),
                    "input_sha256": attempt.get("input_sha256"),
                    "diagnostics": attempt.get("diagnostics"),
                }
                for attempt in (attempts if isinstance(attempts, list) else [])
                if isinstance(attempt, dict)
            ],
        })
    return views


def _allowed_actions(status: str) -> list[str]:
    if status == STATUS_QUEUED:
        return [ACTION_RESUME]
    if status in (STATUS_FAILED, STATUS_INTERRUPTED):
        return [ACTION_RESUME, ACTION_RECONCILE]
    if status == STATUS_UNKNOWN:
        return [ACTION_RECONCILE]
    return []


def _source_attempt_is_safe(attempt: Any) -> bool:
    if not isinstance(attempt, dict):
        return False
    observations = attempt.get("observations")
    route = attempt.get("source_route")
    # The previous version recorded reuse intent, which said nothing about
    # metadata calls. It also inferred zero usage from the reuse outcome.
    if route not in ("local_catalog", "provider_possible"):
        return False
    if isinstance(observations, dict):
        downloads = observations.get("download_events")
        if (type(downloads) is int and downloads > 0) or observations.get("source_effect_unconfirmed") is True:
            return False
        if observations.get("source_no_external_effect") is True:
            return True
    return attempt.get("status") != "completed" and route == "local_catalog"


def _cost_projection(job: dict[str, Any], status: str) -> tuple[dict[str, Any] | None, str]:
    attempts = [(stage, attempt) for stage in STAGES
                for attempt in job.get("stages", {}).get(stage, {}).get("attempts", [])]
    if status == STATUS_QUEUED or not attempts:
        return None, COST_NOT_APPLICABLE
    if status == STATUS_RUNNING:
        return None, COST_UNKNOWN
    for stage, attempt in attempts:
        if not isinstance(attempt, dict):
            return None, COST_UNKNOWN
        observations = attempt.get("observations")
        if (not isinstance(observations, dict)
                or type(observations.get("download_events")) is not int
                or observations["download_events"] != 0
                or type(observations.get("model_calls")) is not int
                or observations["model_calls"] != 0
                or (stage == "source" and not _source_attempt_is_safe(attempt))):
            return None, COST_UNKNOWN
    return {"currency": "USD", "value": "0.00"}, COST_KNOWN


def job_view(job: dict[str, Any], store: JobStore, *, lock_alive: bool | None = None) -> dict[str, Any]:
    if lock_alive is None:
        # A lock only distinguishes a recorded running attempt from a dead
        # one. Terminal records and their artifacts are readable without it.
        stages = job.get("stages")
        lock_alive = False
        if isinstance(stages, dict) and set(stages) == set(STAGES) and any(
            (latest_attempt(stage) or {}).get("status") == "running"
            for stage in stages.values() if isinstance(stage, dict)
        ):
            try:
                lock_alive = store.lock(job["owner_job_id"]).is_locked()
            except OSError:
                # Inaccessible is not the same as abandoned. Do not offer a
                # retry when the owner may still be performing paid work.
                return unknown_job_view(job["owner_job_id"])
    status = derive_live_status(job, store, lock_alive=lock_alive)
    if status == STATUS_UNKNOWN:
        # an unparsable attempt record means the state is NOT known: keep the
        # contract pairing status=unknown <-> status_known=false intact
        return unknown_job_view(job.get("owner_job_id"))
    stage_views = derive_stage_views(job, store, lock_alive=lock_alive)
    actions = _allowed_actions(status)
    if (ACTION_RESUME in actions and stage_views[0]["status"] != "completed"
            and not all(_source_attempt_is_safe(attempt) for attempt in job["stages"]["source"]["attempts"])):
        actions.remove(ACTION_RESUME)
    view: dict[str, Any] = {
        "schema_version": PROTOCOL_SCHEMA,
        "kind": "rf_job",
        "owner_job_id": job.get("owner_job_id"),
        "status": status,
        "status_known": True,
        "allowed_actions": actions,
        "cost": None,
        "cost_state": COST_NOT_APPLICABLE,
        "recovery_capability": RECOVERY_DURABLE,
        "command_recovery": dict(COMMAND_RECOVERY),
        "stages": stage_views,
        "scope": job.get("scope"),
        "limits_ref": job.get("limits_ref"),
        "budget": job.get("budget"),
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
        "idempotent_replay": bool(job.get("idempotent_replay", False)),
        "result": job.get("result"),
        "catalog_history": {
            "cli": "scripts/report_catalog_cli.py",
            "registration": ("separate RF owner admission via import-research-publication "
                             "or import-research-attempt"),
            "this_job_registered": False,
        },
    }
    cost, cost_state = _cost_projection(job, status)
    view["cost"] = cost
    view["cost_state"] = cost_state
    return view


def unknown_job_view(owner_job_id: str | None) -> dict[str, Any]:
    return {
        "schema_version": PROTOCOL_SCHEMA,
        "kind": "rf_job",
        "owner_job_id": owner_job_id,
        "status": STATUS_UNKNOWN,
        "status_known": False,
        "allowed_actions": [ACTION_RECONCILE],
        "cost": None,
        "cost_state": COST_UNKNOWN,
        "recovery_capability": RECOVERY_DURABLE,
        "command_recovery": dict(COMMAND_RECOVERY),
    }


class JobReader:
    """Read the actual job record and locked status without a stage runner."""

    def __init__(self, store: JobStore) -> None:
        self.__store = store

    def get_status(self, owner_job_id: str) -> dict[str, Any]:
        try:
            job = self.__store.load_job(owner_job_id)
        except JobFacadeError as exc:
            if exc.code != "job_state_unreadable":
                raise
            return {"owner_job_id": owner_job_id, "job_view": unknown_job_view(owner_job_id)}
        return {"owner_job_id": owner_job_id, "job_view": job_view(job, self.__store)}

    def list_jobs(self, limit: int = 50) -> dict[str, Any]:
        ids = self.__store.list_job_ids()
        selected = ids[-limit:] if limit > 0 else ids
        views: list[dict[str, Any]] = []
        for owner_job_id in selected:
            try:
                job = self.__store.load_job(owner_job_id)
            except JobFacadeError:
                views.append(unknown_job_view(owner_job_id))
                continue
            views.append(job_view(job, self.__store))
        return {"schema_version": PROTOCOL_SCHEMA, "jobs": views}
