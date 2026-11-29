"""Orchestrate RF job admission, reconciliation and explicit continuation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from rf_forecast.jobs.rf_job_artifacts import latest_attempt
from rf_forecast.jobs.rf_job_contract import (
    ACTION_RECONCILE,
    ACTION_RESUME,
    STAGES,
    STATUS_RUNNING,
    STATUS_UNKNOWN,
    JobFacadeError,
    now_iso,
)
from rf_forecast.jobs.rf_job_deployment import Deployment
from rf_forecast.jobs.rf_job_execution import run_stages
from rf_forecast.observability.rf_job_feedback import publish_attempt
from rf_forecast.jobs.rf_job_request import normalize_request
from rf_forecast.jobs.rf_job_store import JobStore
from rf_forecast.jobs.rf_job_view import (
    JobReader,
    derive_live_status,
    derive_stage_status,
    job_view,
    unknown_job_view,
)
from rf_forecast.jobs.rf_job_worker import StageRunner, SubprocessStageRunner


class JobFacade:
    """The public full_research job facade over one owner workspace."""

    def __init__(self, owner_root: Path, deployment: Deployment | None,
                 runner_factory: Callable[[JobStore, str], StageRunner] | None = None):
        self.owner_root = owner_root
        self.__store = JobStore(owner_root)
        self.deployment = deployment
        self._runner_factory = runner_factory or SubprocessStageRunner
        self.__reader = JobReader(self.__store)

    def _required_deployment(self) -> Deployment:
        if self.deployment is None:
            raise JobFacadeError("deployment_config_required",
                                 "submit and resume require the trusted --deployment-config")
        return self.deployment

    # ---- submit ------------------------------------------------------------

    def submit(self, raw_request: Any) -> dict[str, Any]:
        normalized = normalize_request(raw_request)
        limits = self._required_deployment().limits_for(normalized["limits_ref"])
        job, replay = self.__store.admit(normalized, limits)
        owner_job_id = job["owner_job_id"]
        if replay:
            job["idempotent_replay"] = True
            return {"owner_job_id": owner_job_id, "job_view": job_view(job, self.__store)}
        return self._orchestrate_locked(owner_job_id, submitting=True)

    # ---- status ------------------------------------------------------------

    def get_status(self, owner_job_id: str) -> dict[str, Any]:
        return self.__reader.get_status(owner_job_id)

    def list_jobs(self, limit: int = 50) -> dict[str, Any]:
        return self.__reader.list_jobs(limit)

    # ---- actions -----------------------------------------------------------

    def act(self, owner_job_id: str, action: str) -> dict[str, Any]:
        if action not in (ACTION_RESUME, ACTION_RECONCILE):
            raise JobFacadeError("action_not_allowed",
                                 "the requested action is not a facade action")
        if action == ACTION_RECONCILE:
            return self._reconcile(owner_job_id)
        return self._orchestrate_locked(owner_job_id)

    def _repair_stages(self, job: dict[str, Any], status: str) -> bool:
        """Repair only under the per-job owner mutex."""
        if status == STATUS_UNKNOWN:
            return False
        changed = job.get("status") != status or job.get("status_known") is not True
        job["status"] = status
        job["status_known"] = True
        for stage in STAGES:
            state = job["stages"][stage]
            last = latest_attempt(state)
            if last is not None and last.get("status") == "running":
                last["status"] = "interrupted"
                last["ended_at"] = last.get("ended_at") or now_iso()
                last["interrupted_by"] = "reconcile"
                last["execution_state"] = "unknown"
                changed = True
            derived = derive_stage_status(job, self.__store, stage, lock_alive=False)
            changed |= state.get("status") != derived
            state["status"] = derived
        return changed

    @staticmethod
    def _report_recovered_attempts(job: dict[str, Any]) -> None:
        for stage in STAGES:
            for attempt in job["stages"][stage]["attempts"]:
                if attempt.get("interrupted_by") == "reconcile" and attempt.get("feedback_run_id"):
                    publish_attempt(job["owner_job_id"], attempt)

    def _reconcile(self, owner_job_id: str) -> dict[str, Any]:
        if not self.__store.job_file(owner_job_id).is_file():
            return {"owner_job_id": owner_job_id, "job_view": unknown_job_view(owner_job_id)}
        lock = self.__store.lock(owner_job_id)
        if not lock.acquire():
            return self.get_status(owner_job_id)
        try:
            try:
                job = self.__store.load_job(owner_job_id)
            except JobFacadeError:
                return {"owner_job_id": owner_job_id, "job_view": unknown_job_view(owner_job_id)}
            status = derive_live_status(job, self.__store, lock_alive=False)
            if self._repair_stages(job, status):
                self.__store.save_job(job)
            if status != STATUS_UNKNOWN:
                self._report_recovered_attempts(job)
            return {"owner_job_id": owner_job_id,
                    "job_view": job_view(job, self.__store, lock_alive=False)}
        finally:
            lock.release()

    def _orchestrate_locked(self, owner_job_id: str, *, submitting: bool = False) -> dict[str, Any]:
        if not self.__store.job_file(owner_job_id).is_file():
            raise JobFacadeError("owner_job_not_found", "no such owner job exists in the store")
        lock = self.__store.lock(owner_job_id)
        if not lock.acquire():
            if submitting:
                return self.get_status(owner_job_id)
            raise JobFacadeError("lock_unavailable", "another orchestration of this job is active")
        try:
            job = self.__store.load_job(owner_job_id)
            view = job_view(job, self.__store, lock_alive=False)
            if ACTION_RESUME not in view["allowed_actions"]:
                if submitting:
                    return {"owner_job_id": owner_job_id, "job_view": view}
                raise JobFacadeError("action_not_allowed", "resume would not safely advance this job")
            deployment = self._required_deployment()
            self._repair_stages(job, view["status"])
            job["status"] = STATUS_RUNNING
            job.pop("stop", None)
            self.__store.save_job(job)
            self._report_recovered_attempts(job)
            runner = self._runner_factory(self.__store, owner_job_id)
            try:
                run_stages(job, store=self.__store, deployment=deployment, runner=runner)
            except JobFacadeError:
                pass  # phase failures are recorded durably
            persisted = self.__store.load_job(owner_job_id)
            view = job_view(persisted, self.__store, lock_alive=False)
            if view["status_known"]:
                last = next((latest_attempt(persisted["stages"][stage]) for stage in reversed(STAGES)
                             if persisted["stages"][stage]["attempts"]), None)
                if last is not None:
                    publish_attempt(owner_job_id, last, cost_state=view["cost_state"])
            return {"owner_job_id": owner_job_id, "job_view": view}
        finally:
            lock.release()
