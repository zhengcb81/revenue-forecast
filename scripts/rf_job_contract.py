"""Public RF job protocol, state tokens and new durable record."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

PROTOCOL_SCHEMA = "rf-job/1"


JOB_STATE_SCHEMA = "rf-job-state/1"


DEPLOYMENT_SCHEMA = "rf-job-deployment/1"


STAGES: tuple[str, ...] = ("source", "compute", "publication")


STATUS_QUEUED = "queued"


STATUS_RUNNING = "running"


STATUS_SUCCEEDED = "succeeded"


STATUS_FAILED = "failed"


STATUS_INTERRUPTED = "interrupted"


STATUS_UNKNOWN = "unknown"


ACTION_RESUME = "resume"


ACTION_RECONCILE = "reconcile"


RECOVERY_DURABLE = "durable_owner_job"


RECOVERY_SHORT_REQUEST = "short_request_only"


RECOVERY_UNAVAILABLE = "unavailable"


COST_KNOWN = "known"


COST_UNKNOWN = "unknown"


COST_NOT_APPLICABLE = "not_applicable"


COMMAND_RECOVERY: dict[str, str] = {
    "rf_job.submit": RECOVERY_DURABLE,
    "rf_job.get_status": RECOVERY_DURABLE,
    "rf_job.act": RECOVERY_DURABLE,
    "rf_job.list_jobs": RECOVERY_DURABLE,
    "source_preparation": RECOVERY_SHORT_REQUEST,
    "revenue_forecast": RECOVERY_SHORT_REQUEST,
    "publication_registry.audit": RECOVERY_SHORT_REQUEST,
    "report_catalog.management_import": RECOVERY_UNAVAILABLE,
}


class JobFacadeError(RuntimeError):
    """A named, pathless facade failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def new_job_record(*, owner_job_id: str, normalized: dict[str, Any], limits_ref: str,
               limits: dict[str, Any], request_sha256: str) -> dict[str, Any]:
    now = now_iso()
    stages: dict[str, Any] = {}
    for stage in STAGES:
        stages[stage] = {"status": "pending", "attempts": []}
    return {
        "schema_version": JOB_STATE_SCHEMA,
        "protocol": PROTOCOL_SCHEMA,
        "kind": "rf_job",
        "owner_job_id": owner_job_id,
        "workflow": normalized["scope"]["workflow"],
        "scope": normalized["scope"],
        "forecast_input": normalized["forecast_input"],
        "idempotency_key_sha256": normalized["idempotency_key_sha256"],
        "request_sha256": request_sha256,
        "limits_ref": limits_ref,
        "limits": limits,
        "status": STATUS_QUEUED,
        "status_known": True,
        "created_at": now,
        "updated_at": now,
        "stages": stages,
        "budget": {"wall_seconds_used": 0.0, "new_downloads": 0, "paid_model_calls": 0},
        "result": None,
        "idempotent_replay": False,
    }
