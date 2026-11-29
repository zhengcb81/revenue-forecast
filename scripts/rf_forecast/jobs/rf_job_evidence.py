"""Interpret RF stage source receipts and freeze observed output."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from rf_forecast.sources.filing_upstream_cause import failure_observation
from rf_forecast.jobs.rf_job_store import write_job_json


def source_observations(envelope: dict[str, Any]) -> dict[str, Any] | None:
    source = envelope.get("source")
    if not isinstance(source, dict):
        return None
    receipt = source.get("reuse_receipt")
    if not isinstance(receipt, dict):
        return None
    downloads = receipt.get("download_calls")
    llm_calls = receipt.get("llm_calls")
    if type(downloads) is not int or downloads not in (0, 1):
        return None
    return {
        "download_events": downloads,
        # The v2 source chain never starts a model: llm_calls None means
        # "none invoked", observed directly from the producer receipt.
        "model_calls": 0 if llm_calls is None or type(llm_calls) is int and llm_calls == 0 else None,
        "source_outcome": receipt.get("outcome"),
    }


def companion_is_read_only(request: dict[str, Any]) -> bool:
    companion = request.get("companion_transcript")
    return companion is None or isinstance(companion, dict) and companion.get("intent") == "reuse_only"


def is_local_source_request(request: dict[str, Any]) -> bool:
    mode = str(request.get("mode") or "exact").strip().lower()
    return (request.get("schema_version") == "2.0" and mode == "exact"
            and request.get("filing_intent") == "reuse_only" and companion_is_read_only(request))


def confirms_no_provider_effect(observation: dict[str, Any]) -> bool:
    return (observation["provider_started"] is False and observation["usage_complete"] is True
            and observation["http_exchanges"] == observation["wire_body_bytes"] == observation["entity_body_bytes"] == 0
            and observation["http_observation"] is None and observation["cost_usd"] is not None
            and Decimal(observation["cost_usd"]) == 0)


def source_failure_observations(stderr: bytes, *, companion_read_only: bool) -> dict[str, Any] | None:
    """Real resource observations from a failed source attempt's stderr doc.

    The filing-fetch ``calls`` counter counts local company-wiki subprocess
    invocations (fetch_filing.py: "every real company-wiki subprocess
    invocation"), NOT paid model calls, so it is recorded as
    ``acquisition_calls`` and never enters the paid-call budget.
    """
    try:
        payload = json.loads(stderr.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    observations: dict[str, Any] = {}
    downloads = payload.get("downloads")
    if isinstance(downloads, int) and not isinstance(downloads, bool):
        observations["download_events"] = downloads
    calls = payload.get("calls")
    if isinstance(calls, int) and not isinstance(calls, bool):
        observations["acquisition_calls"] = calls
    observed = failure_observation(payload)
    reason = observed.get("source_failure_reason") or payload.get("error_code")
    if isinstance(reason, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,80}", reason):
        observations["failure_reason"] = reason
    cause = observed.get("upstream_cause")
    companion = observed.get("companion_observation")
    acquisition = observed.get("acquisition_observation")
    failure = observed.get("acquisition_failure")
    usage = failure["acquisition_usage"] if failure is not None else None
    failure_unconfirmed = (failure is not None and (failure["provider_started"] is not False
                            or failure["usage_complete"] is not True
                            or (usage is not None and (usage["response_bytes"] != 0
                                or Decimal(usage["cost_usd"]) != 0))))
    source_may_have_effect = failure_unconfirmed or (acquisition is not None
                                                     and not confirms_no_provider_effect(acquisition))
    if source_may_have_effect:
        observations["source_effect_unconfirmed"] = True
    if (observations.get("download_events") == 0 and cause is not None
            and cause.get("provider_started") is False and cause.get("usage_complete") is True
            and (companion_read_only or companion is not None)
            and not source_may_have_effect):
        observations["source_no_external_effect"] = True
        observations["model_calls"] = 0
    return observations or None


def local_stage_observations(stage: str) -> dict[str, Any]:
    # The compute engine is a pure calculator (never touches the network and
    # starts no model); the publication audit is a read-only registry check.
    return {
        "download_events": 0,
        "model_calls": 0,
        "basis": "engine_is_pure_calculator" if stage == "compute" else "read_only_audit",
    }


def freeze_source_artifact(stdout: bytes, artifact_path: Path) -> dict | None:
    """Capture the source stage's stdout envelope as the durable artifact."""
    try:
        envelope = json.loads(stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(envelope, dict) or envelope.get("schema_version") != "source-preparation-result/1":
        return None
    write_job_json(artifact_path, envelope)
    return envelope
