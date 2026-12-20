"""RF job request validation and binding to the forecast input."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Any, cast

from rf_forecast.engine.revenue_core import Collector, ForecastInputError, validate_document
from rf_forecast.jobs.rf_job_contract import PROTOCOL_SCHEMA, JobFacadeError

# Card 3A structured identity fields (all optional; company_query stays the
# required natural entry).  The same bounded opaque-token shape as the catalog.
_IDENTITY_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,191}$")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _optional_identity_fields(raw: dict[str, Any]) -> dict[str, str]:
    """Validate the optional Card 3A structured identity fields (additive).

    ``entity_id`` / ``market`` / ``exchange_mic`` / ``ticker`` are optional
    bounded opaque tokens.  Absent fields stay absent from the normalized
    scope, so legacy ``company_query``-only requests normalize identically.
    """
    fields: dict[str, str] = {}
    for key in ("entity_id", "market", "exchange_mic", "ticker"):
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not _IDENTITY_TOKEN_RE.fullmatch(value.strip()):
            raise JobFacadeError(
                "request_invalid",
                f"{key} must be an optional opaque bounded token when present",
            )
        fields[key] = value.strip()
    return fields


def normalize_request(raw: Any) -> dict[str, Any]:
    """Validate the fixed-shape rf-job/1 request and return the normalized job.

    The request carries content, never paths, command strings or credentials.
    The engine input document is validated fail-fast with the engine's own
    validator (revenue_core.validate_document) plus scope cross-checks.
    """
    if not isinstance(raw, dict):
        raise JobFacadeError("request_invalid", "the request must be a JSON object")
    if raw.get("schema_version") != PROTOCOL_SCHEMA:
        raise JobFacadeError("request_invalid", f"schema_version must be {PROTOCOL_SCHEMA}")
    if raw.get("workflow") != "full_research":
        raise JobFacadeError("request_invalid", "workflow must be full_research")
    company_query = raw.get("company_query")
    if not isinstance(company_query, str) or not company_query.strip():
        raise JobFacadeError("request_invalid", "company_query must be a non-empty string")
    identity_fields = _optional_identity_fields(raw)
    information_as_of = raw.get("information_as_of")
    if not isinstance(information_as_of, str):
        raise JobFacadeError("request_invalid", "information_as_of must be an ISO date string")
    try:

        date.fromisoformat(information_as_of)
    except ValueError as exc:
        raise JobFacadeError("request_invalid", "information_as_of must be an ISO date") from exc
    horizon = raw.get("horizon_end_year")
    if not _is_int(horizon):
        raise JobFacadeError("request_invalid", "horizon_end_year must be an integer")
    horizon_end_year: int = cast(int, horizon)
    scenario_set = raw.get("scenario_set")
    if (not isinstance(scenario_set, list) or not scenario_set
            or not all(isinstance(s, str) and s.strip() for s in scenario_set)
            or len(set(scenario_set)) != len(scenario_set)):
        raise JobFacadeError("request_invalid",
                             "scenario_set must be a non-empty list of unique scenario names")
    snapshots = raw.get("source_snapshot_ids", [])
    if (not isinstance(snapshots, list)
            or not all(isinstance(s, str) and s.strip() for s in snapshots)
            or len(set(snapshots)) != len(snapshots)):
        raise JobFacadeError("request_invalid",
                             "source_snapshot_ids must be a list of unique non-empty strings")
    idempotency_key = raw.get("idempotency_key")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 200:
        raise JobFacadeError("request_invalid", "idempotency_key must be a 1..200 character string")
    limits_ref = raw.get("limits_ref")
    if not isinstance(limits_ref, str) or not limits_ref.strip() or len(limits_ref) > 200:
        raise JobFacadeError("request_invalid", "limits_ref must be a 1..200 character string")
    forecast_input = raw.get("forecast_input")
    if not isinstance(forecast_input, dict):
        raise JobFacadeError("request_invalid",
                             "forecast_input must be the full RF input document object")
    _validate_forecast_input(forecast_input, information_as_of=information_as_of,
                             horizon_end_year=horizon_end_year, scenario_set=scenario_set)
    scope = {
        "workflow": "full_research",
        "company_query": company_query.strip(),
        "information_as_of": information_as_of,
        "horizon_end_year": horizon,
        "scenario_set": list(scenario_set),
        "source_snapshot_ids": list(snapshots),
        **identity_fields,
    }
    return {
        "scope": scope,
        "forecast_input": forecast_input,
        "idempotency_key_sha256": _sha256_text(idempotency_key.strip()),
        "limits_ref": limits_ref.strip(),
        "request_sha256": _sha256_text(json.dumps(raw, ensure_ascii=False, sort_keys=True,
                                                  allow_nan=False)),
    }


def _validate_forecast_input(document: dict[str, Any], *, information_as_of: str,
                             horizon_end_year: int, scenario_set: list[str]) -> None:
    """Fail-fast engine validation plus scope cross-checks (no writes)."""
    try:
        validate_document(document, collector=Collector())
    except ForecastInputError as exc:
        raise JobFacadeError("request_invalid",
                             f"forecast_input refused by the engine: {exc}") from exc
    if document.get("as_of_date") != information_as_of:
        raise JobFacadeError("request_invalid",
                             "forecast_input.as_of_date must equal information_as_of")
    years = document.get("forecast_years")
    if isinstance(years, list) and any(
            (not _is_int(year) or year > horizon_end_year) for year in years):
        raise JobFacadeError("request_invalid",
                             "forecast_input.forecast_years must not exceed horizon_end_year")
    document_scenarios: set[str] = set()
    for segment in document.get("segments", []):
        scenarios = segment.get("scenarios") if isinstance(segment, dict) else None
        if isinstance(scenarios, dict):
            document_scenarios.update(str(key) for key in scenarios)
    missing = [name for name in scenario_set if name not in document_scenarios]
    if missing:
        raise JobFacadeError("request_invalid",
                             "scenario_set contains scenarios the forecast_input does not model")
