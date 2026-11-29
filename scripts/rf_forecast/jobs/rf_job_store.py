"""Own durable RF job state, atomic admission and its inventory."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rf_forecast.common.owner_atomic_io import native_path, replace_file_bytes
from rf_forecast.common.owner_file_lock import OwnerFileLock
from rf_forecast.jobs.rf_job_artifacts import (
    STAGE_RESULTS,
    selected_artifacts,
    stage_directory,
)
from rf_forecast.jobs.rf_job_contract import JOB_STATE_SCHEMA, JobFacadeError, new_job_record, now_iso
from rf_forecast.jobs.rf_job_index import JobInventoryIndex, is_owner_job_id


def _new_owner_job_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"rfjob-{stamp}-{uuid.uuid4().hex[:12]}"


def hash_job_artifact(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_job_text(path: Path, text: str) -> None:
    replace_file_bytes(path, text.encode("utf-8"))


def write_job_json(path: Path, payload: dict[str, Any]) -> None:
    write_job_text(path, json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                        allow_nan=False, indent=2) + "\n")


def read_job_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


class JobLock(OwnerFileLock):
    """Per-job and store creation mutex using the owner lease protocol."""

    def __enter__(self) -> "JobLock":
        if not self.acquire():
            raise JobFacadeError("lock_unavailable",
                                 "another orchestration of this job is active")
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


class JobStore:
    """Durable job state under ``<owner-root>/artifacts/rf_jobs/``."""

    def __init__(self, owner_root: Path):
        self.owner_root = native_path(owner_root).resolve()
        self.store_root = self._owned_path(self.owner_root / "artifacts" / "rf_jobs")
        self.jobs_dir = self.store_root / "jobs"
        self.index_dir = self.store_root / "index"
        self.locks_dir = self.store_root / "locks"
        self.idempotency_file = self._owned_path(self.index_dir / "idempotency.json")
        self.jobs_index_file = self._owned_path(self.index_dir / "jobs.jsonl")
        self.__job_inventory = JobInventoryIndex(self.jobs_index_file)

    def _owned_path(self, path: Path) -> Path:
        resolved = path.resolve()
        if not resolved.is_relative_to(self.owner_root):
            raise JobFacadeError("job_store_path_invalid", "job storage must stay inside the owner workspace")
        return resolved

    def _require_job_id(self, owner_job_id: str) -> None:
        if not is_owner_job_id(owner_job_id):
            raise JobFacadeError("owner_job_id_invalid", "owner job id must be a job token")

    def job_dir(self, owner_job_id: str) -> Path:
        self._require_job_id(owner_job_id)
        return self._owned_path(self.jobs_dir / owner_job_id)

    def job_file(self, owner_job_id: str) -> Path:
        return self._owned_path(self.job_dir(owner_job_id) / "job.json")

    def lock(self, owner_job_id: str) -> JobLock:
        self._require_job_id(owner_job_id)
        return JobLock(self._owned_path(self.locks_dir / f"{owner_job_id}.lock"))

    def _creation_lock(self) -> JobLock:
        return JobLock(self._owned_path(self.locks_dir / "creation.lock"))

    def load_job(self, owner_job_id: str) -> dict[str, Any]:
        path = self.job_file(owner_job_id)
        if not path.exists():
            raise JobFacadeError("owner_job_not_found", "no such owner job exists in the store")
        try:
            payload = read_job_json(path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise JobFacadeError("job_state_unreadable",
                                 "the durable job state is unreadable; reconcile is required") from exc
        if (not isinstance(payload, dict) or payload.get("schema_version") != JOB_STATE_SCHEMA
                or payload.get("owner_job_id") != owner_job_id):
            raise JobFacadeError("job_state_unreadable",
                                 "the durable job state schema is unrecognized; reconcile is required")
        return payload

    def save_job(self, job: dict[str, Any]) -> None:
        job["updated_at"] = now_iso()
        write_job_json(self.job_file(job["owner_job_id"]), job)

    def admit(self, normalized: dict[str, Any], limits: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Reserve an original identity before materializing the record and list row."""
        key = normalized["idempotency_key_sha256"]
        request_sha = normalized["request_sha256"]
        with self._creation_lock():
            claims = self._read_claims()
            claim = claims.get(key)
            replay = claim is not None
            if claim is None:
                claim = self._reserve(claims, key, normalized, limits)
            job = self._materialize(claim, request_sha)
            job_id = job["owner_job_id"]
            if not replay or not self.__job_inventory.contains(job_id):
                self.__job_inventory.append(job_id, job["created_at"])
            if "pending_record" in claim:
                del claim["pending_record"]
                write_job_json(self.idempotency_file, claims)
            return job, replay

    def _reserve(self, claims: dict[str, Any], key: str,
                 normalized: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
        job_id = _new_owner_job_id()
        request_sha = normalized["request_sha256"]
        record = new_job_record(owner_job_id=job_id, normalized=normalized,
                                limits_ref=normalized["limits_ref"], limits=limits, request_sha256=request_sha)
        claim = {"owner_job_id": job_id, "request_sha256": request_sha,
                 "created_at": record["created_at"], "pending_record": record}
        claims[key] = claim
        write_job_json(self.idempotency_file, claims)
        return claim

    def _materialize(self, claim: Any, request_sha: str) -> dict[str, Any]:
        if not isinstance(claim, dict) or not is_owner_job_id(job_id := claim.get("owner_job_id")):
            raise JobFacadeError("job_state_unreadable",
                                 "the idempotency index references an unusable job id")
        self._check_request_identity(claim, request_sha)
        pending = claim.get("pending_record")
        if pending is not None and not self.job_file(job_id).is_file():
            if (not isinstance(pending, dict) or pending.get("schema_version") != JOB_STATE_SCHEMA
                    or pending.get("owner_job_id") != job_id or pending.get("request_sha256") != request_sha):
                raise JobFacadeError("job_state_unreadable", "the reserved job record is unusable")
            self.save_job(pending)
        job = self.load_job(job_id)
        self._check_request_identity(job, request_sha)
        return job

    @staticmethod
    def _check_request_identity(record: dict[str, Any], request_sha: str) -> None:
        if record.get("request_sha256") != request_sha:
            raise JobFacadeError("idempotency_key_conflict",
                                 "the idempotency key is already bound to a different request")

    def _read_claims(self) -> dict[str, Any]:
        try:
            claims = read_job_json(self.idempotency_file)
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise JobFacadeError("job_state_unreadable", "the idempotency index is unreadable") from exc
        if not isinstance(claims, dict):
            raise JobFacadeError("job_state_unreadable", "the idempotency index is unreadable")
        return claims

    def list_job_ids(self) -> list[str]:
        return self.__job_inventory.read_ids()

    # ---- per-job workspace -------------------------------------------------

    def stage_dir(self, owner_job_id: str, stage: str, attempt: dict[str, Any]) -> Path:
        return self._owned_path(self.job_dir(owner_job_id) / stage_directory(stage, attempt))

    def logs_dir(self, owner_job_id: str) -> Path:
        return self._owned_path(self.job_dir(owner_job_id) / "logs")

    def registry_file(self, job: dict[str, Any]) -> Path:
        return self._owned_path(self.job_dir(job["owner_job_id"]) / selected_artifacts(job)["publication_registry"])

    def result_artifact(self, owner_job_id: str, stage: str, attempt: dict[str, Any]) -> Path:
        return self._owned_path(self.stage_dir(owner_job_id, stage, attempt) / STAGE_RESULTS[stage])

    def log_paths(self, owner_job_id: str, stage: str, attempt_no: int) -> tuple[Path, Path]:
        logs_dir = self.logs_dir(owner_job_id)
        return (logs_dir / f"{stage}-{attempt_no}.stdout.txt",
                logs_dir / f"{stage}-{attempt_no}.stderr.txt")
