"""Resolve the trusted RF deployment configuration."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from rf_forecast.common.owner_atomic_io import native_path
from rf_forecast.common.settings import DEFAULT_FILING_TIMEOUT_SECONDS
from rf_forecast.jobs.rf_job_contract import DEPLOYMENT_SCHEMA, JobFacadeError


class Deployment:
    """Validated trusted deployment configuration (rf-job-deployment/1)."""

    def __init__(self, payload: dict[str, Any]):
        if not isinstance(payload, dict):
            raise JobFacadeError("deployment_config_invalid", "deployment config must be a JSON object")
        if payload.get("schema_version") != DEPLOYMENT_SCHEMA:
            raise JobFacadeError("deployment_config_invalid",
                                 f"deployment config schema_version must be {DEPLOYMENT_SCHEMA}")
        python = payload.get("python")
        if python is not None and (not isinstance(python, str) or not python.strip()):
            raise JobFacadeError("deployment_config_invalid", "python must be a non-empty string")
        self.python: str = python or sys.executable

        stages = payload.get("stages")
        if not isinstance(stages, dict):
            raise JobFacadeError("deployment_config_invalid", "stages must be an object")
        source = stages.get("source")
        if not isinstance(source, dict):
            raise JobFacadeError("deployment_config_invalid", "stages.source must be an object")
        self.source_filing_fetch_root = self._absolute(source, "filing_fetch_root")
        self.source_company_wiki_config = self._absolute(source, "company_wiki_config")
        self.source_catalog_config = self._absolute(source, "company_wiki_catalog_config")
        receipt = source.get("source_reader_receipt_version", "2.1")
        if receipt not in ("2.1", "2.2"):
            raise JobFacadeError("deployment_config_invalid",
                                 "source_reader_receipt_version must be 2.1 or 2.2")
        self.source_receipt_version: str = receipt
        reader = source.get("source_reader_command")
        if reader is not None and (
            not isinstance(reader, list) or not reader
            or any(not isinstance(arg, str) or not arg.strip() or "\x00" in arg for arg in reader)
        ):
            raise JobFacadeError("deployment_config_invalid", "source_reader_command must be an argv list")
        self.source_reader_command: list[str] | None = reader
        self.source_timeout = self._positive(source, "timeout_seconds", default=DEFAULT_FILING_TIMEOUT_SECONDS)
        template = source.get("request_template")
        if not isinstance(template, dict):
            raise JobFacadeError("deployment_config_invalid",
                                 "stages.source.request_template must be an object")
        for key in ("schema_version", "market", "document_kind", "fiscal_year", "filing_intent"):
            if key not in template:
                raise JobFacadeError("deployment_config_invalid",
                                     f"request_template is missing {key}")
        self.source_request_template: dict[str, Any] = dict(template)
        self.source_request_template.pop("company_query", None)
        self.source_request_template.pop("as_of_date", None)

        compute = stages.get("compute")
        if not isinstance(compute, dict):
            raise JobFacadeError("deployment_config_invalid", "stages.compute must be an object")
        self.compute_timeout = self._positive(compute, "timeout_seconds", default=DEFAULT_FILING_TIMEOUT_SECONDS)
        publication = stages.get("publication")
        if not isinstance(publication, dict):
            raise JobFacadeError("deployment_config_invalid", "stages.publication must be an object")
        self.publication_timeout = self._positive(publication, "timeout_seconds", default=120.0)

        limits = payload.get("limits")
        if not isinstance(limits, dict):
            raise JobFacadeError("deployment_config_invalid", "limits must be an object")
        refs = limits.get("refs")
        if not isinstance(refs, dict) or not refs:
            raise JobFacadeError("deployment_config_invalid", "limits.refs must be a non-empty object")
        self.limits_refs: dict[str, dict[str, Any]] = {}
        for ref, value in refs.items():
            if not isinstance(ref, str) or not ref.strip() or not isinstance(value, dict):
                raise JobFacadeError("deployment_config_invalid", "limits.refs entries are malformed")
            self._validate_limits(value)
            self.limits_refs[ref] = value
        default_ref = limits.get("default_ref")
        if default_ref is not None and default_ref not in self.limits_refs:
            raise JobFacadeError("deployment_config_invalid", "limits.default_ref is not in limits.refs")

    @staticmethod
    def _validate_limits(limits: dict[str, Any]) -> None:
        max_cost = limits.get("max_cost_usd")
        if max_cost is not None:
            if not isinstance(max_cost, str):
                raise JobFacadeError("deployment_config_invalid", "max_cost_usd must be a decimal string")
            try:
                if float(max_cost) < 0:
                    raise ValueError
            except ValueError as exc:
                raise JobFacadeError("deployment_config_invalid",
                                     "max_cost_usd must be a non-negative decimal string") from exc

    @staticmethod
    def _absolute(container: dict[str, Any], key: str) -> Path:
        value = container.get(key)
        if not isinstance(value, str) or not value.strip():
            raise JobFacadeError("deployment_config_invalid", f"{key} must be a non-empty string")
        path = Path(value)
        if not path.is_absolute():
            raise JobFacadeError("deployment_config_invalid", f"{key} must be an absolute path")
        return path

    @staticmethod
    def _positive(container: dict[str, Any], key: str, *, default: float) -> float:
        value = container.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise JobFacadeError("deployment_config_invalid", f"{key} must be a positive number")
        return float(value)

    def limits_for(self, limits_ref: str) -> dict[str, Any]:
        limits = self.limits_refs.get(limits_ref)
        if limits is None:
            raise JobFacadeError("limits_ref_unknown",
                                 "the submitted limits_ref is not a configured owner budget reference")
        return limits

    @classmethod
    def load(cls, path: Path) -> "Deployment":
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise JobFacadeError("deployment_config_invalid",
                                 "deployment config is unreadable or not JSON") from exc
        return cls(payload)


def resolve_owner_root(value: str | None) -> Path:
    """Validate the trusted job-store workspace (the facade's own rule).

    Unlike report_catalog_deployment.resolve_owner_root (whose managed-catalog
    requirement stays untouched for the catalog readers), the job store is a
    separate artifact: an existing absolute directory is enough.  Zero catalog
    rows never mean the workspace cannot host jobs; admission is a separate
    explicit management step.
    """
    if value is None:
        raise JobFacadeError("owner_root_required", "the job store requires --owner-root")
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise JobFacadeError("owner_root_invalid", "the owner root must be an absolute workspace path")
    path = Path(value)
    if not path.is_absolute():
        raise JobFacadeError("owner_root_invalid", "the owner root must be an absolute workspace path")
    try:
        resolved = native_path(path).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise JobFacadeError("owner_root_invalid",
                             "the owner root must be an absolute workspace path") from exc
    if not resolved.is_dir():
        raise JobFacadeError("owner_root_absent", "the owner root does not exist")
    return resolved
